# Artifact 11: Stakeholder and Power-User Validation

**Hoang Vo · Week 3 · Sun Dec 6, 2026**
Prototype: Artifact 10 (`main`, tags `clinic-v1` → `revision-1` → `revision-2`). Clinic: Sat Dec 5, with Ken as the Carbon Bank and Silico power users.

## 1. Summary

- We ran three hands-on tasks with Carbon Bank and Silico recruiters, logged 16 pieces of feedback, and **shipped two revisions by Sunday**: row 05 (fix and import a needs-review row, CL-8) and row 06 (show a pod its withdrawn submittals, CL-15). Both have automated proofs and a browser check.
- Most of the other 14 items aren't build work. Four are **questions for decision-makers** (who owns a candidate, stage visibility, the 4-hour KPI, restoring submittals after a cancel). Three **validate flows we already built**. The rest are logged for ROADMAP-02 with a reason.
- We validate with **two audiences separately**. Recruiters judge UX, speed and trust. Decision-makers judge ROI, risk and policy. We never commit to a power user, and we never ask a recruiter to settle a policy question.

## 2. Two-audience validation plan

| | **Daily recruiters** (CB recruiter, CB RecOps, Silico pod recruiters and pod leads) | **Decision-makers** (CB CISO Hoang Le, Silico CTO Jason Dang, Silico leadership, Duc Tran, Finance) |
|---|---|---|
| **What they validate** | Can I do today's job without Excel, Slack or a re-key? Is it fast? Do I trust what it shows? | Is it safe (isolation, PII, payroll lock)? Does it meet the gates (the CTO's 500 ms integration gate, and the ≥ 65% gross-margin floor from the course handout, which needs AI cost data this slice doesn't have)? What is the policy? |
| **How** | Hands-on tasks given as goals, not clicks. We watch. Mom Test questions about the last time it happened. | Evidence packs: proof scripts, isolation tests, PII scans, latency figures. Explicit decision requests with options. |
| **What we never do** | Commit to a feature, say "we can't support this", or ask them to decide ownership rules | Ask them to judge screen layout, or present a power user's request as a requirement |
| **Evidence we bring** | The running prototype with seeded bilingual data and the live event console | six proof scripts (`proof_01/02/03/05/06/07`, 0 failures), 768 tests, the live `/impact` panel, PII scan of 0, p95 figures, the SPEC known-limits list |

### Decisions that go to decision-makers, not built

| CL | Question | Owner | Options we'll bring | What the system does meanwhile |
|---|---|---|---|---|
| 10 | Does a contact "hold" a candidate, or does the first offer win? | Silico leadership / HR manager | (a) first offer wins, as today; (b) contact holds for N days; (c) submittal holds | First offer wins. The database lock can enforce whichever rule is chosen. |
| 12 | Can pods see another pod's stage (interviewed, offered)? | Silico leadership | none / stage only / stage + client | "Another pod", no stage, no pod name |
| 9 | What is the 4-hour shortlist target based on? | Silico leadership | Keep / per-role SLA / measure first | No change; query time is measured (`pool_search`), the time to find an engineer is projected |
| — | After a cancelled placement, do the other pods' submittals come back? | Silico leadership (follows CL-10) | auto-restore / restore on request / stay withdrawn | Stay withdrawn. Row 06 makes this visible; the restore path is already tested (AC-06-05b). |
| 14 | Blind CV: fields, volume, approver | Silico CTO + leadership | Scope from the clinic: name, phone, GitHub, contact details; 10–20 CVs a day | Out of scope in `CLAUDE.md`; first on the roadmap |

## 3. Hands-on tasks and Mom Test prompts (as run on Dec 5)

| # | Persona | Task (a goal, not clicks) | What we watched | Mom Test prompt |
|---|---|---|---|---|
| 1 | Carbon Bank recruiter | "Here's this morning's ITviec and LinkedIn export. Get these candidates into the system and tell me how many are new." | Do they reach for Excel? Do they understand "held for HR review"? | "When did you last import candidates from a job board? Walk me through what you did." |
| 2 | Carbon Bank RecOps | "Your candidate just accepted. Record the offer with your row on the task sheet, typo first, and show me where the hire is." (We flip the payroll lock mid-task.) | Do they trust "held" to go through without them? | "What happened the last time a hire missed the payroll cut-off?" |
| 3 | Silico recruiter | "A client needs a senior Go engineer starting next week. Find someone across all pods." | Do they find the engineer rolling off in 3 days? Is "taken" unmistakable within 2 s? | "The last time you needed an engineer urgently, where did you look first, and how long did it take?" |

**What the tasks told us** (change log rows):

- Task 1: Excel use is about **access and trust**, not missing columns (CL-5). Recruiters fix incomplete rows by calling the candidate (CL-8, shipped as row 05). Duplicates with different contact details per board are missed (CL-7, parked: larger than M, and it needs a rule change).
- Task 2: a missed payroll cut-off is common and expensive: allowance, audit fix, legal risk (CL-6). **This validates flow #2.**
- Task 3: roll-offs reach recruiters 1–2 days ahead at best, and the ERP side knows first (CL-11). **This validates flow #3.** Pods find a lost finalist only when they look (CL-15, shipped as row 06).

## 4. Iteration hypotheses (pass/fail thresholds)

Each hypothesis names its event from Artifact 12, so the pilot measures it instead of asking about it.

### Recruiters (UX, speed, trust)

| ID | Hypothesis | Measure | Pass | Fail → what we iterate next |
|---|---|---|---|---|
| H-R1 | Carbon Bank recruiters stop using Excel for intake | Share of new candidates entering via import (`import_completed.created + merged`) vs the pilot's total intake | ≥ 80% by week 2 of the pilot (R1 early signal) | Interview on CL-5 (offline access, trust); offline-tolerant upload |
| H-R2 | Recruiters fix incomplete rows in the ATS instead of a side sheet (row 05) | `import_row_fixed` ÷ `import_completed.needs_review`, within 48 h | ≥ 70% fixed, ≤ 30% discarded | Look at which fields are missing; prefill from the CV |
| H-R3 | RecOps trusts a held hire to go out by itself | Manual retries on held hires (`hire_retried` after `handoff_held`); "where is my hire" questions | 0 retries and 0 questions in one payroll cycle | Show a release time on the held row, or notify on release (prep-doc fallback) |
| H-R4 | Silico recruiters find bench engineers before they're idle | Time from `bench_rolloff_received` to the first `contact_logged` for that candidate | Median ≤ 1 business day | Push a "rolling off" digest to all pods |
| H-R5 | The multi-pod lock is unmistakable | Task: names the taken engineer within 2 s; `submittal_collision_blocked` per week | 3 of 3 participants; collisions fall week on week | Make the lock state louder (prep-doc fallback) |
| H-R6 | Pods learn about a lost finalist where they work (row 06) | Pods with N > 0 that open `/pool/withdrawn` within 2 days | ≥ 60% of affected pods | Move the signal to the candidate row in search results |

H-R6 needs a view event that doesn't exist yet (see the Artifact 12 gaps). Until then, it's measured in the next clinic by watching.

### Decision-makers (ROI, risk, policy)

| ID | Hypothesis | Owner | Measure | Pass | Fail → |
|---|---|---|---|---|---|
| H-D1 | Shared pool, no leak | CISO Hoang Le | Isolation tests and pentest; PII scan of events, logs and outbox | 0 cross-tenant or cross-pod reads; PII scan = 0 | Kill switch: that tenant's search turns off; ADR-2026-001 reopens |
| H-D2 | Silico's 500 ms gate holds at burst | CTO Jason Dang | Roll-off reply time (`proof_03`, HTTP) and `webhook_delivered.latency_ms`, p95 | ≤ 500 ms at burst volume (today, sequential runs: reply p95 19 ms (n = 23), webhook p95 20 ms (n = 23)) | B-02 burst test first; pause background jobs (R6) |
| H-D3 | Payroll stays safe | Duc Tran | Hand-offs sent inside the lock window; sends per hire | 0 in the lock; exactly 1 send per hire | Stop the HCM rollout (R8) |
| H-D4 | Carbon Bank's AM glue goes away | Finance / Carbon Bank | Unbilled AM hours scrubbing CSVs (baseline ~90 h a month) | < 10 h a month after one payroll cycle | Find which hires still go by hand (`handoff_failed`, `hire_rejected.reason`) |
| H-D5 | The decisions above unblock work, not add it | Silico leadership | CL-10, CL-12 and the restore rule decided | Decided within 2 weeks | Keep the safe default; re-raise at the renewal review |

## 5. Clinic change log and revisions shipped

Full log: [`docs/clinic/2026-12-05-clinic-change-log.md`](../clinic/2026-12-05-clinic-change-log.md) (16 rows).

| Outcome | Rows |
|---|---|
| **Shipped by Sunday** | CL-8 → row 05 (`revision-1`), CL-15 → row 06 (`revision-2`) |
| Validates a built flow | CL-6 (flow #2), CL-11 (flow #3), CL-13 (show a contact straight away) |
| Decision-maker question | CL-9, CL-10, CL-12, and the restore after a cancel |
| Roadmap (ROADMAP-02 Parked, in order) | CL-14 blind CV, CL-7 "possibly the same person", CL-4 internal transfers, CL-5 offline and trust, CL-3 offer revisions, CL-1, CL-2 |
| Acknowledged, not pursued | CL-16 (low business impact) |

**Why these two shipped:** each has direct clinic evidence, is small, and contradicts no stakeholder. Neither needs a policy decision.

| Revision | What changed | Proof |
|---|---|---|
| Row 05 · `revision-1` | The uploading pod edits a needs-review row and imports it through the same dedupe. A match with the hidden candidate is only "held for HR review". | `proof_05.sh` 27/0; SPEC-05; KL-05-01 → B-01 |
| Row 06 · `revision-2` | Pool shows "N of your pod's submittals were withdrawn in the last 14 days → view"; the list shows each one with "Withdrawn when another pod placed this candidate". Read-only, no migration, no other pod named. | `proof_06.sh` 34/0; 22 tests including 3 mutation checks; query 285 ms → 2.6 ms on a loaded DB; browser check H-06-005-1 pass |

**What we learned while building row 06** (recorded, not hidden):

- `submittals` are tenant-scoped in the database by design, because "active in N other pods" needs it. Pod scoping for the banner is enforced in the query (KL-06-02). `CLAUDE.md` and the README now list which tables the database scopes by pod.
- The app and worker roles can still update or delete `events` (B-11). Nothing in the code does, so a `REVOKE` is safe; it's scheduled after the freeze.
- After a cancelled placement, other pods' submittals stay withdrawn (CL-10 pending). The banner now makes that visible, which is a question for leadership, not a bug.
- Indirect Python packages weren't pinned (B-13), although `CLAUDE.md` says to pin every package. We found it through a test warning from FastAPI's own code, then pinned all 28 installed packages in `constraints.txt`, frozen from the running image so no version changed. After a rebuild the installed set diffs identical to the file, and the tests and proof scripts pass. The warning itself remains: it comes from the pinned versions, and we chose not to upgrade on submission day.

## 6. What we iterate next

1. **Measure before building:** add the two missing view events (Artifact 12, gaps) so H-R6 and H-R2 are measured in the pilot, not guessed.
2. **Decision-maker session:** CL-10 and CL-12 with Silico leadership, each with the options in section 2.
3. **Next build, if leadership agrees:** CL-14 blind CV (needs a `CLAUDE.md` scope change and its own SPEC), then B-02 burst-load test for H-D2.
