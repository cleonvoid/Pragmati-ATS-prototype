"""A single, versioned rehearsal ledger in a pod-level note. All changes are atomic."""

import json
from contextlib import contextmanager
from datetime import datetime

from app.core import shortlists
from app.core.locks import lock_for_update
from app.db.session import tenant_tx
from app.scout.matching import SKILLS, allocate, impact
from app.scout.scenario import ICT, RECRUITER, enabled, initial, now

NOTE = "a5a04b62-4de8-42a9-bc91-22b9e5b2d460"
FINAL = ("Closed", "Expired")


class Conflict(Exception):
    pass


def read(conn):
    row = conn.execute("select body from pod_notes where id=%s and candidate_id is null", (NOTE,)).fetchone()
    return json.loads(row[0]) if row else {}


@contextmanager
def edit(persona=RECRUITER):
    if not enabled() or persona != RECRUITER:
        raise Conflict("Demo seat required.")
    with tenant_tx(persona) as conn:
        conn.execute("select pg_advisory_xact_lock(648298112)")
        state = read(conn)
        before = json.dumps(state)
        yield conn, state
        if state and json.dumps(state) != before:
            state["version"] += 1
            if before == "{}":
                conn.execute("""insert into pod_notes(id,tenant_id,pod_id,body)
                                values(%s,current_setting('app.tenant_id'),current_setting('app.pod_id'),%s)""",
                             (NOTE, json.dumps(state)))
            else:
                conn.execute("update pod_notes set body=%s where id=%s", (json.dumps(state), NOTE))


def event(state, kind, text, key=None, source="ATS", status="Recorded"):
    entry = dict(seq=len(state["events"]) + 1, at=now(), kind=kind, text=text,
                 key=key, source=source, status=status)
    state["events"].append(entry)
    return entry["seq"]


def add_request(state, key, source="Simulator", **fields):
    existing = next((r for r in state["requests"] if r["key"] == key), None)
    if existing:
        if existing["status"] in FINAL:
            raise Conflict("This client’s request has ended. Reset the rehearsal to use this slot again.")
        return
    r = initial(key, state["start"])
    r.update(fields)
    state["requests"].append(r)
    event(state, "Request received", f"{r['client']} needs a {r['level'].lower()} engineer", key, source, "New")


def roster(conn, state):
    records = conn.execute("""
        select c.id::text, c.skills, c.seniority, c.availability, c.available_from,
               exists(select 1 from submittals s where s.candidate_id=c.id and s.status in ('active','placed'))
          from candidates c where c.id=any(%s::uuid[]) and confidentiality_tier='standard'
    """, (list(state["ids"].values()),))
    aliases = {cid: alias for alias, cid in state["ids"].items()}
    pool = []
    for cid, skills, level, availability, start, busy in records:
        alias = aliases[cid]
        pool.append(dict(alias=alias, skills=[s for s in SKILLS if s in skills],
                         absent=[s for s in SKILLS if s not in skills and s in state.get("absent", {}).get(alias, [])],
                         level=(level or "").title() if level in ("junior","mid","senior","lead") else "Unknown",
                         free=availability == "available", date=start.isoformat() if start else None, busy=busy))
    return sorted(pool, key=lambda e: e["alias"])


def revoke(conn, p):
    if p.get("lid"):
        shortlists.revoke_link(conn, p["sid"], p["lid"])


def lock_reviews(conn, state):
    # Always lock the shortlists before any of their links, including during a reset.
    reviews = [r["proposal"] for r in state["requests"] if r.get("proposal") and r["proposal"].get("sid")]
    for p in reviews:
        lock_for_update(conn, shortlist_id=p["sid"])
    for p in reviews:
        if p.get("lid"):
            lock_for_update(conn, link_id=p["lid"])


def retire(conn, r, status):
    p = r["proposal"]
    if p:
        revoke(conn, p)
        p["status"] = status
        r["proposals"].append(p)
        r["proposal"] = None


def reviews(conn, state):
    changed = False
    for r in state["requests"]:
        p = r["proposal"]
        if not p or not p.get("lid") or p["status"] == "accepted":
            continue
        link = conn.execute("""select last_used_at is not null, revoked_at is not null or expires_at<=now()
                               from guest_links where id=%s and shortlist_id=%s""", (p["lid"], p["sid"])).fetchone()
        decision = conn.execute("""select decision,reason from shortlist_decisions where link_id=%s and item_id=%s
                                   order by decided_at asc,id asc limit 1""", (p["lid"], p["iid"])).fetchone()
        if link and link[0] and not p.get("opened"):
            p["opened"] = True
            event(state, "Guest review", "Anonymous review opened", r["key"], "Guest", "Opened")
            changed = True
        if decision:
            if decision[0] == "approve":
                p["status"] = "accepted"
                event(state, "Client accepted", f"Engineer {p['alias']} approved for review", r["key"], "Guest", "Accepted")
                revoke(conn, p)
            else:
                r["rejected"][p["alias"]] = decision[1]
                retire(conn, r, "rejected")
                event(state, "Client declined", decision[1].replace("_", " ").capitalize(), r["key"], "Guest", "Rejected")
            changed = True
        elif not link or link[1]:
            retire(conn, r, "expired")
            event(state, "Review expired", "The review window ended", r["key"], status="Expired")
            changed = True
    return changed


def update_status(r, plan):
    p, key = r["proposal"], r["key"]
    if p:
        if plan["optimized"].get(key) != p["alias"]:
            return "Needs review"
        if p["status"] == "accepted":
            return "Accepted"
        return {"draft": "Awaiting approval", "approved": "Approved", "released": "Awaiting response",
                "sent": "Proposal sent"}[p["status"]]
    if r["clarify"]:
        return "Clarification"
    if key in plan["optimized"]:
        return "Match found"
    return "Monitoring"


def refresh(conn, state, force=False, *, already_checked=False):
    """After outbox delivery or any other authoritative change, reconcile even with no open browser."""
    if not state:
        return
    changed = False
    if not already_checked:
        lock_reviews(conn, state)
        changed = reviews(conn, state)
    pool = roster(conn, state)
    before = state["pool"]
    changed |= pool != before
    for r in state["requests"]:
        accepted = (r["proposal"] or {}).get("status") == "accepted"
        if r["status"] not in FINAL and not accepted and r["expires"] and r["expires"] < datetime.now(ICT).date().isoformat():
            retire(conn, r, "expired")
            r["status"] = "Expired"
            changed = True
            event(state, "Request expired", "Monitoring stopped", r["key"], status="Expired")
    if not (force or changed):
        return
    old = {e["alias"]: e for e in before}
    for e in pool:
        a = e["alias"]
        if a not in old or old[a] == e:
            continue
        if not old[a]["free"] and e["free"]:
            delivered = conn.execute("""select 1 from events where event_name='bench_rolloff_received'
                                        and properties->>'candidate_id'=%s""", (state["ids"][a],)).fetchone()
            local = state.pop("local_release", False)
            event(state, "Engineer available", f"Engineer {a} became available",
                  source="Simulator" if local else "ERP" if delivered else "ATS")
        elif old[a]["busy"] and not e["busy"]:
            event(state, "Conflict cleared", f"Engineer {a} is no longer submitted")
        else:
            event(state, "Bench changed", f"Engineer {a} updated")
    state["pool"] = pool
    active = [r for r in state["requests"] if r["status"] not in FINAL]
    for r in active:
        p = r["proposal"]
        if p and p["status"] in ("draft", "approved") and p["evidence"] not in pool:
            kind = "Draft superseded" if p["status"] == "draft" else "Approval invalidated"
            retire(conn, r, "stale")
            event(state, kind, "Candidate evidence or availability changed", r["key"])
    previous = state["plan"]
    plan = allocate(active, pool)
    # Resolve all invalid reservations before publishing any allocation or queue changes.
    # Removing a hold cannot make another fixed, eligible reservation ineligible.
    withdrawn = False
    for r in active:
        p = r["proposal"]
        if p and p["status"] in ("released", "sent") and plan["optimized"].get(r["key"]) != p["alias"]:
            retire(conn, r, "stale")
            event(state, "Review withdrawn", "No longer eligible. Contact the reviewer.", r["key"])
            withdrawn = True
    if withdrawn:
        plan = allocate(active, pool)
    if changed and previous and pool != before and active:
        event(state, "Bench rechecked", f"Reevaluated {len(active)} active request" + ("s" if len(active) != 1 else ""))
    for r in active:
        key, p = r["key"], r["proposal"]
        alias = plan["optimized"].get(key)
        if p and p["status"] == "draft" and alias != p["alias"]:
            retire(conn, r, "stale")
            event(state, "Draft superseded", "Allocation changed", key)
        r["evaluated"] = now()
        r.setdefault("updated", r["evaluated"])
        status = update_status(r, plan)
        if status != r["status"]:
            r["updated"] = now()
            if status == "Needs review":
                event(state, "Hold needs review", f"Engineer {p['alias']} no longer meets the requirements",
                      key, status=status)
            elif status == "Accepted" and r["status"] == "Needs review":
                event(state, "Hold restored", f"Engineer {p['alias']} is eligible again", key, status=status)
            elif status == "Monitoring":
                event(state, "Monitoring", "No exact assignment. Watching the bench.", key, status=status)
        r["status"] = status
        if alias and not r["proposal"] and (alias != previous.get("optimized", {}).get(key)
                                             or r.get("evaluated_revision") != r["revision"]):
            seq = event(state, "New match", f"Engineer {alias} meets all mandatory requirements", key, status=status)
            state["queue"].append(dict(seq=seq, key=key, alias=alias, revision=r["revision"]))
        r["evaluated_revision"] = r["revision"]
    if not previous and any(e["busy"] for e in pool):
        event(state, "Conflict detected", "Active submissions excluded from the search")
    if plan["optimized"] != previous.get("optimized") and len(plan["optimized"]) > len(plan["baseline"]):
        event(state, "Allocation improved", f"{len(plan['optimized'])} requests covered instead of {len(plan['baseline'])}")
    # Keep just the first unread notification per active opportunity, including
    # when a rehearsal saved by an older build already has duplicate entries.
    pending = {r["key"]: (r["revision"], plan["optimized"].get(r["key"]))
               for r in active if not r["proposal"]}
    unread = {}
    for q in state["queue"]:
        if pending.get(q["key"]) == (q["revision"], q["alias"]):
            unread.setdefault(q["key"], q)
    state["queue"] = list(unread.values())
    state["plan"] = plan


def snapshot(state):
    """Allowlist projection. No free-text correspondence, internal identifiers, recipient or URL."""
    plan = state["plan"]
    cards = []
    for r in state["requests"]:
        if r["status"] in FINAL:
            continue
        card = {k:r[k] for k in ("key","client","required","preferred","level","start","flexible","clarify","status","updated","evaluated","privacy")}
        rows = plan["matrix"][r["key"]]
        card["exact"] = [m["alias"] for m in rows if m["exact"]]
        card["alternatives"] = sorted([m for m in rows if m["alternative"]],
                                      key=lambda m: (len(m["concessions"]), bool(m["missing"] or m["unverified"]), m["late"]))
        card["alternatives"] = [m for m in card["alternatives"] if m["alias"] not in plan["optimized"].values()]
        cards.append(card)
    metrics = dict(active=len(cards), available=sum(e["free"] and bool(e["date"]) and not e["busy"]
                                                   and e["alias"] not in plan["holds"].values() for e in state["pool"]),
                   eligible=sum(len(r["exact"]) for r in cards), monitored=sum(r["status"]=="Monitoring" for r in cards),
                   pending=sum(r["status"]=="Awaiting approval" for r in cards), coverage=len(plan["optimized"]))
    return dict(requests=cards, pool=state["pool"], events=state["events"], metrics=metrics, plan={**plan, 'impact': impact(cards, plan)},
                queue=state["queue"], version=state["version"], synced=now())
