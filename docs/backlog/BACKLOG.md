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
| – | [B-28](B-28.md) PROOF-05's second fix POST races the worker | S | sonnet | small change | Either 409 text is right; the check accepted one (Dec 7, C-09-004) | Affects main: yes; on main, rerun PROOF-05 once if its first run fails | fixed on full-app |
| – | [B-29](B-29.md) Proof page scans counted in a subshell (PROOF-03, PROOF-06) | S | sonnet | small change | A FAIL in a piped `scan_page` never reached FAILS (Dec 7, C-09-006 STOP) | Affects main: yes; verified on a main-proof stack: all 7 scans PASS | fixed on full-app |
| – | [B-30](B-30.md) An HR fix merged into a hidden candidate was visible to the recruiter (row 05) | S | opus | small change | Job page, poll, counts and console showed a merge into exec_band_L9 (audit, Dec 7) | Affects main: yes (row 05) | fixed on full-app |
| 14 | [B-31](B-31.md) A NUL byte fails the whole import after three retries | S | sonnet | small change | Should be file_unreadable at once (audit, Dec 7) | A wrong reason after a wait; rare input | queued |
| 15 | [B-33](B-33.md) Import idempotency keys shared by every pod | S | sonnet | small change | Two pods, one key: a 409 that tells Pod B another pod uploaded (audit, Dec 7) | API only; the form makes a new key | queued |
| 16 | [B-34](B-34.md) The sims container holds every database password | S | sonnet | small change | The sim_role boundary rests on one call (audit, Dec 7) | Hardening; no leak today | queued |
| – | [B-32](B-32.md) Cancel after a timed-out hand-off | S | opus | small change | Cancel leaves the hire recorded in PeopleCore or the Bench ERP (audit, Dec 7) | Changes a decided rule | **pending decision (Hoang)** |
| – | [B-35](B-35.md) An HR upload's matches_two_candidates row shows a hidden candidate's contact to the recruiter | S | opus | small change | Audit Case B, left open by B-30 (Dec 7); option A chosen | Affects main: yes (row 05); fixed on full-app | fixed on full-app |
| 22 | [B-41](B-41.md) Name matching takes most of the blind-CV latency budget (proof 08 fails 1 in 10 on pre-FIX-04 code; failed again Dec 12 under load) | M | opus | feature | Dec 9, FIX-04 timing: name matching ~85% of mask + check on the long CV; Dec 12 FIX-07 full proof run: p95 53.21 ms | Flaky proof; no user sees 50 ms | queued |
| 21 | [B-40](B-40.md) A lowercase word, " at ", and a host hold the blind CV back ("engineer at Tiki.vn") | S | opus | small feature | FIX-04 (Dec 9): the check is broader than the masker on purpose | Fail-safe; no fixture or seed CV has such a line | queued |
| 20 | [B-39](B-39.md) The event console shows other pods' activity in the same tenant (notes, contacts, screening runs; ids only, pod redacted) | M | opus | feature | Live check Dec 9, PROOF-15: Pod B's console shows Pod A's `pod_note_added`, `contact_logged`, `screening_*` | Affects main: yes (tenant-only `events` since 002) | queued |
| 19 | [B-38](B-38.md) Silico seed CVs contradict their seniority label | S | sonnet | small feature | 6 of 14 "junior" CVs claim ≥ 8 years (counted Dec 8, C-15-009) | Affects main: yes; calibration groups by CV text meanwhile | queued |
| 18 | [B-37](B-37.md) Bench ERP sim clock-skew test flakes at the 300 s boundary | S | sonnet | small change | `int(time.time()) + 301` can measure as 300 s (failed once Dec 8, C-15-006) | Affects main: yes; fix on full-app by controlling the planted clock | queued |
| 17 | [B-36](B-36.md) Hash-chained requisition decisions (SBV audit) | S | opus | small change | Row 10 is append-only by trigger; owner or superuser can bypass it (KL-10-02) | Full-app only | queued |
| 14 | [B-19](B-19.md) A permanent hand-off failure is saved in two transactions | S | opus | small change | Audit Dec 7, finding 10; affects main: yes; reproduced: no | P1 | queued |
| 15 | [B-16](B-16.md) Retry waits vanish when a try is slow | S | opus | small change | Audit Dec 7, finding 7; affects main: yes; reproduced: no | P1 | queued |
| 16 | [B-14](B-14.md) One non-text value in an ITviec JSON row fails the whole import | S | opus | small change | Audit Dec 7, finding 5; affects main: yes; reproduced: no | P2 | fixed on full-app (FIX-05) |
| 17 | [B-15](B-15.md) A short LinkedIn CSV row creates a candidate named "None None" | S | opus | small change | Audit Dec 7, finding 6; affects main: yes; reproduced: no | P2 | queued |
| 18 | [B-17](B-17.md) "Edit and import" returns 500 for an ITviec row that lacks an editable key | S | opus | small change | Audit Dec 7, finding 8; affects main: yes; reproduced: no | P2 | queued |
| 19 | [B-24](B-24.md) Double-clicking "Roll off" sends two roll-offs | S | sonnet | small change | Audit Dec 7, finding 17; affects main: yes; reproduced: no | P2; reachable from the recording (roll-off button) | fixed on full-app (FIX-05) |
| 20 | [B-23](B-23.md) The "held for HR" rule copies the RLS policy by hand | S | opus | small change | Audit Dec 7, finding 16; affects main: yes; reproduced: no | P2 | queued |
| 21 | [B-18](B-18.md) A damaged ITviec ZIP is retried 3 times and reported with the wrong reason | S | sonnet | small change | Audit Dec 7, finding 9; affects main: yes; reproduced: no | P2 | queued |
| 22 | [B-20](B-20.md) The hand-off key is written in five places | S | sonnet | small change | Audit Dec 7, finding 13; affects main: yes; reproduced: no | P3 | queued |
| 23 | [B-21](B-21.md) The board list is written in four places | S | sonnet | small change | Audit Dec 7, finding 14; affects main: yes; reproduced: no | P3 | queued |
| 24 | [B-22](B-22.md) Fix outcomes are listed twice | S | sonnet | small change | Audit Dec 7, finding 15; affects main: yes; reproduced: no | P3 | queued |
| 25 | [B-25](B-25.md) `POST /login` with a body that isn't UTF-8 returns 500 | S | sonnet | small change | Audit Dec 7, finding 18; affects main: yes; reproduced: no | P3 | queued |
| 26 | [B-26](B-26.md) Dead function `pool.can_see` | S | sonnet | small change | Audit Dec 7, finding 19; affects main: yes; reproduced: no | P3 | queued |
| 27 | [B-27](B-27.md) The ERP id pattern lets a phone-shaped id through, against its comment | S | sonnet | small change | Audit Dec 7, finding 20; affects main: yes; reproduced: no | P3 | queued |
| 23 | [B-42](B-42.md) Event coverage depends on run order and one process | S | sonnet | small change | `test_zz` + `conftest.SEEN_EVENTS` need one ordered process (Dec 9, C-14-001) | Before any pytest-xdist card; harmless until then | queued |
| 28 | [B-43](B-43.md) Row 14b: dashboards on /impact | M | opus | feature | Cut from row 14 (SPEC-14 D12, Dec 9); 12 tests skipped, waiting | Retention-due tile needs a design decision first (stub) | queued |
| 29 | [B-44](B-44.md) The sims' `/` answers raw JSON 404 | S | sonnet | small change | H-deploy-2, Dec 10: `https://sims.prats.uspark.space/` shows `{"detail":"Not Found"}` | Cosmetic: the two sim pages work | pulled (row 16, C-16-008) |
| 30 | [B-45](B-45.md) `live_15.py` picks CVs by a random id, so dry runs aren't comparable | S | sonnet | small change | C-16-003, Dec 10: two dry runs on the same code differ (random UUID order) | Proof convenience; a fixed-input comparison works today | queued |
| 31 | [B-46](B-46.md) Saving screening criteria writes no event and skips `lock_for_update` | S | opus | small feature (SPEC-15 change first) | Review Dec 11 (FIX-05) | P2 | queued |
| 32 | [B-47](B-47.md) The same small web helpers exist two or three times | S | sonnet | small change | Review Dec 11 (FIX-05) | P3 | queued |
| 33 | [B-48](B-48.md) The simulators each have their own DB connect helper | S | sonnet | small change | Review Dec 11 (FIX-05) | P3 | queued |
| 34 | [B-49](B-49.md) The FDE inspector answers 500 on odd input | S | sonnet | small change | Review Dec 11 (FIX-05) | P3 | queued |
| 35 | [B-50](B-50.md) Outbox idempotency keys are unique across all tenants | S | opus | small change (a migration) | Review Dec 11 (FIX-05) | P3 | queued |
| 36 | [B-51](B-51.md) `outbox.receive_once` reports its lock by key, not by row id | S | opus | small change | Review Dec 11 (FIX-05) | P3 | queued |
| 37 | [B-52](B-52.md) The PeopleCore simulator misses a seeded duplicate national ID when the hire ref is missing | S | sonnet | small change | Review Dec 11 (FIX-05) | P3 | queued |
| 38 | [B-53](B-53.md) Bench ERP simulator: a same-key placement race answers 200 for a different body | S | sonnet | small change | Review Dec 11 (FIX-05) | P3 | queued |
| 39 | [B-54](B-54.md) `POST /v1/erp/events` reads an unlimited body before checking the signature | S | opus | small change | Review Dec 11 (FIX-05) | P3 | queued |
| 40 | [B-55](B-55.md) `tests/conftest.py` re-implements the DSN helpers of `app/settings.py` | S | sonnet | small change | Review Dec 11 (FIX-05) | P3 | queued |
| 40 | [B-56](B-56.md) No cap on the number of chunks one CV can make | S | opus | small feature | FIX-05, Dec 11: up to ~88 calls (~$0.03) per CV; bounded by the $5 cap | P3; needs a SPEC-15 change | queued |
| 41 | [B-57](B-57.md) Bench ERP `seat.closed` event for Silico requisitions | S | opus | small feature | Row 13 review, Dec 11: ATS close takes Silico ads down while Bench ERP seat stays open | P3; revisit once ERP emits `seat.closed` | queued |
| 42 | [B-58](B-58.md) Inspector hint "3 calls fail one CV" is true only for a one-CV run | S | sonnet | small change | H-17-003-1 walkthrough, Dec 12: ×3 on 2 CVs failed none (calls interleave) | P3; demo wording | queued |
| 43 | [B-59](B-59.md) Persona token signed asymmetrically (sims get the public key only) | M | opus | feature | FIX-06 KL-F06-01, Dec 12: the sims hold DEV_JWT_SECRET, so they can mint persona cookies | P3; needs an ADR (HS256 only today) | queued |
| 44 | [B-60](B-60.md) Re-import after erasure: skip rows matching an erased person's contacts (salted hash in the tombstone) | M | opus | feature | SPEC-14 KL-14-01, FIX-09 (Dec 12): a manual re-upload re-creates an erased person | P2; needs a SPEC-14 change and an ADR line | queued |
| 45 | [B-61](B-61.md) Refuse the direct hire POST for tenants whose offers need approval | M | opus | feature | FIX-10 KL-F10-01 (Dec 12): the form is hidden, the POST still hands a hire to PeopleCore with no approved offer | P2; ~3–4 h (tests helper, demo_activity) | queued |
| 46 | [B-62](B-62.md) Soft-lock cover: acknowledgement stamp vs submittal start time | S | opus | small feature | Row 18 review, Dec 12: a pod waiting on the candidate lock can stamp its submittal before an acknowledgement it follows, so that pod counts as covered | P3; fail-open on a soft warning, needs two pods in one lock wait | queued |
| 47 | [B-63](B-63.md) Band C/D reason: one justification covers later shortlist adds from the same run | S | opus | small feature | Row 19 review, Dec 12 (SPEC-19 KL-19-01): the cover is keyed on (run, candidate), not the shortlist | P2; fail-open on the HITL prompt, needs a SPEC-19 line | queued |
| 48 | [B-64](B-64.md) `screening_advances.shortlist_id`: composite pod foreign key | S | opus | small feature | Row 19 review, Dec 12 (SPEC-19 KL-19-02): plain FK while `run_id` is composite | P2; defence in depth, the only writer checks visibility first | queued |
| 49 | [B-65](B-65.md) Injection detector misses "rank" phrasing (Data Room's "Rank 99%") | S | opus | small feature | PLAN-20, Dec 12: `IMPERATIVE` has rate/score/grade, not rank | P2; detection gap, no leak (masked text, quotes validated) | done (C-20-007) |
| 50 | [B-66](B-66.md) Name search sent as a query parameter on background requests | S | opus | small feature | Row 21 PROOF review, Dec 13: `/pool/results?q=` from the form and chips; never in history, links, app or proxy logs | P3; known limit accepted by Hoang, planned: POST search | queued |
| 51 | [B-67](B-67.md) Order-dependent test: blank-seniority test in test_first_look_ux fails right after test_erasure | S | sonnet | bug | Reported by Hoang, Dec 13; cause not found | P3; test order only, no app behaviour | queued |
| 52 | [B-68](B-68.md) Simulator endpoints have no service auth, and prod exposes them | M | opus | feature | Gemini review, Dec 13 (C-5, H-8.3); not reproduced | P2; verify the claim with a failing test first | queued |
| 53 | [B-69](B-69.md) No CSRF check, no security headers, no `no-store` on authenticated pages | M | opus | feature | Gemini review, Dec 13 (H-7.1, H-7.3); not reproduced | P2; verify the claim with a failing test first | queued |
| 54 | [B-70](B-70.md) `app` and `worker` receive the Postgres superuser password in prod | M | opus | feature | Gemini review, Dec 13 (H-7.2, M-5); not reproduced | P2; verify the claim with a failing test first | queued |
| 55 | [B-71](B-71.md) Request bodies are read before they are checked (guest POSTs, login, import, ERP webhook) | M | opus | feature | Gemini review, Dec 13 (H-8.1, M-7); not reproduced | P2; verify the claim with a failing test first | queued |
| 56 | [B-72](B-72.md) Missing indexes, and a quadratic regex in the leftover check | M | opus | feature | Gemini review, Dec 13 (H-10, M-2); not reproduced | P3; verify the claim with a failing test first | queued |
| 57 | [B-73](B-73.md) Requisition close, posting `on_dead` and import races | M | opus | feature | Gemini review, Dec 13 (H-11); not reproduced | P2; verify the claim with a failing test first | queued |
| 58 | [B-74](B-74.md) Guest page: second interview, unvalidated `tz`, Host-built links, tokens in proxy logs | M | opus | feature | Gemini review, Dec 13 (M-4); not reproduced | P2; verify the claim with a failing test first | queued |
| 59 | [B-75](B-75.md) Outbound HTTP: no pooling, no size cap, unguarded `.json()`, unquoted `external_id` | S | opus | small feature | Gemini review, Dec 13 (M-3); not reproduced | P3; verify the claim with a failing test first | queued |
| 60 | [B-76](B-76.md) Migrations take no advisory lock | S | opus | small feature | Gemini review, Dec 13 (M-5); not reproduced | P3; verify the claim with a failing test first | queued |
| 61 | [B-77](B-77.md) Container and prod hardening, and cost shown to Silico recruiters | M | sonnet | feature | Gemini review, Dec 13 (M-6); not reproduced | P3; verify the claim with a failing test first | queued |
| 62 | [B-78](B-78.md) Edge-case crashes and small queue bugs found by the review | M | opus | feature | Gemini review, Dec 13 (M-7 (rest), L-3); not reproduced | P3; verify the claim with a failing test first | queued |
| 63 | [B-79](B-79.md) Database defence in depth: tier on candidates WITH CHECK, offer templates and panelists RLS, definer helpers | M | opus | feature | Gemini review, Dec 13 (L-1, M-1); not reproduced | P2; verify the claim with a failing test first | queued |
| 64 | [B-80](B-80.md) N+1 queries and unbounded lists | S | sonnet | small feature | Gemini review, Dec 13 (L-2); not reproduced | P3; verify the claim with a failing test first | queued |
| 68 | [B-84](B-84.md) A second run_proofs.sh fails PROOF-15's ledger check | S | sonnet | small change | B-83 proof run, Dec 14 | P3 | done (Dec 14, `chore/b84-proof15-ledger`) |
| 67 | [B-83](B-83.md) Postgres error logs carry the values of a failed key | S | opus | small change | PROOF log scan, Dec 14 | P2 | done (Dec 14, chore/b83-db-log-terse) |
| 66 | [B-82](B-82.md) Masking gaps that need a SPEC-08 change | M | opus | feature | FIX-18, Dec 14 (review C-2, H-12) | P2; decisions recorded Dec 14 | queued (Phase 2) |
| 69 | [B-85](B-85.md) A multi-chunk screening that stops partway stores no cost | S | opus | small feature | Review H-12.3, split from B-82 Dec 14 | P2 | queued (Phase 2) |
| 70 | [B-86](B-86.md) Nothing measures screening rank quality or resistance to stuffing and inflated years | M | opus | feature | Comparison with a public course prototype, Dec 15 | P2 | queued (Phase 2) |
| 65 | [B-81](B-81.md) Database guard: no child row on an erased candidate | M | opus | feature | FIX-14, Dec 14 (review H-4); not reproduced for the other tables | P2; reproduce one race first | Phase 2 (ROADMAP-03 row 23 parked; INTENT/SPEC-23 drafts) |

<!-- Status: queued → pulled (named roadmap row or card) → done. Pulled only per WORKFLOW.md "The backlog". -->

**Added Dec 7 (C-08-003b):** B-14…B-27 from the repo audit (findings 5–10 and 13–20), appended at 14–27 in priority
order, B-19 and B-16 first (P1). All affect main; none was reproduced. Not yet ordered against items 1–13 (Hoang's call).
Reachable from the recording or `scripts/demo_activity.sh`: **B-24 only** (a double-click on the simulator's Roll off button).

**Added Dec 11 (FIX-05):** B-46…B-56 from the repo review of Dec 11: finding 9 (needs a SPEC-15 change), 11, 13, 14 and the 6 smaller
findings; finding 12 was added to B-26. Findings fixed in FIX-05 close B-14 and B-24 when it merges. None reachable from the recording.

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
