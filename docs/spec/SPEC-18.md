# SPEC-18: Cross-pod soft lock (double-pitch warning)

**Status:** Approved (Dec 12, Hoang; all leans Q1–Q4)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-18](../intent/INTENT-18.md) · **Builds on:** SPEC-01 (Log contact, submittals), SPEC-03 (placement hard lock, `submittal_collision_blocked`), SPEC-09 (shortlist add), SPEC-14 (erasure), SPEC-17 (pipeline status). All `CLAUDE.md` and `.claude/rules/` constraints apply.

## Decided already (Hoang, Dec 12; not open)
- Soft lock, not a block: the second pod may go ahead after an explicit acknowledgement with a reason of at least 20 characters.
- Checked on the server (`409 needs_acknowledgement`), not only in the page.
- Current visibility kept ("active in N other pods", "contacted this week by another pod"); the other pod stays anonymous.
- The reason never goes into an event; it stays in the acting pod.
- Placement hard lock unchanged.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-18-01 | **Collision:** for a persona with a pod, a candidate is *collided* when another pod of the same tenant holds an `active` submittal for them (`submittals.pod_id <> app.pod_id`, read under the existing tenant-only RLS). Pod-less personas and single-pod tenants never collide. **A pod that already holds its own active submittal for the candidate is not asked** (no 409, no acknowledgement row, no event, no `/impact` count); it still sees the warning as information only (Hoang, Dec 12, PLAN STOP). | OUT-18-01 |
| FR-18-02 | **Log contact** (`POST /candidates/{id}/contact`) on a collided candidate without a valid acknowledgement → `409`, code `needs_acknowledgement`, **nothing written** (no submittal created or touched, no `contact_logged`). | OUT-18-01 |
| FR-18-03 | **Add to shortlist** (`POST /shortlists/{sid}/items`) of a collided candidate without a valid acknowledgement → `409 needs_acknowledgement`, nothing written (no item, no `shortlist_item_added`). The existing refusals (restricted, placed, duplicate, full, withheld) come first, unchanged. | OUT-18-01 |
| FR-18-04 | **Valid acknowledgement:** form fields `acknowledge=yes` and `ack_reason`, the reason 20–500 characters after trimming. Shorter, longer or without `acknowledge=yes` → `409 needs_acknowledgement` with the problem named ("Give a reason of at least 20 characters"); the reason is never echoed in an error. | OUT-18-01 |
| FR-18-05 | With a valid acknowledgement the action runs as today (`303`), and in the same transaction one acknowledgement row is stored for the acting pod (FR Data) and one `submittal_collision_acknowledged` event is emitted (no reason). | OUT-18-01 |
| FR-18-06 | **Placed wins:** a placed candidate is refused as today (`409`, `submittal_collision_blocked` / shortlist `placed`) whether or not an acknowledgement is sent; the check order is placed → collision. | OUT-18-01 |
| FR-18-07 | **Warning UI:** the 409 answers with a fragment (`data-needs-acknowledgement`) that replaces the passive amber note: "Already submitted by another pod {age}. Pitching twice risks a double-pitch to clients." ({age}: "today", "1 day ago", "N days ago", from the newest other-pod active submittal's `created_at`, Q4), a reason box (`name="ack_reason"`, 20–500), a checkbox `acknowledge` and the same action's button. The candidate page shows the same warning up front (`data-collision-warning`) where the amber note was, so the first click can already carry the acknowledgement. | OUT-18-01 |
| FR-18-08 | **Status:** where row 17 would show `in_pool`, a collided candidate shows "**Submitted in another pod**" (`data-status="submitted_elsewhere"`) on Pool and the candidate page. Every other status keeps its precedence (hired, offer, placed, shortlisted, submitted by your pod win). | OUT-18-02 |
| FR-18-09 | **Event:** `submittal_collision_acknowledged` = `{candidate_id: ID, pod_id: POD (the acting pod), action: "log_contact" \| "shortlist_add", other_pods: COUNT}`, allowlisted in `app/core/events.py`; never the reason, never another pod's id. | OUT-18-01 |
| FR-18-10 | **/impact:** a tile for tenants configured with it (`impact_tiles` gains `"pitch"`: Silico only): "Double-pitch warnings acknowledged: N" next to "Double-pitches blocked: M" (M = `submittal_collision_blocked` events, the placement 409s), per tenant, from events since the latest `demo_reset` like the other tiles. | OUT-18-03 |
| FR-18-11 | **Erasure** deletes the candidate's acknowledgement rows (they may hold personal data in free text) and counts them in `candidate_erased.rows`; the PII scan covers `ack_reason`. | OUT-18-01 |

## Data (migration `036_submittal_acknowledgements.sql`)
`submittal_acknowledgements` (new; Q1): `id` uuid pk · `tenant_id` text FK `tenants` · `pod_id` text, composite FK `(tenant_id, pod_id)` → `pods` · `candidate_id` uuid FK `candidates` · `action` text check in (`log_contact`, `shortlist_add`) · `reason` text not null, check `char_length(btrim(reason)) between 20 and 500` · `other_pods` int · `created_at` timestamptz default now(). Index on `(candidate_id)`.
- **RLS, FORCE:** pod-scoped like `pod_notes`: `tenant_id = nullif(current_setting('app.tenant_id', true), '') and pod_id = nullif(current_setting('app.pod_id', true), '')`; no tenant → zero rows.
- **Grants:** `pragmati_app` `select, insert` (no update, no delete: append-only); `pragmati_eraser` `select, delete` (its tenant-wide `eraser_tenant` policy, as for `pod_notes`); worker, integration, guest, masker, approvers, panelists: nothing. `tests/test_eraser_role.py` and the grant tests updated.
- Retention: not activity (the submittal or shortlist item it goes with already is). Inserting a row locks nothing; erasure deletes them under the candidate lock, like `pod_notes` (no new lock rank).

## Flows
1. Pod B recruiter opens engineer X (Pod A holds an active submittal). The page shows the warning with the reason box instead of the amber note; status "Submitted in another pod".
2. Pod B presses Log contact without a reason → `409` fragment (warning + reason box); nothing written.
3. Pod B ticks "I understand", types a reason (≥ 20 chars), presses Log contact → `303` to the profile; Pod B's submittal is active with `contacted_at`; one acknowledgement row (Pod B only); one `submittal_collision_acknowledged` event; the status now reads "Submitted" (your pod).
4. Same for Add to shortlist (the shortlists picker posts with the two fields; a 409 re-shows the picker with the warning).
5. Failure: Pod A places X meanwhile → Pod B's action is `409` placed, as today, even with a valid acknowledgement.

## API contract
- `POST /candidates/{id}/contact` (form): new optional `acknowledge` (`yes`), `ack_reason` (string). `303` · `404` (unchanged) · `409` placed (unchanged) · **`409` `needs_acknowledgement`**: HTML fragment `<section data-needs-acknowledgement data-code="needs_acknowledgement">`, body never contains the reason, another pod's id or name.
- `POST /shortlists/{sid}/items` (form): same two optional fields; `303` · `404` · `409` with the refusal code (unchanged) · **`409` `needs_acknowledgement`** (the shortlists page with the warning, `data-needs-acknowledgement`).
- No new endpoint. OpenAPI `responses` of both routes list the new 409.

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input | now | Reason < 20 or > 500 after trim, whitespace only, missing `acknowledge`: `409 needs_acknowledgement` naming the problem, reason not echoed: the form is re-shown with an empty reason box (AC-18-02 wins: the reason is never in a response) |
| Duplicates | now | Log contact again by the same pod: Q2 (lean: one acknowledgement covers that pod until another pod submits again) |
| Two people at once | now | Pod A submits while Pod B's page is open: Pod B's un-acknowledged POST gets 409 (checked at POST time, not page time). Pod A places while Pod B acknowledges: placed wins (candidate lock, as today) |
| Failure and retry | now | The acknowledgement row, the action and the event commit together or not at all |
| Permissions | now | Pod-less personas (delivery lead, HR exec without a pod) never collide; acknowledgement rows readable only by their pod (FORCE RLS); guest/masker/approver/panelist roles have no grant |
| Money / time | now | {age} computed in SQL from `now() - created_at`, whole days; no clock in Python |
| Other pod withdraws/places later | n/a | Acknowledgement rows are history; nothing updates them |
| Carbon Bank | now | One pod: no collision ever, no change (proofs 01–02 unchanged) |

## Security
- The other pod stays anonymous: pages, fragments, events and the console show "another pod" only. **Known limit KL-18-01 (by design, Hoang Dec 12):** a pod sees *that* and *how long ago* another pod submitted, never which pod or client; reason: client confidentiality, a pod must not learn which client another pod is pitching to.
- The reason is free text and may hold personal data: pod-private (FORCE RLS), never in events, logs, URLs or error messages, erased with the candidate, covered by the PII scan.
- The check is server-side; the page only helps fill it in.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-18-01 | Pod B, Log contact on an engineer with Pod A's active submittal, no acknowledgement → `409`, `data-code="needs_acknowledgement"`; Pod B has no submittal; no `contact_logged` event | FR-18-01, 02 |
| AC-18-02 | Same with a 19-character reason, or without `acknowledge=yes` → `409 needs_acknowledgement`; nothing written; the reason is not in the response | FR-18-04 |
| AC-18-03 | Same with `acknowledge=yes` and a 20+ character reason → `303`; Pod B's active submittal; one acknowledgement row for Pod B; one `submittal_collision_acknowledged` with exactly the allowlisted keys and no reason | FR-18-05, 09 |
| AC-18-04 | AC-18-01..03 for Add to shortlist (`POST /shortlists/{sid}/items`) | FR-18-03..05 |
| AC-18-05 | A placed engineer: Log contact and Add to shortlist → `409` placed as today, with or without a valid acknowledgement; no acknowledgement row | FR-18-06 |
| AC-18-06 | Pod A's id and name ("pod-a", "Pod A") appear in none of Pod B's candidate page, pool rows, 409 fragments, or the console; no event property holds another pod's id | FR-18-07, Security |
| AC-18-07 | As `pragmati_app` with Pod C's context: 0 of Pod B's acknowledgement rows; with no tenant: 0 rows; guest and masker roles: permission denied | Data |
| AC-18-08 | Pool and candidate page: a collided engineer not otherwise in your pipeline shows "Submitted in another pod" (`data-status="submitted_elsewhere"`); after Pod B's acknowledged Log contact it shows "Submitted" | FR-18-08 |
| AC-18-09 | Silico `/impact`: "Double-pitch warnings acknowledged" and "Double-pitches blocked" equal direct SQL counts of the two events since the latest `demo_reset`; Carbon Bank has no such tile | FR-18-10 |
| AC-18-10 | Erasing a candidate with acknowledgement rows deletes them (`rows.submittal_acknowledgements`); the PII scan finds no planted reason text anywhere | FR-18-11 |
| AC-18-11 | Carbon Bank: Log contact and shortlist add never answer `needs_acknowledgement`; proofs 01, 02 unchanged | FR-18-01 |
| AC-18-12 | Race: Pod A logs contact after Pod B's page loaded without a warning → Pod B's plain POST gets `409 needs_acknowledgement` | Edge cases |
| AC-18-13 | Own submittal skips the ask: Pod A logs contact first; Pod B acknowledges and logs contact; Pod A's next Log contact and shortlist add → `303`, no acknowledgement row for Pod A, no new `submittal_collision_acknowledged`; Pod B's later Log contact and shortlist add → `303` without an acknowledgement, no new event. Pod A's candidate page shows the warning as information (`data-collision-warning="info"`, no reason box) and the status "Submitted" | FR-18-01, 08 |

## Decided by Hoang (Dec 12, at the INTENT + SPEC STOP)
- **Q1–Q4:** all leans accepted as drafted below.
- **At the PLAN STOP (Dec 12):** a pod with its own active submittal skips the check (FR-18-01, AC-18-13 added); the status precedence stays as FR-18-08 (your own "Submitted" wins).

## Open at the SPEC STOP (as drafted; the leans)
- **Q1. Where the reason is stored.** You asked for "on the submittal, own pod only", but `submittals` is tenant-only by design (row 03's "active in N other pods" reads other pods' rows), so a reason column there would be readable by every pod. **Lean:** the pod-scoped table above (FORCE RLS like `pod_notes`), one row per acknowledgement, linked by candidate and action. *Alt:* a column on `submittals` plus a view that blanks other pods' reasons (weaker: the app role could still read the base column).
- **Q2. How often to ask.** **Lean:** a pod's acknowledgement covers its later Log contact / shortlist adds for that candidate until another pod creates a newer active submittal (so a pod isn't asked on every contact). *Alt:* ask on every action, literally.
- **Q3. What "warnings" counts on `/impact`.** **Lean:** acknowledged warnings (the new event) only; one new event. *Alt:* also count warnings shown and abandoned, with a second event `submittal_collision_warned` on each 409.
- **Q4. The age in the warning.** **Lean:** whole days since the newest other-pod active submittal's `created_at`. *Alt:* since its latest contact (`greatest(created_at, contacted_at)`).
