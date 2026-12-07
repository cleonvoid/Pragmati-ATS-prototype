# SPEC-09: Guest review links

**Status:** Draft  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-09](../intent/INTENT-09.md) · **Mode:** fast lane, Opus · **Branch:** `feat/09-guest-links` off `full-app`
**Builds on:** SPEC-08 (`mask()`, `MASK_PURPOSES` already holds `"guest"`; `GET /candidates/{id}/blind` is the preview
stub whose page a guest now gets behind a link), ADR-2026-002 (scope), CLAUDE.md Rules (all still apply).

## Decided already (CLAUDE.md Rules and SPEC-08; not open)
- The guest CV view goes **only** through `masking.mask(conn, candidate_id, purpose="guest", profile=masking_profile(tenant))`
  under the guest's own RLS. No guest route reads `cv_text` or calls the CV tab, the import review rows or any raw route.
  A `Withheld` result shows the fixed withheld message and nothing else.
- **`exec_band_L9` is never visible to a guest** (INTENT-08 section 1), whoever made the shortlist.
- PII never leaves the database: events, logs, errors and the outbox carry ids, codes and counts only; `emit()`'s allowlist
  grows for each new event. The access log records route templates only, never a token.
- Fail closed: no valid guest context → `401`/`404`, never a default tenant or shortlist; RLS with no context returns 0 rows.
- The UI never names another pod. Every new table: tenant FK, `(tenant_id, pod_id)` FK to `pods` where it has a pod, RLS,
  FORCE RLS, `nullif(current_setting(...), '')`. Migration 012 is new (never edit an applied one) and runs under the
  `MIGRATIONS_MAX` ceiling until PROOF-09. No core branching: `app/core/shortlists.py` names no tenant or client system.
- Lock order is unchanged: row 09 takes no `FOR UPDATE` lock on candidates, hires or import rows. Its writes are single
  conditional statements (see Flows), so it adds no lock and no race with the worker.
- Any template or CSS change reruns every proof (01, 02, 03, 05, 06, 07, 08) before merge.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-09-01 | **Shortlists.** A sharer (role `recruiter` or `hr_exec`) creates a shortlist in their pod and adds or removes candidates. A candidate can be added only if the sharer can see it (RLS), it is `standard` tier (never `exec_band_L9`), it is not `placed` (row 03), and `mask(purpose="preview")` returns `Masked` (a CV that can't be masked safely can't go on a guest shortlist; the sharer sees why as a code). At most 20 active items. Shortlists are pod-private (like hires). | OUT-09-01 |
| FR-09-02 | **Guest links.** On a shortlist, the sharer creates a link for one reviewer: a reviewer label (internal, ≤ 60 characters, never in events) and a lifetime of 24 h, 72 h (default) or 7 days. The full URL is shown **once**; only its SHA-256 is stored. At most 10 unrevoked, unexpired links per shortlist. | OUT-09-01 |
| FR-09-03 | **Token format.** A JWT, HS256 pinned, signed with a new secret `GUEST_JWT_SECRET` (separate from `DEV_JWT_SECRET`, so a persona token is never a guest token and back). Claims, all required: `typ: "guest"`, `tid` (tenant), `lid` (link id), `n` (128-bit random nonce, so the token can't be rebuilt from the claims even with the secret), `iat`, `exp` (= the link's `expires_at`). Nothing else: no pod, shortlist, candidate or reviewer label. | OUT-09-01 |
| FR-09-04 | **Opening a link.** `GET /g/{token}`: verify the signature and claims (no DB touched if this fails → `404`); open a guest transaction for `tid` and `lid`; the row must exist, its `token_sha256` must equal the presented token's (constant-time compare), `revoked_at` must be null and `expires_at > now()` (the database clock). Then set the guest cookie and `303` to `/guest`. The cookie (`pragmati_guest`: HttpOnly, SameSite=Lax, Path=/, Max-Age = seconds left) holds the same token, and every guest request rechecks all of the above, so a revoke takes effect on the next request. | OUT-09-01 |
| FR-09-05 | **Scope.** A guest request runs as a new DB role `pragmati_guest` with `app.tenant_id`, `app.pod_id` (the link's pod), `app.role = 'guest'` and `app.guest_link_id` set. Restrictive RLS policies for that role only limit it to its own link row, that link's shortlist, its active items, and, for `mask()`, those items' candidates (`standard` only), their `candidate_sources` contacts and their hires' national IDs. Grants are exactly what the guest routes need (Data); everything else is refused by the database, not just by the routes. | OUT-09-01 |
| FR-09-06 | **Guest pages.** `/guest` lists the shortlist's active items as "Candidate 1…N" (by position; never a name, a candidate id or a pod name) with this link's latest decision on each. `/guest/items/{item_id}` shows that item's masked CV (`mask(purpose="guest")`) or the withheld message, and the decision form. Guest pages use their own base template: no persona picker, no event console, no link to any internal page. | OUT-09-01 |
| FR-09-07 | **Decisions.** `POST /v1/shortlists/{id}/approve` (guest cookie or `Authorization: Bearer <token>`; form or JSON) records `decision` (`approve` or `reject`) and `reason` (a code from a fixed list) for one `item_id` of that shortlist. `{id}` must be the link's shortlist, else `404`. Decisions are append-only; the latest per (link, item) is current (Q2). The insert is one statement that also checks the link is still valid, so a decision can't land after a revoke commits. | OUT-09-02 |
| FR-09-08 | **Sharer view.** The shortlist page (pod-only) shows each item and, per link, the reviewer label, the latest decision, reason and time; each link's state (active, expired, revoked) and a Revoke button. Revoke is one conditional update (`revoked_at = now() where revoked_at is null`); revoking twice is a no-op. | OUT-09-02 |
| FR-09-09 | **Limits.** Per link, at most 120 guest requests per 10 minutes, counted in Postgres by one conditional update on the link row (works across processes); past it `429`, and one `guest_link_throttled` event per window. A forged or garbled token is refused before any DB access (no event; it has no tenant). Request bodies: `reason` from the list, `comment` (if Q1 says yes) ≤ 500 characters. | OUT-09-01 |
| FR-09-10 | **Events** (`app/core/events.py` `ALLOWED`): `shortlist_created` {shortlist_id}; `shortlist_item_added` / `shortlist_item_removed` {shortlist_id, candidate_id}; `shortlist_item_refused` {shortlist_id, reason: code}; `guest_link_created` {shortlist_id, link_id, expires_in_hours}; `guest_link_revoked` {shortlist_id, link_id}; `guest_link_opened` {shortlist_id, link_id}; `guest_cv_viewed` {shortlist_id, link_id, candidate_id, result: masked/withheld}; `guest_decision_recorded` {shortlist_id, link_id, candidate_id, decision, reason}; `guest_link_refused` {link_id, reason: expired/revoked/token_mismatch}; `guest_link_throttled` {link_id}. `mask()` adds its own `cv_masked` / `cv_mask_withheld` with `purpose: guest`. Never a token, its hash, a reviewer label, a comment or a title. | OUT-09-03 |
| FR-09-11 | **Response headers on every guest route:** `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`. | OUT-09-01 |
| FR-09-12 | **Cookies don't cross.** Internal routes read only the persona cookie; guest routes read only the guest cookie (or the Bearer header on the API). A guest cookie on `/pool`, `/candidates/{id}`, `/candidates/{id}/blind` or `/events/recent` → `401`; a persona cookie on `/guest` → `401`. | OUT-09-01 |
| FR-09-13 | **Route classes** (`tests/test_cv_text_paths.py`): `GET /guest/items/{item_id}` is `MASKED` (must equal `mask()`'s text); every other new route is `NONE`. The crawl also runs with a guest cookie and finds the planted CV's raw sentinel on no guest response. | OUT-09-01 |
| FR-09-14 | **No core branching:** shortlist, link and decision logic in `app/core/shortlists.py`, client-neutral; the masking profile and any wording come from `app/config/tenants.py`. `tests/test_no_core_branching.py` passes. | OUT-09-01 |

Reason codes (fixed list, both tenants): `approve` with `strong_match`, `good_match` or `no_reason`; `reject` with
`skills_gap`, `experience_level`, `availability`, `budget`, `location`, `other`.

## Data (migration 012; under the `MIGRATIONS_MAX` ceiling until PROOF-09)
- `shortlists`: `id` uuid pk, `tenant_id` FK, `pod_id`, FK `(tenant_id, pod_id)` → `pods`, `title` (internal, ≤ 80),
  `created_at`. RLS: tenant and pod (app role); restrictive for `pragmati_guest`: `id` = its link's shortlist.
- `shortlist_items`: `id` uuid pk (the id a guest sees; never the candidate id), `tenant_id` FK, `shortlist_id` FK,
  `candidate_id` FK, `position`, `added_at`, `removed_at` null. Unique (`shortlist_id`, `candidate_id`) where
  `removed_at is null`. RLS: tenant, and the shortlist visible (so pod-private through it); guest: active items of its shortlist.
- `guest_links`: `id` uuid pk, `tenant_id` FK, `pod_id` + FK to `pods`, `shortlist_id` FK, `token_sha256` bytea unique not
  null, `reviewer_label` (≤ 60), `created_at`, `expires_at` (check: ≤ `created_at` + 7 days), `revoked_at` null,
  `window_start`, `window_count` (the rate limit). RLS: tenant and pod (app); guest: its own row only.
- `shortlist_decisions`: `id` bigserial, `tenant_id` FK, `link_id` FK, `item_id` FK, `decision` check in (approve,
  reject), `reason` check in the list, `comment` null (≤ 500, only if Q1 is yes), `decided_at` default `now()`. Append-only:
  no role has `update` or `delete`. RLS: tenant, and the link's pod (app); guest: insert and select its own link's rows.
- **Role `pragmati_guest`** (created by `ensure_roles`, password `GUEST_DB_PASSWORD` in `.env.example`). Grants, exactly:
  `select` on `guest_links`, `update (window_start, window_count)` on `guest_links`; `select` on `shortlists`,
  `shortlist_items`; `select` on `candidates` only the columns `mask()` reads plus `id`, `tenant_id`,
  `confidentiality_tier`; `select (candidate_id, email, phone, email_norm, phone_norm)` on `candidate_sources`;
  `select (candidate_id, national_id)` on `hires` (plus what its existing policies reference); `insert, select` on
  `shortlist_decisions`; `insert` and `select (id)` on `events`. Nothing on `submittals`, `pod_notes`, `import_*`,
  `outbox`, `branches`, `sim_*`. `tests/test_guest_role.py` checks the grants exactly, as `test_integration_role.py` does.
- Every new table: FORCE RLS (`tests/test_tenant_guard.py` covers it).

## Flows
**Share (sharer):**
1. On a candidate (pool or profile), "Add to shortlist" → choose or create a shortlist in your pod. The core checks
   visibility, tier, `placed` and `mask(purpose="preview")` in the sharer's transaction; refused → the code is shown
   ("This CV can't be masked safely", "Placed", "Shortlist full") and `shortlist_item_refused` is written.
2. On the shortlist page, "Create guest link": reviewer label and lifetime → the token is made, its hash stored, the URL
   shown once in a copy box → `guest_link_created`.
3. Later: the page shows decisions per link; "Revoke" ends a link at once → `guest_link_revoked`.

**Review (guest):**
1. `GET /g/{token}` → checks (FR-09-04) → cookie, `303 /guest` → `guest_link_opened`.
2. `GET /guest` → "Candidate 1…N" with this link's latest decisions.
3. `GET /guest/items/{item_id}` → masked CV (or withheld message) → `guest_cv_viewed` (+ `cv_masked`, purpose guest).
4. Decide → `POST /v1/shortlists/{id}/approve` → `insert … select … where` the link is valid and the item is active on
   that shortlist → `303` back to the item (form) or `201` JSON → `guest_decision_recorded`.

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
| `POST /shortlists/{id}/links` | persona | form: `reviewer_label`, `lifetime` (24h, 72h, 7d) | `200` page with the URL once; `401`; `404`; `409` (10 links); `422` |
| `POST /shortlists/{id}/links/{link_id}/revoke` | persona | – | `303` (also when already revoked); `401`; `404` |
| `GET /g/{token}` | anyone | – | `303 /guest` + cookie; `404`; `410`; `429` |
| `GET /guest` | guest cookie | – | `200`; `401` (no cookie); `404`; `410`; `429` |
| `GET /guest/items/{item_id}` | guest cookie | – | `200` masked or withheld (`data-mask`); `401`; `404`; `410`; `429` |
| `POST /v1/shortlists/{id}/approve` | guest cookie or Bearer | `item_id`, `decision`, `reason` (+ `comment` if Q1) | `303` (form) or `201` `{"decision_id": …}` (JSON); `401`; `404`; `410`; `422`; `429` |

4xx guest pages are deliberate fragments (htmx 4 swaps errors): the same short text for every `404` ("This link isn't
valid"), never which check failed. The access log shows `/g/{token}` as the template, never the token.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input: garbled, truncated, `alg: none`, another algorithm, a persona JWT used as a guest token | now | `404`, no DB access (pinned HS256, `typ`, separate secret) |
| Token valid but its row's hash differs | now | `404` + `guest_link_refused token_mismatch` |
| Expired (DB clock) or revoked | now | `410`, same page for both; the cookie is cleared |
| Revoke while a guest is mid-decision | now | The decision insert checks validity in the same statement: it lands before the revoke commits or not at all |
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
| Free text from a guest (comment) | Q1 | If yes: ≤ 500 characters, stored only in `shortlist_decisions`, shown only to the pod, never in events or logs |
| Time zones | n/a | Expiry is compared in the DB (`timestamptz`); pages show the time left, not a clock time |
| Money | n/a | – |

## Security
- **The link is the credential.** It is long, unguessable and shown once; the DB keeps only its SHA-256, so a database
  read can't produce a working link. It expires (≤ 7 days) and can be revoked at once. It carries no personal data.
- **Two independent walls:** the routes only ever ask for the link's shortlist, and the `pragmati_guest` role's grants and
  restrictive RLS make the database refuse anything else, so a route bug can't widen a guest's reach.
- **Only masked text:** the one CV route for guests calls `mask(purpose="guest")`; the route test and a guest-cookie crawl
  prove no raw CV text reaches a guest page. `exec_band_L9` is refused at add time and hidden by RLS at view time.
- **Pod isolation (SI-F7's wrong-pod leak):** a link belongs to one pod's shortlist; another pod's shortlist or item is a
  `404`, and no page names a pod.
- **No PII or secret in events, logs or errors:** ids, codes, counts only; never the token, its hash, a reviewer label, a
  title or a comment. `tests/pii_scan.py` and `tests/scan_logs.py` run over the new tables and the logs in PROOF.
- **Secrets:** `GUEST_JWT_SECRET` and `GUEST_DB_PASSWORD` go in `.env.example` with dummy values. Rotating
  `GUEST_JWT_SECRET` invalidates every link (accepted).
- CSRF on the decision POST: the guest cookie is SameSite=Lax and the POST needs a valid link for that shortlist; the form
  posts same-origin.

## Done when: tests (C-09-001 writes them first, failing)
- `tests/test_guest_links.py`: token checks (forged, `alg` swap, persona JWT, missing claim, expired, revoked, hash
  mismatch); scope (another shortlist's item, another pod's, another tenant's, L9, removed item → `404`); decisions
  (append-only, latest wins, refused after revoke, `{id}` mismatch → `404`); rate limit; headers; cookies don't cross;
  the URL shown once and only a hash stored; events carry only allowed keys.
- `tests/test_guest_role.py`: exact grants; restrictive policies; the role sees 0 rows of other shortlists and of
  `submittals`, `pod_notes`, `outbox`, `import_*`.
- `tests/test_cv_text_paths.py`: new routes classified; the guest crawl.
- Revoke vs decision interleaved (as `test_lock_order.py` does): never a decision after the revoke's commit.

## Done when: `scripts/proof_09.sh`
Real calls against the stack (resets before and after): create shortlists as Carbon Bank and as Pod A and Pod B; add
candidates (an L9 and a withheld CV refused); create links; open each as a guest with curl; every guest page masked
(planted values 0); cross-pod and cross-tenant ids → `404`; revoke → `410`; an expired link (created with a short
lifetime in the test DB only, or by a clock setting the proof can use) → `410`; decisions recorded and shown; events with
allowed keys only; PII and log scans 0; the time from `shortlist_created` to `guest_link_created` printed. Ends with
`PROOF-09: N PASS / M FAIL` and `PROOF-09 live checks: ALL PASS`. Then proofs 01–08 rerun (template change) and the
full suite, each quoted with its totals line.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-09-01 | A sharer can add a visible, standard, unplaced, maskable candidate; an L9, placed, withheld or 21st candidate is refused with its code and an event | FR-09-01 |
| AC-09-02 | A link's URL is shown once; the DB holds only its SHA-256; the token's claims are exactly `typ, tid, lid, n, iat, exp` | FR-09-02, FR-09-03 |
| AC-09-03 | Forged, `alg`-swapped, persona-JWT and garbled tokens → `404` with no DB query; hash mismatch → `404` + `token_mismatch` event | FR-09-03, FR-09-04 |
| AC-09-04 | Revoked → `410` on the very next request; expired (DB clock) → `410`; same page for both | FR-09-04, FR-09-08 |
| AC-09-05 | A guest sees only its shortlist's active items: another shortlist's, another pod's, another tenant's, a removed item or an L9 candidate → `404`; no page names a pod | FR-09-05, FR-09-06 |
| AC-09-06 | The guest CV page's text equals `mask(purpose="guest")`'s; planted values on every guest page = 0; a withheld CV shows only the message | FR-09-06, FR-09-13 |
| AC-09-07 | `pragmati_guest` has exactly the listed grants and is refused everything else (`test_guest_role.py`) | FR-09-05 |
| AC-09-08 | Decisions: recorded per (link, item), append-only, latest current; `{id}` not the link's shortlist → `404`; none lands after a revoke commits (interleaved test) | FR-09-07 |
| AC-09-09 | The sharer's page shows each link's state and decisions; other pods get `404` | FR-09-08 |
| AC-09-10 | 121st request in 10 minutes on one link → `429`, one `guest_link_throttled` per window | FR-09-09 |
| AC-09-11 | Every create, open, refusal, revoke, view and decision is one event with only allowed keys; PII and log scans 0; no token or hash anywhere in events or logs | FR-09-10 |
| AC-09-12 | Every guest response carries the five headers | FR-09-11 |
| AC-09-13 | Guest cookie on internal routes → `401`; persona cookie on guest routes → `401` | FR-09-12 |
| AC-09-14 | Every new route is classified; the guest crawl finds no raw CV text | FR-09-13 |
| AC-09-15 | `test_no_core_branching.py` passes; proofs 01–08 rerun and pass; the full suite passes | FR-09-14 |

## CLAUDE.md changes on approval (shown at this STOP; written when the SPEC is approved)
- Tenancy: "Guest review links are out of scope. Only the JWT stub is needed." → "Guest review links (row 09, `full-app`):
  a signed guest JWT (`GUEST_JWT_SECRET`, claims `typ, tid, lid, n, iat, exp`), only its SHA-256 stored, ≤ 7 days,
  revocable; guest requests run as DB role `pragmati_guest` with restrictive RLS to the link's shortlist; the guest CV view
  only through `mask(purpose="guest")`."
- API paths: `POST /v1/shortlists/{id}/approve` is built in row 09 (guest token only).
- Telemetry: the FR-09-10 events.
- Rules: one line, "Guest routes read only the guest cookie and internal routes only the persona cookie; a guest route
  never reads `cv_text` except through `mask()`."

## Open questions for Hoang
- **Q1. Free-text comment from guests?** Proposed: yes, optional, ≤ 500 characters, stored only in `shortlist_decisions`,
  shown only to the sharer's pod, never in events or logs (SI-F7: "rejection reasons never logged"). Or reason codes only.
- **Q2. Can a reviewer change a decision while the link is valid?** Proposed: yes; append-only, the latest counts, every
  change is an event. Or the first decision is final.
- **Q3. Lifetimes and limit:** 24 h / 72 h (default, the case's figure) / 7 days, and 120 requests per 10 minutes per link.
  Other numbers?
- **Q4. One link per reviewer** (attributable decisions; a committee gets one link per member) — or also one shared link
  for a whole committee?

## Change log
| Date | Change | By |
| --- | --- | --- |
| Dec 7 | Drafted with INTENT-09 (fast lane, one STOP) | Claude, for Hoang |
