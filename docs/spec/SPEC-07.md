# SPEC-07: Impact panel, the figures read from stored events

**Status:** Approved  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** INTENT-07 · **Fast lane** (INTENT + SPEC in one STOP) · **Cut at 12:00 ICT Sun Dec 6** (through PROOF and merged; moved from 08:00 by Hoang, Dec 6). 18:00 freeze unchanged

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-07-01 | `GET /impact` renders the viewer's tenant's tiles. Which tiles a tenant has comes from a new `impact_tiles` list in `app/config/tenants.py` (Carbon Bank: `import`, `handoff`, `pii`; Silico: `import`, `rolloff`, `pii`). No `if tenant ==` anywhere | OUT-07-01 |
| FR-07-02 | **Import tile** ("measured from events"): over the tenant's `import_completed` events, merge rate = sum(`merged`) ÷ sum(`rows`) as a %, total `needs_review`, worded "N rows need review" like the import page ("held" is kept for HR holds and the payroll lock; Hoang, Dec 6), total `rows`, and n = the number of import jobs | OUT-07-01 |
| FR-07-03 | **Hand-off tile** ("Hand-off to {handoff_system_name}", "measured from events"). **No held → sent time** (changed Dec 6 by Hoang, PLAN-07 Step 0: that time is how long the lock stayed on, not product speed, and `events` can't separate the two because `handoff_released` and the sent event share a transaction, `app/core/hires.py:395-396`). It shows: held = distinct `hire_id`s with `handoff_held`; released = distinct `hire_id`s with `handoff_released`; still held now (`hires.status = 'held'`, the viewer's pod); duplicate sends = hires with more than one sent event (must be 0); tries used by held hires = `attempts` on the sent event of each hire that had a `handoff_held` (expect 1 each). Static line: "After the lock lifts, sent within 5 s — measured in proof_02 (AC-02-21)." | OUT-07-01 |
| FR-07-04 | **Roll-off tile** ("measured from events"): `bench_rolloff_received.latency_ms`, labelled exactly "roll-off received → worker makes the engineer searchable (the commit adds a few ms)" (Q-07-01, decided Dec 6), and the tenant's sent-event `latency_ms` (`webhook_delivered`). **Each is shown by n** (changed Dec 6 by Hoang, C-07-006): n ≥ 20 → "p95 X ms, n = N"; n = 1 → "n = 1: X ms (too few for a p95)"; 2 ≤ n < 20 → "n = N: median X ms, max Y ms (too few for a p95)". Nearest rank, rounded to whole ms in SQL. Static line: "ATS reply to the ERP (the 202): p95 19 ms, n = 23 — measured in proof_03." `events` doesn't store that figure | OUT-07-01 |
| FR-07-05 | **PII tile** ("measured from events"): the number of distinct contact and ID values the viewer can read that appear anywhere in the text of the tenant's `events.properties`. Values: `candidates.email`, `phone`, `email_norm`, `phone_norm`; the same four on `candidate_sources`; each phone also in its local `0…` form (from `+84…`); `hires.national_id`. One read-only SQL statement under the viewer's RLS, with the events' text read once (`with ev as materialized (select properties::text …)`; see *Measured*). It must show **0**, with "scanned N values you can read" and "logs and the outbox are scanned by the proof scripts" | OUT-07-01 |
| FR-07-06 | A tile whose events don't exist yet shows **"no events yet"**, never 0 or 0 %. The PII tile with no events shows "no events yet" too | OUT-07-01 |
| FR-07-08 | A header on the page, always shown: "Figures from this database's events since <oldest event time>, <N> events. On the demo database these come from scripted or demo activity, not real usage." The tiles keep their labels (Hoang, Dec 6) | OUT-07-01 |
| FR-07-09 | The hand-off change of PLAN-07 Step 0. It is folded into FR-07-03 as changed Dec 6, so it has no separate requirement | OUT-07-01 |
| FR-07-10 | `scripts/demo_activity.sh` drives real routes only: the three board imports, the seeded `payroll_lock_demo` hire confirmed with the lock on, then the lock off after about 5 s and back to `auto`, one Silico roll-off (not ERP-ENG-111) and one Pod A placement. It never resets, plants or inserts, and stops if a precondition doesn't hold, saying: "Already run on this database: reset with `python -m app.seed --reset`, then run this again (from the host: `docker compose exec app python -m app.seed --reset`)." | OUT-07-01 |
| FR-07-11 | README "Impact panel" section: `docker compose up --build -d`, then `scripts/demo_activity.sh`, then open `/impact`. The proof scripts reset the DB, so run `demo_activity.sh` last | OUT-07-01 |
| FR-07-07 | One nav link "Impact" in `base.html` (`data-nav="impact"`). Each tile and value carries a `data-tile` / `data-value` marker for the proof script | OUT-07-01 |

## Data
None added or changed. Reads `events` (RLS: tenant only), and for the PII tile `candidates` (tenant + tier), `candidate_sources`
(tenant) and `hires` (tenant + pod), all under the viewer's existing session context. The SQL lives in `app/core/impact.py`
(client-neutral: event names and tile list come in as arguments from `tenants.py`). No migration, so `MIGRATIONS_MAX` is not needed.

## Flows
1. A signed-in persona clicks **Impact**. The middleware sets tenant, pod and role as on every page. The route reads the
   tenant's `impact_tiles`, runs one query per tile in the request's transaction, and renders the page. Nothing is written.
2. No valid JWT → `401` (the existing fail-closed middleware).

## API contract
`GET /impact` → `200` HTML page. No JSON route, no POST. Access log line: `GET /impact 200 <latency_ms>`.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input | n/a | The page takes no input |
| Duplicates | now | Duplicate sends are the measured thing (FR-07-03); a hire held twice counts once |
| Two people at once | n/a | Read-only |
| Failure and retry | now | A hire that is held and not yet sent shows in "still held now"; no timing is shown (FR-07-03) |
| Permissions | now | No JWT → 401. Each tenant sees only its own events (RLS). A recruiter's PII scan covers what they can read: the `exec_band_L9` contacts and another pod's hire national IDs are outside it, and the tile's "values you can read" says so. The HR exec's scan includes the exec candidate |
| Money / time | now | All events since the DB was seeded. `--reset-hires` doesn't reset the page (nothing is deleted; the figures are history). The page shows the time of the oldest event it counted |
| No data | now | "no events yet" (FR-07-06) |
| Pod names, ids | now | The page shows totals only: no pod name or id, no candidate or hire id |

## Security
Read-only, under the viewer's RLS context. It renders only aggregates: no names, contacts, IDs or pod names. The PII scan
returns a count, never the values matched. Queries take no request parameters. No new secret.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-07-01 | `GET /impact` with no cookie or a bad JWT → `401` | FR-07-01 |
| AC-07-02 | Carbon Bank sees `import`, `handoff`, `pii` and Silico sees `import`, `rolloff`, `pii` (by `data-tile`); `tests/test_no_core_branching.py` still passes | FR-07-01 |
| AC-07-03 | Import tile values equal a direct SQL sum over that tenant's `import_completed` | FR-07-02 |
| AC-07-04 | After a held hire is released: held, released, still held, duplicate sends and tries equal direct SQL; duplicate sends = 0; tries = 1; the page has no held → sent time | FR-07-03 |
| AC-07-05 | After a roll-off and a placement (n = 1 each): each figure reads "n = 1: X ms (too few for a p95)" with X = SQL, and no p95 figure; with n = 5 planted: median and max = SQL; with n ≥ 20 planted: p95 and n = SQL, no "too few". The live figure carries the Q-07-01 label; the static line carries "proof_03" | FR-07-04 |
| AC-07-06 | PII tile shows 0. **Mutation check (test DB only):** a planted `events` row with a seeded email in `properties` (inserted by SQL, past `emit()`) makes it 1 | FR-07-05 |
| AC-07-12 | The PII tile returns a count only. A planted value (AC-07-06's test) never appears in the page HTML, the access log, the app's logs or any error response; the access log line for the page is `GET /impact 200 <ms>` with no query string, and a request to `/impact?x=<planted value>` logs no query either | FR-07-05 |
| AC-07-07 | A tenant with no events of a tile's kind shows "no events yet" on it, never `0` | FR-07-06 |
| AC-07-08 | Isolation: a Carbon Bank event doesn't change Silico's figures and vice versa; the page contains no pod name or id, candidate id or hire id | FR-07-01, FR-07-05 |
| AC-07-09 | Read-only: row counts of `events`, `outbox`, `hires`, `candidates` are unchanged by `GET /impact`; no new migration file | FR-07-01 |
| AC-07-10 | `scripts/proof_07.sh` passes, then `proof_01`, `02`, `03`, `05`, `06` pass (each with its pass and fail totals) | FR-07-07 |
| AC-07-13 | The header's oldest event time and N equal SQL over the viewer's tenant | FR-07-08 |
| AC-07-14 | `proof_07.sh` checks both states: after a fresh reset (header N for Carbon Bank = 0; every Carbon Bank tile "no events yet") and after activity (filled) | FR-07-06, FR-07-08 |
| AC-07-15 | After `demo_activity.sh` on a fresh reset, every configured tile for both tenants shows a figure, **except Silico's import tile** (no Silico board export exists; changed Dec 6 by Hoang), which says "no events yet" with the note "No Silico board import in this data (the fixtures are Carbon Bank board exports)."; the script holds no SQL write (no `insert`, `update`, `delete`); a second run stops and changes nothing | FR-07-10, FR-07-11 |
| AC-07-11 | Human check: the **Impact** link shows for every persona; the tiles read sensibly for the Carbon Bank recruiter, the HR exec and Pod B | FR-07-07 |

## Known limits
- **KL-07-01:** pods see tenant-wide aggregates (counts and times only; no pod named). `events` is tenant-scoped in the
  DB, so Pod B's page includes Pod A's activity in its totals; it never shows which pod.
- **KL-07-02:** the PII scan is (values the viewer can read) × (tenant's events): linear in both. The PII query takes
  ~180 ms at 20k events (C-07-002, synthetic events; 65–73 ms on real test events): fine for a demo; a pilot would need a
  materialised count or a scheduled scan (Hoang, Dec 6).

## Measured (Dec 6, before PLAN): EXPLAIN ANALYZE of the PII query, as `pragmati_app` under RLS, read-only
| DB | Viewer | Values scanned | Tenant's events | Execution time |
| --- | --- | --- | --- | --- |
| demo `pragmati` (seed fixture) | Carbon Bank recruiter | 48 | 0 | 0.28 ms |
| demo `pragmati` | Carbon Bank HR exec | 51 (the 3 extra are the exec_band_L9 candidate's: the tier rule shows) | 0 | 0.25 ms |
| demo `pragmati` | Silico Pod A | 120 | 4 | 0.89 ms |
| test `pragmati_test` (same fixture + 20,060 Silico events from test runs) | Silico Pod A | 120 | 20,060 | 327–339 ms with `strpos(e.properties::text, v)` per pair; **65–73 ms with `ev as materialized`** (chosen). Found: 0 |

## Q-07-01 evidence (decided Dec 6: compute live, with the exact label in FR-07-04)
- Emitted: `app/core/availability.py:69` (success, with `latency_ms`) and `:57` (unknown engineer, no latency), inside
  `run_release` (`:48`), which the worker calls at `app/worker.py:62`.
- **Start:** `outbox.created_at` (`db/migrations/001_foundation.sql:29`, `default now()`), written by the insert at
  `app/core/outbox.py:88`, reached from `availability.receive` (`app/core/availability.py:32`) in the 202 request's own
  transaction (`app/adapters/inbound/erp_events.py:101-104`). After a Resend it is the latest `rolloff_requeued` instead
  (`availability.py:86-88`).
- **End:** `now()` in the worker's transaction, read at `availability.py:51` (`_since_received`, `:80-92`), **before** the
  `update candidates set availability = 'available'` at `:62`. The engineer becomes searchable when that same transaction
  commits, after `:62` and `:69`.
- So `latency_ms` = 202 request's transaction start → the worker's transaction start for the release. That is
  received → searchable minus the worker's own update-and-commit (one row update and one insert, single-digit ms; not
  measured separately). The tile labels it "roll-off received → made searchable (worker's measure)".
- **The 202 reply time** is measured by the ERP simulator around its POST: `app/sims/bench_erp.py:189` (start,
  `perf_counter`) to `:194` ("202 in N ms"). `scripts/proof_03.sh:89-95` (`roll_off`) collects it, and `:270-271`
  summarise it (nearest rank, `:259-268`). PLAN-03 PROOF (`docs/plan/PLAN-03.md:169`): n = 23, median 12, **p95 19**,
  max 20 ms.

## Open
None. Q-07-01 was decided Dec 6 (FR-07-04). The hold time was decided the same day (FR-07-03).
