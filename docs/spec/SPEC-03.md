# SPEC-03: Bench ERP both ways (SI-F2 + SI-F9 + SI-F6)

**Status:** Approved  <!-- Draft → Approved → Building (C-03-00X) → Proof → Done -->
**Intent:** INTENT-03 · **Mode:** fast lane (INTENT + SPEC in one STOP)

Already decided (CLAUDE.md Rules): there is **no separate placement path**. A Silico placement is a hire in the same hires
core, outbox and `HiringEventsPort`, with `NoHcmDirectory` + `BenchErpEvents`, and Silico's `hire_handoff` flips to `True`.
The outbox stores only `hire_id`, the core reads the hire fresh at send time, and outbound adapters never get a DB connection.
Retries: 3 tries (1 s, 2 s) → `dead` + `webhook_alert`; a permanent 4xx is `dead` after one try. Roll-off in: signed
`engineer.rolled_off` → `POST /v1/erp/events` → `202` in < 500 ms, then the work in the background. Confirming a placement
withdraws every other pod's active submittals **in the same transaction**. The UI never names another pod. The core never names a
client or its system.

**Decided Dec 4 at this STOP (Hoang):**
1. **Idempotency-Key = the outbox row's idempotency key** (`handoff:<hire_id>:<round>`, unique per row, stable across Retry).
   The CLAUDE.md line is reworded. **The key is signed:** `X-Pragmati-Signature` = `sha256=` + hex(HMAC-SHA256(secret,
   f"{timestamp}.{idempotency_key}.{raw_body}")). A request whose key was changed fails verification: **`401 bad_signature`**.
   A test replays a captured webhook with a different key and expects `401`. The roll-off direction uses the same scheme, with
   the ERP's event id as its `Idempotency-Key`. `bad_signature` replaces the unused reason code `signature_invalid`.
2. **The lock follows the engineer's availability, not the hire's status.** Confirming a placement sets
   `candidates.availability = 'placed'`, and the block holds while it is `placed`. A verified Bench ERP roll-off sets it back to
   `available` and the block lifts. Other pods see "Placed by another pod", with **no Log contact button and no Record
   placement**. A direct POST of either is refused with `submittal_collision_blocked`. AC for the full cycle (AC-03-09).
3. **Hires are pod-private (RLS on `hires.pod_id`).** The "Placed by another pod" label is driven by `candidates.availability`,
   never by hires. When the one-open-hire index blocks Pod B (another pod's hire is in progress), Pod B sees only **"In progress
   in another pod"**, with no hire ID and no pod (AC-03-10). Carbon Bank's recruiter and HR exec still see every Carbon Bank
   hire they saw before (AC-03-13).
4. **Placement side effects are behind a config flag.** `placement_locks_candidate` in `tenants.py` is Silico `True` and
   Carbon Bank `False`. Only when it is `True` does Confirm lock the candidate row, check the block, withdraw other pods,
   make a `placed` submittal and set `availability`. **Carbon Bank's confirm behaves exactly as in PROOF-02.** The web layer
   reads the flag and passes it to the core as an argument, so `app/core/` never reads tenant config.
5. **Kept:** roll-off ends a placement; Cancel lifts the lock. **Deferred and parked:** the larger `--reset-hires` (Silico
   placements, submittals, roll-offs). `--reset-hires` stays as row 02 built it.
6. **Process for this row:** after **every** row-03 card, run `scripts/proof_02.sh` and the full suite and report both, as
   well as the card's own done-check. At the end of the row, a human check reruns clinic task 2 (sheet row 1) from a clean
   start (AC-03-18).
7. "Roll-off in" comes **off the cut list** (ROADMAP-01): clinic task 3 depends on it.
8. **Clinic task 3 is reworded** (Hoang, Dec 4, after C-03-001): "A client needs a senior Go engineer starting next week. Find someone across all pods." The seed keeps `ERP-ENG-111`'s roll-off 3 days
   ahead: SI-F2 roll-offs come with 14–30 days' notice, and seeing engineers before they reach the bench is the point. The
   "available" filter matches every `available` engineer whatever their release date, so an engineer rolling off within the
   next 30 days is found (no code change; a test pins it). Results and the profile say **"Available from {date}"**. New
   AC-03-20. `docs/build-plan.md` and INTENT-03 carry the new task text.
9. **`--reset-hires` is Carbon Bank only, now** (Hoang, Dec 4, during C-03-002): it deletes only `carbon_bank` hires, their
   outbox rows and the PeopleCore simulator's received workers. It never touches Silico hires, availability or submittals
   (it used to delete every hire, which would leave a placed engineer `placed` with no hire to Cancel). The Silico reset stays
   parked. New AC-03-21.

Also proposed here, and approved with this SPEC: roll-off in goes through the outbox (the inbound adapter verifies, enqueues one
row keyed by the event id, replies `202`; the worker sets `available`). There are two secrets, one per direction. The
simulator has its own HMAC code. The events a hand-off emits are named in config (`handoff_events`).

CLAUDE.md Rules win over anything here.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-03-01 | **Bench ERP simulator** (`app/sims/bench_erp.py`, on the `sims` service :8001, `sim_role`, `sim_*` only). Page `/sim/bench-erp` (any persona, like PeopleCore's): the engineers (ERP id, seniority, skills, current client, roll-off date, rolled off yes/no; **no names**); a **Roll off** button on each engineer with a scheduled roll-off (the 5 seeded) or a placement the ERP received, that hasn't rolled off since; **Resend** on a rolled-off one; a **"Fail the next 3 calls"** toggle showing how many are left; the placements log (time, hire ref, ERP id, start date, signature ok, answer code; no pod, no name). | OUT-03-01, OUT-03-02 |
| FR-03-02 | **Roll off** (`POST /sim/bench-erp/engineers/{erp_id}/roll-off`): marks the engineer rolled off, gives the roll-off a new `event_id` (uuid, kept; Resend reuses it), and `POST`s `{"type":"engineer.rolled_off","erp_id","release_date"}` to `ATS_URL/v1/erp/events` with `Idempotency-Key: <event_id>` and the timestamp and signature over `f"{ts}.{event_id}.{raw_body}"` (`BENCH_ERP_EVENTS_SECRET`), with a 2 s timeout. `release_date` = the scheduled roll-off date, or today for a placed engineer. The page shows the ATS's answer code and round-trip ms, or "ATS unreachable" (the engineer stays rolled off; Resend sends the same event). | OUT-03-01 |
| FR-03-03 | **`POST /v1/erp/events`** (inbound adapter `app/adapters/inbound/erp_events.py`; no JWT: the signature is the auth). It reads the raw bytes and finds the tenant whose `erp_events_secret_env` secret verifies `f"{ts}.{key}.{raw_body}"` (today only Silico). Missing headers or no tenant verifies → `401 {"error":"bad_signature"}`; a timestamp more than 300 s off → `401 {"error":"clock_skew"}`. Only then is the body parsed: `type` must be `engineer.rolled_off`, `erp_id` a string, `release_date` an ISO date, and the key a uuid, else `422 {"error":"invalid_event","fields":[…]}` (no values). Then one short transaction in that tenant's context enqueues outbox kind `availability.released`, key `erp-event:<key>`, payload `{"source","external_ref","release_date"}` (`source` = the tenant's `availability_source`, `bench_erp`). It replies **`202 {"status":"accepted"}`**, or `{"status":"duplicate"}` for a key already enqueued. Target < 500 ms; nothing else happens in the request. | OUT-03-01 |
| FR-03-04 | **Release handler** (`app/core/availability.py`, registered in `app/worker.py`, client-neutral). Runs as `system` in the tenant: finds the candidate by `candidate_sources (board = source, external_ref)`; sets `availability = 'available'`, `available_from = release_date` (**this lifts the block**); sets the candidate's `placed` submittals to `ended`; emits `bench_rolloff_received` {`candidate_id`, `outbox_id`, `latency_ms` = now − the row's `created_at`}. An unknown ERP id changes nothing and emits `bench_rolloff_received` {`outbox_id`, `reason`: `engineer_unknown`}. Pool search needs no change: the next search shows the engineer. | OUT-03-01 |
| FR-03-05 | **Record placement** for Silico: the same route and core as row 02 (`POST /candidates/{id}/hires` → `record_offer` → `confirm`). The form's title, fields and the nav label come from `tenants.py` `hire_ui`: Silico "Record placement (client confirmed)", **start date only**, nav **Placements**; Carbon Bank unchanged ("Record accepted offer", the three fields, nav **Hires**). `NoHcmDirectory.check_hire` → always valid, no HTTP call. Silico `hire_handoff` → `True`. | OUT-03-02 |
| FR-03-06 | **Placement lock in `confirm`**, only when the caller passes `locks_candidate=True` (the tenant's `placement_locks_candidate`), in the transaction that queues the hire (client-neutral helper `app/core/placements.py`): (1) lock the candidate row (`for update`); (2) `availability = 'placed'` → **blocked**: no hire change, no outbox row, `submittal_collision_blocked` {`candidate_id`, `pod_id` = the trying pod}, `409` "Placed by another pod" (`placed_by_another_pod`); (3) every other pod's `active` submittal for the candidate → `withdrawn`, with `submittal_withdrawn` {`submittal_id`, `candidate_id`, `pod_id`} for each; (4) this pod's `active` submittal → `placed`, or a new `placed` one if it had none, holding `hire_id` and the candidate's `availability` / `available_from` from **before** the placement; (5) the candidate's `availability` → `placed`, `available_from` → null. With `locks_candidate=False` (Carbon Bank) none of (1)–(5) runs. | OUT-03-03 |
| FR-03-07 | **Block on submit:** `log_contact` (row 01's submit, which creates the pod's active submittal) locks the candidate row and refuses when `availability = 'placed'`: no submittal, `submittal_collision_blocked` {`candidate_id`, `pod_id`}, `409` with the profile fragment "Placed by another pod: can't be submitted" (the placing pod reads "Placed by your pod"). The check runs under the same row lock as FR-03-06, so a submit and a placement at the same moment can't leave an `active` submittal beside a placement. Data-driven: a tenant whose candidates never become `placed` is never blocked. | OUT-03-03 |
| FR-03-08 | **What pods see** (driven by `candidates.availability`, never by hires; never a pod name). When `availability = 'placed'`: the profile says **"Placed by your pod"** if this pod holds the `placed` submittal, else **"Placed by another pod"**, plus "Your pod's submittal was withdrawn" if this pod has a `withdrawn` one. **Neither Log contact nor Record placement is shown**, to any pod. The pool row shows availability `placed`. | OUT-03-03 |
| FR-03-09 | **"In progress in another pod":** when `record_offer` finds no in-progress hire it can see, but the insert fails on `hires_one_open_per_candidate` and a re-read still finds none visible, another pod's hire is in progress. It answers `409` "In progress in another pod" (`hire_in_progress_elsewhere`), with no hire id and no pod, and emits `submittal_collision_blocked`. This check runs **before** the `placed` check, so it wins when both apply. When the re-read finds the hire (same pod: Carbon Bank's two-offers-at-once race), the answer stays row 02's `hire_in_progress`. | OUT-03-03 |
| FR-03-10 | **`BenchErpEvents.send("hire.handoff", payload, key)`** (`app/adapters/silico/bench_erp.py`, no DB). Body (JSON, IDs only): `{"type": "placement.confirmed", "hire_ref", "candidate_id", "erp_id", "pod_id", "start_date"}`; `erp_id` from `payload["external_refs"]["bench_erp"]` (null if the candidate isn't from the ERP). Headers: `X-Pragmati-Timestamp`, `X-Pragmati-Signature` over `f"{ts}.{key}.{raw_body}"` with the exact bytes sent (`BENCH_ERP_WEBHOOK_SECRET`), `Idempotency-Key: <key>`, `Content-Type: application/json`. 2 s timeout. `200`/`201` → delivered; timeout, unreachable, `5xx`, `429` → failed, retryable; any other `4xx` → failed, permanent, detail = the ERP's code if it is on the reason list (`bad_signature`, `clock_skew`), else `http_<status>`. Every Delivery sets `retryable` and `latency_ms`. | OUT-03-02 |
| FR-03-11 | **The core's hand-off payload** gains `pod_id` (the hire's) and `external_refs` (`{board: external_ref}` from the candidate's sources, read fresh). `PeopleCoreHandoff` builds its body from named keys and is unchanged. **Per-attempt latency:** `outbox.Retry` gains an optional `latency_ms`; the worker's log line for every attempt shows the code and `latency_ms` (ids and numbers only). | OUT-03-02 |
| FR-03-12 | **Bench ERP placement API** `POST /sim/bench-erp/api/placements`. While the fail counter is > 0 it answers `503 erp_unavailable` and takes 1 off the counter. Otherwise it verifies the signature with its own HMAC code (mismatch, including a changed key → `401 bad_signature`; > 300 s → `401 clock_skew`; missing headers → `401 bad_signature`). Bad fields → `422`. A key seen before with the same body → `200`, the original result and no second record. The same key with a different body → `409 idempotency_key_reused`. Otherwise `201`: one `sim_webhook_log` record, and the engineer (by `erp_id`) is marked assigned in the ERP (`rolled_off = false`, event id cleared), so it can be rolled off again later. Every call is a log line with its answer code. | OUT-03-02 |
| FR-03-13 | **Events from config:** `tenants.py` `handoff_events` = `{"sent", "failed"}` names: Carbon Bank `handoff_sent` / `handoff_failed` (unchanged), Silico `webhook_delivered` / `webhook_alert`. The core emits `names["sent"]` {`hire_id`, `outbox_id`, `attempts`, `latency_ms`} and `names["failed"]` {`hire_id`, `outbox_id`, `attempts`, `reason`}. Allowlist: `webhook_delivered` and `webhook_alert` gain `hire_id`; `handoff_failed` gains `attempts`; `bench_rolloff_received` gains `outbox_id` and `reason`; new reason codes `bad_signature` (replacing the unused `signature_invalid`), `engineer_unknown`, `placed_by_another_pod`, `hire_in_progress_elsewhere`. | OUT-03-02 |
| FR-03-14 | **Cancel lifts the lock:** row 02's Cancel (from `accepted`, `rejected`, `failed`), when the hire has a `placed` submittal, also sets it to `withdrawn` and puts the candidate's `availability` / `available_from` back to the values the submittal kept (FR-03-06 step 4). Other pods' withdrawn submittals stay withdrawn (*later*). Data-driven: a Carbon Bank hire has no `placed` submittal, so its Cancel is unchanged. | OUT-03-03 |
| FR-03-15 | README: the Bench ERP simulator (page, roll-off, fail toggle, placement API), the signature with a worked `openssl` example, `POST /v1/erp/events`, the new env settings, and the flag. | OUT-03-01, OUT-03-02 |

## Data (migration `db/migrations/008_bench_erp.sql`; 001–007 are not edited)
| Table / change | Columns | RLS |
| --- | --- | --- |
| `candidates` | `availability` check adds **`placed`** (`assigned` / `available` / `placed`; null for Carbon Bank) | unchanged |
| `hires` | new `pod_id text not null`, default `nullif(current_setting('app.pod_id', true), '')`, composite FK (`tenant_id`, `pod_id`) → `pods`; existing rows backfilled with their tenant's only pod (`cb-ta`); the seed passes it explicitly | **tightened:** tenant AND candidate visible AND (`pod_id = nullif(current_setting('app.pod_id', true), '')` OR worker-system). Carbon Bank's two personas are both `cb-ta`, so what each sees is unchanged |
| `submittals` | status check adds `ended`; new `hire_id uuid` → `hires (id)`, `availability_before text`, `available_from_before date` (set on a `placed` one only), `updated_at`; partial unique index `submittals_one_placed_per_candidate` (`candidate_id`) where status = `placed` (last line of defence) | tenant (unchanged; pages show "your pod" / "another pod" only) |
| `outbox` | new kind `availability.released`, key `erp-event:<event_id>`, payload `{source, external_ref, release_date}` (no PII) | tenant (unchanged) |
| `sim_bench_engineers` | new `rolloff_event_id uuid`, `rolled_off_at timestamptz` | none (sim) |
| `sim_webhook_log` (new) | `id`, `received_at`, `idempotency_key`, `body_sha256`, `hire_ref`, `erp_id`, `pod_id`, `start_date`, `signature_ok`, `status_code`, `error` (a code); unique `idempotency_key` where `status_code = 201` | none; `sim_role` only |
| `sim_settings` | key `bench_fail_next` (int, seeded 0) | none |
| `app/config/tenants.py` | Silico `hire_handoff: True`, `placement_locks_candidate: True`, `availability_source: "bench_erp"`, `erp_events_secret_env: "BENCH_ERP_EVENTS_SECRET"`; Carbon Bank `placement_locks_candidate: False`; both get `hire_ui` {`nav`, `form_title`, `fields`} and `handoff_events` {`sent`, `failed`} | |
| env | `BENCH_ERP_URL` (default `http://sims:8001/sim/bench-erp`), `ATS_URL` (sims → app, default `http://app:8000`), `BENCH_ERP_WEBHOOK_SECRET`, `BENCH_ERP_EVENTS_SECRET`; in `.env.example` (dummy values) and Compose | |

## Flows
1. **Clinic task 3 (roll-off in; "A client needs a senior Go engineer starting next week. Find someone across all pods."):** Pod B `/pool`: skill Go, seniority senior, available → no results. `/sim/bench-erp` → **Roll
   off** `ERP-ENG-111` → "ATS answered 202 in N ms" → (worker ≤ 1 s) → the same search → exactly that engineer, "Available
   from <release date>"; the console shows `bench_rolloff_received` with `latency_ms`.
2. **Placement:** Pod A → profile of `ERP-ENG-136` (active in Pod A and Pod B) → **Record placement**, start date → `303
   /hires` (Placements). In one transaction: hire `queued`, one outbox row, Pod B's submittal `withdrawn`
   (`submittal_withdrawn`), Pod A's `placed`, candidate `placed`. Worker → signed webhook → ERP `201` → hire `sent`,
   `webhook_delivered` (`attempts` 1, `latency_ms`). `/sim/bench-erp` lists it, signature ok.
3. **Blocked:** Pod B → profile of 136 → "Placed by another pod · Your pod's submittal was withdrawn", no Log contact, no Record
   placement. A direct POST of either → `409` + `submittal_collision_blocked`.
4. **In progress in another pod:** with the fail toggle on, Pod A places another engineer; the hire is `queued`, then `failed`
   after 3 tries. Pod B sees "Placed by another pod" and can't see Pod A's hire. A direct Record placement POST → `409` "In
   progress in another pod".
5. **ERP failure (failure path):** toggle on → tries at ≈0 s, 1 s, 3 s, each `503` → outbox `dead`, hire `failed` "Bench ERP
   didn't answer", `webhook_alert` (`retries_exhausted`, `attempts` 3) → toggle now 0 → Pod A **Retry** → delivered once.
6. **Full cycle:** after flow 2, roll off 136 in the ERP → `available`, Pod A's submittal `ended` → Pod B sees Log contact and
   Record placement again, and Log contact works.
7. **Cancel lifts the lock:** a `failed` placement → Pod A **Cancel** → its `placed` submittal `withdrawn`, the candidate's
   availability back to what it was before → other pods can log contact.

## API contract
| Method + path | Auth | Request | Responses |
| --- | --- | --- | --- |
| `POST /v1/erp/events` (app :8000) | HMAC: `X-Pragmati-Timestamp`, `X-Pragmati-Signature`, `Idempotency-Key` (event id) | raw JSON `{type, erp_id, release_date}` | `202 {"status":"accepted"}` / `202 {"status":"duplicate"}`; no tenant verifies or headers missing → `401 {"error":"bad_signature"}`; skew > 300 s → `401 {"error":"clock_skew"}`; signed but bad body, unknown type or a key that isn't a uuid → `422 {"error":"invalid_event","fields":[…]}` (no values) |
| `POST /candidates/{id}/hires` | JWT | as row 02; Silico sends `start_date` only | row 02's answers, plus `409` fragment "In progress in another pod" or "Placed by another pod" |
| `POST /candidates/{id}/contact` | JWT | – | as row 01, plus `409` with the profile fragment "Placed by another pod: can't be submitted" |
| `GET /hires`, `/hires/{id}/status`, `/v1/hires/{id}`, confirm, retry, cancel | JWT | – | row 02's answers, now also for Silico; another pod's hire → `404` |
| `GET /sim/bench-erp` · `POST /sim/bench-erp/engineers/{erp_id}/roll-off` · `POST /sim/bench-erp/fail-next` (sims :8001) | JWT persona (shared secret) | form `mode` ∈ `on` (3 calls) / `off` (0) | `200` page / `303 → page`; an ERP id that doesn't exist or can't roll off now → `404`; bad mode → `422` |
| `POST /sim/bench-erp/api/placements` | HMAC (`BENCH_ERP_WEBHOOK_SECRET`) + `Idempotency-Key` | JSON as FR-03-10 | `201`; `200` same key and body (original result); `409 idempotency_key_reused`; `401 bad_signature` / `clock_skew`; `422 invalid_request`; `503 erp_unavailable` (toggle) |

Error bodies and fragments hold a code or fixed text, never a value sent. htmx 4 swaps 4xx by default, so every error
fragment is returned on purpose.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Signature bad, missing, made with the other direction's secret, or over a changed key | now (Rules, Q1) | `401 bad_signature`; nothing enqueued / recorded |
| Timestamp more than 300 s off | now (Rules) | `401 clock_skew` |
| Same roll-off twice (Resend, ERP retry) | now | same key → `202 duplicate`; one outbox row, one `bench_rolloff_received` |
| Roll-off for an unknown ERP id | now | `202`; `bench_rolloff_received` `engineer_unknown`; nothing changes |
| ATS down when Roll off is pressed | now | "ATS unreachable" on the sim page; Resend sends the same event |
| Two pods place one engineer at the same moment | now | candidate row lock orders them; the second gets "In progress in another pod" (the index) or "Placed by another pod"; never two `placed` |
| A pod logs contact while another places | now | same row lock: created first then withdrawn, or blocked. Never `active` beside a placement |
| Another pod's hire in progress and the engineer `placed` | now (Q3) | "In progress in another pod" wins (FR-03-09) |
| Carbon Bank Confirm, offer, Cancel, re-placement | now (item 4) | exactly as PROOF-02: `placement_locks_candidate` is `False`; no candidate lock, no submittal, no availability change |
| Webhook `5xx` / `429` / timeout / unreachable | now (Rules) | 3 tries (1 s, 2 s) → `dead`, hire `failed`, `webhook_alert` `retries_exhausted` |
| Webhook `401` / `409` / `422` | now (Rules) | `dead` after 1 try, hire `failed`, `webhook_alert` with the code |
| Worker dies after the ERP accepted, before commit | now | retry, same key → `200` original; one ERP record; `webhook_delivered` `attempts` 2 |
| Two workers | now (Rules) | `SKIP LOCKED`; one send |
| Cancel a `failed` placement | now (item 3) | `placed` submittal `withdrawn`, availability restored; lock lifts |
| Restore other pods' submittals after a Cancel | later | they stay withdrawn |
| Roll-off while the placement is `queued` / `held` / `failed` | later | availability → `available`; the hire is left as it is |
| `--reset-hires` for Silico | later (parked) | unchanged from row 02; a full `--reset` restores Silico's demo state |
| Soft locks / interview holds | later | SI-F6 full state machine |
| Pod B opens Pod A's placement URL, retry or cancel | now | `404` (pod RLS); its `hire_id` shows as `hidden` in the console |
| Carbon Bank persona opens `/sim/bench-erp` | now | allowed (outside system's page, no names, no pods) |
| Money (billing start date) | now | the ERP gets the hire's `start_date` exactly (AC-03-04) |

## Security
- **PII never leaves:** the webhook and the roll-off event carry ids, dates and codes only. Both stay in the PII scan, unlike
  PeopleCore's request. The core hands `BenchErpEvents` the same in-memory payload as PeopleCore (with name and national ID),
  and the adapter must drop them. A test captures the body and fails on any key outside the list and on any seeded name,
  email, phone or national ID.
- **Signatures:** HMAC-SHA256 over `f"{ts}.{key}.{raw_body}"`, compared with `hmac.compare_digest`. The inbound route verifies
  the raw bytes before parsing JSON. Skew is 300 s both ways. Error answers never echo the body.
- **Fail closed:** `/v1/erp/events` without a verifying signature → `401`. There is no default tenant: the tenant is the one
  whose secret verified. Every ATS page route still needs a persona (`401`).
- **Pod privacy:** hires are pod-private by RLS. Submittals stay tenant-wide (the lock needs them), but pages show "your pod" /
  "another pod" only. The labels come from `availability`. The sim page shows no pod and no name. The console redacts other
  pods' ids.
- `pragmati_app` / `pragmati_worker` get no grant on `sim_webhook_log`; `sim_role` gets nothing on ATS tables.
- Secrets go in `.env.example` with dummy values; the real `.env` stays out of git.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-03-01 | **Clinic task 3:** as Pod B, search `Go` + `senior` + `available` → 0 hits. Roll off `ERP-ENG-111` on the sims process (real HTTP, calling a real ATS process) → the sim reports `202`; within **2 s** the same search returns exactly that engineer, available from their seeded roll-off date; `bench_rolloff_received` {candidate_id, outbox_id, latency_ms} | FR-03-01–04 |
| AC-03-02 | `POST /v1/erp/events` over real HTTP: 10 signed events each `202` in **< 500 ms**, measured in the test around the request. **The work is done after the reply:** at the moment the `202` arrives the candidate is unchanged and the event's outbox row is `pending`; the candidate becomes `available` only after the worker runs. Wrong secret, the outbound secret, a changed key, no headers → `401 bad_signature`; timestamp 301 s off → `401 clock_skew`; unknown `type`, bad date, non-uuid key → `422` with no value echoed; none of these enqueue. The same key twice → `accepted` then `duplicate`, 1 outbox row, 1 event. Unknown ERP id → `202`, then `engineer_unknown`, no candidate changed | FR-03-03, 04 |
| AC-03-03 | **Placement:** Pod A records a placement for `ERP-ENG-136` → `303 /hires`. Before the worker runs: hire `queued` with `pod_id` `pod-a`, one `hire.handoff` row with payload exactly `{"hire_id"}`, Pod B's submittal `withdrawn`, `submittal_withdrawn` {pod_id `pod-b`}, Pod A's submittal `placed` with that `hire_id` and the old availability `assigned`, candidate `placed`. Within 5 s: hire `sent`, 1 ERP record, `webhook_delivered` {hire_id, outbox_id, attempts 1, latency_ms **< 500**}, no `handoff_sent` for Silico | FR-03-05, 06, 10, 13 |
| AC-03-04 | **Webhook content and signature:** the captured request has `X-Pragmati-Timestamp` within 5 s of now; `X-Pragmati-Signature` equals `sha256=` + HMAC computed **in the test** over `f"{ts}.{key}.{raw_bytes}"`; `Idempotency-Key` = `handoff:<hire_id>:<round>`; body keys exactly {type, hire_ref, candidate_id, erp_id, pod_id, start_date}; `erp_id` `ERP-ENG-136`; `start_date` equals the hire's; no seeded name, email, phone or national ID in the request. **Replay with a different `Idempotency-Key`** (same timestamp, signature and body) → `401 bad_signature`, no record | FR-03-10, 11, 12 |
| AC-03-05 | **ERP simulator:** bad signature → `401 bad_signature`; 301 s off → `401 clock_skew`; same key and body twice → `201` then `200`, 1 record; same key, different body → `409 idempotency_key_reused`; Fail the next 3 → `503` ×3, then `201`; the page shows the log with no names and no pods | FR-03-12, 01 |
| AC-03-06 | **Failure path:** toggle on → a placement → tries ≈0 s, ≈1 s, ≈3 s → outbox `dead`, `attempts` 3, hire `failed` `retries_exhausted`, `webhook_alert` {hire_id, outbox_id, attempts 3, reason `retries_exhausted`}; the worker log has a `latency_ms` for each of the 3 attempts; no ERP record. Retry → `sent`, 1 record, `webhook_delivered` | FR-03-10, 11, 13 |
| AC-03-07 | **Permanent:** the ATS signs with a different `BENCH_ERP_WEBHOOK_SECRET` → `401` → one try: outbox `dead`, `attempts` 1, hire `failed`, `webhook_alert` `bad_signature`, no backoff wait. `BenchErpEvents` sets `retryable` true for timeout / unreachable / 500 / 502 / 503 / 504 / 429, false for 400 / 401 / 404 / 409 / 422 (real-HTTP stand-in) | FR-03-10 |
| AC-03-08 | **Blocked:** after AC-03-03, Pod B's and Pod C's profiles of 136 say "Placed by another pod" (Pod B also "Your pod's submittal was withdrawn") and show **no Log contact and no Record placement**; Pod A's says "Placed by your pod" and shows neither. Pod B's direct Log contact POST → `409`, no new submittal, `submittal_collision_blocked` {candidate_id, pod_id `pod-b`}; Pod C's direct Record placement POST after the hire is `sent` → `409` "Placed by another pod", no hire, no outbox row, the event. No Pod B or Pod C page contains `pod-a` or "Pod A" | FR-03-06, 07, 08 |
| AC-03-09 | **Full cycle (Q2):** place 136 (Pod A) → Pod B blocked (no buttons; direct POST `409`) → roll off 136 in the ERP → candidate `available` with the release date, Pod A's submittal `ended` → Pod B's profile shows Log contact and Record placement again, and Log contact answers `303` (to the profile, as in row 01) with a new active submittal *(wording fixed Dec 4, C-03-006: it said `200`)* | FR-03-04, 06, 07, 08 |
| AC-03-10 | **In progress in another pod (Q3):** Pod A's placement of another engineer is in progress (`queued`, or `failed` via the toggle) → Pod B's profile says "Placed by another pod"; Pod B gets 0 rows for that hire by SQL, doesn't see it on `/hires`, gets `404` on `/v1/hires/{id}`, `/hires/{id}/status`, retry and cancel, and sees its `hire_id` as `hidden` in the console; Pod B's Record placement POST → `409` "In progress in another pod", whose body holds no hire id and no pod, and `submittal_collision_blocked` | FR-03-08, 09 |
| AC-03-11 | **Races:** (a) Pod A's Confirm holds its transaction open while Pod B's Log contact starts → Pod B waits, then is blocked; (b) Log contact committed first → the placement withdraws it. Never `active` beside `placed`. Two pods place at once → one `queued`, one `409`. A direct second `placed` insert fails on `submittals_one_placed_per_candidate` | FR-03-06, 07, 09 |
| AC-03-12 | **Cancel lifts the lock:** a `failed` placement of an `available` engineer → Pod A Cancel → `cancelled`, its submittal `withdrawn`, the candidate `available` again with the same `available_from`; Pod B sees Log contact and it works | FR-03-14 |
| AC-03-13 | **Carbon Bank unchanged (items 1, 2):** `scripts/proof_02.sh` passes all its checks and every row-02 test passes. A Carbon Bank Confirm (valid, rejected, held) and a Cancel create **no** submittal and change **no** `availability`. After migration 008, the CB recruiter sees every Carbon Bank hire except the `exec_band_L9` one, and the CB HR exec sees every Carbon Bank hire including it (by SQL and on `/hires`): the same sets as before the migration | FR-03-06, 14 |
| AC-03-14 | **PII:** after the row's tests, no seeded Silico or Carbon Bank name, email, phone (3 forms) or national ID in `events`, `outbox.payload`, `outbox.last_error`, `sim_webhook_log`, any captured webhook or roll-off body, or `docker compose logs app sims worker` (`tests/scan_logs.py` in PROOF, after flows 1–7) | FR-03-10, 12 |
| AC-03-15 | **Architecture:** `tests/test_no_core_branching.py` passes (no `silico`, `bench erp`, `peoplecore`, `payroll` in `app/core/`; the core reads no tenant config); `tests/test_adapters_no_db.py` passes and covers `app/adapters/silico/`; the hand-off's event names come from `handoff_events` and the lock from `placement_locks_candidate` | FR-03-05, 06, 13 |
| AC-03-16 | **Access:** no cookie → `401` on every new ATS page route and the sim page; `/v1/erp/events` unsigned → `401`; `pragmati_app` / `pragmati_worker` have no grant on `sim_webhook_log`; a Carbon Bank persona sees no Silico data through any new route | FR-03-03, 12 |
| AC-03-19 | **Webhook latency, per attempt and p95:** every outbound webhook attempt (delivered, retryable or permanent) writes a worker log line with its `latency_ms` (ids and numbers only). The PROOF run sends 20 placements against the Bench ERP simulator, collects every attempt's `latency_ms`, and reports the count, the median and the **p95** in the PROOF log (target: p95 < 500 ms, as the CTO's gate) | FR-03-10, 11 |
| AC-03-20 | **Task 3, as reworded:** after the roll-off event for `ERP-ENG-111` (seeded 3 days ahead), Pod B's search `Go` + `senior` + `available` shows that engineer with **"Available from {date}"** (the release date) within **5 s** of Roll off being pressed (the worker loop running on its own, real time). An engineer whose roll-off event carries a release date 30 days ahead is also in the `available` results, with its date; the profile shows the same text | FR-03-04 |
| AC-03-21 | **`--reset-hires` is Carbon Bank only:** after a Silico placement (hire `sent`, its outbox row, the engineer `placed`, Pod A's submittal `placed`, Pod B's `withdrawn`), `--reset-hires` leaves the Silico hire, its outbox row, the engineer's availability and every Silico submittal exactly as they were, and restores Carbon Bank's 3 seeded hires (`tests/test_reset_hires.py`; mutation check: the old "delete every hire" fails it) | FR-03-14 |
| AC-03-17 | **README** documents the Bench ERP simulator, the signature with a worked example, `POST /v1/erp/events`, the env settings and the flag; a stranger can run flows 1 and 2 from it | FR-03-15 |
| AC-03-18 | **Human check, end of row 03 (item 5):** from a clean start (`docker compose exec app python -m app.seed --reset`, then task 1's three imports), clinic task 2 runs for `fixtures/clinic_task2_ids.md` row 1: typo → rejected; lock on; fix → `held`; lock off → `sent`, with 1 PeopleCore record. Recorded in PLAN-03's Human checks with the date | FR-03-06, 14 |

**Every card (item 4):** its done-check, plus `scripts/proof_02.sh` and the full suite, both reported at the card's STOP.

## Known limits (accepted Dec 4, 2026, at the C-03-006 STOP)
- **KL-03-01** The worker holds the candidate and hire locks during the placement send (up to the 2 s timeout). After the clinic: hold only the outbox row during HTTP, and lock candidate and hire just for the final status update.
- **KL-03-02** The lock-order scan checks FOR UPDATE only. Rule: an UPDATE on candidates or hires happens only after lock_for_update in the same transaction.

Both are stated in the PROOF log.

## Research (2026-12-04)
- No new library. `hmac` + `hashlib` (stdlib), `hmac.compare_digest`; httpx (pinned) both ways. FastAPI `await request.body()`
  gives the raw bytes for verification before JSON parsing (the route must not declare a Pydantic body, which would
  re-serialise them).
- Tests: a real ATS process (`uvicorn app.main:app` on `127.0.0.1:8100`, `pragmati_test`) beside the existing sims process on
  8101, so the Roll off button's call is real HTTP end to end; `ATS_URL` and `BENCH_ERP_URL` point at them.
- htmx 4: forms and error fragments as in rows 01–02 (4xx swapped on purpose; attributes on the firing element).
