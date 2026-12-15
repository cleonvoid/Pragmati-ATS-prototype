---
paths:
  - "app/web/**"
  - "app/adapters/inbound/**"
  - "app/main.py"
---

# Web: routes, pages, guests

## htmx 4.0.2
- Vendored as `app/web/static/htmx-4.0.2.min.js` (from `https://cdn.jsdelivr.net/npm/htmx.org@4.0.2/dist/htmx.min.js`). Never an unversioned CDN URL or `npm install htmx.org` (npm `latest` is 2.x). htmx 4 is not htmx 2: read the htmx 4 docs and migration notes before writing `hx-*` markup.
- Attribute inheritance is off: put attributes on the element that fires, or use the `:inherited` suffix.
- 4xx and 5xx responses are swapped in by default: return error fragments deliberately.
- It uses `fetch()`, history no longer snapshots the DOM, and several event names changed.

## Personas, auth, tenant context
- The header picker issues a dev JWT (HS256, local secret; claims `tenant_id`, `pod_id`, `role`) in a cookie. Personas: Carbon Bank recruiter and HR exec (`hr_exec`) in pod `cb-ta`; Silico Pod A/B/C (`pod-a`, `pod-b`, `pod-c`) as `recruiter`; Branch manager and HQ/Risk approver (own DB roles, see the database rules).
- Middleware verifies the JWT, opens the transaction and sets tenant context. No valid tenant → `401`, never a default tenant.
- Guest routes read only the guest cookie; internal routes only the persona cookie.
- A route that locks rows does it through `app/core/locks.py` in the one lock order (`.claude/rules/core.md`, "Lock order").
- An `async def` route never runs a DB transaction on the event loop (a lock wait stalls every request): use a plain `def` or `run_in_threadpool`.

## API paths (Week 2 table; exact paths)
- `POST /v1/candidates/import`: `Idempotency-Key` header required, `202`.
- `POST /v1/erp/events`: verify the HMAC and reply in under 500 ms, then work in the background.
- `POST /v1/shortlists/{id}/approve`: guest token only (row 09). `DELETE /v1/candidates/{id}`: row 14 only. `POST /v1/applications`: out of scope.

## What a page may show
- **Never another pod's name:** show "your pod", "another pod" or "N other pods" ("contacted this week by a recruiter in another pod", "in process with N other pods", "withdrawn: placed by another pod", "Placed by your pod" / "Placed by another pod" from `availability`, never from hires). While `placed`, no pod sees Log contact or Record placement.
- The event console (`GET /events/recent`, polled every 2 s) redacts at read time: other pods' ids show as `another-pod`, an unreadable `candidate_id` as `hidden`. Stored events are never changed. It shows events from the latest `demo_reset` on, with "show all".
- **What a viewer can't see reads exactly as "held for HR review":** an import row whose candidate the viewer's RLS hides renders `_held_row.html`, counts as held, and its `import_row_fixed` event shows that viewer `outcome: "held_for_hr"`, `row_id: "hidden"`.
- **National ID in forms:** POST body only, never a URL, query string or redirect. Errors name the problem ("National ID must be 12 digits") and never echo the value. A rejected form is re-shown in place with the field filled in.
- **Logs:** uvicorn's access log is off (`--no-access-log`); `app/web/access_log.py` logs method, route template (or `unmatched`), status and `latency_ms`, never a query string or raw path (`tests/test_access_log.py`).

## Guests (row 09)
- Guest JWT (`GUEST_JWT_SECRET`, HS256, claims `typ, tid, lid, n, iat, exp`), only its SHA-256 stored, 24 h or 72 h, revocable, one link per reviewer. Guest requests run as `pragmati_guest`.
- A guest route never reads `cv_text` except through `mask(purpose="guest")`.
- Guest pages and URLs show no internal id, pod, tenant or client name: items and the shortlist are named by `guest_auth.ref(link_id, id)`. **White-label exception (row 19, SPEC-19):** tenants configured with a white-label `guest_brand` (Silico) display their own brand (`Silico`) with zero Pragmati chrome; Carbon Bank, internal IDs, pod names/IDs, and client names remain strictly forbidden on all guest pages. "Latest decision" is `ORDER BY decided_at, id`.

## Templates and CSS
- Tests and proof scripts find elements by `data-*` attributes or ids, never by page text, classes or layout (a message the SPEC fixes, e.g. "Held for HR review", may be checked as text).
- Any template or CSS change reruns every proof script before merge (`scripts/run_proofs.sh`), each reported with its pass and fail totals.
