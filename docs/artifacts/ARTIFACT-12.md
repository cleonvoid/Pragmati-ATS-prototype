# Artifact 12 (optional): Usage Telemetry and Impact Validation

**Hoang Vo · Week 3 · Sun Dec 6, 2026**
Source of truth: `app/core/events.py` (`ALLOWED`), the `events` table, and the live console (`GET /events/recent`).

## 1. PII-free event schema

Every event is one row with exactly the four required fields (the values below are illustrative):

```json
{
  "event_name": "handoff_sent",
  "ui_trigger": "confirm_hire",
  "tenant_context": {"tenant_id": "carbon_bank", "pod_id": "", "role": "recruiter"},
  "properties": {"hire_id": 41, "outbox_id": 77, "attempts": 1, "latency_ms": 18}
}
```

- **`tenant_context` can't be faked.** `emit()` reads it from the transaction's session settings (`app.tenant_id`, `app.pod_id`, `app.role`). If no tenant is set, the insert is refused: no context, no event.
- **`properties` is an allowlist.** Each `event_name` lists its keys and a validator for each (ID, count, latency, code from a fixed set). Anything else raises an error. There are no free-text fields.
- **PII is proved absent, not assumed.** A scan checks events, logs and the outbox against every seeded name, email, phone and national ID (526 values, 0 found in the cold-clone run). The access log records route templates only.
- **The live console shows the events as they happen.** Every signed-in page polls `/events/recent` every 2 s and shows the tenant's newest 20 events as JSON, so clinic tasks show their own telemetry.

## 2. Impact statements mapped 1-to-1 to events and formulas

The statements use the course's causal syntax. Every baseline comes from the problem statements in `INTENT-01/02/03` (Week 1–2 discovery). Nothing is an invented percentage. Each target carries one of two labels:

- **measured**: already observed in the prototype (proof scripts or stored events), and only where the event measures the same thing as the baseline.
- **projected**: a pilot target or ADR-2026-001 gate that only real usage can confirm.

Where the baseline is human time (days of retyping, Slack waits, hand re-keying) and the event is system time, the row is split: the system part is **measured**, the end-to-end gain is **projected**. Latency figures are written as "p95 X ms (n = N)".

### Impact Statement 1: shared pool (CB-F3 + SI-F3)

> By implementing **async 202 board import with dedupe on every email and phone ever seen, plus one cross-pod search**, for **Carbon Bank recruiters and Silico pod recruiters**, we eliminate **the VDI unzip → Excel retype → 10–15-CV chunked upload (504 above 25 CVs), and the own-pod-sheet-then-Slack broadcast**, improving **board-to-pool intake from 2–4 days to same day (one request, 202 in under 1.2 s)** and **search coverage from under 10% of the pool (one pod) to all pods in one search (3 in the demo seed; 18 in production), instead of a 4–16 h Slack wait**, driving **≥ 80% of candidates entering through the ATS (risk R1), which retires the Excel intake tracker and stops three recruiters messaging the same engineer in a week**.

| Metric | Type | Event(s) | Formula | Baseline → target |
|---|---|---|---|---|
| Intake time | Leading | `import_completed.duration_sec` | p95 of `duration_sec` per job | 2–4 days → same day · system part **measured on the seed (demo run)** (65 rows in 0.037 s, `import_completed.duration_sec` summed over the 3 board jobs); same day end to end **projected** |
| Upload accepted | SLA | `import_started` (+ HTTP 202 reply time in proof) | share of uploads answered `202` | 504 above 25 CVs → 150 rows in < 1.2 s, 0 504s · **measured** |
| Dedupe yield | Leading | `import_completed.created`, `.merged` | `merged ÷ rows` | by eye → 21 of 65 merged · **measured** on the fixtures (their duplicates are planted); the yield on real exports is **projected** |
| Review load | Leading | `import_completed.needs_review`, `import_row_fixed` | `fixed ÷ needs_review` (H-R2) | side sheet → ≥ 70% fixed in-app · **projected** |
| ATS intake share | Lagging | `import_completed.created + merged`, plus pilot intake count | `(created + merged) ÷ total new candidates in the period` | Excel-first → ≥ 80% (R1) · **projected** |
| Search coverage | Leading | `pool_search.pods_covered` | mean `pods_covered ÷ 18` (Silico) | < 10% of pool → all pods (3 in the demo seed; 18 in production) · **measured** on the seed (`pods_covered` = 3, `proof_01`) |
| Search speed | SLA | `pool_search.latency_ms` | p95 | 4–16 h Slack wait → sub-second query · query time **measured on the seed (demo run)** (`pool_search.latency_ms` median 4 ms (n = 6); too few searches for a p95); time to find an engineer **projected** |
| Duplicate outreach | Lagging | `submittal_collision_blocked` | count per week | 3 recruiters per engineer per week → falling to 0 · **projected** |

### Impact Statement 2: payroll-safe hand-off (CB-F9)

> By implementing **validate-at-acceptance plus an outbox hand-off to PeopleCore that holds hires during the VN-PaySync lock and re-validates before send**, for **Carbon Bank recruiters and RecOps**, we eliminate **the Friday `v14.xlsm` merge, the 14:00–17:30 CSV burst (6,840 ms P99, 18.7% 504s) and the AM's Zoom scrubbing**, improving **accepted-to-PeopleCore time from a ~4-day wait for the Friday batch to seconds after confirm (or within 5 s of the lock lifting), with bad IDs caught at confirm instead of at upload**, driving **~90 unbilled AM hours a month down to under 10, and 0 writes in the lock window (no 2.0× SLA credits)**.

| Metric | Type | Event(s) | Formula | Baseline → target |
|---|---|---|---|---|
| Hand-off time | Leading | `hire_validated` → `handoff_sent` (same `hire_id`) | p95 of time between the two events; `handoff_sent.latency_ms` for the send itself | ~4 days → seconds · **measured** |
| Release after lock | SLA | `handoff_held` → `handoff_released` → `handoff_sent` | time from lock lift to `handoff_sent`; `attempts` of held hires | Dropped or rushed → sent ≤ 5 s after lift, 0 of 3 tries used · **measured** |
| Early rejection | Leading | `hire_rejected.reason`, `hire_validated` | `rejected ÷ (validated + rejected)`, by `reason` | found at upload by FK errors → found at confirm · **measured** |
| Exactly once | Guardrail | `handoff_sent` | `count(handoff_sent) per hire_id` must be 1 | force-pushed duplicates → 1 · **measured** (FIX-02: 300 runs, 0 doubles) |
| Lock safety | Guardrail | `handoff_sent` time vs lock window | count of `handoff_sent` inside the lock | risk of 2.0× credits → 0 · **measured** in the demo, **projected** for a real payroll cycle |
| Manual effort left | Lagging | `handoff_failed`, `hire_retried` | hires needing a person ÷ hires | ~90 AM h a month → < 10 h · **projected** (H-D4; AM timesheet) |

### Impact Statement 3: Bench ERP both ways (SI-F2 + SI-F9 + SI-F6)

> By implementing **a signed roll-off endpoint that answers 202 at once, a signed placement webhook out, and a multi-pod placement lock**, for **Silico pod recruiters, pod leads and Bench Ops**, we eliminate **the Bench Manager's DM to the original pod only, the 0.5–2-day manual re-key into the Bench ERP, and the Slack scramble when an engineer is placed**, improving **roll-off visibility from 1 of 18 pods to all pods (3 in the demo seed; 18 in production) within seconds (p95 315 ms (n = 23)) and placement-to-ERP from 0.5–2 days to under 500 ms (system part p95 20 ms (n = 23))**, driving **less bench idle time (baseline 1–3 weeks), no billing-date drift across 180+ placements a quarter, and Silico's CTO integration gate met**.

| Metric | Type | Event(s) | Formula | Baseline → target |
|---|---|---|---|---|
| Roll-off reply (the `202`) | SLA (CTO gate) | not an event: timed by the ERP simulator in `proof_03` | p95 of the HTTP reply time | none → ≤ 500 ms · **measured** p95 19 ms (n = 23); sequential runs, not burst |
| Roll-off reach | Leading | `bench_rolloff_received.latency_ms` (received → the worker makes the engineer searchable; the commit adds a few ms) and `pool_search.pods_covered` | p95 of `latency_ms`; pods able to find the engineer ÷ 18 | 1 of 18 pods → all pods (3 in the demo seed; 18 in production) · **measured** on the seed (latency p95 315 ms (n = 23); `pods_covered` = 3) |
| Time to first pitch | Leading | `bench_rolloff_received` → first `contact_logged` (same `candidate_id`) | median time between them (H-R4) | learned 1–2 days ahead at best → ≤ 1 business day · **projected** |
| Placement sync | SLA (CTO gate) | `webhook_delivered.latency_ms`, `.attempts` | p95 latency; share delivered on attempt 1 | 0.5–2 days by hand → ≤ 500 ms · system part **measured** (webhook p95 20 ms (n = 23)); the hand re-key removed end to end **projected** |
| Sync failures | Guardrail | `webhook_alert`, `rolloff_failed`, `rolloff_requeued` | count per week; failures ÷ sends | silent drift → every failure alerted and resendable · **measured** |
| Collision prevention | Leading | `submittal_withdrawn`, `submittal_collision_blocked` | withdrawals per placement; blocked attempts per week | Slack scramble → automatic withdraw · **measured**; blocked pitches → 0 · **projected** |
| Bench idle | Lagging | `bench_rolloff_received` → `webhook_delivered` for the same engineer (`hire_id` joined to candidate in the DB) | median days from roll-off to next placement | 1–3 weeks → falling · **projected** |

**Live audit:** each "eliminate" clause points to a To-Be node: the import job (`/v1/candidates/import`, 202 + worker), the outbox hold (`handoff_held`), the signed endpoints (`POST /v1/erp/events`, placement webhook), and the `lock_for_update` placement lock.

## 3. Live impact panel (`/impact`, row 07)

The mapping above is also a running page. `/impact` computes each figure from the `events` table at page load, per tenant, read-only: no new event, no write route, no migration. To fill it on a fresh clone, run `scripts/demo_activity.sh` after the proof scripts. It drives real routes only and leaves every README "Try it" case untouched.

| Tile | Shows | Source label on the page |
|---|---|---|
| Header | Oldest event time and event count, and that the figures come from scripted or demo activity, not real usage | — |
| Import (IS-1) | Merged ÷ rows (21 of 65 = 32.3%), rows that need review | measured from events |
| Hand-off (IS-2, Carbon Bank) | Held, released, still held now, sent more than once (must be 0), tries used by held hires (1 each: holding costs no retries) | measured from events; "sent within 5 s after the lock lifts" is labelled *measured in proof_02* |
| Roll-off and placement (IS-3, Silico) | Roll-off received → searchable, placement webhook latency | measured from events; the ATS reply (the `202`): p95 19 ms (n = 23), labelled *measured in proof_03* |
| Personal data in events | Values found in event properties (0) and how many values were checked | measured from events, under the viewer's own access; logs and the outbox are covered by the proof scripts |

**Rigour rules the page follows:**

- **No percentile from a small sample.** Below 20 values it shows "n = 1: X ms (too few for a p95)", or the median and max; from 20 up, "p95 X ms, n = N".
- **A tile with no source events says "no events yet".** A real zero (for example, no duplicate sends when hires were sent) shows as 0.
- **No held → sent time.** In demo data that number measures how long a script left the payroll lock on, not product speed, so the page doesn't show it.
- **The PII tile returns a count only.** A planted value is caught (proved in `proof_07`) and never appears in the page, the logs or an error.

Evidence: `proof_07.sh` 78 PASS / 0 FAIL. It checks every figure against a direct SQL count, the fresh and filled states, isolation, read-only access and the logs, and that the showcase cases are intact after `demo_activity.sh`. Two browser checks (H-07-003-1 and H-07-003-2) passed. Known limits: pods see tenant-wide totals with no pod named (KL-07-01); the PII query takes about 180 ms at 20,000 events (fine for a demo; a pilot would need a scheduled scan).

## 4. FinOps and SLA metrics

| Required metric | Status | Where |
|---|---|---|
| `latency_ms` | **Emitted** | `pool_search`, `handoff_sent`, `bench_rolloff_received` (received → searchable), `webhook_delivered` |
| `duration_sec` | **Emitted** | `import_completed` |
| Collision blocks | **Emitted** | `submittal_collision_blocked`, `submittal_withdrawn` |
| `cache_hit`, `token_cost_usd` | **Not applicable yet: no AI in this slice** (AI scoring is out of scope in `CLAUDE.md`) | Reserved schema for when scoring ships: `scoring_completed {latency_ms, cache_hit, token_cost_usd, tokens_in, tokens_out}`. It feeds the Week 2 targets ($0.08 a run, cache hits ≥ 80%) and the kill switch (daily spend over 120% of quota → queue scoring). |

**Kill switches these events can back:** placement webhook p95 over 500 ms for 5 minutes (`webhook_delivered`) and hand-offs during the lock (`handoff_sent`). The roll-off *reply* time isn't an event (gap 6), so that half of the ERP kill switch needs request timing first.

## 5. Known gaps (honest list)

1. **No view events.** Nothing records a pod opening `/pool/withdrawn` or a recruiter opening a review row, so H-R6 and part of H-R2 can't be measured from telemetry yet. Fix: add `withdrawn_list_viewed {count}` and `review_row_opened {job_id, row_id}` to the allowlist. Planned for after the freeze.
2. **Events can still be changed** by the app and worker roles (B-11). No code does it; a `REVOKE` migration is planned, so the impact figures rest on an append-only log.
3. **Latency is from sequential runs on one machine,** not a burst load (B-02). The 500 ms gate is met with a wide margin, but it isn't proven at burst.
4. **Two lagging metrics need data outside the events table:** AM hours (timesheet) and bench idle days (DB join from `hire_id` to candidate). Both formulas are defined above.
5. **Raw opaque IDs** (`outbox_id`, `submittal_id`) show in the console (B-12). They aren't PII and other pods can't resolve them; redaction is scheduled after the freeze.
6. **The roll-off reply time (the `202` the ERP waits for) isn't stored as an event.** Only `proof_03` measures it, from the ERP simulator's side. `bench_rolloff_received.latency_ms` measures received → searchable instead. Fix: record request time for `POST /v1/erp/events` (access-log field or a metric), so the CTO's 500 ms gate can be watched in the pilot, not only in a proof run.
