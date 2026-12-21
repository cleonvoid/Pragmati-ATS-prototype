"""Pure simulations. Inputs are already scoped to active requests and this run's roster."""
from copy import deepcopy
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.scout import matching
from app.scout.ledger import Conflict, FINAL
from app.scout.workflow import day, required


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Patch(Strict):
    key: str
    start: str | None = None
    days: int | None = Field(default=None, ge=-3650, le=3650)
    skills: dict[str, Literal["required", "preferred", "remove"]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def supported(self):
        required(not (self.start is not None and self.days is not None), "Choose one date adjustment.")
        required(set(self.skills) <= set(matching.SKILLS), "That skill is outside the verified vocabulary.")
        if self.start is not None:
            required(day(self.start) == self.start, "Use YYYY-MM-DD in local time.")
        return self


def active(state):
    return [r for r in state["requests"] if r["status"] not in FINAL]


def target(requests, key):
    r = next((r for r in requests if r["key"] == key), None)
    required(r, "Choose an active request and refresh the desk.")
    return r


def shift(start, days):
    try:
        return (date.fromisoformat(start) + timedelta(days=days)).isoformat()
    except OverflowError:
        raise Conflict("Choose a date in range.") from None


def revise(request, patch, origin=None):
    """Only the explicit fields may change. Follow-up delays replace the previous delay."""
    result = deepcopy(request)
    if patch.days is not None:
        result["start"] = shift(origin or request["start"], patch.days)
    elif patch.start:
        result["start"] = patch.start
    if patch.skills:
        for field in ("required", "preferred"):
            values = [s for s in request[field] if s not in patch.skills or patch.skills[s] == field]
            values.extend(s for s in matching.SKILLS if patch.skills.get(s) == field and s not in values)
            result[field] = values
        required(result["required"], "Keep at least one required skill.")
    return result


def differences(before, after):
    def category(r, s):
        return next((f.title() for f in ("required", "preferred") if s in r[f]), "Absent")
    fields = [("Start date", before["start"], after["start"])]
    fields += [(s, category(before, s), category(after, s)) for s in matching.SKILLS]
    return [dict(field=f, before=a, after=b) for f, a, b in fields if a != b]


def summary(plan):
    assignments = plan["optimized"]
    return dict(coverage=matching.coverage(assignments, len(plan["matrix"])), assignments=assignments,
                eligible={k: [m["alias"] for m in rows if m["exact"]] for k, rows in plan["matrix"].items()})


def compare(requests, current, projected, key):
    before, after = summary(current), summary(projected)
    matched = after["assignments"]
    delta = len(matched) - len(before["assignments"])
    assignment_changes = matching.changes(projected["matrix"], before["assignments"], matched)
    gained, lost, remaining = {}, {}, {}
    for r in requests:
        k = r["key"]
        a, b = (set(s["eligible"][k]) for s in (before, after))
        gained[k], lost[k] = sorted(b-a), sorted(a-b)
        if k not in matched:
            remaining[k] = []
            for m in projected["matrix"][k]:
                reasons = m["blockers"] + m["concessions"]
                if r["clarify"]:
                    reasons = ["Awaiting clarification"]
                elif k in projected["holds"] and projected["holds"][k] != m["alias"]:
                    reasons = ["Existing reservation retained"]
                remaining[k].append(dict(alias=m["alias"], reasons=reasons or ["Capacity used elsewhere"]))
    return dict(current=before, projected=after, gain=delta, improved=delta > 0, changed=assignment_changes,
                other_requests=[c for c in assignment_changes if c["key"] != key],
                newly_eligible=gained, lost_eligibility=lost, remaining=remaining,
                fulfilled=key in matched, becomes_fulfillable=key in matched and key not in before["assignments"])


def options(requests, pool, plan, key):
    """Eligibility can change only at an availability boundary. Check full allocations there."""
    r = target(requests, key)
    if key in plan["optimized"] or r["clarify"] or key in plan["holds"]:
        return []
    dates = sorted({e["date"] for e in pool if e["free"] and not e["busy"] and e["date"] and e["date"] > r["start"]})
    choices = []
    for skill in [None, *r["required"]]:
        if skill and len(r["required"]) == 1:
            continue
        # Keep the earliest target match and, if different, the earliest net gain.
        seen = False
        for start in [r["start"], *dates]:
            if not skill and start == r["start"]:
                continue
            proposal = Patch(key=key, start=start, skills={skill: "preferred"} if skill else {})
            changed = revise(r, proposal)
            result = matching.allocate([changed if t["key"] == key else t for t in requests], pool)
            alias = result["optimized"].get(key)
            gain = len(result["optimized"]) - len(plan["optimized"])
            if not alias or (seen and gain <= 0):
                continue
            delay = (date.fromisoformat(start) - date.fromisoformat(r["start"])).days
            choices.append(dict(key=key, skill=skill, start=start, delay=delay, alias=alias, gain=gain,
                                coverage=matching.coverage(result["optimized"], len(requests)),
                                changed=matching.changes(result["matrix"], plan["optimized"], result["optimized"])))
            if gain > 0:
                break
            seen = True
    # Do not recommend weakening evidence if waiting alone does at least as well, just as soon.
    choices = [x for x in choices if not x["skill"] or not any(
        not y["skill"] and y["delay"] <= x["delay"] and y["gain"] >= x["gain"] for y in choices)]
    return sorted(choices, key=lambda x: (-x["gain"], bool(x["skill"]), x["delay"]))


def clarification(request, diff):
    terms = [("a start by " + c["after"] if c["field"] == "Start date" else
              c["field"] + " as " + c["after"].lower() if c["after"] != "Absent" else
              "removing " + c["field"]) for c in diff]
    return (f"Hello {request['client']} team, could you confirm whether " + " and ".join(terms) +
            " would work for you? All other requirements would stay the same.") if terms else ""


def preview(requests, pool, patch, *, retire_proposal=False):
    r = target(requests, patch.key)
    current = matching.allocate(requests, pool)
    updated = revise(r, patch)
    diff = differences(r, updated)
    # A real confirmed edit supersedes its own outstanding proposal. Ordinary what-ifs keep all holds.
    if retire_proposal and diff:
        required((r["proposal"] or {}).get("status") != "accepted")
        updated["proposal"] = None
    changed = [updated if t["key"] == patch.key else t for t in requests]
    projected = matching.allocate(changed, pool)
    return dict(**compare(changed, current, projected, patch.key), diff=diff, start=updated["start"],
                clarification=clarification(r, diff), options=options(changed, pool, projected, patch.key))


def presets(requests, pool, key):
    comparisons = []
    for days in [0, 1, 3, 5, 7, 14]:
        try:
            shift(target(requests, key)["start"], days)
        except Conflict:
            continue
        result = preview(requests, pool, Patch(key=key, days=days))
        comparisons.append(dict(days=days, start=result["start"], coverage=result["projected"]["coverage"],
                                newly_eligible=result["newly_eligible"][key],
                                alias=result["projected"]["assignments"].get(key)))
    return comparisons
