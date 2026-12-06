# BACKLOG: ordered queue (highest value first)

**Created:** Sat Dec 5, 2026 · **Rules:** triage in `CLAUDE.md` (Rules: "Until submission, stop and fix only for…"); pull in
`docs/WORKFLOW.md` ("The backlog").

A backlog item is a small, already-evidenced piece of work: size **S** (one card) or **M** (two or three cards). Anything
larger is a ROADMAP row and goes to ROADMAP-02 *Parked* instead. Each item has its own stub, `B-NN.md`, with its Why
(linked evidence), What, Done-check, Size, Model and Path. Numbers are never reused; the order below is what changes (reordered Dec 5, Hoang).

| Order | Item | Size | Model | Path | Why, in one line | Why this position | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | [B-02](B-02.md) Burst-load test for the 500 ms paths | S | opus | small feature | The < 500 ms reply (Week 2 risk R6) is proven only for 10 events one after another (AC-03-02) | Cheapest proof of a graded claim; a test only | pulled (ROADMAP-03 row 10, first card; Dec 7) |
| 2 | [B-07](B-07.md) The import path doesn't validate phones; unreadable ones are kept, not flagged or used for dedupe | M | opus | feature | The fix form refuses them server-side since FIX-03; imports still keep one silently. Also: convert pre-2018 11-digit VN mobiles | The one path left without the check; a parked first implementation exists | queued |
| 3 | [B-04](B-04.md) Roll-off during an in-flight placement | M | opus | feature | A roll-off while the placement is queued/held/failed shows a placed engineer as available (SPEC-03 edge case, later) | A wrong label pods act on | queued |
| 4 | [B-03](B-03.md) Lock-order scan covers plain UPDATEs | S | opus | small feature | "An UPDATE only after `lock_for_update`" is a rule nobody checks (SPEC-03 KL-03-02) | Guards the lock rule before B-05 changes it | queued |
| 5 | [B-05](B-05.md) Hold only the outbox row during the placement send | M | opus | feature | The worker holds candidate and hire locks for up to 2 s of HTTP (SPEC-03 KL-03-01) | Performance only; after B-03 | queued |
| 6 | [B-06](B-06.md) `--reset-hires` for Silico placements | M | opus | feature | Resetting Silico's demo state needs a full `--reset`, which also wipes task 1's imports (ROADMAP-01 Parked, SPEC-03) | Demo convenience; the clinic is over | queued |
| 7 | [B-01](B-01.md) HR imports or merges a held fix | M | opus | feature | Row 05's held fix is a dead end: the HR exec can only discard it (SPEC-05 KL-05-01, CL-8) | Needs a SPEC change; rare, with a manual workaround | queued |
| 8 | [B-08](B-08.md) "Fixed later" line doesn't update until reload | S | sonnet | small change | Found in H-05-006-1: the poll swaps only the row | Cosmetic: right on every load | queued |
| 9 | [B-09](B-09.md) Live withdrawn-submittals notice | S | sonnet | small feature | Row 06 renders on page load only (SPEC-06 Out, Hoang Dec 6) | Saves a reload; the banner is right on every load | queued |
| 10 | [B-10](B-10.md) Seen or dismiss state for withdrawals | M | opus | feature | Row 06 counts 14 days and stores no seen state (SPEC-06 Out) | Needs the client's decision on who clears it for the pod | queued |
| 11 | [B-11](B-11.md) Make `events` append-only in the database | S | opus | small feature | App and worker roles hold update/delete on events; row 06 trusts event times (SPEC-06 KL-06-03) | A guard: no code writes events today | pulled (ROADMAP-03 row 14, first card; Dec 7) |
| 12 | [B-12](B-12.md) The event console shows raw ids | S | sonnet | small change | `outbox_id` and `submittal_id` aren't redacted; nothing identifies another pod (checked Dec 6, C-06-004) | Tidiness: the ids are opaque and unresolvable from the app | queued |
| 13 | [B-13](B-13.md) Pin the transitive dependencies | S | sonnet | small change | `opentelemetry-api` (FastAPI's dependency, source of the suite's one DeprecationWarning) isn't pinned; CLAUDE.md says pin every package (found Dec 6, PROOF-07) | A rebuild could pull a version that breaks FastAPI's import | queued |

<!-- Status: queued → pulled (named roadmap row or card) → done. Pulled only per WORKFLOW.md "The backlog". -->

## Checked and not queued (Dec 5)
- **CL-7 "Possibly the same person"**: larger than M (board data has no employer history; needs a flag store, a decision
  UI and a change to the "never match on names" rule). Stays in ROADMAP-02 *Parked* as a roadmap row.
- **Restore other pods' submittals after a Cancel** (SPEC-03, later): waits on Silico leadership's rule for whether a
  contact holds a candidate (CL-10). ROADMAP-02 *Parked*, waiting on a decision-maker.
- **Soft locks / interview holds** (SPEC-03, later; SI-F6 full state machine): a roadmap row. ROADMAP-02 *Parked*.
- **Import order isn't data age** (SPEC-01 known limit): the exports carry no last-updated date, so there is nothing to
  build until a board gives one.
- **Start date in the past** (SPEC-02, later): needs Carbon Bank's rule first.
- Blind CV, internal transfers, offers, scheduling and scorecards: roadmap rows, left in ROADMAP-02 *Parked*.
