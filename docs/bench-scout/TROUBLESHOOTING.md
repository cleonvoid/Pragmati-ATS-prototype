# Recover without derailing the pitch

| What you see | Do this |
| --- | --- |
| Dot cannot open 127.0.0.1 | Confirm a local task is using the presentation Mac. Cloud loopback is a different machine. Use the operator and label it a local rehearsal |
| Dot has not spoken | Say “Check what changed and continue your pending work.” Read the pending queue on the desk. The board and monitor do not depend on Dot being awake |
| Mail delayed or Gmail unavailable | Use the exact synthetic messages in [the dataset](DEMO_DATA.md). Read the sent thread before retrying. Never mark a message sent just because a review exists |
| No ERP event after a few seconds | Check `bash scripts/scout.sh health`, then `bash scripts/scout.sh up`. Click Release D via ERP again. A 303 is just the simulator redirect. Look for an actual availability event |
| Simulator or worker stays down | Under Recovery choose **Simulate D locally without ERP**. Say “This is a local availability input. The same matcher is running.” The activity should identify the synthetic input |
| Two releases appear to do nothing | The simulator reuses the event ID. Replays are deduplicated. If you made D unavailable after the release, reset before demonstrating a new ERP event |
| Board reports stale sync | Check [health](http://127.0.0.1:8010/healthz). Reopen the board after signing in if needed. Use **Recalculate** only when explaining that the check is manual |
| Board holds at 1 / 2 | Check for the First come selection, reservations, a changed deadline, rejection or an unavailable engineer. Click a card. Inspect both matrices before changing anything |
| Both plans show 2 / 2 | A reservation may already protect D or a requirement changed. Reset and compare immediately after D rolls off, before approving |
| Draft invalid or stale page | Refresh the desk. Check the current recipient, requirements, evidence and approval. Regenerate and seek new consent. A failed issuance is never permission to send |
| Board says Sign in again | Reload the operator tab and choose **Enter as demo recruiter**. Scout has its own session. Refresh the audience tab |
| Accepted engineer now needs review | Keep the reservation while clarifying eligibility. Only after recruiter confirmation, use **Release hold and reopen request** on the desk to resume matching. Do not reset the rehearsal |
| Clipboard access is off | Keep the handoff private. Press Command+C on the selected text and let the intended volunteer use a separate private window on the same Mac |
| The reviewer sees Decision recorded | The decision was saved. Check the desk. The first decision is final and the original review link closes on reconciliation. Refreshing the receipt does not resubmit the decision |
| The guest pressed Send twice and saw an expired link | Keep the guest window private. Refresh the recruiter desk and check the current request status and proposal history. On the audience board, **View all** shows the **Client accepted** or **Client declined** event for the client. An expired link alone does not confirm a decision. If the result is unclear, leave it pending. Do not retry |
| Rejection control is missing | A draft or approved proposal has no issued review yet. Withdraw an unused draft. Record rejection is available for issued reviews and confirmed sends |
| Client slot is closed | Preserve anything you still need before resetting. One slot per client is available in each run |
| Custom guest host reports unavailable | Check the HTTPS scheme, the preserved Host and the single trusted gateway address in SCOUT_PROXY_IP. Switch to same-device review if not verified |
| Lost or expired review | Do not retrieve tokens from storage. Withdraw the old proposal if still active. Prepare a fresh one, obtain consent again and issue once. A reset invalidates old reviews |
| Volunteer sees a localhost link on their phone | Use the presenter Mac with a private window. Remote links require a preconfigured HTTPS guest gateway. Never expose the complete local ATS |
| Launcher reports a name conflict | Scout only replaces stopped rehearsal containers with the expected project and demo labels. Leave other containers intact. Confirm the running project and name with the operator |
| Incomplete ATS roles | The launcher preserves existing shared roles. Complete the repository’s local initialization before retrying |
| Local app cannot start | Confirm Docker is running, port 8010 is free, the local Compose image and DB roles exist, and the launch command runs in the repo. Use `bash scripts/scout.sh restart` after a code or environment change |
| Need to stop | Use `bash scripts/scout.sh stop`. Pause any Dot schedule. Do not wipe volumes, reset unrelated records, or publish the dev server |

## Thirty-second fallback

Say “I’m using synthetic inputs on this laptop. The matching and privacy checks are live.” Show the initial board, release D using the simulator or labelled local control, switch between the two strategies, and make the production Kubernetes request. Show the approval count. If there is no volunteer, leave the proposal awaiting approval. Never narrate an email, guest acceptance or Dot action that did not occur.

## Decision support

- **Board does not change.** Use the same local browser profile, sign-in and 127.0.0.1 host. Select Show on board or run a challenge. Merely calculating a desk preview keeps it private. Reload both tabs after a service restart. A separate browser profile intentionally sees a different stage.
- **Stale preview.** Recalculate, or Return to live and start again. After a reset, expiry or restart create a new preview. Dismiss a stale feedback review, refresh status and preview again before requesting fresh consent.
- **No optimization gain.** Compare immediately after the signed D release, before approvals or deadline changes. Check the activity rail for ERP and make sure neither assignment is reserved. Return to live does not change any requirements. Reset both requests starts a fresh synthetic run and retires outstanding reviews.
- **Dot cannot reach the local browser.** Say you are running the manual simulation. Use the desk and projector controls yourself. Do not substitute another profile, email or a public tunnel. The same prompts and computations work locally.
- **A question is ambiguous or unsupported.** Ask for the client, full date, skill or evidence. Use Insufficient data when the records cannot establish the answer. Never infer staffing cost, identity, availability or a placement from a recommendation.
