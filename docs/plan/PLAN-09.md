# PLAN-09: Guest review links

**Status:** Done (Dec 7: Hoang's browser checks all PASS; merged into full-app)  <!-- Draft → Approved → Building (C-NN-00X) — next: <one line> → Proof → Done -->
**Spec:** [SPEC-09](../spec/SPEC-09.md) (approved Dec 7) · **Branch:** `feat/09-guest-links` (off `full-app`) · **Mode:** fast lane, Opus
**Approved:** Dec 7, Hoang, with changes (SPEC-09 "Decided by Hoang at the PLAN STOP": the masker role, the ageing rule,
the five details, no event console, the lock helper). **Estimate:** about 11 h (C-001 120 m, C-002 150 m (+60 m: the masker), C-003 75 m, C-004 90 m, C-005 75 m, C-006 75 m, C-007 + reruns 90 m). Cut: Dec 14 EOD (ICT).
**Migration:** `db/migrations/012_guest_links.sql`. `docker-compose.yml` sets `MIGRATIONS_MAX: "011"` in the shared environment
from C-09-002 until PROOF-09, whose step deletes the line (CLAUDE.md Rules). The test DB always has 012 (`tests/conftest.py`).

**Written with Docker off-limits (Dec 7):** no `docker compose`, no pytest, nothing run. Every fact below comes from reading
the code and migrations 001–011. Four things are marked **checked against the running code at C-09-001** (listed under
Order and risks, step 1); any difference is a STOP.

## Files that change
- `db/migrations/012_guest_links.sql` (new): the four tables, their app policies (tenant and pod), the `pragmati_guest`
  grants and restrictive `guest_*` policies, the own-row permissive policy on `guest_links`, the `events` guest policy (SPEC-09 Data).
- `db/migrations/012_guest_links.sql` also (PLAN STOP): the `pragmati_masker` grants (raw columns only), the security-definer
  function `guest_link_candidates()` (owned by `pragmati_owner`, `execute` only for the masker) and the restrictive
  `masker_*` policies on `candidates`, `candidate_sources` and `hires`; the guest gets `select (id)` on `candidates` and nothing
  on `candidate_sources` or `hires`.
- `app/db/migrate.py`: `ensure_roles` creates `pragmati_guest` and `pragmati_masker`; `grant usage on schema public` includes both.
- `app/settings.py`: `guest_dsn()`, `guest_db_password()`, `guest_jwt_secret()`, `masker_dsn()`, `masker_db_password()`.
- `app/db/session.py`: `guest_tx(tenant_id, link_id)` (connects as `pragmati_guest`; sets tenant, link id, role `guest`;
  the pod is set after the link row is read) and `masker_tx(tenant_id, pod_id, link_id)` (connects as `pragmati_masker`;
  only `app/core/masking.py` calls it).
- `app/core/masking.py` (PLAN STOP): for `purpose="guest"`, `_known_values` reads through `masker_tx` with the tenant,
  pod and link id read from the caller's connection; the event is still emitted on the caller's connection. Preview and
  model unchanged.
- `app/core/locks.py` (PLAN STOP): `lock_for_update` gains `shortlist_id=` and `link_id=`, locked first, in that order.
- `docker-compose.yml` (`GUEST_DB_PASSWORD`, `MASKER_DB_PASSWORD`, `GUEST_JWT_SECRET` defaults; `MIGRATIONS_MAX: "011"` until PROOF-09), `.env.example`.
- `app/core/events.py`: the eleven FR-09-10 events, their codes and ui_triggers in `ALLOWED`; `emit()` adds
  `guest_link_id` to `tenant_context` only when `app.guest_link_id` is set.
- `app/core/shortlists.py` (new, client-neutral): shortlists, items, links, revoke (sharer); link check, rate limit, guest
  list, guest item, decisions (guest). The core never sees a secret or a token, only its SHA-256.
- `app/web/guest_auth.py` (new): mint and verify the guest JWT (HS256 pinned, `typ`, required claims, `verify_exp` off).
- `app/web/guest.py` (new): `GET /g/{token}`, `GET /guest`, `GET /guest/items/{item_id}`, `POST /v1/shortlists/{id}/approve`,
  the guest headers (a small middleware on the guest paths, so error responses get them too), fixed error pages.
- `app/web/shortlists.py` (new): the sharer routes of the API contract. `app/main.py`: two `include_router` lines.
- Templates (new): `guest_base.html`, `guest_list.html`, `guest_item.html`, `guest_error.html`, `shortlists.html`,
  `shortlist.html`, `link_created.html`. Changed: `candidate.html` (an "Add to shortlist" link), `base.html` (a nav link).
- Tests (new): `tests/test_guest_links.py`, `tests/test_guest_role.py`, `tests/test_shortlists.py`. Changed:
  `tests/test_cv_text_paths.py` (route classes, sample params, guest crawl), `tests/test_tenant_guard.py` (`INSERTS`),
  `tests/test_pod_guard.py` (`POD_TABLES`), `tests/test_lock_order.py` (the scan covers `shortlists` and `guest_links`;
  the helper's order), `tests/conftest.py` (`guest_dsn`, `masker_dsn`, the link-building helpers).
- `scripts/proof_09.sh` (new); `scripts/run_proofs.sh` (default list gains 09).
- `CLAUDE.md`: the lock-order line for the shortlist and link rows (C-09-003, shown at its STOP); the Tenancy line on
  guest links gains the masker (C-09-002, shown at its STOP).
- Not changed: `app/core/events.py`'s mask events (`"guest"` is already in `MASK_PURPOSES`), `app/config/tenants.py` (`masking_profile()`
  exists; no client wording is needed), every outbound adapter, the worker.

## Order and risks
1. **C-09-001 tests fail first** — risks: the every-table test (AC-09-16) is only as good as its fixture, so it first
   asserts, as the owner, that out-of-scope rows exist in every granted table; the race tests need two real connections
   and `pg_blocking_pids`. **Checked against the running code here** (Docker was off-limits while planning): (i) whether
   `pragmati_guest` needs column grants for its tables' own policy columns, or only for the policies' subqueries
   (`candidates.id`), SPEC-09 Data; (ii) that FastAPI's default `422` body echoes input, so guest routes need their own;
   (iii) the route walk sees the new routes; (iv) the access log writes `/g/{token}` as the template. A difference is a STOP.
   **Results (Dec 7):** (i) own-table policy columns need no grant, a policy's subquery does (now matters for the masker,
   hence `guest_link_candidates()`); (ii) yes for JSON and form bodies (a garbled JSON body is not echoed); (iii) yes;
   (iv) yes, and an unmatched `/g/<token>/x` logs `unmatched`. No difference that changes the plan (C-09-001 Result).
2. **C-09-002 migration, roles, `guest_tx`, `masker_tx`, `mask()` for guests** — risks: a restrictive policy that reads a
   table whose policy reads back (infinite recursion): the chain is candidates → shortlist_items → guest_links (and, for
   the masker, candidates → `guest_link_candidates()` → guest_links, shortlist_items as the owner), none reads candidates;
   the security-definer function: `set search_path = public`, `execute` revoked from `public`, and it relies on FORCE RLS
   applying to the owner (probed at C-09-001: a wrong pod setting gives 0 rows); `mask()` opens one extra short
   connection per guest CV view (latency, measured in PROOF) and must close it on every path, errors included (test: no
   `pragmati_masker` backend left); `test_tenant_guard`
   and `test_pod_guard` need every new policy to use `nullif(current_setting(…), '')`. **The ceiling:** with
   `MIGRATIONS_MAX: "011"` the demo DB has no new tables, so no page proofs 01–08 open may query them: the candidate page
   gets a plain link (`/shortlists?add=<id>`), not a shortlist picker, and the nav link needs no query.
3. **C-09-003 core, sharer side** — risks: the caps under two sharers at once (the shortlist row lock, shown waiting in a
   race test); `emit()` tenant_context must stay byte-identical for every existing event (test).
4. **C-09-004 token and guest core** — risks: constant-time hash compare (`hmac.compare_digest`); the rate-limit window
   in one SQL update; a decision waiting on an uncommitted revoke must re-read the row and get `410` (READ COMMITTED
   re-checks the `where` on the new row version), proven by the interleaved test in both orders.
5. **C-09-005 guest routes and pages** — risks: headers on error responses (middleware, not per route); a `500` must not
   print the path (the token) anywhere; no htmx on guest pages (plain forms and `303`), so htmx 4's error swapping
   doesn't apply; the cookie can't be `Secure` without TLS (no hosting in scope; noted, not built).
6. **C-09-006 sharer routes and pages** — risk: template change, so every proof reruns at C-09-007.
7. **C-09-007 `proof_09.sh` and the reruns** — risks: ageing a link in the demo DB (owner update between the proof's own
   resets, only a link the proof created, by id, asserting exactly 1 row; never a seeded or showcase row); scanning `docker compose -p ats-fullapp logs` for every token the proof made. PROOF deletes
   the `MIGRATIONS_MAX` line right before the browser checks.

## Cards
| Card | Job | ACs | Done-check | Status | Model |
| --- | --- | --- | --- | --- | --- |
| C-09-001 | Acceptance tests from SPEC-09 (fail first), incl. Hoang's three Done-when tests, the masker ACs (20–22), the event-console AC (19), the lock-helper tests and the race tests | all | Tests run and fail for the right reason (missing relation, role, module or route); every existing test passes; the four running-code checks reported | done | opus |
| C-09-002 | Migration 012 (tables, `pragmati_guest` without raw columns, **`pragmati_masker`**, `guest_link_candidates()`, all policies), both roles in `ensure_roles`, `guest_tx`, `masker_tx`, **`mask(purpose="guest")` through the masker**, settings, compose and `.env.example`, `MIGRATIONS_MAX: "011"`, `emit()` `guest_link_id`; CLAUDE.md Tenancy line (masker) at its STOP; **hardening of the function (Hoang, C-09-001 STOP)**; **fixes at its own STOP** (`search_path = public, pg_temp` and qualified tables, app update on two columns, masker spy test) | 05, 07, 16, 20, 21, 22, 23, 24, 25 | `test_guest_role.py` (grants of both roles, policies, every table, raw columns, the masker's scope and `mask()` for guests), `test_tenant_guard.py`, `test_pod_guard.py`, `test_migration_*`, `test_masking.py`, `test_cv_text_paths.py` static scans pass | done | opus |
| C-09-003 | `app/core/shortlists.py` sharer side (create, add with its checks, remove, create link, revoke), events allowlist, `lock_for_update` gains `shortlist_id=` / `link_id=` (shortlist row lock), CLAUDE.md lock-order line (order and position) | 01, 02, 09, 11 | Core tests in `test_shortlists.py` pass, incl. the caps race; `test_lock_order.py` (scan, planted lines incl. a **link → shortlist sequence that must fail**, helper order) and `test_no_core_branching.py` pass; **at the STOP, every path's lock sequence** (Hoang, C-09-001 STOP) | done (STOP) | opus |
| C-09-004 | `app/web/guest_auth.py` (mint, verify) and the guest core (link check: link row through `lock_for_update`, then the rate limit; list, item via `mask(purpose="guest")`, decisions) | 02, 03, 04, 05, 06, 08, 10, 11, 18 | Token, scope, decision, rate-limit and revoke-race tests pass (core level) | done (STOP) | opus |
| C-09-005 | Guest routes, guest templates (no event console), headers middleware, fixed error pages, cookie; route classes | 03, 04, 05, 06, 12, 13, 14, 17, 19 | All of `test_guest_links.py` and `test_cv_text_paths.py` pass; full suite `0 failed` except C-09-006's tests | done | opus |
| C-09-006 | Sharer routes and pages (shortlists, add link on the candidate page, link-created page, revoke, decisions with escaped comments) | 01, 02, 09, 12, 18 | `test_shortlists.py` passes; full suite `0 failed` | done | sonnet |
| C-09-007 | `proof_09.sh` (ageing only a link it made, exactly 1 row; **the guest CV view's p95 on the long CV**, Hoang, C-09-002 STOP), `run_proofs.sh` gains 09, reruns of proofs 01–08, full suite; at PROOF delete `MIGRATIONS_MAX` | 15, 17, 26 (and every AC live) | `PROOF-09: N PASS / 0 FAIL` (incl. p95 ≤ 150 ms, n ≥ 20); each `PROOF-0N` 0 FAIL; pytest `0 failed, M passed` | done (STOP) | opus |

## Trace check
- [x] Every AC has at least one card (AC-09-01…26): 01 (003, 006), 02 (003, 004, 006), 03 (004, 005), 04 (004, 005),
      05 (002, 004, 005), 06 (004, 005), 07 (002), 08 (004), 09 (003, 006), 10 (004), 11 (003, 004), 12 (005, 006),
      13 (005), 14 (005), 15 (007), 16 (002), 17 (005, 007), 18 (004, 006), 19 (005), 20 (002), 21 (002), 22 (002), 23–25 (002; Hoang, C-09-001 STOP, their tests written first in C-09-002); 26 (007; Hoang, C-09-002 STOP);
      01–22 in C-09-001.
- [x] Every card names its ACs.
- [x] C-09-001 is the acceptance tests.
- [x] The plan follows the Stack, Architecture and Rules in CLAUDE.md: no new dependency or service (PyJWT, psycopg,
      Jinja2 already pinned); two new DB roles like `pragmati_integration` (exact-grants tests); migration 012 new, under
      the ceiling until PROOF; lock order: the shortlist and link rows are each locked alone and only through
      `lock_for_update`, no new lock on candidates, hires or import rows; events through the allowlist (unchanged for
      `mask()`); route classes in `tests/test_cv_text_paths.py`; every proof reruns (templates change); every compose
      command names `-p ats-fullapp`. One deliberate exception, Hoang's (PLAN STOP): `mask()` in `app/core/` opens its
      own short `pragmati_masker` connection for `purpose="guest"`, the only core code that connects.
- [x] No tenant names in `app/core/` (`tests/test_no_core_branching.py` runs in every card's suite).

## Human checks
### C-09-005 Guest pages (steps: `docs/plan/cards/C-09-005.md`, "Human checks")
- **H-09-005-1** Open a link in a private window: "Candidate 1…N", masked CV, no persona picker, no event console, no pod
  name; the address bar shows `/guest`, not the token. ACs: AC-09-05, AC-09-06, AC-09-13, AC-09-19.
  Result: PASS (Hoang, Dec 7): /g/<token> lands on /guest, no token in URL; "Candidate 1/2/3"; no persona picker, no event console, no pod/client name in the HTML; item CV shows [NAME], no email or phone anywhere on the page.
- **H-09-005-2** Approve with a reason, then change to reject with the comment `<script>alert("x")</script><b>bold</b>`: no
  alert, no bold; the guest page shows the latest decision and no comment. ACs: AC-09-08, AC-09-18.
  Result: PASS (Hoang, Dec 7): approve (strong match), then reject (skills gap) with the script/bold comment: no alert, no <b> or <script> in the DOM; /guest shows "Candidate 1 · your decision: reject (skills gap)", no comment.
- **H-09-005-3** DevTools, Network, on `/guest` and an item page: `Referrer-Policy: no-referrer` and `Cache-Control: no-store`. ACs: AC-09-12.
  Result: PASS (Hoang, Dec 7): /guest and /guest/items/… both 200 with Referrer-Policy: no-referrer, Cache-Control: no-store (also X-Robots-Tag, X-Frame-Options DENY, nosniff).
### C-09-006 Sharer pages (steps: `docs/plan/cards/C-09-006.md`, "Human checks")
- **H-09-006-1** As the Carbon Bank HR exec, add three candidates and then the `exec_band_L9` one: the L9 one is refused
  with its reason. Create a link (only 24 h and 72 h offered, 72 h selected): the URL shows once and not after a reload.
  ACs: AC-09-01, AC-09-02.
  Result: PASS (Hoang, Dec 7): L9 (Vũ Minh Khải) refused "This candidate can't be shared.", shortlist still 3 items; lifetime offers only 24 h / 72 h, 72 h pre-selected; URL shown once ("shown only once and works for 72 hours"), gone when the shortlist page is reopened.
- **H-09-006-2** After H-09-005-2: the sharer page shows both decisions (history), the comment as literal text, no alert.
  Revoke; the guest window's next click shows "This link has expired or was withdrawn". As Pod B, Pod A's shortlist URL → not found. ACs: AC-09-04, AC-09-09, AC-09-18.
  Result: PASS (Hoang, Dec 7): sharer page shows reject (latest) above approve, comment as literal text, no alert or bold; after Revoke, /guest shows "This link has expired or was withdrawn. Ask the person who sent it for a new one."; Pod A's /shortlists/<id> opened as Pod B → 404 "Not found".

## PROOF log
(Results of the Human checks are copied in here with their dates: evidence "human checked: H-09-00X-N, <date>: <what was seen>".)

Dec 7 (C-09-007): `MIGRATIONS_MAX` deleted from `docker-compose.yml` (ceiling 011 → none); `init` applied `012_guest_links.sql`,
logs: `migrations: ceiling none, applied up to 012`. `PROOF-09: 141 PASS / 0 FAIL`. PROOF-01, 02, 03, 05 ALL PASS (61, 63, 129, 27 PASS lines);
`PROOF-06: 37 PASS / 0 FAIL`; `PROOF-07: 78 PASS / 0 FAIL`; `PROOF-08: 78 PASS / 0 FAIL`. pytest: `1108 passed, 1 warning in 148.75s`.
Latency: `n=25 p95=56.3 ms (nearest rank, HTTP time_total; median 54.0, max 60.8) on the long CV (28078 characters); cv_masked.latency_ms p95 40.77 ms`.
Found by proof_09 and fixed: the guest decision route (async) ran its DB transaction on the event loop, so a decision waiting on
the link row lock stalled every request (now `run_in_threadpool`); `revoked_at` was the revoke transaction's start, so a revoke
that waited behind a decision looked older than it (now `clock_timestamp()` after the lock; test tightened, red before the fix).

Dec 7 (before the merge): human checked H-09-006-1, H-09-005-1, H-09-005-2, H-09-005-3, H-09-006-2, Dec 7 (Hoang): all PASS (what was
seen: each check's Result line above). After the audit fixes and B-35 (990367b): pytest `1130 passed, 1 warning in 146.91s`;
PROOF-01, 02, 03, 05 ALL PASS (61, 63, 129, 27 PASS lines); `PROOF-06: 37 PASS / 0 FAIL`; `PROOF-07: 78 PASS / 0 FAIL`;
`PROOF-08: 78 PASS / 0 FAIL`; PROOF-09 141 PASS / 0 FAIL (first run 140/1: a random guest ref starting with `-` was read by grep as
an option; fixed with `grep -cF --`).

| AC | Pass / fail | Evidence |
| --- | --- | --- |
| AC-09-01 | pass (auto, Dec 7); human checked H-09-006-1 (Hoang, Dec 7): pass | proof_09 §1: adds 303; L9/duplicate/withheld/placed/21st → 409 with code, one event each; test_shortlists.py |
| AC-09-02 | pass (auto, Dec 7); human checked H-09-006-1 (Hoang, Dec 7): pass | proof_09 §2: 24/72/default 72 h by the DB; 7d/48h/168h → 422; DB check refuses 7 days; claims exact; only SHA-256 stored; URL once |
| AC-09-03 | pass (auto, Dec 7) | proof_09 §4: HS512, alg none, persona JWT, flipped, garbled, +x → 404, no event; mismatch → 404 + token_mismatch |
| AC-09-04 | pass (auto, Dec 7); human checked H-09-006-2 (Hoang, Dec 7): pass | proof_09 §6, §7: revoked → 410 next request; own link aged 73 h (UPDATE 1) → 410, byte-identical page; cookie cleared |
| AC-09-05 | pass (auto, Dec 7); human checked H-09-005-1 (Hoang, Dec 7): pass | proof_09 §3, §10: other link ref, internal ids, removed item → 404; no pod/tenant/client name; guest role outside-link rows 0 on all 6 tables |
| AC-09-06 | pass (auto, Dec 7); human checked H-09-005-1 (Hoang, Dec 7): pass | proof_09 §3: items masked, scan_logs 0 on every guest page; equality to mask(): test_guest_links.py, test_cv_text_paths.py |
| AC-09-07 | pass (auto, Dec 7) | test_guest_role.py (58 passed, run in proof_09 §13) |
| AC-09-08 | pass (auto, Dec 7); human checked H-09-005-2 (Hoang, Dec 7): pass | proof_09 §5, §8: append-only, latest shown; internal ids → 404; both revoke races over HTTP, waits seen (1 1), no decision after revoke |
| AC-09-09 | pass (auto, Dec 7); human checked H-09-006-2 (Hoang, Dec 7): pass | proof_09 §5, §1: sharer page 3 decisions, history, last opened; other pod/tenant 404 |
| AC-09-10 | pass (auto, Dec 7) | proof_09 §9: 120 allowed, 121st and 122nd → 429, one guest_link_throttled |
| AC-09-11 | pass (auto, Dec 7) | proof_09 §11: check_event on every demo event 0 bad; row 09 events present; scan_logs 0 on events, outbox, logs |
| AC-09-12 | pass (auto, Dec 7); human checked H-09-005-3 (Hoang, Dec 7): pass | proof_09 §11: 5 headers on every guest response (all of 200/303/401/404/410/422/429) and the link-created page |
| AC-09-13 | pass (auto, Dec 7); human checked H-09-005-1 (Hoang, Dec 7): pass | proof_09 §3: guest cookie on 5 internal routes → 401; persona cookie on guest routes → 401; Bearer on /events/recent → 401 |
| AC-09-14 | pass (auto, Dec 7) | test_cv_text_paths.py (7 passed, proof_09 §13) |
| AC-09-15 | pass (auto, Dec 7) | test_no_core_branching.py; proofs 01–08 all pass; full suite 1108 passed, 0 failed |
| AC-09-16 | pass (auto, Dec 7) | test_guest_role.py; proof_09 §10 live |
| AC-09-17 | pass (auto, Dec 7) | proof_09 §11: 8 tokens × 5 forms: 0 hits in logs, events, outbox, error bodies; /g/{token} logged as template |
| AC-09-18 | pass (auto, Dec 7); human checked H-09-005-2, H-09-006-2 (Hoang, Dec 7): pass | proof_09 §5: 501 → 422 not echoed; escaped on sharer page; never on guest pages, events or logs |
| AC-09-19 | pass (auto, Dec 7); human checked H-09-005-1 (Hoang, Dec 7): pass | proof_09 §3: no console, htmx, picker or internal link on guest pages; test_guest_links.py |
| AC-09-20 | pass (auto, Dec 7) | test_guest_role.py |
| AC-09-21 | pass (auto, Dec 7) | test_guest_role.py |
| AC-09-22 | pass (auto, Dec 7) | test_guest_role.py |
| AC-09-23 | pass (auto, Dec 7) | test_guest_role.py |
| AC-09-24 | pass (auto, Dec 7) | test_guest_role.py |
| AC-09-25 | pass (auto, Dec 7) | test_guest_role.py |
| AC-09-26 | pass (auto, Dec 7) | proof_09 §12: n=25, p95 56.3 ms (median 54.0, max 60.8), long CV 28,078 chars; cv_masked p95 40.77 ms |
