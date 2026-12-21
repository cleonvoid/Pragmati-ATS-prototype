# Connect Dot to Bench Scout

## Update an existing Dot for 2.1

1. Start Scout using the [local runbook](DEMO_RUNBOOK.md). In the same browser profile open the operator, desk and board using **127.0.0.1** for each. Enter as demo recruiter once. Keep the first two tabs private.
2. In your existing Dot conversation paste the entire plain text of [DOT_UPDATE_2_1.md](DOT_UPDATE_2_1.md) as additional standing instructions. Keep your existing role and permissions. If you maintain the role manually, append the same block at the end. No new account, API key, plugin or webhook is required by Scout.
3. Ask “Use the connected Mac's local Bench Scout desk. Read both requests and compare the allocation counts. Do not write, contact anyone or open links.” After a default reset expect 1/2 for each strategy. Then ask “Show the minimum concession for Mekong on the board, then return to live.” Watch the board for the +7 result and its removal. Check that requests have not changed.
4. If the desktop task cannot share the authorized profile or access loopback, keep **Manual** selected and operate locally. The speaker can still ask Dot to interpret synthetic examples. Describe exactly which parts ran. The source selector is an operator-declared label. There is no native Dot identity or callback.

| Intent | Desk control | Result |
| --- | --- | --- |
| Why optimized wins | Refresh status | Counts, assignments, verified explanation above the queue |
| Compare delays, minimum concession | What if? | Date-only table, best useful concession, separate trade-offs |
| One custom projection | Days or date plus optional skill, Calculate preview | Eligibility and assignment changes. Show on board publishes only the controlled summary |
| Ask for flexibility | Prepare clarification | Local unsent text for the selected scenario, or the recommendation when no change is selected |
| Interpret feedback | Review client feedback, Preview changes | Private diff. Edit proposal or Dismiss cancels the review. Confirm changes requires a separate human decision |
| Audience question | Challenge Dot, Custom challenge | Select the category. Run challenge starts a chain. Follow up preserves scenario assumptions. Return to live clears it |

The integration uses the existing authorized browser. The [structured contracts](ARCHITECTURE.md#decision-support-in-21) are provided for maintenance. Dot never needs cookie values, form identifiers or a terminal.

## What is verified

The repository on `hackathon-base` has a browser workflow for a recruiter, signed ERP callbacks and guest reviews. Its older rehearsal notes refer to a cloud browser agent. There is no native Dot callback, mailbox listener or Dot API client in the branch. This app supplies a focused browser desk and a persistent opportunity queue.

[OpenAI’s Dot setup guide](https://help.openai.com/en/articles/20001530-getting-started-with-your-dot) describes the cloud browser, optional local computer tasks, recurring work and access by account. [OpenAI’s permissions guide](https://help.openai.com/en/articles/20001529-dots-privacy-security-and-safety-faqs) describes shared plugin connections and custom rules. Access depends on the account. This build session exposed Gmail tools and a local browser, but no active Dot browser. No mailbox was accessed. A direct ATS wake-up API has not been verified.

## Before the show

1. Run `bash scripts/scout.sh up` from the repository. Open [the operator](http://127.0.0.1:8010/scout/operator), choose **Enter as demo recruiter**, then **Reset both requests**. Check the simulator indicator. Keep that tab private.
2. Open [Dots](https://chatgpt.com/dots) in your eligible workspace. Check that the dot is available and active. Use the desktop app on the presentation Mac if choosing to allow local computer access. This grants broader access to that computer. Use your approved demo environment. A cloud browser's loopback points to its own machine.
3. Paste [DOT_ROLE.md](DOT_ROLE.md) or [DOT_ROLE_SHORT.md](DOT_ROLE_SHORT.md) into the Dot conversation. Give it the desk URL and ask it to use the connected Mac's local browser. Do not give it a credential, bearer link or server shell. If access fails, use the manual fallback below.
4. Optionally connect the demo Gmail account through ChatGPT Plugins and confirm the account visible to Dot. Grant only the operations you intend to use. Limit the role to synthetic threads and keep sends under explicit approval. Avoid starting an inbox task against a personal mailbox. For local rehearsal leave mail off.
5. Run the read-only check below. Expect Lotus → B, Mekong monitored, C seven days late, A already submitted and D assigned. If Dot cannot report this accurately from the desk, use the local operator. Never project the desk or mailbox.
6. For recurring checks, ask Dot to check the desk on an available schedule, and inspect the saved instructions, next time and task history in Scheduled or Activity. Do not rely on a scheduled run during a three-minute pitch. Pause any rehearsal schedule afterward. The ATS monitors independently while the app is up.

> On my connected Mac, read the Bench Scout desk. Tell me which requests are still open, what blocks each engineer, and the two allocation counts. Do not write, send or open a review.

## Operations

| Task | Browser operation |
| --- | --- |
| Open requests, eligible engineers, alternatives, trade-offs | Refresh status and read both matrices and the allocation comparison |
| Record an email | Start with empty demo slots and use Record [client] request. Include the safe conversation reference |
| Review or change requirements | Check history, then Review client feedback and Preview changes |
| Flag ambiguity or stop tracking | Await clarification, Close request or Expire request |
| Check new work | Pending opportunities and Activity. Mark reviewed consumes just that item |
| Propose | Prepare proposal or Revise draft with the selected introduction and reviewer |
| Bind consent | After explicit recruiter approval only, check consent and Record approval |
| Private handoff | Human recruiter uses Issue private review once and follows the handoff instructions |
| Check outcomes | Refresh status. Guest accept or reject is read from the ATS. External delivery confirmation is a separate action. Manual rejection is available only after a review is issued or delivery is recorded |
| Recover | Withdraw a pending proposal only when authorized, recheck the allocation and ask for fresh approval. For a hold marked **Needs review**, leave the release and reopening decision to the recruiter |

The anonymous projection is also available to the signed-in recruiter at `GET /scout/state?since=N`. The cursor filters event sequence numbers in the active run. Restart at zero after a reset. Internal proposal handles and form fields are managed by the browser. The app does not authenticate a separate Dot identity. Entered actions use recruiter authority.

## Manual fallback

> Check what changed and continue your pending work.

That sentence prompts a check. It is not an event push. If Dot cannot reach the Mac at all, read the board summary into the conversation or run the operator locally and label it a synthetic rehearsal. The board's Dot briefing is computed guidance for the conversation. It never asserts that Dot ran.

## Optional external handoff

Default guest links are loopback-only. Use **Copy private review link** and a separate private window on the demo Mac for the volunteer. A remote reviewer needs an already provisioned, trusted HTTPS guest gateway serving this rehearsal database. No gateway is deployed by these scripts. **Never publish the recruiter app or simulator.**

A gateway must forward only `/g/`, `/guest`, `/guest/`, `/static/` and the guest POST under `/v1/shortlists/`. Preserve the public Host, pass the trusted HTTPS scheme, bypass caches, suppress raw path and query logging at every hop, and disable preview crawlers. Deny all other paths before proxying. Use fresh non-placeholder signing and database secrets through your normal secure environment setup. Keep the guest host separate from any persona-cookie domain. The local app refuses non-HTTPS requests for the configured guest host. For an existing gateway, set `SCOUT_REVIEW_ORIGIN` to the HTTPS origin without a path or port and `SCOUT_PROXY_IP` to the gateway’s single IPv4 source address as seen by the container. The gateway must strip client-supplied forwarding headers and supply its own HTTPS scheme. Confirm the address with the gateway operator. Never use a wildcard. Follow [Uvicorn’s proxy configuration guidance](https://www.uvicorn.org/settings/). Run `bash scripts/scout.sh restart` with both variables set. Local Uvicorn tests cover trusted and untrusted source addresses. Public TLS and phone access still require a separate rehearsal. The operator should show **Custom HTTPS guest origin**. Confirm access with a separate synthetic review and intended tester first. Restart without both variables to return to local mode.

Only after a new explicit approval, issue once and privately copy the approved body from the handoff. Send through the separately authorized connected mail workflow, if available, to that exact reviewer in the correct thread. Never post the secret in chat. Check the sent record before recording delivery or considering a retry. The ATS cannot verify or recall mail sent outside it. No live messages were sent during development.
