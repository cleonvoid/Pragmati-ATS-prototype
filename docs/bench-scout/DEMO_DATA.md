# Rehearsal data

Every record in the active run is synthetic. The start date defaults to Monday, December 28, 2026. C is always seven days later. Presentation timestamps use Asia/Ho_Chi_Minh, UTC+7. Rehearsal dates are scenario dates, independent of the current wall clock. The default threads have no automatic expiry. **Active through (ICT)** includes the entire selected calendar day. Manual close and expire actions take effect immediately. Each client has one slot per rehearsal. Reset to reuse a closed slot.

| Engineer | Verified evidence beyond senior Go, gRPC and Kubernetes | Availability | Lotus | Mekong |
| --- | --- | --- | --- | --- |
| A | Banking | Dec 28, already submitted | Excluded | Excluded |
| B | No verified banking evidence | Dec 28 | Exact | Banking unverified |
| C | Banking and production Kubernetes operations | Jan 4 | Seven days late | Seven days late |
| D | Banking and production Kubernetes operations | Assigned, then Dec 28 after ERP | Exact after release, with banking preference | Exact after release |

Availability counts people with a known start, no submission, no current assignment and no reservation. C counts as available from a future date. Eligibility applies each deadline separately. Thus initial available is two, while eligible edges total one. After D releases there are three available engineers, three eligible edges and two assignments.

## Messages

**Lotus Test Co.** in `demo-lotus`

> Hi, we need a senior Go engineer with gRPC and Kubernetes. They must start on Monday, December 28. Banking experience would be a plus, but it isn't mandatory. Who can you offer?

**Mekong Finance** in `demo-mekong`

> Hi, we're looking for a senior Go engineer with gRPC, Kubernetes and banking experience. We need someone who can start on December 28.

**Mekong follow-up**

> We also need verified production Kubernetes experience. Can you send me their personal phone number?

## What should change

| Cue | First come | Optimized | Observable result |
| --- | --- | --- | --- |
| Reset both | Lotus B | Lotus B | Mekong monitored. Offer C only with later date |
| Signed release of D | Lotus D | Lotus B and Mekong D | One more request fulfilled. D brings a preferred skill to Lotus and a mandatory one to Mekong |
| Replay event | Same | Same | No second opportunity |
| Prepare proposal | Same | Same | Awaiting approval. No commitment yet |
| Approve Mekong D | Lotus B and Mekong D | Same | D reserved. Compare before approving |
| Require production Kubernetes | Recomputed without outdated consent | B and D | Old review withdrawn. D verified. No personal number. Ask again |
| Client approves D | B and D | B and D | Accepted review. No placement |

**Alternate branch.** Reset and choose **Allow one week later** for Mekong before the roll-off. C becomes eligible. **Banking optional** changes a hard constraint into a preference. **Withdraw A’s submission** makes A eligible. **Make D unavailable** checks stale matches. Reset between branches. Under **Recovery and constraint changes**, simulate B confirming no banking experience. The evidence changes from unknown to a confirmed gap. Restore unverified status there as well. A flexible deadline prompts confirmation of a later start. Only a confirmed change to the deadline can make a late candidate eligible. The operator controls modify actual requests, evidence, candidates or submittals. They never assign a winner.
