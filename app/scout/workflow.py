"""Scoped request updates, immutable proposal revisions, and one-shot guest handoff."""

from datetime import date, timedelta
import hashlib
import json
import os
import re
import uuid

from app.config.tenants import masking_profile
from app.core import masking, shortlists
from app.core.locks import lock_for_update, note_locks
from app.scout.ledger import Conflict, FINAL, event, retire, roster
from app.scout.matching import LEVELS, SKILLS
from app.scout.scenario import CHALLENGE, PRIVACY, PRODUCTION, RECRUITER, now
from app.web import guest_auth


def required(condition, reason="This view is stale. Refresh the desk and review the current match."):
    if not condition:
        raise Conflict(reason)


def get_request(s, key):
    r = next((r for r in s["requests"] if r["key"] == key), None)
    required(r and r["status"] not in FINAL and r["status"] != "Accepted")
    return r


def day(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (ValueError, TypeError):
        raise Conflict("Choose a valid start date.") from None


def constraints(form):
    skills, preferred = form.getlist("required"), form.getlist("preferred")
    required(skills and set(skills+preferred) <= set(SKILLS) and not set(skills) & set(preferred),
             "Choose required skills and remove any overlap with preferences.")
    required(form.get("level") in LEVELS, "Choose a seniority level.")
    return dict(required=[s for s in SKILLS if s in skills], preferred=[s for s in SKILLS if s in preferred],
                start=day(form.get("start")), flexible=form.get("flexible") == "yes",
                level=form["level"], clarify=form.get("clarify") == "yes",
                expires=day(form["expires"]) if form.get("expires") else None)


def feedback(conn, s, r, action, form):
    if action == "challenge":
        changes = dict(required=list(dict.fromkeys(r["required"]+[PRODUCTION])),
                       preferred=[t for t in r["preferred"] if t != PRODUCTION], privacy=True)
        reply = CHALLENGE
    elif action == "relax":
        date_str = (date.fromisoformat(s["start"])+timedelta(days=7)).isoformat()
        changes = dict(start=date_str, flexible=True, clarify=False)
        reply = f"Actually, production starts later. {date_str} is fine."
    elif action == "optional":
        changes = dict(required=[t for t in r["required"] if t != "Banking"],
                       preferred=list(dict.fromkeys(r["preferred"]+["Banking"])))
        reply = "Banking experience is optional."
    else:
        changes = constraints(form)
        reply = form.get("reply", "").strip()
        required(0 < len(reply) <= 1200, "Record the client reply before changing constraints.")
        if re.search(r"phone|personal|contact detail|điện thoại|liên hệ riêng", reply, re.I):
            changes["privacy"] = True
    if r["history"] and r["history"][-1]["reply"] == reply and all(r[k] == v for k,v in changes.items()):
        return
    record_change(conn, s, r, changes, reply, "Recruiter" if action == "update" else "Simulator")


def record_change(conn, s, r, changes, reply, source):
    previous = {k:r[k] for k in ("required","preferred","level","start","flexible","expires","clarify","privacy")}
    r["history"].append(dict(at=now(), before=previous, reply=reply, revision=r["revision"]))
    r.update(changes)
    r["revision"] += 1
    r["updated"] = now()
    if r["proposal"]:
        retire(conn, r, "superseded")
        event(s, "Proposal withdrawn", "Requirements changed. Fresh approval needed.", r["key"])
    event(s, "Requirements changed", "Client constraints updated", r["key"],
          source)
    if r["privacy"]:
        event(s, "Privacy protected", "Personal details withheld", r["key"])


def fingerprint(r, p):
    material = [r["key"], r["thread"], r["revision"], p["id"], p["alias"], p["recipient"],
                p["body"], p["evidence"], p["profile"], os.getenv("SCOUT_REVIEW_ORIGIN", "")]
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()


def preview(conn, cid):
    masked = masking.mask(conn, cid, purpose="preview", profile=masking_profile(RECRUITER.tenant_id))
    required(isinstance(masked, masking.Masked), "This profile needs a privacy review.")
    return masked.sha256


def draft(conn, s, r, form):
    alias = s["plan"]["optimized"].get(r["key"])
    required(alias and alias == form.get("alias") and not r["clarify"])
    recipient = form.get("recipient", "").strip()
    required(re.fullmatch(r"[A-Za-z0-9._+-]{1,64}@[A-Za-z0-9.-]{1,125}\.[A-Za-z]{2,24}", recipient),
             "Enter one reviewer address.")
    existing = r["proposal"]
    required(not existing or existing["status"] in ("draft","approved"))
    evidence = next(e for e in s["pool"] if e["alias"] == alias)
    greeting = {"follow":"Thanks for waiting. A new match is available.",
                "reply":"Thank you for clarifying the requirements.",
                "offer":"Thank you for your staffing request."}.get(form.get("tone"))
    required(greeting, "Choose an introduction.")
    facts = ", ".join(r["required"])
    body = (f"Hello {r['client']} team,\n\n{greeting} I can offer a {evidence['level'].lower()} engineer "
            f"for {r['start']}. Verified experience includes {facts}. "
            + (PRIVACY + " " if r["privacy"] else "")
            + "Please review the anonymous profile and let me know if you would like an introduction.\n\n[Private review link]")
    profile = preview(conn, s["ids"][alias])
    if (existing and existing["body"] == body and existing["recipient"] == recipient
            and existing["profile"] == profile and existing["digest"] == fingerprint(r, existing)):
        return
    retire(conn, r, "superseded")
    p = r["proposal"] = dict(id=str(uuid.uuid4()), alias=alias, recipient=recipient, body=body,
                             status="draft", evidence=evidence, profile=profile,
                             revision=r["revision"])
    p["sid"] = shortlists.create_shortlist(conn, "Anonymous review")
    p["digest"] = fingerprint(r, p)
    event(s, "Anonymous profile prepared", f"Engineer {alias} ready for recruiter approval", r["key"],
          status="Awaiting approval")


def authorize(conn, s, r, action, form):
    p = r["proposal"]
    required(p and p["digest"] == form.get("digest") == fingerprint(r,p))
    required(p["alias"] == s["plan"]["optimized"].get(r["key"]))
    cid = s["ids"][p["alias"]]
    if action == "approve":
        required(p["status"]=="draft" and form.get("consent")=="yes",
                 "Explicit approval of the exact message and recipient is required.")
        lock_for_update(conn, candidate_id=cid)
        required(p["evidence"] in roster(conn,s) and preview(conn,cid)==p["profile"])
        p.update(status="approved", approved=now(), approval=p["digest"])
        event(s, "Recruiter approval", f"Engineer {p['alias']} approved for sharing", r["key"], "Recruiter", "Approved")
        return
    required(p["status"]=="approved" and p["approval"]==p["digest"], "A fresh approval is required.")
    sid = p["sid"]
    iid = shortlists.add_item(conn, sid, cid, profile=masking_profile(RECRUITER.tenant_id))
    # add_item has locked the candidate. Re-read the current bench under that lock.
    required(p["evidence"] in roster(conn,s) and preview(conn,cid)==p["profile"])
    lid = str(uuid.uuid4())
    token, digest = guest_auth.mint(RECRUITER.tenant_id, lid, 24)
    shortlists.create_link(conn, sid, link_id=lid, token_sha256=digest, reviewer_label="Reviewer", hours=24)
    p.update(sid=sid, iid=iid, lid=lid, status="released", released=now())
    event(s, "Private review issued", "Waiting for client review", r["key"], "Recruiter", "Awaiting response")
    return token


def simulate(conn, s, action):
    if action == "withdraw":
        cid = s["ids"]["A"]
        lock_for_update(conn, candidate_id=cid)
        note_locks(conn, ("submittals", cid))
        conn.execute("""update submittals set status='withdrawn', updated_at=now() where candidate_id=%s
                        and status='active' and pod_id=current_setting('app.pod_id')""", (cid,))
    else:
        cid = s["ids"]["D"]
        lock_for_update(conn, candidate_id=cid)
        free = action == "local"
        s["local_release"] = free
        conn.execute("""update candidates set availability=%s,available_from=%s,updated_at=now()
                        where id=%s and availability!='placed'""",
                     ("available" if free else "assigned", s["start"] if free else None, cid))
    event(s, "Synthetic input", {"withdraw":"Submission withdrawn for Engineer A",
                                  "local":"Local availability update for Engineer D",
                                  "unavailable":"Engineer D assigned to a project"}[action], source="Simulator")


def apply(conn, s, action, key, form):
    if action in ("gap","unverified"):
        # A synthetic evidence source only. Never override positive ATS evidence.
        engineer = next((e for e in s["pool"] if e["alias"] == "B"), None)
        required(engineer and "Banking" not in engineer["skills"],
                 "Engineer B already has verified banking evidence.")
        absent = s.setdefault("absent", {})
        if bool(absent.get("B")) != (action == "gap"):
            absent["B"] = ["Banking"] if action == "gap" else []
            message = ("Engineer B confirmed no banking experience" if action == "gap"
                       else "Engineer B’s banking experience is unverified")
            event(s, "Evidence updated", message, source="Simulator")
        return
    if action in ("withdraw","local","unavailable"):
        return simulate(conn, s, action)
    r = get_request(s, key)
    required(str(r["revision"]) == form.get("revision"))
    p = r["proposal"]
    if action == "reopen":
        required(r["status"] == "Needs review" and p and p["status"] == "accepted"
                 and s["plan"]["optimized"].get(key) != p["alias"] and p["digest"] == form.get("digest")
                 and form.get("confirmed") == "yes",
                 "Confirm that the accepted hold still needs review before reopening.")
        # Retain the actual decision. Reopening releases a reservation, never a rejection.
        p["released_hold_at"] = now()
        retire(conn, r, "accepted")
        r["revision"] += 1
        event(s, "Request reopened", f"Recruiter released the hold on Engineer {p['alias']}", key, "Recruiter")
        return
    required(not p or p["status"] != "accepted", "Review the accepted reservation before making changes.")
    if action in ("challenge", "relax", "optional", "update"):
        feedback(conn, s, r, action, form)
    elif action == "draft":
        draft(conn, s, r, form)
    elif action in ("approve","issue"):
        return authorize(conn, s, r, action, form)
    elif action == "sent":
        p = r["proposal"]
        required(p and p["status"]=="released" and p["digest"]==form.get("digest") and form.get("confirmed")=="yes")
        p["status"] = "sent"
        event(s, "Delivery reported", "Recruiter confirmed an external send", key, "Recruiter", "Proposal sent")
    elif action in ("reject","cancel","close","expire"):
        p = r["proposal"]
        if action in ("cancel","reject"):
            required(p and p["digest"]==form.get("digest"))
        if action == "reject":
            required(p["status"] in ("released", "sent"),
                     "Client feedback requires an issued review. Withdraw an unused draft instead.")
            required(form.get("reason") in ("skills_gap","availability","experience_level","other"))
            r["rejected"][p["alias"]] = form["reason"]
        retire(conn, r, {"reject":"rejected","cancel":"cancelled","close":"closed","expire":"expired"}[action])
        if action in ("close","expire"):
            r["status"] = "Closed" if action == "close" else "Expired"
        event(s, "Request updated", {"close":"Request closed","expire":"Request expired",
              "reject":"Client rejection recorded","cancel":"Proposal withdrawn"}[action], key, "Recruiter")
    elif action == "ack":
        s["queue"] = [q for q in s["queue"] if q["key"]!=key or str(q["seq"])!=form.get("seq")]
    else:
        raise Conflict("Unknown operation.")
