# Bench Scout 2.0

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
