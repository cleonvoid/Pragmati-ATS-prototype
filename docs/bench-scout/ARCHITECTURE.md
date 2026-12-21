# Bench Scout 2.1

The vertical slice runs behind a separate local entry point in the existing ATS repository. It uses the installed FastAPI, Jinja, psycopg and PostgreSQL stack. No dependency, database migration, model provider, frontend build, normal app router or production configuration was added or changed.

```text
Synthetic inbox or authorized mail → Dot on the connected Mac
                                        │ local browser
Presenter → operator ──────────────── recruiter desk
    │                                   │
    └→ Bench ERP simulator              │ signed recruiter session
          │ HMAC + idempotency key      ▼
      /v1/erp/events → outbox → ATS worker → candidates / submittals
                                               │
                                     monitor + request ledger
                                      │         │           │
                             pending queue    allocator    board
                                      │
                        reviewed draft → explicit consent
                                      │
                    masked shortlist + one-time handoff
                                      │
                        intended guest → decision → monitor
```

## Boundaries

- Dot understands messages, maintains two threads, asks about ambiguity and acceptable concessions, explains recommendations and requests a decision. A browser session on the authorized machine is the interface. External notifications and mail delivery depend on the user's actual account and actions.
- `app/scout/main.py` runs only with an explicit demo flag, outside production, against the dedicated rehearsal database or test database. The signed demo seat uses the existing authorized recruiter persona with a dedicated Scout cookie scoped to `/scout`. Opening Scout leaves the main ATS recruiter selection intact. PostgreSQL enforces tenant and pod visibility under `tenant_tx`. The synthetic persona picker is a development convenience, unsuitable for public access. The production app does not import this router.
- `scenario.py` uses the existing seed helpers for four synthetic candidates. Only the current run's four references are considered. The simulator side registers D under a run-specific reference. Old callbacks cannot release D in a new run. The standard independent simulator signer, inbound verification, outbox, worker and availability handler do the release.
- `ledger.py` stores the versioned state in a reserved pod-level note with no candidate attached. The note contains request, original synthetic conversation, history, evaluations, pending opportunities, proposal versions and safe activity. It is a small rehearsal aggregate under existing FORCE RLS, with a transaction advisory lock serializing writers. Its run and client slot form the request key. A reset replaces that run's ledger and revokes review links. Old anonymous ATS rows and standard audit events remain, so reruns grow the dedicated DB. It is not a production event store.
- The app lifespan monitor reconciles ATS snapshots and authorized guest outcomes about every 400 ms even if every tab closes. It writes only on change. It can recover after a restart by rereading the current state. Interim changes that both happen and reverse between observations can be missed. The board polls an allowlisted projection every 750 ms. Monitoring health reflects the last successful check. The wire carries no review URL, message, recipient, candidate ID or CV. The operator's ERP status checks simulator liveness, not successful delivery.
- `matching.py` checks minimum level, all mandatory evidence, known availability, latest approved date, active submissions, holds and prior rejections. Missing evidence differs from a confirmed gap. An alternative lists exact concessions and supporting evidence. The client must confirm any relaxation. No phased staffing is offered because capacity is one full-time assignment.
- The first-come algorithm uses request creation order, most verified preferences, then alphabetical alias. The exact optimizer uses dynamic programming over request index and a bit mask of occupied engineers. It maximizes headcount, then total verified preferences, then stable assignment order with empty slots last. Cost grows exponentially in pool size, appropriate for four engineers. Both strategies take the same eligible edges. Approved, issued and accepted reservations stay fixed. An ineligible accepted engineer stays reserved and drops out of coverage. The request shows **Needs review**. Eligibility returning restores the same acceptance. Explicit recruiter confirmation can instead release the reservation and reopen the request while preserving the accepted proposal in history. Stale issued reviews are retired before a single round of match notifications. Drafts do not reserve anyone.
- `workflow.py` binds the conversation, revision, proposal, alias, exact recipient and body, verified evidence, masked profile digest and review origin. An explicit recruiter confirmation records authorization. A changed draft or client reply requires fresh consent. Issuance revalidates the current evidence under the candidate lock, calls existing shortlist and masking rules and creates one signed 24-hour guest link. The token is returned only at handoff. Only its hash is persisted. The external mailbox is a human-controlled boundary, so delivery is separately attested. No placement operation is exposed.
- Scout reuses the ATS guest list, profile and link pages. Its decision handler in `review.py` runs the standard signed-link check, validation and decision write under the guest role. The existing link row lock protects the read and write, so only the first decision is stored. The handler clears the guest cookie. After the guest transaction commits, Scout reconciles the decision and revokes the link before replying. If reconciliation fails, the monitor retries it and a second decision is still refused. A successful browser POST redirects to a separate, data-free confirmation instead of reloading the revoked profile. The confirmation uses an hour-long, path-scoped display flag that provides no authorization. Successful JSON submissions keep the original ATS status and response body. The HTTPS guest host preserves separate Secure cookies for clearing the session and displaying the receipt. Rejection records the reason and reopens matching. Acceptance reserves capacity without confirming a hire. Stale issued reviews are withdrawn. A stale page, duplicate approval or repeated issuance is refused. Lock order remains shortlist, guest link, candidate, submittal.

See [the rehearsed dataset](DEMO_DATA.md), [Dot setup](DOT_SETUP.md) and [test evidence](ACCEPTANCE_TESTS.md).

## Decision support in 2.1

The monitor, ledger, polling interval, signed seat, guest boundaries, simulator and allocation objective are unchanged. All routes below use the same recruiter dependency and same-origin POST check. Only active requests and allowlisted roster attributes from the rehearsal ledger enter the simulations. Only anonymous, controlled descriptions and calculations reach the board.

- **Why optimized wins** is an additive `plan.impact` projection in `GET /scout/state`. It includes coverage before and after, percentage points, gained and remaining request keys, changed assignments, preference difference and verified decisive constraints. The swap explanation requires exactly one unmet skill on the reverse edge, with no other blocker or delay. With equal counts it reports an actual preference gain or remains neutral. Empty denominators have no percentage.
- **What if?** uses `decisions.py` to copy the target, recalculate via `matching.allocate` and compare all eligible edges and optimized assignments. Minima come from every actual future availability boundary, including non-preset dates. It tries a date alone, each single required skill moved to preferred, and each in combination. It distinguishes increased coverage from a reshuffle and removes options dominated by waiting alone. Hard commitments, holds and clarification gates stay in place. A clarification is unsent local text.
- **Feedback** takes structured fields from Dot or manual controls. No message interpreter or separate model runs on the server. The current run, client slot, revision and source category identify the feedback context. Only changed fields, their controlled before/after values and the source label enter history. Raw mail, excerpts and audience questions are deliberately omitted. Ambiguity or a no-op disables confirmation. A confirmed change supersedes the target's outstanding draft, approval or review. Its preview models that withdrawal, unlike a general what-if. Accepted holds cannot be edited. Under the ledger advisory lock, lock existing reviews then candidates, refresh, revalidate revision, roster and impact, retire superseded consent and rematch atomically. Replay returns the prior result while the session review remains current. New proposals and sharing always have separate actions.
- **Challenge Dot** replays at most 20 structured steps against copies. New delays replace prior delays relative to live. Request edits and availability assumptions accumulate. Explanatory queries, first-pick and swap comparisons apply to the current view only. Earlier availability can be assumed only for an unreserved, free engineer with a known later date and no active submission. A disruption cannot release a reservation. Recovery must increase matches and restore lost requests. The biggest skill gap counts missing or unverified required skills on unblocked, on-time edges. Criticality tests each single absence including ties.
- **Session isolation** uses an HTTP-only, strict, Scout-path presentation cookie paired with the existing recruiter session. It grants no authority. Only tabs sharing the same local profile, host and session see the same stage. In-memory state in the single app process is capped at 128 sessions, expires after 15 minutes without a stage or review operation, and is invalidated by a new run or restart. The business version is checked on every step. A changed version hides results until recalculation, even for unrelated activity. A stale review needs a new preview and confirmation. No preview writes an event or invokes a webhook.

### Browser operations and JSON examples

The desk fills current version, run, revision and private review references itself. Do not copy these fields into chat. Each example shows the structured business portion of a POST.

| Endpoint | Body or form fields |
| --- | --- |
| /scout/preview | `{"key":"mekong","days":5}` returns current and projected eligibility, matches, blockers, options and presets. Use just the key for the initial comparison |
| /scout/preview | `{"key":"lotus","start":"2027-01-04","skills":{"Banking":"required"}}` combines changes. Use required, preferred or remove on supported skills, leaving at least one required skill |
| /scout/challenge | Send current integer version, action start, source Manual or Dot-guided, and question `{"kind":"unavailable","alias":"D"}` |
| /scout/challenge | For action follow use `{"kind":"change","patch":{"key":"mekong","days":7}}` or `{"kind":"change","patch":{"key":"both","skills":{"Banking":"required"}}}`. Actions undo, clear and recalculate take no question |
| /scout/challenge | Other question kinds are earlier (alias and date), why (alias and key), compare, minimum, priority (each with key), critical, optimize, reverse, bottleneck, unsupported and privacy (protection identity, conflict, link or send) |
| /scout/requirements/preview | Current run and revision, source, message category, `patch` such as `{"key":"mekong","skills":{"Production Kubernetes":"required"}}`, `protected` such as `["Phone"]`, and `ambiguous` such as `["Start date"]` |
| /scout/requirements/confirm | Current session review reference and boolean confirmed set to true only after explicit confirmation |
| /scout/requirements/discard | Current review reference only. Editing discards the active review before preparing another |

The browser is the integration surface. No external Dot webhook, shared cloud tab, mailbox automation or free-form API is assumed. A date is an ICT calendar day in YYYY-MM-DD. Relative offsets are integers up to 3,650 days either way. For supported English and Vietnamese examples see [audience challenges](AUDIENCE_CHALLENGES.md).
