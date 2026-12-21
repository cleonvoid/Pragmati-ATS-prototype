"""Structured, session-bound review. Only a confirmed, revalidated diff can reach the ledger."""
from time import monotonic
from typing import Literal
import uuid

from pydantic import Field

from app.core.locks import lock_for_update
from app.scout import decisions as ds, ledger, presentation, workflow
from app.scout.workflow import required


class Proposal(ds.Strict):
    run: str
    revision: int
    patch: ds.Patch
    source: Literal["Manual", "Dot-guided"]
    message: Literal["Client reply", "Follow-up", "Clarification"] = "Client reply"
    protected: list[Literal["Phone", "Identity", "Personal contact", "Private review", "Other client"]] = Field(default_factory=list)
    ambiguous: list[Literal["Start date", "Skill priority", "Seniority", "Other"]] = Field(default_factory=list)


class Reference(ds.Strict):
    review: str


class Confirmation(Reference):
    confirmed: bool


def evaluate(state, proposal):
    p = proposal.patch
    r = workflow.get_request(state, p.key)
    required(proposal.run == state["run"] and proposal.revision == r["revision"])
    required((r["proposal"] or {}).get("status") != "accepted", "Accepted holds are protected.")
    result = ds.preview(ds.active(state), state["pool"], p, retire_proposal=True)
    fields = [d["field"] for d in result["diff"]]
    unchanged = [r["level"], *(s for s in r["required"] if s not in fields)]
    unchanged += [s+" (preferred)" for s in r["preferred"] if s not in fields]
    if "Start date" not in fields:
        unchanged.append(r["start"])
    return dict(**result, revision=r["revision"], source=proposal.source, message=proposal.message,
                unchanged=unchanged, protected=proposal.protected, ambiguous=proposal.ambiguous,
                supersedes=bool(fields and r["proposal"]), confirmable=bool(fields and not proposal.ambiguous))


def prepare(request, state, proposal):
    result = evaluate(state, proposal)
    with presentation.lock:
        session = presentation.get(request, state, True)
        session.expires = monotonic() + presentation.TTL
        session.review = dict(id=uuid.uuid4().hex, proposal=proposal.model_dump(), version=state["version"],
                              pool=state["pool"], result=result, applied=None)
        return dict(**result, review=session.review["id"])


def lookup(request, state, ref):
    session = presentation.get(request, state)
    required(session and session.review and session.review["id"] == ref.review,
             "Review expired or superseded. Preview the changes again.")
    return session


def discard(request, state, ref):
    with presentation.lock:
        lookup(request, state, ref).review = None
    return {"discarded": True}


def confirm(request, persona, ref):
    required(ref.confirmed is True, "Explicit confirmation is required.")
    with presentation.lock:
        with ledger.edit(persona) as (conn, state):
            session = lookup(request, state, ref)
            review = session.review
            if review["applied"]:
                return review["applied"]
            required(review["version"] == state["version"], "The live plan changed. Review a fresh preview.")
            ledger.lock_reviews(conn, state)
            for cid in sorted(state["ids"].values()):
                lock_for_update(conn, candidate_id=cid)
            ledger.refresh(conn, state)
            proposal = Proposal.model_validate(review["proposal"])
            result = evaluate(state, proposal)
            required(state["pool"] == review["pool"] and result == review["result"],
                     "Availability or impact changed. Review a fresh preview.")
            required(result["confirmable"], "Clarify uncertainties and select a genuine change first.")
            key = proposal.patch.key
            r = workflow.get_request(state, key)
            updated = ds.revise(r, proposal.patch)
            changes = {f: updated[f] for f in ("required", "preferred", "start")}
            if proposal.protected:
                changes["privacy"] = True
            # No raw feedback, contact data or client-supplied instructions in the ledger.
            note = proposal.message + " · " + proposal.source + " · " + ", ".join(
                d["field"] + " " + d["before"] + " → " + d["after"] for d in result["diff"])
            workflow.record_change(conn, state, r, changes, note, "Recruiter")
            ledger.refresh(conn, state, True, already_checked=True)
            required(state["plan"]["optimized"] == result["projected"]["assignments"])
            answer = dict(revision=r["revision"], assigned=state["plan"]["optimized"].get(key))
        # Mark success only after the database transaction has committed.
        review["applied"] = answer
        return answer
