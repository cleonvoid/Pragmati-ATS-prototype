"""Pure eligibility and maximum-cardinality assignment for a small verified pool."""

from datetime import date
from functools import lru_cache

LEVELS = ("Junior", "Mid", "Senior", "Lead")
SKILLS = ("Go", "gRPC", "Kubernetes", "Banking", "Production Kubernetes", "Kafka", "Python", "AWS")
HELD = ("approved", "released", "sent", "accepted")


def explain(request, engineer):
    verified = set(engineer["skills"])
    required = set(request["required"])
    lacking = required - verified
    missing = sorted(lacking.intersection(engineer["absent"]))
    unknown = sorted(lacking.difference(missing))
    start = engineer["date"]
    late = (date.fromisoformat(start) - date.fromisoformat(request["start"])).days if start else 0
    blockers = []
    if engineer["busy"]:
        blockers.append("Active submission")
    if not engineer["free"] or not start:
        blockers.append("Unavailable")
    if engineer["alias"] in request["rejected"]:
        blockers.append("Previously rejected")
    if engineer["level"] not in LEVELS or LEVELS.index(engineer["level"]) < LEVELS.index(request["level"]):
        blockers.append("Seniority below minimum or unverified")
    concessions = []
    if late > 0:
        action = "Confirm flexible start on" if request["flexible"] else "Move start to"
        concessions.append(f"{action} {start} (+{late} days)")
    if unknown:
        concessions.append("Verify or waive " + ", ".join(unknown))
    if missing:
        concessions.append("Waive " + ", ".join(missing))
    preferred = sorted(verified.intersection(request["preferred"]))
    return dict(alias=engineer["alias"], exact=not blockers and not concessions,
                satisfied=sorted(required & verified), preferred=preferred, score=len(preferred),
                missing=missing, unverified=unknown, blockers=blockers, concessions=concessions,
                alternative=not blockers and bool(concessions), available=start, late=max(0, late))


def allocate(requests, pool):
    """First arrival order and lexicographic DP over a bit mask of occupied engineers.

    Preserve reviewed commitments, even if they need manual resolution. Unmatched
    sorts after A–D when both headcount and total preferred matches tie.
    """
    holds = {r["key"]: r["proposal"]["alias"] for r in requests
             if r.get("proposal") and r["proposal"]["status"] in HELD}
    used = set(holds.values())
    if len(used) != len(holds):
        raise ValueError("Duplicate commitment")
    matrix, choices = {}, {}
    for req in requests:
        key = req["key"]
        rows = matrix[key] = []
        for engineer in pool:
            row = explain(req, engineer)
            if row["alias"] in used and holds.get(key) != row["alias"]:
                row["exact"] = row["alternative"] = False
                row["blockers"].append("Reserved for another request")
            rows.append(row)
        options = sorted((row for row in rows if row["exact"]), key=lambda row: (-row["score"], row["alias"]))
        if key in holds:
            options = [row for row in options if row["alias"] == holds[key]]
        if req.get("clarify"):
            options = []
        choices[key] = {row["alias"]: row["score"] for row in options}

    keys = list(choices)
    baseline = {}
    for key in keys:
        for alias in choices[key]:
            if alias not in baseline.values():
                baseline[key] = alias
                break

    @lru_cache(None)
    def solve(i, occupied):
        if i == len(keys):
            return 0, 0, ()
        best = None
        for alias, score in [*choices[keys[i]].items(), ("~", 0)]:
            bit = 0 if alias == "~" else 1 << (ord(alias) - ord("A"))
            if bit & occupied:
                continue
            count, weight, tail = solve(i + 1, occupied | bit)
            result = count - bool(bit), weight - score, (alias,) + tail
            if best is None or result < best:
                best = result
        return best

    sequence = solve(0, 0)[2]
    optimized = {k: a for k, a in zip(keys, sequence) if a != "~"}
    contested = [a for a in sorted({a for row in choices.values() for a in row})
                 if sum(a in row for row in choices.values()) > 1]
    return dict(matrix=matrix, baseline=baseline, optimized=optimized, contested=contested, holds=holds)
