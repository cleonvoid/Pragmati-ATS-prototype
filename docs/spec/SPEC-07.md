# SPEC-07: Impact panel, the figures read from stored events

**Status:** Approved  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** INTENT-07 · **Fast lane** (INTENT + SPEC in one STOP) · **Cut at 12:00 ICT Sun Dec 6** (through PROOF and merged; moved from 08:00 by Hoang, Dec 6). 18:00 freeze unchanged

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-07-01 | `GET /impact` renders the viewer's tenant's tiles. Which tiles a tenant has comes from a new `impact_tiles` list in `app/config/tenants.py` (Carbon Bank: `import`, `handoff`, `pii`; Silico: `import`, `rolloff`, `pii`). No `if tenant ==` anywhere | OUT-07-01 |
| FR-07-02 | **Import tile** ("measured from events"): over the tenant's `import_completed` events, merge rate = sum(`merged`) ÷ sum(`rows`) as a %, total `needs_review`, total `rows`, and n = the number of import jobs | OUT-07-01 |
| FR-07-03 | **Hand-off tile** ("Hand-off to {handoff_system_name}", "measured from events"): held = distinct `hire_id`s with a `handoff_held`; time held → sent per hire = its first sent event (the tenant's `handoff_events.sent`) after its first `handoff_held`, shown as median and max (nearest rank) with n; duplicate sends = hires with more than one sent event (must be 0) | OUT-07-01 |
| FR-07-04 | **Roll-off tile** ("measured from events"): p95 (nearest rank, as in PLAN-03's PROOF) and n of `bench_rolloff_received.latency_ms`, which is the worker's own roll-off → searchable time (`app/core/availability.py`), and of the tenant's sent-event `latency_ms` (`webhook_delivered`). Beside it, one static figure labelled "measured in proof_03": **ATS reply to a roll-off, p95 19 ms, max 20 ms, n = 23** (PLAN-03 PROOF). That figure is the ERP's own timing and isn't stored in `events`. See Q-07-01 | OUT-07-01 |
| FR-07-05 | **PII tile** ("measured from events"): the number of distinct contact and ID values the viewer can read that appear anywhere in the text of the tenant's `events.properties`. Values: `candidates.email`, `phone`, `email_norm`, `phone_norm`; the same four on `candidate_sources`; each phone also in its local `0…` form (from `+84…`); `hires.national_id`. One read-only SQL statement under the viewer's RLS, with the events' text read once (`with ev as materialized (select properties::text …)`; see *Measured*). It must show **0**, with "scanned N values you can read" and "logs and the outbox are scanned by the proof scripts" | OUT-07-01 |
| FR-07-06 | A tile whose events don't exist yet shows **"no events yet"**, never 0 or 0 %. The PII tile with no events shows "no events yet" too | OUT-07-01 |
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
| Duplicates | now | Duplicate sends are the measured thing (FR-07-03); a hire held twice counts once, from its first hold |
| Two people at once | n/a | Read-only |
| Failure and retry | now | A hire that is held and never sent counts in "held" and not in the timings ("still held: N") |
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
| AC-07-04 | After a held hire is released: held, median and max held → sent equal direct SQL; duplicate sends = 0 | FR-07-03 |
| AC-07-05 | After a roll-off and a placement: both p95s and n equal direct SQL (nearest rank); the static figure carries "proof_03" | FR-07-04 |
| AC-07-06 | PII tile shows 0. **Mutation check (test DB only):** a planted `events` row with a seeded email in `properties` (inserted by SQL, past `emit()`) makes it 1 | FR-07-05 |
| AC-07-12 | The PII tile returns a count only. A planted value (AC-07-06's test) never appears in the page HTML, the access log, the app's logs or any error response; the access log line for the page is `GET /impact 200 <ms>` with no query string, and a request to `/impact?x=<planted value>` logs no query either | FR-07-05 |
| AC-07-07 | A tenant with no events of a tile's kind shows "no events yet" on it, never `0` | FR-07-06 |
| AC-07-08 | Isolation: a Carbon Bank event doesn't change Silico's figures and vice versa; the page contains no pod name or id, candidate id or hire id | FR-07-01, FR-07-05 |
| AC-07-09 | Read-only: row counts of `events`, `outbox`, `hires`, `candidates` are unchanged by `GET /impact`; no new migration file | FR-07-01 |
| AC-07-10 | `scripts/proof_07.sh` passes, then `proof_01`, `02`, `03`, `05`, `06` pass (each with its pass and fail totals) | FR-07-07 |
| AC-07-11 | Human check: the **Impact** link shows for every persona; the tiles read sensibly for the Carbon Bank recruiter, the HR exec and Pod B | FR-07-07 |

## Known limits
- **KL-07-01:** pods see tenant-wide aggregates (counts and times only; no pod named). `events` is tenant-scoped in the
  DB, so Pod B's page includes Pod A's activity in its totals; it never shows which pod.
- **KL-07-02:** the PII scan is (values the viewer can read) × (tenant's events): linear in both. Measured below; at 20k
  events it is about 70 ms. Past roughly 200k events it would need a different approach (backlog then, not now).

## Measured (Dec 6, before PLAN): EXPLAIN ANALYZE of the PII query, as `pragmati_app` under RLS, read-only
| DB | Viewer | Values scanned | Tenant's events | Execution time |
| --- | --- | --- | --- | --- |
| demo `pragmati` (seed fixture) | Carbon Bank recruiter | 48 | 0 | 0.28 ms |
| demo `pragmati` | Carbon Bank HR exec | 51 (the 3 extra are the exec_band_L9 candidate's: the tier rule shows) | 0 | 0.25 ms |
| demo `pragmati` | Silico Pod A | 120 | 4 | 0.89 ms |
| test `pragmati_test` (same fixture + 20,060 Silico events from test runs) | Silico Pod A | 120 | 20,060 | 327–339 ms with `strpos(e.properties::text, v)` per pair; **65–73 ms with `ev as materialized`** (chosen). Found: 0 |

## Q-07-01 evidence (default taken only if Hoang agrees at the PLAN STOP)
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
- **Q-07-01 (needs Hoang):** the brief puts "roll-off → searchable p95 ≈ 0.3 s" on the tile as a static proof_03 figure,
  but `bench_rolloff_received.latency_ms` already *is* roll-off → searchable (proof_03 reported p95 315 ms from that
  field), so the page can compute it live. Default above: compute it live, and use the static slot for the figure
  `events` can't give, the ATS reply time (p95 19 ms). Alternative: keep the static 0.3 s as written.
