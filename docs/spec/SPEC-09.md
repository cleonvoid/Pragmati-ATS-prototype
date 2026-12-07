# SPEC-09: Guest review links

**Status:** Approved (Dec 7, Hoang; his answers to Q1–Q4 and three Done-when tests, in the change log; amended at the PLAN approval, Dec 7)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-09](../intent/INTENT-09.md) · **Mode:** fast lane, Opus · **Branch:** `feat/09-guest-links` off `full-app`
**Migration:** 012 (under the `MIGRATIONS_MAX` ceiling until PROOF-09)
**Builds on:** SPEC-08 (`mask()`, `MASK_PURPOSES` already holds `"guest"`; `GET /candidates/{id}/blind` is the preview
stub whose page a guest now gets behind a link), ADR-2026-002 (scope), CLAUDE.md Rules (all still apply).

## Decided by Hoang (Dec 7, at the SPEC STOP)
- **Q1 Comments: yes.** Optional, ≤ 500 characters, stored only in `shortlist_decisions.comment`, visible only to the
  owning pod (the guest role has no `select` on the column, so not even the guest reads it back), never in events or logs,
  always rendered escaped (a test posts an HTML/`<script>` payload), and **included in row 14's erasure** (ROADMAP-03 notes).
- **Q2 The latest decision counts while the link is valid.** A reviewer may change a decision until the link expires or is
  revoked; every decision is a new row (append-only history), the latest per (link, item) is current, and each one is an event.
- **Q3 Lifetimes: 24 h or 72 h only, default 72 h** (the 7-day option is removed; the database refuses more than 72 h).
  Rate limit: 120 requests per 10 minutes per link.
- **Q4 One link per reviewer.** A committee gets one link per member, so every decision is attributable. No shared link.
- **Three Done-when tests added by Hoang:** (a) the guest role can read nothing outside its own link: a test lists every
  table from the catalog and checks each, `hires` and `candidate_sources` included; (b) guest pages send
  `Referrer-Policy: no-referrer` and `Cache-Control: no-store`; (c) the token never appears in logs, events or error
  pages. They are AC-09-16, AC-09-12 and AC-09-17.

## Decided by Hoang at the PLAN STOP (Dec 7)
- **Decision 1 rejected: the guest's DB session can't read raw CV text or contacts.** Migration 012 gives
  `pragmati_guest` column-level `select` that leaves out raw CV text and every contact column (on `candidates` only
  `id`; nothing at all on `candidate_sources` or `hires`). `mask(purpose="guest")` reads the raw values through
  its own short connection as a new DB role, `pragmati_masker`, which can read them only for candidates on a valid,
  unrevoked link (checked in SQL) and has no other grants (FR-09-16, Data). New ACs: AC-09-20 (the guest role's
  `select` on each raw column fails with a permission error), AC-09-21 (the masker reads nothing for a candidate not on
  the link), AC-09-22 (a revoked or expired link gives the masker nothing). Built in C-09-002 (extended, Opus).
  The schema has no address or profile-URL column (they live inside `cv_text`); the raw-column test reads the catalog,
  so one added later is caught.
- **Ageing in `proof_09.sh`:** only for a link the proof itself created between its own resets, never a seeded or
  showcase row; the `update` asserts exactly 1 row affected.
- **The five details are accepted:** (1) all four new tables have a `pod_id`; (2) events written for a guest carry
  `guest_link_id` in `tenant_context`; (3) expiry is decided by the database clock only; (4) the first statement of
  every guest request holds the link row, so a decision and a revoke are strictly ordered; (5) adding an item or a link
  locks the shortlist row, so the 20-item and 10-link caps hold.
- **Guest pages show no event console and can't reach `/events/recent`** (AC-09-19, tested).
- **The link-row and shortlist-row locks go through the existing lock helper** (`app/core/locks.py`
  `lock_for_update`, new keywords `shortlist_id=` and `link_id=`); `tests/test_lock_order.py`'s scan covers
  `shortlists` and `guest_links`. Their position in the fixed lock order is written into CLAUDE.md at C-09-003's STOP.
- (`.claude/worktrees/` in `.gitignore`: done by Hoang on `full-app`, 93be2b5; not part of this branch.)

## Decided by Hoang at the C-09-001 STOP (Dec 7)
- **`guest_link_candidates()` approved, hardened:** `security definer`, owned by the table owner (`pragmati_owner`,
  not a superuser), `set search_path` fixed, `execute` revoked from `public` and granted to `pragmati_masker` only. It
  returns candidate ids only (never raw text) and checks validity in SQL (`revoked_at is null`, `expires_at > now()`).
  The masker's `select` on raw columns is limited by an RLS policy that calls it; the masker also sets tenant context.
  New ACs: AC-09-23 (the guest role and the app role can't execute it), AC-09-24 (the masker reads no raw text for a
  candidate on another link, in another tenant, or on a revoked or an expired link, each its own case), AC-09-25 (the
  function's properties, read from the catalog). Built in C-09-002.
- **Lock order shortlist → link → outbox → import → candidate → hire → submittals: confirmed, on one condition: no path
  takes the link row and then the shortlist row.** At C-09-003's STOP, every code path that takes either lock is listed
  with its lock sequence (guest view, guest decision, guest comment, add item, create link, revoke link). The lock-order
  scan must fail on a link → shortlist sequence, proven with a planted case (C-09-003).

## Decided by Hoang at the C-09-002 STOP (Dec 7)
- **Function hardening:** `guest_link_candidates()` has `set search_path = public, pg_temp` (pg_temp last; left out,
  pg_temp is searched first) and every table in its body is schema-qualified (`public.guest_links`,
  `public.shortlist_items`), so a caller's temp table can't stand in for them. Only `pragmati_owner` (superusers
  aside) has `CREATE` on schema `public`; `PUBLIC` has nothing on it. Tests: a planted temp table, as the masker, is
  ignored; the `CREATE` check reads every role in `pg_roles`.
- **App-role grants:** `pragmati_app` updates only the columns that change: `guest_links.revoked_at` and
  `shortlist_items.removed_at` (`position` is set on insert and never changed). An update of `expires_at` or
  `token_sha256` is refused with a permission error (tested).
- **mask() opens the masker only for guests:** a spy test shows `masker_tx` opened exactly once for `purpose="guest"`
  and never for any other `MASK_PURPOSES` value.
- **Latency budget for the guest CV view** (FR-09-17, AC-09-26), measured in PROOF-09.

## Decided already (CLAUDE.md Rules and SPEC-08; not open)
- The guest CV view goes **only** through `masking.mask(conn, candidate_id, purpose="guest", profile=masking_profile(tenant))`.
  For `purpose="guest"`, mask() reads the raw values through its own `pragmati_masker` connection (FR-09-16), never
  through the guest's, which can't read them. No guest route reads `cv_text` or calls the CV tab, the import review rows or any raw route.
  A `Withheld` result shows the fixed withheld message and nothing else.
- **`exec_band_L9` is never visible to a guest** (INTENT-08 section 1), whoever made the shortlist.
- PII never leaves the database: events, logs, errors and the outbox carry ids, codes and counts only; `emit()`'s allowlist
  grows for each new event. The access log records route templates only, never a token.
- Fail closed: no valid guest context → `401`/`404`, never a default tenant or shortlist; RLS with no context returns 0 rows.
- The UI never names another pod. Every new table: tenant FK, `(tenant_id, pod_id)` FK to `pods` where it has a pod, RLS,
  FORCE RLS, `nullif(current_setting(...), '')`. Migration 012 is new (never edit an applied one) and runs under the
  `MIGRATIONS_MAX` ceiling until PROOF-09. No core branching: `app/core/shortlists.py` names no tenant or client system.
- Lock order: row 09 takes no `FOR UPDATE` lock on outbox, import, candidate, hire or submittal rows. It locks two new
  kinds of row, each **alone** in its transaction and **only through `lock_for_update`** (`shortlist_id=`, `link_id=`;
  Hoang, PLAN STOP): the **shortlist row** (add-item and create-link, so the 20-item and 10-link caps hold with two
  sharers at once) and the **link row** (the first statement of every guest request, then the rate-limit update; also
  Revoke; it orders a decision against a revoke, see FR-09-07). Foreign-key checks on inserts take only `KEY SHARE`,
  which no existing update conflicts with. So there is no cycle with the existing order. **Proposed position** (written
  into CLAUDE.md at C-09-003's STOP): **shortlist row → link row → outbox row → import row → candidate row → hire row →
  submittals**; the helper locks shortlist, link, import row, candidate, hire in that order (each only if given).
  Container before content: a later row (10) that locks a candidate after a link or shortlist stays in order.
  `tests/test_lock_order.py` scans `shortlists` and `guest_links` too, and pins the helper's order. **Confirmed (Hoang,
  C-09-001 STOP) on one condition: no path takes the link row and then the shortlist row;** the scan fails on a link →
  shortlist sequence (a planted case proves it), and C-09-003's STOP lists every path's lock sequence.
- Any template or CSS change reruns every proof (01, 02, 03, 05, 06, 07, 08, and the new 09) before merge.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-09-01 | **Shortlists.** A sharer (role `recruiter` or `hr_exec`) creates a shortlist in their pod and adds or removes candidates. A candidate can be added only if the sharer can see it (RLS), it is `standard` tier (never `exec_band_L9`), it is not `placed` (row 03), and `mask(purpose="preview")` returns `Masked` (a CV that can't be masked safely can't go on a guest shortlist; the sharer sees why as a code). At most 20 active items. Shortlists are pod-private (like hires). | OUT-09-01 |
| FR-09-02 | **Guest links.** On a shortlist, the sharer creates a link for **one reviewer** (a committee gets one link per member; Q4): a reviewer label (internal, ≤ 60 characters, never in events) and a lifetime of **24 h or 72 h (default)** (Q3). The full URL is shown **once**, on a page sent with `Cache-Control: no-store` and `Referrer-Policy: no-referrer`; only its SHA-256 is stored. At most 10 unrevoked, unexpired links per shortlist. | OUT-09-01 |
| FR-09-03 | **Token format.** A JWT, HS256 pinned, signed with a new secret `GUEST_JWT_SECRET` (separate from `DEV_JWT_SECRET`, so a persona token is never a guest token and back). Claims, all required: `typ: "guest"`, `tid` (tenant), `lid` (link id), `n` (128-bit random nonce, so the token can't be rebuilt from the claims even with the secret), `iat`, `exp` (= `iat` + the lifetime). Nothing else: no pod, shortlist, candidate or reviewer label. `exp` is required but not enforced by PyJWT (`verify_exp` off): the link row's `expires_at`, compared with the database clock, is the only expiry check, so an expired link always answers `410` with its event. Minting and verifying live in `app/web/guest_auth.py` (web layer; the core never reads a secret). | OUT-09-01 |
| FR-09-04 | **Opening a link.** `GET /g/{token}`: verify the signature and claims (no DB touched if this fails → `404`); open a guest transaction for `tid` and `lid` (`guest_tx` in `app/db/session.py`); the row must exist, its `token_sha256` must equal the presented token's (constant-time compare), `revoked_at` must be null and `expires_at > now()` (the database clock). Then set the guest cookie and `303` to `/guest`. The cookie (`pragmati_guest`: HttpOnly, SameSite=Lax, Path=/, Max-Age = seconds left) holds the same token, and every guest request rechecks all of the above, so a revoke takes effect on the next request. | OUT-09-01 |
| FR-09-05 | **Scope.** A guest request runs as a new DB role `pragmati_guest` with `app.tenant_id`, `app.guest_link_id`, `app.role = 'guest'` and then `app.pod_id` (read from the link row) set. Restrictive RLS policies for that role only limit it to its own link row, that link's shortlist, its active items, its own decisions, its own events and those items' candidates' **ids** (`standard` only). It can't read a column of raw CV text or contacts anywhere (`candidates`: `id` only; nothing on `candidate_sources` or `hires`): the database refuses it with a permission error (AC-09-20; Hoang, PLAN STOP). Grants are exactly what the guest routes need (Data); everything else is refused by the database, not just by the routes. A test lists every table in the catalog and proves it (AC-09-16). | OUT-09-01 |
| FR-09-06 | **Guest pages.** `/guest` lists the shortlist's active items as "Candidate 1…N" (by position; never a name, a candidate id or a pod name) with this link's latest decision on each (never a comment, Q1). `/guest/items/{item_id}` shows that item's masked CV (`mask(purpose="guest")`) or the withheld message, and the decision form. Guest pages use their own base template: no persona picker, no event console, no link to any internal page. | OUT-09-01 |
| FR-09-07 | **Decisions.** `POST /v1/shortlists/{id}/approve` (guest cookie or `Authorization: Bearer <token>`; form or JSON) records `decision` (`approve` or `reject`), `reason` (a code from a fixed list) and an optional `comment` (≤ 500 characters; Q1) for one `item_id` of that shortlist. `{id}` must be the link's shortlist, else `404`. Decisions are append-only; the latest per (link, item) counts while the link is valid (Q2). The request's first statement locks the link row (`lock_for_update(conn, link_id=…)`), and the next is the rate-limit update, which also checks `revoked_at is null and expires_at > now()`; the row stays held until commit; a revoke (an update of the same row) therefore waits for an in-flight decision, and a decision that arrives while a revoke is uncommitted waits, re-reads the revoked row and gets `410`. A decision never lands after a revoke commits. | OUT-09-02 |
| FR-09-08 | **Sharer view.** The shortlist page (pod-only) shows each item and, per link, the reviewer label, the latest decision, reason, comment (escaped by Jinja's autoescape, never `|safe`) and time, and the earlier decisions as history; each link's state (active, expired, revoked) and a Revoke button. Revoke is one conditional update (`revoked_at = now() where revoked_at is null`); revoking twice is a no-op. | OUT-09-02 |
| FR-09-09 | **Limits.** Per link, at most 120 guest requests per 10 minutes, counted in Postgres by one conditional update on the link row (works across processes); past it `429`, and one `guest_link_throttled` event per window. A forged or garbled token is refused before any DB access (no event; it has no tenant). Request bodies: `reason` from the list, `comment` ≤ 500 characters (longer → `422`, nothing stored). | OUT-09-01 |
| FR-09-10 | **Events** (`app/core/events.py` `ALLOWED`): `shortlist_created` {shortlist_id}; `shortlist_item_added` / `shortlist_item_removed` {shortlist_id, candidate_id}; `shortlist_item_refused` {shortlist_id, reason: code}; `guest_link_created` {shortlist_id, link_id, expires_in_hours: 24 or 72}; `guest_link_revoked` {shortlist_id, link_id}; `guest_link_opened` {shortlist_id, link_id}; `guest_cv_viewed` {shortlist_id, link_id, candidate_id, result: masked/withheld}; `guest_decision_recorded` {shortlist_id, link_id, candidate_id, decision, reason, has_comment: bool}; `guest_link_refused` {link_id, reason: expired/revoked/token_mismatch}; `guest_link_throttled` {link_id}. `mask()` adds its own `cv_masked` / `cv_mask_withheld` with `purpose: guest`. Never a token, its hash, a reviewer label, a comment or a title. Events written in a guest transaction carry `guest_link_id` in `tenant_context` (added by `emit()` only when `app.guest_link_id` is set; every other event's `tenant_context` is unchanged), so the guest role can be limited to its own events. | OUT-09-03 |
| FR-09-11 | **Response headers on every guest route, error responses included, and on the link-created page:** `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`. | OUT-09-01 |
| FR-09-12 | **Cookies don't cross.** Internal routes read only the persona cookie; guest routes read only the guest cookie (or the Bearer header on the API). A guest cookie on `/pool`, `/candidates/{id}`, `/candidates/{id}/blind` or `/events/recent` → `401`; a persona cookie on `/guest` → `401`. | OUT-09-01 |
| FR-09-13 | **Route classes** (`tests/test_cv_text_paths.py`): `GET /guest/items/{item_id}` is `MASKED` (must equal `mask()`'s text); every other new route is `NONE`. The crawl also runs with a guest cookie and finds the planted CV's raw sentinel on no guest response. | OUT-09-01 |
| FR-09-14 | **No core branching:** shortlist, link and decision logic in `app/core/shortlists.py`, client-neutral; the masking profile and any wording come from `app/config/tenants.py`. `tests/test_no_core_branching.py` passes. | OUT-09-01 |
| FR-09-15 | **The token never leaves.** It appears only in the link-created page's copy box and in the request the guest makes (`/g/{token}`, the guest cookie, the Bearer header). Never in a log line (the access log writes the template `/g/{token}`), an event, an outbox row, a redirect `Location` (the `303` goes to `/guest`), or any error page (`401`, `404`, `410`, `422`, `429`, `500`): guest routes return their own fixed error pages, never FastAPI's default `422` body (which echoes input). Neither does its SHA-256 or its nonce. | OUT-09-01 |
| FR-09-16 | **The masker role** (Hoang, PLAN STOP). `mask(conn, candidate_id, purpose="guest", profile=…)` reads the raw values (`_known_values`: name, emails, phones, national IDs, CV text) not through `conn` but through its own short connection as DB role `pragmati_masker` (`masker_tx(tenant_id, pod_id, link_id)` in `app/db/session.py`), opened and closed inside `mask()` and never returned or handed to the caller. The tenant, pod and link id come from `conn`'s own settings (`app.tenant_id`, `app.pod_id`, `app.guest_link_id`), so a caller can't name another link; with no link id set the masker reads nothing and `mask()` raises `CandidateNotVisible`. The masker sees a candidate only while it is an active item of that link's shortlist and the link is unrevoked and unexpired by the database clock (`guest_link_candidates()`, Data), and never an `exec_band_L9` one. The event (`cv_masked` / `cv_mask_withheld`, `purpose: guest`) is still written on `conn` (the guest transaction, so it carries `guest_link_id`); the allowlist is unchanged. `purpose="preview"` and `"model"` read through `conn` exactly as in row 08. Only `app/core/masking.py` (and its definitions in `settings.py` and `session.py`) uses `masker_tx` / `masker_dsn`. **Hardening (Hoang, C-09-001 STOP):** `guest_link_candidates()` is `security definer`, owned by the table owner `pragmati_owner` (not a superuser), with a fixed `search_path`, `execute` revoked from `public` and granted to `pragmati_masker` only (the guest and app roles get a permission error); it takes no argument, returns candidate ids only and checks the link's validity in SQL; the masker's `select` on raw columns is limited by the `masker_*` RLS policies that call it, each with the tenant clause. | OUT-09-01 |
| FR-09-17 | **Latency budget for the guest CV view** (Hoang, C-09-002 STOP): `GET /guest/items/{item_id}` on the long CV (`scripts/cv_pii_board.py --long`, about 28,000 characters) has a nearest-rank p95 ≤ 150 ms over n ≥ 20 views, measured in proof_09 over HTTP, so the time includes the guest transaction, the `pragmati_masker` connection, `mask()` and the page. (`cv_masked.latency_ms` alone can't show it: it times masking and the check only, after the masker's read.) | OUT-09-01 |

Reason codes (fixed list, both tenants): `approve` with `strong_match`, `good_match` or `no_reason`; `reject` with
`skills_gap`, `experience_level`, `availability`, `budget`, `location`, `other`.

Refusal codes (fixed, pinned by C-09-001's tests): adding an item → `restricted` (`exec_band_L9`), `placed`, `withheld`
(`mask(purpose="preview")` withheld it), `full` (20 active items), `duplicate` (already active on the shortlist); creating
a link → `links_full` (10 unrevoked, unexpired links). A candidate or shortlist the sharer can't see is `404`, not a code.

## Data (migration 012; under the `MIGRATIONS_MAX` ceiling until PROOF-09)
All four new tables carry `tenant_id` (FK to `tenants`) and `pod_id` (FK `(tenant_id, pod_id)` → `pods`), so each has the
same app-side policy, `tenant and pod` with `nullif(current_setting(…), '')`, and a line in `test_tenant_guard.py`
`INSERTS` and `test_pod_guard.py` `POD_TABLES`. Ids are `uuid default gen_random_uuid()` (no sequence to grant).
- `shortlists`: `id`, `tenant_id`, `pod_id`, `title` (internal, ≤ 80), `created_at`.
- `shortlist_items`: `id` (the id a guest sees; never the candidate id), `tenant_id`, `pod_id`, `shortlist_id` FK,
  `candidate_id` FK, `position`, `added_at`, `removed_at` null. Unique (`shortlist_id`, `candidate_id`) where
  `removed_at is null`.
- `guest_links`: `id`, `tenant_id`, `pod_id`, `shortlist_id` FK, `token_sha256` bytea unique not null, `reviewer_label`
  (≤ 60), `created_at`, `expires_at` (check: `expires_at - created_at` is 24 h or 72 h), `revoked_at` null,
  `window_start`, `window_count` (the rate limit), `last_used_at` null (set by the rate-limit update; the sharer sees it as "last opened", a timestamp and nothing else about the reviewer; Hoang, C-09-003).
- `shortlist_decisions`: `id`, `tenant_id`, `pod_id`, `link_id` FK, `item_id` FK, `decision` check in (approve, reject),
  `reason` check in the list (and matching the decision), `comment` null (check ≤ 500), `decided_at` default `now()`.
  Append-only: no role has `update` or `delete` on it.
- **Role `pragmati_guest`** (created by `ensure_roles`, password `GUEST_DB_PASSWORD` in `.env.example`). Grants, exactly:
  - `guest_links`: `select`; `update (window_start, window_count, last_used_at)`, all set in the one rate-limit statement on each accepted request; this grant is also what lets the guest lock its own link row (Hoang, C-09-003). Never `revoked_at`, `expires_at` or `token_sha256`.
  - `shortlists`, `shortlist_items`: `select`.
  - `shortlist_decisions`: `insert`; `select` on every column **except `comment`** (Q1: the guest never reads a comment back).
  - `candidates`: `select (id)` only: the list and the policies' subqueries. **No column of raw CV text or contacts**
    (`full_name`, `email`, `phone`, `email_norm`, `phone_norm`, `cv_text`) and nothing on `candidate_sources` or `hires`
    (Hoang, PLAN STOP; `mask()` reads them through `pragmati_masker`, below).
  - `events`: `insert`; `select (id)` (`emit()` returns the id).
  - Nothing on `tenants`, `pods`, `branches`, `submittals`, `pod_notes`, `candidate_sources`, `hires`, `import_*`, `outbox`,
    `schema_migrations`, `sim_*`. `tests/test_guest_role.py` checks the grants exactly, as `test_integration_role.py` does.
- **Policies for `pragmati_guest`** (migration 012). Every table it has a grant on gets a **restrictive** policy `guest_*`
  `to pragmati_guest`, each with the tenant clause (so `test_tenant_guard.py` finds it):
  - `guest_links`: `id = app.guest_link_id`. Plus one **permissive** policy for `pragmati_guest` only with the same
    condition, because the guest reads its link row before it knows the pod (the app-side policy needs the pod).
  - `shortlists`: `id` = its link's shortlist. `shortlist_items`: its link's shortlist and `removed_at is null`.
  - `shortlist_decisions`: `link_id = app.guest_link_id` (using and with check).
  - `candidates`: `id` in its link's active items.
  - `events`: `tenant_context->>'guest_link_id' = app.guest_link_id` (using and with check).
- **Role `pragmati_masker`** (Hoang, PLAN STOP; created by `ensure_roles`, password `MASKER_DB_PASSWORD` in
  `.env.example`). Used only by `mask(purpose="guest")`, through `masker_tx(tenant_id, pod_id, link_id)`, which sets
  `app.tenant_id`, `app.pod_id`, `app.guest_link_id` and `app.role = 'masker'` (not `hr_exec` or `system`, so
  the tier rule hides `exec_band_L9`). Grants, exactly (what `_known_values` reads, nothing else):
  - `candidates`: `select (id, full_name, email, phone, email_norm, phone_norm, cv_text)` (`id` also serves the
    `candidate_sources` and `hires` policies' subqueries).
  - `candidate_sources`: `select (candidate_id, email, phone, email_norm, phone_norm)`. `hires`: `select (candidate_id, national_id)`.
  - `execute` on `guest_link_candidates()`. Nothing on `guest_links`, `shortlist_items`, `events` or any other
    table; it writes nothing (the event is written on the guest's connection).
- **`guest_link_candidates()`** (migration 012): no argument, `returns setof uuid` (candidate ids only, never raw text),
  `language sql stable security definer`, owned by `pragmati_owner` (the owner of every table, not a superuser),
  `set search_path = public, pg_temp` with every table schema-qualified (Hoang, C-09-002 STOP), `execute` revoked
  from `public` and granted to `pragmati_masker` only (Hoang, C-09-001 STOP).
  It returns the candidate ids of the active items (`removed_at is null`) of the shortlist of the link
  `id = app.guest_link_id` where `revoked_at is null and expires_at > now()` (the database clock). It runs as the owner,
  and FORCE RLS applies to the owner too, so the app-side policies of `guest_links` and `shortlist_items` (tenant and
  pod) still filter it: a wrong tenant or pod setting gives nothing. A function and not a policy subquery because a
  subquery would run as the masker and need `select` on `guest_links` and `shortlist_items` (checked at C-09-001: a
  policy's subquery needs column privileges; its own table's columns don't).
- **Role `pragmati_app`** (the sharer) on the new tables: `select, insert` on `shortlists`, `shortlist_items`,
  `guest_links`; `update` only on `guest_links (revoked_at)`, `shortlist_items (removed_at)` and `shortlists (updated_at)` (Hoang, C-09-002
  STOP); `select` on `shortlist_decisions`. No `delete` anywhere.
- **Policies for `pragmati_masker`**: a **restrictive** `masker_*` policy `for select to pragmati_masker` on
  `candidates` (`id in (select guest_link_candidates())`), `candidate_sources` and `hires` (`candidate_id in (…)`),
  each with the tenant clause. The existing permissive policies (no `to` clause) apply to it too: `tenant_and_tier`
  hides `exec_band_L9`; `candidate_sources` needs a visible candidate; `hires` needs `pod_id = app.pod_id` (the
  link's pod), so a hire recorded by another pod is invisible to the masker, as it is to the sharer's preview, and
  `mask(purpose="guest")` gives the guest the same text as the sharer's `mask(purpose="preview")`.
- **Checked against the running code (C-09-001, Dec 7, a probe role in a rolled-back transaction on `pragmati_test`):**
  a role with only `select (id)` on `candidates` reads `id` through the existing `tenant_and_tier` policy (its own
  columns `tenant_id`, `confidentiality_tier` need no grant) and gets 39 Carbon Bank rows, `exec_band_L9` hidden;
  `select full_name` or `cv_text` → `permission denied for table candidates`. `hires` and `candidate_sources`
  through their policies need `select (id)` on `candidates` (the subquery): without it, `permission denied for table
  candidates`. The security-definer function design: on-link candidate visible; off-link, `exec_band_L9` on the link, no
  link id, revoked, expired, and a wrong pod setting all give 0 rows; the masker's `select` on the link table and on
  `candidates.tenant_id` are refused.
- **The wall is now in the database too:** the guest's connection can't read raw CV text or contacts at all (AC-09-20);
  the masker reads them only for the link's active, standard candidates while the link is valid (AC-09-21, AC-09-22),
  and only inside `mask()`. The routes still keep raw text off the page (route classes and the guest crawl, AC-09-14),
  and outside its link the guest's database refuses everything (AC-09-16).
- Every new table: FORCE RLS (`tests/test_tenant_guard.py` covers it).
- **Row 14 erasure** must clear `shortlist_decisions.comment` on the erased candidate's items (free text about a person)
  and remove their `shortlist_items`; the line is added to ROADMAP-03's notes.

## Flows
**Share (sharer):**
1. On a candidate (pool or profile), "Add to shortlist" → choose or create a shortlist in your pod. The core checks
   visibility, tier, `placed` and `mask(purpose="preview")` in the sharer's transaction; refused → the code is shown
   ("This CV can't be masked safely", "Placed", "Shortlist full") and `shortlist_item_refused` is written.
2. On the shortlist page, "Create guest link" (one per reviewer): reviewer label and lifetime (24 h or 72 h) → the token is
   made, its hash stored, the URL shown once in a copy box → `guest_link_created`.
3. Later: the page shows the latest decision per link and item, with its reason and comment, and the history; "Revoke"
   ends a link at once → `guest_link_revoked`.

**Review (guest):**
1. `GET /g/{token}` → checks (FR-09-04) → cookie, `303 /guest` → `guest_link_opened`.
2. `GET /guest` → "Candidate 1…N" with this link's latest decisions.
3. `GET /guest/items/{item_id}` → masked CV (or withheld message) → `guest_cv_viewed` (+ `cv_masked`, purpose guest).
4. Decide (and optionally comment) → `POST /v1/shortlists/{id}/approve` → the link's rate-limit update (valid, row held) →
   `insert … select … where` the item is active on that shortlist → `303` back to the item (form) or `201` JSON →
   `guest_decision_recorded`. Deciding again on the same item adds a row; the latest counts.

**Refused:** bad signature, wrong `typ`, missing claim, garbled → `404` (no DB, no event). Signed but no such row (another
tenant's `lid`, or a deleted DB) → `404`. Signed, row found, hash differs → `404` + `guest_link_refused`
`token_mismatch` (it means the secret leaked). Expired or revoked → `410` with one page for both ("This link has expired
or was withdrawn. Ask the person who sent it for a new one.") + `guest_link_refused`. Over the limit → `429`.
An item removed from the shortlist, or a candidate since made `exec_band_L9` → `404` for that item.

## API contract
| Method, path | Who | Request | Responses |
| --- | --- | --- | --- |
| `POST /shortlists` | persona | form: `title` | `303` to the shortlist; `401`; `422` |
| `GET /shortlists`, `GET /shortlists/{id}` | persona | – | `200`; `401`; `404` (another pod's or tenant's) |
| `POST /shortlists/{id}/items` | persona | form: `candidate_id` | `303`; `401`; `404`; `409` with the refusal code |
| `POST /shortlists/{id}/items/{item_id}/remove` | persona | – | `303`; `401`; `404` |
| `POST /shortlists/{id}/links` | persona | form: `reviewer_label`, `lifetime` (`24h` or `72h`; default `72h`) | `200` page with the URL once (no-store, no-referrer); `401`; `404`; `409` (10 links); `422` |
| `POST /shortlists/{id}/links/{link_id}/revoke` | persona | – | `303` (also when already revoked); `401`; `404` |
| `GET /g/{token}` | anyone | – | `303 /guest` + cookie; `404`; `410`; `429` |
| `GET /guest` | guest cookie | – | `200`; `401` (no cookie); `404`; `410`; `429` |
| `GET /guest/items/{item_id}` | guest cookie | – | `200` masked or withheld (`data-mask`); `401`; `404`; `410`; `429` |
| `POST /v1/shortlists/{id}/approve` | guest cookie or Bearer | `item_id`, `decision`, `reason`, optional `comment` (≤ 500) | `303` (form) or `201` `{"decision_id": …}` (JSON); `401`; `404`; `410`; `422`; `429` |

Path parameters are named `{shortlist_id}`, `{item_id}`, `{link_id}` and `{token}` in the code (so the route
templates the access log and the route classes use are `/v1/shortlists/{shortlist_id}/approve` and so on; the URLs are
the ones above). 4xx guest pages are deliberate fragments (htmx 4 swaps errors): the same short text for every `404` ("This link isn't
valid"), never which check failed. The access log shows `/g/{token}` as the template, never the token.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input: garbled, truncated, `alg: none`, another algorithm, a persona JWT used as a guest token | now | `404`, no DB access (pinned HS256, `typ`, separate secret) |
| Token valid but its row's hash differs | now | `404` + `guest_link_refused token_mismatch` |
| Expired (DB clock) or revoked | now | `410`, same page for both; the cookie is cleared |
| Revoke while a guest is mid-decision | now | The guest request holds the link row from its first statement (the rate-limit update): the revoke waits for it, or the decision waits for the revoke and then gets `410`. Never a decision after the revoke commits |
| Same link open in two browsers; two reviewers deciding at once | now | Separate rows, append-only; the latest per (link, item) is current; no lock |
| Duplicate add of a candidate | now | Partial unique index: `409` "Already on this shortlist" |
| Candidate removed from the shortlist, made `exec_band_L9`, or erased (row 14) after the link was made | now | That item → `404`; the list no longer shows it |
| CV changes after it was added and can no longer be masked safely | now | The guest sees the withheld message (`mask()` runs on every view); the sharer's page flags the item |
| Candidate placed (Silico) after being shortlisted | later | Still shown to the guest; the sharer sees "Placed" (row 03 labels). Pipeline effects are rows 10–12 |
| Another pod's shortlist, item or link id; another tenant's | now | `404` for sharers (pod RLS) and guests (guest RLS); no pod is named |
| A guest cookie on internal routes; a persona cookie on guest routes | now | `401` (FR-09-12) |
| Brute-forcing tokens | now | Infeasible (256-bit HMAC, 128-bit nonce); refused before the DB. Per-IP limits: later (no hosting) |
| Hammering one valid link | now | 120 requests / 10 min per link, then `429` |
| Lost link | now | The sharer revokes it and creates a new one (the URL is shown once) |
| Free text from a guest (comment) | now | ≤ 500 characters (501 → `422`, nothing stored); stored only in `shortlist_decisions`; shown only to the owning pod, escaped (an HTML/`<script>` payload shows as text); never in events or logs; erased in row 14 |
| A reviewer changes their mind | now | A new decision row; the latest counts while the link is valid; the sharer sees the history |
| A committee | now | One link per member (Q4); each member's decisions are separate |
| A lifetime other than 24 h or 72 h in the form | now | `422`; the database check refuses it too |
| Time zones | n/a | Expiry is compared in the DB (`timestamptz`); pages show the time left, not a clock time |
| Money | n/a | – |

## Security
- **The link is the credential.** It is long, unguessable and shown once; the DB keeps only its SHA-256, so a database
  read can't produce a working link. It never appears in logs, events or error pages (FR-09-15). It expires (24 h or 72 h) and can be revoked at once. It carries no personal data.
- **Two independent walls:** the routes only ever ask for the link's shortlist, and the `pragmati_guest` role's grants and
  restrictive RLS make the database refuse anything else, so a route bug can't widen a guest's reach.
- **Only masked text:** the one CV route for guests calls `mask(purpose="guest")`; the route test and a guest-cookie crawl
  prove no raw CV text reaches a guest page. `exec_band_L9` is refused at add time and hidden by RLS at view time.
- **Pod isolation (SI-F7's wrong-pod leak):** a link belongs to one pod's shortlist; another pod's shortlist or item is a
  `404`, and no page names a pod.
- **No PII or secret in events, logs or errors:** ids, codes, counts only; never the token, its hash, a reviewer label, a
  title or a comment. A guest comment is free text and may hold personal data: it stays in `shortlist_decisions`, the
  owning pod sees it escaped, and row 14 erases it. `tests/pii_scan.py` and `tests/scan_logs.py` run over the new tables and the logs in PROOF.
- **Secrets:** `GUEST_JWT_SECRET` and `GUEST_DB_PASSWORD` go in `.env.example` with dummy values. Rotating
  `GUEST_JWT_SECRET` invalidates every link (accepted).
- CSRF on the decision POST: the guest cookie is SameSite=Lax and the POST needs a valid link for that shortlist; the form
  posts same-origin.

## Done when: tests (C-09-001 writes them first, failing)
- `tests/test_guest_links.py`: token checks (forged, `alg` swap, persona JWT, missing claim, expired, revoked, hash
  mismatch); scope (another shortlist's item, another pod's, another tenant's, L9, removed item → `404`); decisions
  (append-only, latest wins, refused after revoke, `{id}` mismatch → `404`); lifetimes (24 h, 72 h, default 72 h; `7d`
  and any other value → `422`); rate limit; cookies don't cross; the URL shown once and only a hash stored; events carry
  only allowed keys.
- **Comments (Q1):** optional; 500 characters stored, 501 → `422` and nothing stored; the sharer's page shows the payload
  `<script>alert("x")</script><b>bold</b>` escaped (`&lt;script&gt;` in the body, no raw `<script>alert`, no `<b>bold`);
  never on a guest page; the guest role is refused `select comment`; no event, outbox row or log line holds it.
- **(a) The guest reads nothing outside its own link** (`tests/test_guest_role.py`,
  `test_guest_reads_nothing_outside_its_own_link`): the fixture builds two links on one shortlist, a second shortlist in
  the same pod, another pod's shortlist with the same candidate, another tenant's shortlist, a removed item, an
  `exec_band_L9` candidate planted on the shortlist, another pod's hire of a shortlisted candidate, and decisions and
  events from every link. The test lists **every table and view in schema `public` from `pg_class`** (so a new table is
  caught), `hires` and `candidate_sources` named explicitly in the assertions. As `pragmati_guest` with link 1's context,
  for each table: with no column it may select, `select count(*)` must raise `InsufficientPrivilege`; otherwise it selects
  the columns it may (`has_column_privilege`) and every row must match that table's in-scope rule (`IN_SCOPE`: link 1's
  row, its shortlist, its active items, their standard candidates' ids, link 1's decisions, link 1's events; `hires` and
  `candidate_sources` are now refused outright, PLAN STOP). A granted table with no `IN_SCOPE` entry fails the test. For each granted table the
  owner first proves out-of-scope rows exist, so the test can't pass empty.
- `tests/test_guest_role.py` also: exact grants; every granted table has a restrictive `guest_*` policy for
  `pragmati_guest` only; the role is not privileged; only the guest routes use `guest_tx`.
- **The masker (PLAN STOP), `tests/test_guest_role.py`:** (AC-09-20) as `pragmati_guest`, `select <column>` on every raw
  CV-text or contact column (a fixed list plus a catalog pass over every column named like `email`, `phone`,
  `national_id`, `cv_text`, `full_name`, `raw`, `comment`) fails with `permission denied`; (AC-09-21) as
  `pragmati_masker` with link 1's context, a candidate not on the link, a removed item's candidate, an `exec_band_L9`
  one on the link, another link's candidate and a connection with no link id all return 0 rows, in `candidates`,
  `candidate_sources` and `hires`; (AC-09-22) after a revoke, or once expired by the DB clock, the masker reads 0 rows
  even for the link's own candidates. Also: the masker's exact grants (table, column, function); not privileged; its
  `select` on `guest_links`, `shortlist_items` and `events` refused; `mask(purpose="guest")` in a guest transaction
  returns the same text as the sharer's `mask(purpose="preview")`, writes its event on the guest connection (with
  `guest_link_id`) and leaves no `pragmati_masker` backend open; with no link it raises `CandidateNotVisible`; only
  `app/core/masking.py` uses `masker_tx`. `emit()` leaves every existing event's `tenant_context` keys unchanged.
- **No event console (PLAN STOP):** no guest page holds the console (`id="event-console"`), `/events/recent`, an
  `hx-` attribute, the persona picker or an internal link; `/events/recent` with a guest cookie or Bearer → `401` (AC-09-19).
- **The lock helper (PLAN STOP), `tests/test_lock_order.py`:** the scan covers `shortlists` and `guest_links` (planted
  lines), and `lock_for_update` takes shortlist → link → import row → candidate → hire, in that order.
- **(b) Headers:** every guest response (`/g/{token}` 303, 404, 410 and 429; `/guest`; `/guest/items/{id}`; the approve
  POST's 303, 201, 401, 404, 410, 422 and 429) and the link-created page carry `Referrer-Policy: no-referrer` and
  `Cache-Control: no-store` (and the other three of FR-09-11).
- **(c) The token never leaves** (`test_token_never_leaves`): a planted token (valid, then revoked, expired, garbled and
  with a flipped signature) is driven through every guest route and every error (401, 404, 410, 422 with a bad body, 429);
  the token, its signature part, its SHA-256 hex and its nonce appear in no response body or header except the
  link-created page and the request itself, in no `Location`, in no access-log line (captured), and in no `events`,
  `outbox` or other table column (scanned as text).
- `tests/test_cv_text_paths.py`: new routes classified; the guest crawl.
- Revoke vs decision interleaved (as `test_lock_order.py` does), both orders, each showing the wait
  (`pg_blocking_pids`): never a decision after the revoke's commit.

## Done when: `scripts/proof_09.sh`
Real calls against the stack (resets before and after): create shortlists as Carbon Bank and as Pod A and Pod B; add
candidates (an L9 and a withheld CV refused); create links (24 h and 72 h; `7d` → `422`); open each as a guest with
curl; every guest page masked (planted values 0); cross-pod and cross-tenant ids → `404`; revoke → `410`; an expired
link → `410` (the proof ages one link by moving its `created_at` and `expires_at` back 73 h as the owner, with that link's
tenant and pod set, in the demo DB the proof resets afterwards; **only a link the proof itself created between its own
resets, never a seeded or showcase row**, by its id, and the `update` must report exactly 1 row or the proof stops; Hoang,
PLAN STOP); decisions recorded, changed (latest shown, history kept)
and shown with a `<script>` comment escaped; `Referrer-Policy: no-referrer` and `Cache-Control: no-store` on every guest
response and the link-created page; the guest role's row counts outside its link 0 (one `psql` query per granted table);
events with allowed keys only; PII and log scans 0; **every token the proof made, its hash and its nonce: 0 hits in
`docker compose logs`, `events`, `outbox` and every error body**; the time from `shortlist_created` to
`guest_link_created` printed; **the guest CV view's latency (FR-09-17; Hoang, C-09-002 STOP):** the long CV
(`python3 scripts/cv_pii_board.py --tenant carbon_bank --long`) imported through `POST /v1/candidates/import` as the
Carbon Bank recruiter (202, parsed by the worker), added to a Carbon Bank shortlist (`POST /shortlists/{id}/items`), a
link created (`POST /shortlists/{id}/links`) and opened (`GET /g/{token}`), then 25 views of `GET /guest/items/{item_id}`
with the guest cookie, each `200` and `data-mask="masked"`, timed by curl (`%{time_total}`, no view discarded; 27
requests, well under the 120-per-10-minutes limit); n ≥ 20 and nearest-rank p95 ≤ 150 ms, printed with the median,
the max, the CV's length and, for comparison, the same views' `cv_masked.latency_ms` p95. Ends with
`PROOF-09: N PASS / M FAIL` and `PROOF-09 live checks: ALL PASS`. Then proofs 01–08 rerun (template change;
`scripts/run_proofs.sh` gains 09) and the full suite, each quoted with its totals line.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-09-01 | A sharer can add a visible, standard, unplaced, maskable candidate; an L9, placed, withheld or 21st candidate is refused with its code and an event | FR-09-01 |
| AC-09-02 | A link is for one reviewer with a lifetime of 24 h or 72 h (default 72 h; anything else `422` and refused by the DB); its URL is shown once; the DB holds only its SHA-256; the token's claims are exactly `typ, tid, lid, n, iat, exp` | FR-09-02, FR-09-03 |
| AC-09-03 | Forged, `alg`-swapped, persona-JWT and garbled tokens → `404` with no DB query; hash mismatch → `404` + `token_mismatch` event | FR-09-03, FR-09-04 |
| AC-09-04 | Revoked → `410` on the very next request; expired (DB clock) → `410`; same page for both | FR-09-04, FR-09-08 |
| AC-09-05 | A guest sees only its shortlist's active items: another shortlist's, another pod's, another tenant's, a removed item or an L9 candidate → `404`; no page names a pod | FR-09-05, FR-09-06 |
| AC-09-06 | The guest CV page's text equals `mask(purpose="guest")`'s; planted values on every guest page = 0; a withheld CV shows only the message | FR-09-06, FR-09-13 |
| AC-09-07 | `pragmati_guest` and `pragmati_masker` have exactly the listed grants and are refused everything else (`test_guest_role.py`) | FR-09-05, FR-09-16 |
| AC-09-08 | Decisions: recorded per (link, item), append-only, the latest counts while the link is valid (a changed decision adds a row); `{id}` not the link's shortlist → `404`; none lands after a revoke commits (interleaved test, both orders, the wait shown) | FR-09-07 |
| AC-09-09 | The sharer's page shows each link's state, latest decisions and history; other pods get `404` | FR-09-08 |
| AC-09-10 | 121st request in 10 minutes on one link → `429`, one `guest_link_throttled` per window | FR-09-09 |
| AC-09-11 | Every create, open, refusal, revoke, view and decision is one event with only allowed keys; PII and log scans 0; no token or hash anywhere in events or logs | FR-09-10 |
| AC-09-12 | Every guest response, error responses included, and the link-created page carry `Referrer-Policy: no-referrer` and `Cache-Control: no-store` (Hoang's test b) and the other three headers | FR-09-11 |
| AC-09-13 | Guest cookie on internal routes → `401`; persona cookie on guest routes → `401` | FR-09-12 |
| AC-09-14 | Every new route is classified; the guest crawl finds no raw CV text | FR-09-13 |
| AC-09-15 | `test_no_core_branching.py` passes; proofs 01–08 rerun and pass; the full suite passes | FR-09-14 |
| AC-09-16 | The guest role reads nothing outside its own link: every table and view in the catalog is either refused or returns only in-scope rows, `hires` and `candidate_sources` included (now refused outright); a new table without a decision fails the test (Hoang's test a) | FR-09-05 |
| AC-09-17 | A planted token, its signature, hash and nonce appear in no log line, event, outbox row, table column, redirect or error page (Hoang's test c) | FR-09-15 |
| AC-09-18 | Comments: optional, ≤ 500 (501 → `422`), shown only to the owning pod and escaped (`<script>` payload), never on a guest page, never in events or logs; the guest role can't select them | FR-09-07, FR-09-08, FR-09-10 |
| AC-09-19 | No guest page shows the event console (no `id="event-console"`, no `/events/recent`, no `hx-` attribute, no persona picker, no internal link); `/events/recent` with a guest cookie or Bearer token → `401` (Hoang, PLAN STOP) | FR-09-06, FR-09-12 |
| AC-09-20 | As `pragmati_guest`, `select` on each raw CV-text or contact column (`candidates` `full_name`, `email`, `phone`, `email_norm`, `phone_norm`, `cv_text`; `candidate_sources` contacts; `hires.national_id`; `import_rows.raw` and `edited`; `shortlist_decisions.comment`; and every such column the catalog lists) fails with a permission error (Hoang's (a), PLAN STOP) | FR-09-05 |
| AC-09-21 | As `pragmati_masker` with a link's context, a candidate not on that link (another link's, a removed item's, an `exec_band_L9` one, or any with no link set) returns nothing from `candidates`, `candidate_sources` or `hires` (Hoang's (b)) | FR-09-16 |
| AC-09-22 | A revoked link, or one expired by the database clock, gives the masker nothing, even for that link's own candidates (Hoang's (c)) | FR-09-16 |
| AC-09-23 | `pragmati_guest` and `pragmati_app` calling `guest_link_candidates()` get a permission error (Hoang, C-09-001 STOP) | FR-09-16 |
| AC-09-24 | `pragmati_masker` reads no raw text (`candidates` name, contacts, CV text; `candidate_sources` contacts; `hires.national_id`) for a candidate on another link, in another tenant, on a revoked link, or on an expired link: four cases, each with a control that the same row is readable when the case doesn't apply (Hoang, C-09-001 STOP) | FR-09-16 |
| AC-09-25 | From the catalog: `guest_link_candidates()` is `security definer`, owned by the tables' owner, which is not a superuser; has a fixed `search_path` (`proconfig`; `public, pg_temp` since the C-09-002 STOP, and a planted temp table is ignored); `execute` is not granted to `public`, and `has_function_privilege` is true for `pragmati_masker` and false for every other non-superuser role but the owner; it takes no argument and returns `setof uuid` only (Hoang, C-09-001 STOP) | FR-09-16 |
| AC-09-26 | The guest CV view of the long CV (about 28,000 characters): nearest-rank p95 ≤ 150 ms over n ≥ 20 HTTP views in proof_09, the masker connection included (Hoang, C-09-002 STOP) | FR-09-17 |

## CLAUDE.md changes on approval (shown at this STOP; written when the SPEC is approved)
- Tenancy: "Guest review links are out of scope. Only the JWT stub is needed." → "Guest review links (row 09, `full-app`):
  a signed guest JWT (`GUEST_JWT_SECRET`, claims `typ, tid, lid, n, iat, exp`), only its SHA-256 stored, 24 h or 72 h,
  revocable; guest requests run as DB role `pragmati_guest` with restrictive RLS to the link's shortlist; the guest CV view
  only through `mask(purpose="guest")`."
- API paths: `POST /v1/shortlists/{id}/approve` is built in row 09 (guest token only).
- Telemetry: the FR-09-10 events.
- Rules: one line, "Guest routes read only the guest cookie and internal routes only the persona cookie; a guest route
  never reads `cv_text` except through `mask()`."
- Tenancy, the pod-scoped list: `shortlists`, `shortlist_items`, `guest_links` and `shortlist_decisions` are scoped by pod
  in the database.
- **Added at approval (shown at the PLAN STOP, written by the card that builds them):** the lock-order rule gains "the
  shortlist row and the guest link row are each locked alone in their transaction" (C-09-003, C-09-004).
- **Added at the PLAN approval (Dec 7):** the lock-order rule's order becomes "shortlist row → guest link row → outbox row →
  import row → candidate row → hire row → submittals", both new rows locked only through `lock_for_update` (written at
  C-09-003's STOP). The Tenancy line on guest links gains "`mask(purpose="guest")` reads raw values only through its own
  short connection as DB role `pragmati_masker` (on a valid link's candidates only); `pragmati_guest` can read no raw CV
  text or contact column" (written at C-09-002's STOP).

## Open questions for Hoang
None (Q1–Q4 answered Dec 7; see "Decided by Hoang").

## Change log
| Date | Change | By |
| --- | --- | --- |
| Dec 7 | Drafted with INTENT-09 (fast lane, one STOP) | Claude, for Hoang |
| Dec 7 | **Approved** with Hoang's answers: Q1 comments (≤ 500, owning pod only, never in events, escaped with a `<script>` payload test, erased in row 14); Q2 the latest decision counts while the link is valid, append-only; Q3 24 h or 72 h only (7 days removed), 120 per 10 min; Q4 one link per reviewer. His three Done-when tests added as AC-09-16 (every table from the catalog, `hires` and `candidate_sources` named), AC-09-12 (no-referrer, no-store) and AC-09-17 (token never in logs, events or error pages; FR-09-15). Resolved at approval: the guest role vs the existing `hires` and `candidate_sources` policies (Data), restrictive policies on every granted table, the guest's own-row permissive policy on `guest_links`, `guest_link_id` in events' `tenant_context`, `pod_id` on all four tables, uuid ids, the rate-limit update as the decision/revoke ordering, the shortlist row lock for the caps, `exp` decided by the DB clock | Hoang (answers); Claude (wording) |
| Dec 7 | **C-09-001 STOP** (Hoang): `guest_link_candidates()` approved with hardening (definer owned by the non-superuser table owner, fixed `search_path`, `execute` only for the masker, ids only, validity in SQL; FR-09-16, Data; AC-09-23, 24, 25, built in C-09-002); the lock order shortlist → link → outbox → … confirmed on condition that no path takes link then shortlist (per-path table at C-09-003's STOP; the scan fails on a planted link → shortlist sequence) | Hoang (decisions); Claude (wording) |
| Dec 7 | **PLAN approval changes** (Hoang): decision 1 rejected, so `pragmati_guest` gets no raw CV-text or contact column and `mask(purpose="guest")` reads through a new role `pragmati_masker` limited to a valid link's candidates by `guest_link_candidates()` (FR-09-05, FR-09-16, Data; AC-09-20, 21, 22); ageing in `proof_09` only for a link the proof made, exactly 1 row; the five details accepted; no event console on guest pages (AC-09-19); shortlist and link row locks through `lock_for_update`, scanned by `test_lock_order.py`, position proposed (shortlist → link → outbox → …). Check (i) of PLAN-09 run against the code at C-09-001 and recorded in Data | Hoang (decisions); Claude (wording) |
| Dec 7 | **C-09-002 STOP** (Hoang): `guest_link_candidates()` gets `search_path = public, pg_temp` and schema-qualified tables (a planted temp table test); only `pragmati_owner` may create in `public`; `pragmati_app` updates only `guest_links.revoked_at` and `shortlist_items.removed_at` (Data); a spy test that `mask()` opens the masker only for guests; FR-09-17 / AC-09-26 the guest CV view's p95 ≤ 150 ms on the long CV, n ≥ 20, over HTTP in proof_09 | Hoang (decisions); Claude (wording) |
| Dec 7 | **C-09-002 STOP, part 2** (Hoang): the masker password keeps its dummy value in `.env.example` (the existing convention). `shortlists.updated_at` added in 012; `pragmati_app` gets `update (updated_at)` on `shortlists` only, so the shortlist row can be locked (`for update` needs an UPDATE grant on some column) through `lock_for_update`; adding or removing an item and creating or revoking a link set it. Tests: the app role may lock and set `updated_at` and no other `shortlists` column (from the catalog); each of the four changes moves `updated_at` (C-09-003) | Hoang (decisions); Claude (wording) |
| Dec 7 | **C-09-003 start** (Hoang): `guest_links.last_used_at` added in 012 (still never run on the demo DB); `pragmati_guest`'s update grant on `guest_links` is exactly `window_start`, `window_count`, `last_used_at`, set in the one rate-limit statement; the sharer's page shows it as "last opened" (timestamp only). Lock paths: a guest takes only its link row, sharers take shortlist then link | Hoang (decisions); Claude (wording) |
| Dec 7 | **C-09-003 approved** (Hoang): the runtime lock-order check in `lock_for_update` (`LockOrderViolation`; a path split across two functions is caught; re-locking a row already held is allowed); the 21-candidate tests stay on Silico (the seed keeps its 15 standard Carbon Bank candidates, proofs rely on it) plus a small Carbon Bank add-item and create-link test (rows carry `cb-ta`; an empty pod fails closed). **Migration 012 edited in place after it first ran on the test DB, never on the demo DB (ceiling 011):** `shortlists.updated_at` (C-09-002 STOP, part 2) and `guest_links.last_used_at` with the guest's grant (C-09-003); the C-09-002 STOP fixes before them were logged at that STOP. Once 012 reaches the demo DB at PROOF-09, any change is a new migration | Hoang (decisions); Claude (wording) |
| Dec 7 | **C-09-005 approved** (Hoang), two checks: (1) guest pages and URLs carry no internal id, pod, tenant or client name. Found: the item id (links, list attribute, hidden field) and the shortlist id (form action) were shown. Fixed: guest pages name an item and the shortlist by `guest_auth.ref(link_id, id)` (HMAC with `GUEST_JWT_SECRET`, 22 characters), so `/guest/items/{item_id}`, `POST /v1/shortlists/{id}/approve`'s `{id}` and its body's `item_id` take the link's ref; an internal id there is a 404 (FR-09-06, 07). Test: Pod A's and Pod B's links to one candidate share no identifier. (2) "Latest decision" is `ORDER BY decided_at, id` (already so in all three queries); tie test added | Hoang (decisions); Claude (wording) |
| Dec 7 | **C-09-006 approved** (Hoang): `guest_auth.ref` keeps `GUEST_JWT_SECRET` with a domain-separated input (`guest-ref:` and ':' separators, which a JWT signing input can't hold); test that a ref never verifies as a token and a token is never a ref. **C-09-007:** `revoked_at` and `decided_at` are both the clock after the link row lock (`clock_timestamp()`), so their order is the commit order (FR-09-07, 08); the guest decision route runs its transaction off the event loop | Hoang (decisions); Claude (wording) |
