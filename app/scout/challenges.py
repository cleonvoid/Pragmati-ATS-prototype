"""Replay a short chain from the live snapshot. Only controlled descriptions reach the projector."""
from copy import deepcopy
from typing import Literal

from pydantic import model_validator

from app.scout import decisions as ds, matching
from app.scout.workflow import required


class Question(ds.Strict):
    kind: Literal["change", "compare", "minimum", "unavailable", "earlier", "critical", "why",
                  "optimize", "priority", "reverse", "bottleneck", "privacy", "unsupported"]
    key: str | None = None
    alias: str | None = None
    patch: ds.Patch | None = None
    date: str | None = None
    protection: Literal["identity", "conflict", "send", "link"] | None = None


    @model_validator(mode="after")
    def validate_question(self):
        fields = {
            "why": {"key", "alias"}, "earlier": {"alias", "date"}, "unavailable": {"alias"},
            "change": {"patch"}, "privacy": {"protection"}, "priority": {"key"},
            "compare": {"key"}, "minimum": {"key"},
        }
        supplied = set(self.model_dump(exclude_none=True)) - {"kind"}
        required(supplied == fields.get(self.kind, set()), "Choose only the fields for this question.")
        if self.patch:
            required(self.patch.skills or self.patch.start or self.patch.days is not None,
                     "Choose a date or skill change.")
        return self


PROTECTION = {
    "identity": ("Personal details stay private", "Offer an anonymous introduction with recruiter approval."),
    "conflict": ("Other submissions are confidential", "Explain the conflict without naming another client."),
    "send": ("Sharing needs explicit approval", "Review the anonymous draft and intended recipient privately."),
    "link": ("Only the intended reviewer can open a review", "Check the authorized internal status instead."),
}


def reason(row):
    if row["blockers"]:
        return row["blockers"][0]
    if row["missing"]:
        return "Missing " + ", ".join(row["missing"])
    if row["unverified"]:
        return "Unverified " + ", ".join(row["unverified"])
    if row["late"]:
        return f"Available {row['available']}, {row['late']} days late"
    return "Meets all eligibility checks"


def why(requests, plan, r, alias):
    k = r["key"]
    row = next(m for m in plan["matrix"][k] if m["alias"] == alias)
    if not row["exact"]:
        return f"Engineer {alias} · {reason(row)}."
    if r["clarify"]:
        return "Waiting for clarification before assignment."
    if plan["optimized"].get(k) == alias:
        return f"Engineer {alias} meets all requirements and is matched."
    if k in plan["holds"]:
        return "The existing reservation stays in place."
    impact = matching.impact(requests, plan)
    if any(c["alias"] == alias and c["released_by"] == k for c in impact["decisive"]):
        return impact["explanation"]
    return "Eligible. The plan maximizes matches, then verified preferences, with stable tie-breaking."


def loss_ranking(requests, pool, plan):
    rows = []
    for e in pool:
        disrupted = [dict(item, free=False) if item == e else item for item in pool]
        count = len(matching.allocate(requests, disrupted)["optimized"])
        rows.append(dict(alias=e["alias"], loss=len(plan["optimized"])-count))
    return sorted(rows, key=lambda x: -x["loss"])


def analyze(q, requests, pool, plan, r):
    """Explanations are derived from eligible edges, never audience text."""
    client = r["client"]
    if q.kind == "why":
        return f"Why not Engineer {q.alias} for {client}?", why(requests, plan, r, q.alias)
    if q.kind == "critical":
        ranking = loss_ranking(requests, pool, plan)
        peak = ranking[0]["loss"] if ranking else 0
        ties = ", ".join("Engineer "+t["alias"] for t in ranking if t["loss"] == peak)
        return ("Whose absence matters most?", f"{ties} · losing any one costs {peak} match" + ("." if peak == 1 else "es.") if peak
                else "No single absence reduces coverage.")
    if q.kind == "bottleneck":
        counts = {}
        for req in requests:
            for row in plan["matrix"][req["key"]]:
                if not row["blockers"] and not row["late"]:
                    for s in row["missing"] + row["unverified"]:
                        counts[s] = counts.get(s, 0) + 1
        skills = ", ".join(s for s, n in counts.items() if n == max(counts.values()))
        return ("Which skills block the most options?", f"{skills} · missing evidence on {max(counts.values())} otherwise on-time option(s)."
                if skills else "No missing skill evidence among available, on-time options.")
    if q.kind == "reverse":
        pairs = list(plan["optimized"].items())
        if len(pairs) != 2 or plan["holds"]:
            return "Can we swap assignments?", "A swap requires two unreserved matches."
        for (key, _), (_, alias) in zip(pairs, reversed(pairs)):
            row = next(m for m in plan["matrix"][key] if m["alias"] == alias)
            if not row["exact"]:
                return "Can we swap assignments?", f"Engineer {alias} cannot switch. {reason(row)}."
        plan["optimized"] = {key: alias for (key, _), (_, alias) in zip(pairs, reversed(pairs))}
        return "Can we swap assignments?", "Both reversed assignments meet the mandatory constraints."
    if q.kind == "priority":
        plan["optimized"] = matching.allocate([r, *(a for a in requests if a != r)], pool)["baseline"]
        return f"Give {client} first pick?", "First pick uses verified preferences and keeps every reservation."
    if q.kind == "optimize":
        return "Why optimize?", matching.impact(requests, plan)["explanation"]
    return f"Smallest concession for {client}?", ""


def simulate(requests, pool, history):
    q = history[-1]
    if q.kind == "privacy":
        required(q.protection in PROTECTION)
        title, explanation = PROTECTION[q.protection]
        return dict(kind=q.kind, title=title, explanation=explanation)
    if q.kind == "unsupported":
        return dict(kind=q.kind, title="More evidence needed",
                    explanation="This scenario exceeds the verified data. Ask for a supported skill, date or availability change.")
    base = matching.allocate(requests, pool)
    rs, team = deepcopy((requests, pool))
    assumptions = {}
    title = explanation = ""
    for step in history:
        if step.kind == "change":
            required(step.patch is not None)
            patch = step.patch
            selected = rs if patch.key == "both" else [ds.target(rs, patch.key)]
            required(selected and (patch.key != "both" or len(rs) == 2))
            for r in selected:
                start = ds.target(requests, r["key"])["start"]
                r.update(ds.revise(r, patch, start))
        elif step.kind in ("unavailable", "earlier"):
            e = next((a for a in team if a["alias"] == step.alias), None)
            required(e, "Choose an engineer from the current bench.")
            if step.kind == "unavailable":
                e["free"] = False
                assumptions[step.alias] = f"Engineer {step.alias} unavailable"
            else:
                required(e["free"] and not e["busy"] and e["date"] and step.date and
                         ds.day(step.date) == step.date < e["date"] and step.alias not in base["holds"].values(),
                         "Only an unreserved, available engineer with a verified later date can move earlier.")
                e["date"] = step.date
                assumptions[step.alias] = f"Engineer {step.alias} available {step.date}"
    plan = matching.allocate(rs, team)
    key = q.patch.key if q.kind == "change" else q.key
    if key == "both" and q.kind != "change":
        required(False, "Choose one active request.")
    if key in ("both", None):
        key = next((t["key"] for t in rs if t["key"] not in plan["optimized"]), next(iter(plan["matrix"]), None))
    r = ds.target(rs, key)
    if q.kind in ("unavailable", "earlier"):
        lost_requests = [k for k in base["optimized"] if k not in plan["optimized"]]
        if lost_requests:
            key = lost_requests[0]
            r = ds.target(rs, key)
    if q.kind == "why":
        required(any(e["alias"] == q.alias for e in team))
    labels = list(assumptions.values())
    diffs = []
    for old, new in zip(requests, rs):
        for d in ds.differences(old, new):
            diffs.append(dict(**d, key=new["key"]))
            labels.append(f"{new['client']} · {d['field']} {d['before']} → {d['after']}")
    if q.kind in ("unavailable", "earlier"):
        title = (f"What if Engineer {q.alias} is unavailable?" if q.kind == "unavailable"
                 else f"What if Engineer {q.alias} can start on {q.date}?")
    elif q.kind == "change":
        title = "What if we change the requirements?"
        if q.patch.days is not None and not q.patch.skills:
            title = f"Start {q.patch.days:+d} days from the live deadline?"
        elif q.patch.start and not q.patch.skills:
            title = f"Start by {q.patch.start}?"
        elif not diffs:
            title = "These requirements already apply"
    elif q.kind == "compare":
        title = f"How much time would {r['client']} need?"
    else:
        title, explanation = analyze(q, rs, team, plan, r)
    result = ds.compare(rs, base, plan, key)
    if q.kind == "optimize":
        result["first"] = matching.impact(rs, plan)["before"]
    if q.kind in ("compare", "minimum"):
        result["presets"] = ds.presets(rs, team, key)
    alternatives = []
    for req in rs:
        if q.kind not in ("minimum", "compare") or req["key"] == key:
            alternatives.extend(ds.options(rs, team, plan, req["key"]))
    alternatives.sort(key=lambda x: (-x["gain"], bool(x["skill"]), x["delay"]))
    # A recovery must restore lost requests, not just replace one with another.
    lost_keys = set(base["optimized"]) - set(plan["optimized"])
    recovery = next((x for x in alternatives if x["gain"] > 0 and
                     lost_keys <= {c["key"] for c in x["changed"] if c["after"]}), None)
    if q.kind in ("priority", "reverse"):
        # These two questions compare a fixed alternative rather than the optimized allocation.
        recovery = None
        alternatives = []
    if not explanation:
        if key in plan["holds"]:
            explanation = "The reservation stays protected, even if availability changes."
        elif key not in plan["optimized"]:
            lost = result["lost_eligibility"][key]
            if lost and not result["projected"]["eligible"][key]:
                explanation = f"{r['client']} loses its last eligible option."
                if len(lost) == 1:
                    gap = next((row for row in plan["matrix"][key] if not row["blockers"]
                                and not row["late"] and (row["missing"] or row["unverified"])), None)
                    if gap:
                        explanation += f" Engineer {gap['alias']} · {reason(gap)}."
            elif r["clarify"]:
                explanation = "Clarify the request before matching."
            elif result["projected"]["eligible"][key]:
                explanation = "An eligible engineer is needed elsewhere. Each engineer has one slot."
            else:
                explanation = f"No available engineer meets all of {r['client']}’s requirements on time."
        else:
            explanation = f"Engineer {plan['optimized'][key]} meets {r['client']}’s projected requirements."
        if recovery and recovery["key"] == key and not recovery["skill"] and not q.kind == "unavailable":
            days = recovery["delay"]
            explanation += f" A delay of {days} more " + ("day works." if days == 1 else "days works.")
    return dict(**result, kind=q.kind, key=key, title=title, explanation=explanation, assumptions=labels,
                differences=diffs, recovery=recovery, options=alternatives)
