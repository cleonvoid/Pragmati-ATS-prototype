# SPEC-06: Show a pod its withdrawn submittals

**Status:** Approved  <!-- Draft → Approved → Building (C-06-00X) → Proof → Done -->
**Intent:** INTENT-06 · **Mode:** fast lane

Decided by Hoang on Dec 6, in two rounds of questions:
- Top of the Pool page only, server-rendered, no polling, no base-layout change.
- The count covers the last 14 days. The window is set once, in tenant config, and the template and query read it
  from there.
- The list shows all of the pod's withdrawals, newest first. There is no role column.
- Only withdrawals caused by another pod's placement count.
- `submittals.updated_at` is not the withdrawal time.
- No migration, no seen state and no write route.
- At the SPEC STOP (Hoang, Dec 6): a submittal that leaves `withdrawn` drops out. Count and list use the
  submittal's **current** status and its **latest** `submittal_withdrawn` event, scoped on the **submittal's** pod.
  Each row shows only the fixed row text and the time.
- Dec 6, after the Heads-up on Cancel (Hoang): the row text is "Withdrawn when another pod placed this candidate",
  from tenant config. AC-06-05b guards the future restore only. KL-06-04 records that today's Cancel restores nothing.
- Dec 6, after C-06-004 (Hoang): the query takes each submittal's latest event in one pass over `events` (a CTE with
  `distinct on`), not per submittal. AC-06-13 checks the plan's shape, not its speed.
- Dec 6, at the start of C-06-001 (Hoang): the 14-day window and the order use the raw `timestamptz`; the Vietnam-time
  string is a display column only (AC-06-12). The list is capped at 200 rows, newest first, with a note when capped,
  and the banner count stays exact past the cap (AC-06-11).

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-06-01 | `GET /pool` shows, above the search form, **"N of your pod's submittals were withdrawn in the last D days → view"**. N is the number of **distinct submittals** (FR-06-03) whose latest withdrawal is at or after `now() - D days`, not the number of events. D comes from the tenant config key `withdrawn_banner_days` (14 for both tenants). When N = 0 the banner isn't rendered at all. It is rendered on page load: no `hx-*` attributes, no polling. | OUT-06-01 |
| FR-06-02 | "view" links to **`GET /pool/withdrawn`**: every currently withdrawn submittal of the viewer's pod (FR-06-03), **all time, newest first by latest withdrawal, at most 200 rows** (`WITHDRAWN_LIST_LIMIT` in the core); when more exist the page says **"Showing latest 200"** (`data-withdrawn-capped`). One row per submittal. Columns: **Candidate** (name, linking to `/candidates/{id}`), **Withdrawn at** (the latest withdrawal, Vietnam time, `YYYY-MM-DD HH:MM`) and **Why**, always the tenant's `withdrawn_row_text` from `app/config/tenants.py`, **"Withdrawn when another pod placed this candidate"** for both tenants (config wording, not a template literal). Nothing else from the event is shown: no pod name or id, no hire data, no other payload field. There is no role column. With no rows, the page says "No withdrawn submittals." | OUT-06-01, OUT-06-02 |
| FR-06-03 | **What counts (Hoang, Dec 6):** a submittal **of the viewer's pod** (`submittals.pod_id`) whose **current** `status` is `withdrawn` and that has at least one `submittal_withdrawn` event. Its time is its **latest** such event's `ts`, matched by `properties.submittal_id` only. `placements.place` emits that event in the same transaction as the update, and only for another pod's submittal, never for an own Cancel (`placements.release` emits none). So a submittal that leaves `withdrawn` drops out of both the count and the list, and one withdrawn twice shows once, at its latest time. Scope is **never** read from the event: not its actor (`tenant_context`) and not `properties.pod_id`. The join to `candidates` goes through RLS, so a candidate the viewer can't see drops out. `submittals.updated_at` and `hires` are not read. | OUT-06-01, OUT-06-02 |
| FR-06-04 | **Pod and tenant scope (accepted Dec 6, Hoang: an app-query filter, KL-06-02):** the tenant comes from RLS (events, submittals and candidates all filter by tenant with `nullif`). The pod comes **only from the signed-in session's token**, through `app.pod_id`, in the SQL (`nullif(current_setting('app.pod_id', true), '')`). Neither route takes a pod parameter, and a pod id in the query string, a form or a header is ignored. With an empty tenant or pod setting, the count is 0 and the list is empty. Neither page shows a pod id or another pod's name. | OUT-06-02 |
| FR-06-05 | Read-only. No new event, no write and no migration. Page views emit nothing, the same as the profile and job pages. The access log records only `/pool` and `/pool/withdrawn`. | OUT-06-02 |
| FR-06-06 | Client-neutral. The query lives in a core function, `app/core/placements.withdrawn_for_my_pod(conn, since_days)`, which returns `(recent_count, rows, capped)`: `recent_count` counts every recent submittal, past the cap too; `rows` holds at most `WITHDRAWN_LIST_LIMIT`; `capped` says more exist. The web layer reads `withdrawn_banner_days` and `withdrawn_row_text` from `app/config/tenants.py` (passing the days to the core and the text to the template), as it does `placement_locks_candidate`. There is no tenant or system name in `app/core/`. | OUT-06-01 |

## Data
- **No migration.** It reads `events`, `submittals` and `candidates`, all of which already exist with forced RLS.
- `app/config/tenants.py` gains, on both tenants, `withdrawn_banner_days: 14` and
  `withdrawn_row_text: "Withdrawn when another pod placed this candidate"`, with the helpers
  `withdrawn_banner_days(tenant_id)` and `withdrawn_row_text(tenant_id)`.
- The query (one statement, the constant `WITHDRAWN_SQL`; `%(since)s` is an integer number of days, `%(limit)s` is
  `WITHDRAWN_LIST_LIMIT`). **One pass over `events` (Hoang, Dec 6, after EXPLAIN ANALYZE at C-06-004):** a CTE takes each
  submittal's latest `submittal_withdrawn` event once, and the pod's own withdrawn submittals join to it. (The first
  version asked for each submittal's latest event in a `join lateral`, which scanned `events` once per withdrawn
  submittal: 285 ms at 201 submittals and 50,205 events; this one takes 1.65 ms. Same rows.) The window and the order use
  the raw `timestamptz` `w.ts`; the formatted string is for display only. The window counts run before `limit`, so the
  banner count and `capped` see every row:
  ```sql
  with latest as (
      select distinct on (e.properties->>'submittal_id') e.properties->>'submittal_id' as submittal_id, e.ts
        from events e
       where e.event_name = 'submittal_withdrawn'
       order by e.properties->>'submittal_id', e.ts desc, e.id desc)
  select c.id::text, c.full_name,
         to_char(w.ts at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI') as withdrawn_at,
         count(*) filter (where w.ts >= now() - make_interval(days => %(since)s)) over () as recent_count,
         count(*) over () as total
    from submittals s
    join candidates c on c.id = s.candidate_id
    join latest w on w.submittal_id = s.id::text
   where s.status = 'withdrawn'
     and s.pod_id = nullif(current_setting('app.pod_id', true), '')
   order by w.ts desc, s.id
   limit %(limit)s
  ```
  One row per submittal. With no rows, the count is 0 and nothing is capped. Comparing text avoids a uuid cast on other
  events' properties. The CTE reads events of every pod in the tenant (the tenant comes from RLS); the pod is filtered
  on the submittal, never on the event. The function returns only the candidate id, the name and the time: no event
  payload reaches the template.

## Flows
1. Pod A confirms a placement of the collision engineer. `place()` withdraws Pod B's active submittal and emits
   `submittal_withdrawn` with `{submittal_id, candidate_id, pod_id: "pod-b"}` (row 03; unchanged).
2. Pod B opens `/pool`. The handler opens `tenant_tx`, calls `withdrawn_for_my_pod(conn, 14)` and renders the banner:
   "1 of your pod's submittals were withdrawn in the last 14 days → view".
3. Pod B clicks "view" and goes to `/pool/withdrawn`. The table shows the engineer and the time.
4. Pod A, Pod C and Carbon Bank open `/pool`. They see no banner, and their `/pool/withdrawn` is empty.

Failure path: no cookie gets `401`, the picker, as on every page. There is nothing else to fail. It is one read in one
transaction.

## API contract (HTML pages)
| Method, path | Responses |
| --- | --- |
| `GET /pool` (changed) | `200`: the page as today, plus the banner when N > 0 (`data-withdrawn-banner`, with the count in `data-count`) · `401` |
| `GET /pool/withdrawn` (new) | `200`: the list page (`data-withdrawn-list`, one `data-withdrawn-row` per row) · `401` |

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| No withdrawals | now | no banner; the list says "No withdrawn submittals." |
| Only withdrawals older than 14 days | now | no banner; the list still shows them |
| The same pod is withdrawn for the same engineer twice (placed, rolled off, re-contacted, placed by another pod again) | now | Log contact inserts a new active submittal, so there are two submittals and two rows; each counts if recent |
| A withdrawn submittal is restored (back to `active`) | now (Hoang, Dec 6) | drops out of the count and the list at once. **No code restores a submittal today** (restoring is *Parked*, CL-10), so the AC plants it as admin. |
| The same submittal is withdrawn, restored and withdrawn again | now (Hoang, Dec 6) | one row, counted once, at the latest event's time |
| The pod's own Cancel withdraws its own placed submittal | now (Hoang, Dec 6) | not counted; `release()` emits no `submittal_withdrawn` (KL-06-01) |
| The placement is later cancelled, or the engineer rolls off | now | the withdrawal stays listed **and counted** (KL-06-04). The profile shows the current state |
| A candidate the viewer can't see (L9) | now | dropped by candidates RLS. It can't happen for Silico today, but the join enforces it |
| Empty `app.tenant_id` / `app.pod_id` | now (Rules: fail closed) | count 0, no rows |
| Another pod's withdrawals | now | not counted or listed, and the other pod is never named |
| Carbon Bank | now | always 0; no branch, the data has no such events |
| More than 200 withdrawn submittals | now (Hoang, Dec 6) | the latest 200 are listed with "Showing latest 200"; the banner count is still exact |
| A withdrawal at exactly the window's edge (14 days ± 1 minute) | now (Hoang, Dec 6) | 1 minute inside is counted, 1 minute outside isn't; both are listed |
| Two people at once / failure and retry / money | n/a | read-only |
| Seen or dismiss, live updates | later | backlog B-10, B-09 |

## Security
- **Isolation:** tenant scope comes from RLS on all three tables, and pod scope from the session's `app.pod_id`
  (it is in the JWT and set by the inbound adapter). `submittals` has no pod RLS, on purpose: row 03's "active in N other
  pods" needs to count the other pods. Adding pod RLS would need a migration and would break that count.
- **PII:** the page shows the candidate's name to a pod that can already read that candidate under tenant RLS. Nothing
  is written. No event, no log line with a name, and URLs carry only `candidate_id`.
- **Redaction:** the page shows no pod id. The event console's existing redaction still covers the stored event
  (`another-pod`).

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-06-01 | After Pod A places the collision engineer, Pod B's `GET /pool` has `data-withdrawn-banner` with `data-count="1"` and the text "1 of your pod's submittals were withdrawn in the last 14 days", linking to `/pool/withdrawn`. | FR-06-01, 03 |
| AC-06-02 | Pod B's `GET /pool/withdrawn` has one `data-withdrawn-row`, which links to that candidate and shows the event's time in Vietnam time. The page contains no `pod-a` or `pod-c`. | FR-06-02, 04 |
| AC-06-03 | Pod A, Pod C, the CB recruiter and the CB HR exec: `GET /pool` has no `data-withdrawn-banner`, and `/pool/withdrawn` has 0 rows. | FR-06-01, 04 |
| AC-06-04 | A withdrawal event dated 15 days ago (planted as admin, its `ts` set back) is not counted in the banner but is listed. One dated 13 days ago is counted. Changing `withdrawn_banner_days` changes the count and the banner text (monkeypatched), and no `14` is hard-coded in the template or the core. | FR-06-01, 02, 06 |
| AC-06-05 | Pod A places and then Cancels its own placement: Pod A's count stays 0. | FR-06-03 |
| AC-06-05b | **Guards the future restore (CL-10, parked). Today's Cancel restores nothing (KL-06-04).** **Reversals** (the restore is planted as admin, setting the submittal back to `active` and the candidate back to `available`, because no app path restores one yet): (a) Pod A places → Pod B count 1 → restore → **Pod B count 0, list empty**. (b) Then Pod A places again, so the same submittal is withdrawn a second time with a new event → **Pod B count 1, one row, whose time is the second event's**, not the first's. | FR-06-01, 02, 03 |
| AC-06-05c | **Scope on the submittal, not the event:** a planted `submittal_withdrawn` event whose `properties.pod_id` and `tenant_context.pod_id` say `pod-b`, but whose `submittal_id` is Pod A's withdrawn submittal, gives Pod B a count of 0 and gives Pod A a count of 1. **Mutation check:** with the query scoped on `properties.pod_id` instead, this test fails. | FR-06-03, 04 |
| AC-06-06 | Calling `withdrawn_for_my_pod` as the app role with `app.tenant_id` = '' (and with `app.pod_id` = '') returns `(0, [])`, even though matching events exist. | FR-06-04 |
| AC-06-06b | Signed in as Pod B, `GET /pool?pod_id=pod-a&pod=pod-a` and `GET /pool/withdrawn?pod_id=pod-a`, with an `X-Pod-Id: pod-a` header, still return Pod B's count and rows only. Pod A's withdrawals don't appear. | FR-06-04 |
| AC-06-07 | The banner time comes from the event, not from `submittals.updated_at`. After a withdrawal, setting the submittal's `updated_at` to 30 days ago (as admin) leaves the count and the listed time unchanged. | FR-06-03 |
| AC-06-08 | No cookie → `401` on both pages. Opening both pages writes no event. The access log lines read `/pool` and `/pool/withdrawn`. Each list row's Why reads exactly the tenant's `withdrawn_row_text` ("Withdrawn when another pod placed this candidate"), and that text appears nowhere in the template source. Neither page contains any pod id (`pod-a`, `pod-b`, `pod-c`), the word "Pod A/B/C", the hire id, the `submittal_id`, or any key from the event's payload or `tenant_context`. `test_zz_no_pii_in_events` and `test_no_core_branching` pass. At PROOF, `scan_logs` over `docker compose logs` finds 0. | FR-06-02, 04, 05, 06 |
| AC-06-11 | **Cap (Hoang, Dec 6):** with 201 withdrawn submittals for Pod B (planted as admin, each with its event, all recent), `/pool/withdrawn` has exactly 200 `data-withdrawn-row`, the newest first and the oldest one missing, and `data-withdrawn-capped` with "Showing latest 200"; the banner's `data-count` is 201. With exactly 200, there is no `data-withdrawn-capped`. | FR-06-01, 02, 06 |
| AC-06-12 | **Raw timestamps (Hoang, Dec 6):** order and window use `timestamptz`, not the display string. (a) Two withdrawals in different months list newest first. (b) Two in the same minute (equal display strings), planted with chosen ids so that the newer one belongs to the submittal whose id sorts last: the newer is listed first, which a sort on the string (tie → `s.id` ascending) would get wrong. (c) One at `now() - 14 days + 1 minute` is counted and one at `now() - 14 days - 1 minute` isn't; both are listed. **Mutation:** ordering by the display string makes (b) fail. | FR-06-01, 02, 03 |
| AC-06-13 | **Plan shape (Hoang, Dec 6):** on a loaded fixture (60 withdrawn submittals, 20,000 other events), `EXPLAIN (ANALYZE, FORMAT JSON)` of `WITHDRAWN_SQL` as the app role shows every plan node that reads `events` with `Actual Loops` = 1, so `events` is not scanned once per submittal. No timing is asserted. **Mutation:** the old lateral query makes it fail (`Seq Scan`, 60 loops). | FR-06-03, 06 |
| AC-06-09 | **Regression:** the full `pytest` suite passes (with its `N failed, M passed` totals), and `proof_01.sh`, `proof_02.sh`, `proof_03.sh` and `proof_05.sh` each pass, with their totals (CLAUDE.md: a template change reruns every proof script). A new `scripts/proof_06.sh` runs AC-06-01, 02, 03, 06b and 08 against the live stack. | all |
| AC-06-10 | **Human check (browser), Hoang:** as Pod A, record a placement of the collision engineer. Switch to Pod B and open Pool: the banner shows 1, and "view" lists the engineer. Pod C's Pool shows no banner. | FR-06-01, 02 |

## Known limits
- **KL-06-01 (Hoang, Dec 6):** a withdrawal is "caused by another pod's placement" because the only code that emits
  `submittal_withdrawn` is `placements.place()`, for other pods' submittals. The hire_id-null inference Hoang
  accepted in the questions is **not used**: the event makes it exact, so B-06's hire deletes can't mislabel an own
  Cancel. The new risk: if a future change emits `submittal_withdrawn` from another path (say an own Cancel or a reset),
  it would count here. A test pins it: Pod A's own Cancel gives Pod A a count of 0 (AC-06-05). One corner can't be
  reached today: Pod B's submittal is withdrawn, then restored (no code does this yet), then placed by Pod B and
  Cancelled by Pod B. It would show again, with the old event's time. Whoever builds the restore (*Parked*, CL-10)
  must revisit this.
- **KL-06-02 (accepted Dec 6, Hoang):** Submittals are tenant-scoped in the DB by design. Pod scoping for the
  withdrawn banner and list is enforced in the query. The tests prove the query, not a database guarantee (AC-06-03,
  06, 06b). Pod RLS on `submittals` would need a migration and would break "active in N other pods".
- **KL-06-03:** `events` is append-only by convention, not by grants. `pragmati_app` and `pragmati_worker` have held
  `update, delete` on `events` since 002, though no code in `app/` uses them. A future write to events could move a
  withdrawal time. Revoking those grants needs a migration. → backlog B-11.

- **KL-06-04 (Hoang, Dec 6, after the Heads-up on Cancel):** After another pod cancels its placement, your pod's
  submittal stays withdrawn and still counts (CL-10, decision pending with Silico leadership). Only the placing pod's own
  submittal changes on Cancel (`placements.release`). So the reversal in AC-06-05b can't happen through the app today; that
  check guards the future restore.

## Research (2026-12-06)
- No new library and no htmx: the banner is a plain server-rendered link. `make_interval(days => int)` is in the PG 18
  date/time functions. psycopg 3 passes the int as a parameter.
