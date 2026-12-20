# Verification record · 20 December 2026

Ran from the existing checkout on `hackathon-base`. The selected pytest run used `pragmati_test` in Docker. No mailbox, live model or hosted deployment was used. The local rehearsal ran separately against `pragmati_scout`.

**Final combined result** — 625 passed, 1 warning in 129.82s (0:02:09). This includes 44 Scout cases and 581 existing cases. The warning is an upstream FastAPI OpenTelemetry deprecation. This was a selected regression run. The full repository suite and hosted proof scripts were not run.

```bash
docker compose -p ats-fullapp exec -T app pytest \
  tests/test_bench_scout.py \
  tests/test_shortlists.py \
  tests/test_cv_text_paths.py \
  tests/test_delivery_lead.py \
  tests/test_design_system.py \
  tests/test_white_label_terms.py \
  tests/test_no_core_branching.py \
  tests/test_access_log.py \
  tests/test_guest_links.py \
  tests/test_erp_events_inbound.py \
  tests/test_bench_erp_sim.py \
  tests/test_placement_lock.py \
  tests/test_lock_order.py \
  tests/test_shared_pool_web.py \
  tests/test_guest_role.py \
  tests/test_tenant_guard.py \
  tests/test_pod_guard.py -o addopts='' -q --tb=line --show-capture=no
```

| # | Check | Evidence in tests/test_bench_scout.py | Result |
| --- | --- | --- | --- |
| 1 | Required gap excludes | constraints | Pass |
| 2 | Preferred banking absent stays eligible | constraints | Pass |
| 3 | Unknown experience is distinct from missing | unverified_is_not_negative_evidence | Pass |
| 4 | Submitted engineer excluded | constraints, synthetic_presentation_and_metrics | Pass |
| 5 | Late start is an alternative only | constraints, synthetic_presentation_and_metrics | Pass |
| 6 | Release triggers rematch | live_erp_worker_and_replay, browser run | Pass |
| 7 | Replay creates no duplicate opportunity | live_erp_worker_and_replay | Pass |
| 8 | Feedback invalidates the old proposal | main_demo_privacy_and_acceptance | Pass |
| 9 | Confirmed later date unlocks C | relax_then_change_required_evidence, browser run | Pass |
| 10 | Both requests fulfilled after optimization | maximize_coverage_first_then_preferences_and_preserve_commitments | Pass |
| 11 | Accepted and pending holds preserved | two_review_links_keep_lock_order, main_demo_privacy_and_acceptance | Pass |
| 12 | No double allocation or duplicate issuance | maximize_coverage_first_then_preferences_and_preserve_commitments, concurrent_issue_cannot_release_twice | Pass |
| 13 | Signed-out, wrong tenant, wrong pod and production denied | pod_tenant_guards_and_production_gate | Pass |
| 14 | No candidate identities, contacts or private URLs on projection | synthetic_presentation_and_metrics | Pass |
| 15 | Private handoff needs explicit approval | approval_bound_and_one_time | Pass |
| 16 | Recipient, body or review origin changes invalidate authorization | approval_bound_and_one_time, guest_origin_is_guest_only_and_approval_depends_on_origin | Pass |
| 17 | Only the intended proposal becomes accepted | main_demo_privacy_and_acceptance | Pass |
| 18 | Reset repeatable, obsolete review revoked | rejection_and_reset, old_guest_link_and_session_isolation_after_reset | Pass |
| 19 | Metrics and queue reflect backend | synthetic_presentation_and_metrics, local_fallback_queue_and_change_cursor | Pass |
| 20 | Main scenario through anonymous guest acceptance | live_erp_worker_and_replay | Pass locally |

The end-to-end test sends a real HTTP simulator request twice, exercises the signed callback and outbox worker, prepares a proposal, authorizes the test handoff, changes requirements, obtains fresh test consent and submits the decision using a separate synthetic guest client. Tests never email a reviewer. Further coverage includes unknown dates, minimum seniority, stale availability, changing verified evidence, untrusted reply escaping, empty results, guest rejection, and disconnected ERP fallback.

## First review · eight regression cases

Six new cases failed on the original build. All eight added cases now pass in the combined run.

- For both approval and rejection, submit the guest HTML form and force the monitor to close the review before following the redirect. The receipt and a refresh return **Decision recorded** without profile data. A fresh submission without the cleared cookie returns 401. Reusing the original link returns 410.
- Block manual rejection of a draft and of a recruiter-approved proposal before handoff. Verify the control appears once a review has been issued.
- For closed and expired requests, show reset guidance and refuse a stale add action. Verify the expiry boundary at midnight in Vietnam.
- Simulate confirmed missing banking experience and distinguish it from unverified experience. A flexible start date prompts confirmation. Only a confirmed date change unlocks the later engineer.
- Connect to Uvicorn over loopback TCP and verify forwarded HTTPS handling with trusted and untrusted source addresses. Recruiter routes stay unavailable on the guest hostname.

## Second review · fourteen more regression cases

- **Reservation recovery.** An accepted engineer who becomes ineligible stays reserved, appears as **Needs review** and stops counting towards coverage. A recruiter can explicitly release that hold. Stale and unconfirmed actions fail. If eligibility returns first, the same acceptance becomes valid again. Restarting repairs persisted inconsistent status and duplicate pending entries.
- **One final decision.** The concurrency test held the link row and used PostgreSQL blocking reports to observe two waiting guest transactions. The original code returned two successful responses. The revised route returns one 201 and one 410 with exactly one stored decision. Both HTML outcomes update before redirect in the normal path. A separate test delays reconciliation and verifies the first committed choice remains final.
- **Allocation and activity.** With A returning and D becoming unavailable in one check, the old version announced the same match twice. Now there is one notification and one pending opportunity. An unsent, unapproved draft that becomes stale is identified as a superseded draft.
- **Browser boundaries.** Tested a separate recruiter cookie, sign-in recovery, non-clickable local handoff, escaped error text, return to the originating view, early refusal headers and route-only logs. Extended the existing custom-host test to check two independent Secure cookies and a refreshable receipt.
- **Startup.** Mocked missing, complete and partial role sets. Ran a real local Scout restart followed by another start with the existing data intact and both health indicators true. Five additional shell checks used a Docker stub to simulate running, stopped, foreign and paused containers. No real container crash or empty-cluster setup was forced.

## Follow-up check · duplicate form submissions

The follow-up Scout run passed all 44 cases in 20.83 seconds with one upstream deprecation warning. The local monitor and ERP simulator both reported healthy. The application code was unchanged.

In a separate check on `pragmati_test`, two copies of the same HTML form were queued on the review link lock. This was tested for approval and rejection. Both runs produced one redirect to the receipt and one HTTP 410 response. The receipt remained readable, exactly one decision was stored and the request ended in **Accepted** for approval or **Monitoring** for rejection. The order in which a browser displays concurrent responses was not tested. A volunteer can see an expired-link message after a double-click. Ask them to press **Send** once and wait. See [the recovery steps](TROUBLESHOOTING.md).

## Browser inspection

- Used the in-app browser to enter the isolated rehearsal, observe 1 / 2, release D through the real simulator, watch automatic 2 / 2, select First come, switch back, and inspect the Mekong evidence dialog.
- Prepared the Mekong draft, applied the production Kubernetes and phone challenge and checked the revised private wording. Verified the one-week extension separately and restored the opening scene. Observed saved state across a local restart.
- Inspected 1440×900, 1920×1080, 1280×720 and 390×844. Tightened spacing after the first two projector views overflowed. Checked the projectors again for no page overflow. The phone stacks the pairs vertically without horizontal page scrolling. The activity rail can scroll independently.
- Following the review, checked the operator’s recovery controls and the opening 1 / 2 state in a fresh tab after a restart without resetting the rehearsal.
- Inspected an isolated synthetic hold preview at 1280×720. The board showed 1 / 2, amber **Needs review**, an explicit Engineer D hold, and **Unavailable** in the details. The live local tabs were checked separately after re-entering as the demo recruiter.
- Early tests exposed a guest-link lock order bug and a simulator registration side effect. Both were fixed before the final combined run. Existing route checks were left intact.

## External and operator checks

1. Live Dot was unavailable to this session. Confirm the actual workspace can delegate a local task, read the desk and follow the role. Scheduling, proactive delivery and response speed remain account-dependent. No direct push is implemented.
2. No email was read, drafted in a mailbox or sent. The role and desk gate the intended workflow. The app cannot enforce the behavior of a separate mail client. Confirm authorization, recipient, message, thread and sent status before recording a live delivery.
3. The guest-only origin was tested in-process and forwarded headers were tested against a local Uvicorn server. No real reverse proxy, phone, public TLS session or external guest email was tested. Default loopback reviews work on the demo computer only.
4. The persona picker, two client slots, fixed skill vocabulary and four-profile scope are deliberate synthetic limits. Reset rotates the references and retains prior synthetic ATS audit rows. Do not load real people or live client conversations.
5. Browser interaction covered the presentation, desk and operator. Automated clients exercised the final approval and guest decision, including the HTML form redirect. Rehearse with the volunteer and actual projector before going on stage.
