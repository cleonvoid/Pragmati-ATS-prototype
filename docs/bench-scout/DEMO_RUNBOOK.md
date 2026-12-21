# Bench Scout · Show day

**Use the local rehearsal as the dependable path.** It needs Docker and the existing project image. The browser, fonts, database, rules, simulator, guest review and activity feed can run without external services once those assets are cached. Dot and email need separate access.

## Decision-support presentation

After editing Python, run `bash scripts/scout.sh restart` and reload existing tabs. The local repository is mounted into the containers. For a missing or outdated image, use `docker compose -p ats-fullapp build init` before restarting. The 2.1 changes do not need an image rebuild.

For the three-minute or 90-second run, follow the [English](DEMO_SCRIPT.md) or [Vietnamese](DEMO_SCRIPT_VI.md) opening sequence. Add the [incremental Dot role](DOT_UPDATE_2_1.md) and use the [challenge list](AUDIENCE_CHALLENGES.md). Keep both proposals unapproved until after the challenge. The longer private-review path below is optional.

## Start and reset

Run from the existing Mac checkout.

```bash
cd /Users/tathoang/go/src/github.com/cleonvoid/Pragmati-ATS-prototype
bash scripts/scout.sh up
bash scripts/scout.sh reset
```

The first command starts missing local processes and preserves the last rehearsal. The second starts a new run with both synthetic requests. **Reset both requests** on the operator page does the same. Scout now uses its own recruiter session. On the first visit after upgrading, reload the tab and choose **Enter as demo recruiter** if prompted. Reset invalidates reviews in the current rehearsal. Use **Start empty** or `bash scripts/scout.sh empty` if Dot will record both requests. Add Lotus first to demonstrate first-come behavior. Never run the older hosted wipe script for this exercise.

The launcher uses the existing Compose project, local image, database server and roles. It starts the existing database service and builds the local image if needed. On a fresh cluster it bootstraps the standard roles. It preserves existing ATS roles and stops with guidance if setup is incomplete. It applies the repository migrations to `pragmati_scout`. No new schema migration or new dependency is needed. Existing app and simulator ports remain separate. The rehearsal entry point binds to 127.0.0.1 only.

| Keep open | Use |
| --- | --- |
| [Operator](http://127.0.0.1:8010/scout/operator) | Enter as demo recruiter. Keep on the laptop. Reset, inject synthetic messages, trigger ERP, change constraints and recover |
| [Audience](http://127.0.0.1:8010/scout) | Project only this tab. Use the top right fullscreen button, 100% browser zoom. Select any card for the evidence. The history button opens all events |
| [Dot desk](http://127.0.0.1:8010/scout/desk) | Private session for the recruiter and authorized local Dot task. Review matches, confirm requirements and record explicit decisions |
| [Health](http://127.0.0.1:8010/healthz) | Successful reconciliation in the last three seconds and simulator response. No claim about mail or Dot |

## Five-minute preflight

- [ ] Plug in the laptop, keep it awake and use extended displays. Turn off personal notification previews. Do not mirror the private windows.
- [ ] Run `bash scripts/scout.sh health`. Both checks should be true. Check the worker process in the command output if it exits with an error. Use **Release D via ERP** once to verify the whole path. Confirm ERP availability and optimized 2 / 2 on the board. Reset afterward.
- [ ] Verify the opening board shows B for Lotus, C only as a January 4 alternative, A already submitted, D on project and one monitored request. Leave **Optimized** selected.
- [ ] Follow [Dot setup](DOT_SETUP.md). Load [the role](DOT_ROLE.md) or [the short role](DOT_ROLE_SHORT.md). Ask for a read-only comparison. If Dot cannot reach the desk, announce the local fallback.
- [ ] Pick a volunteer for a local private-window review. Agree on the two synthetic messages. Never use a real candidate. Prepare a fresh private window off the projector. Use the English or Vietnamese script.
- [ ] Ask the volunteer to use only the intended guest page and leave the private session afterward. Dot must not follow the link.

## Optional extended review rehearsal

1. Start with both requests, no holds. Keep the Lotus recommendation as a draft until after comparison.
2. **Release D via ERP** on the operator. Wait for the ERP entry. Choose **First come**, then **Optimized** on the board. Explain how a preference can consume the only qualified person.
3. On the desk, prepare both proposals. Use the intended synthetic recipient, select the introduction and read the exact wording. Obtain approval for each separately. If time is short, demonstrate only Mekong's approval.
4. **Record approval** only after an explicit yes. **Issue private review once** is the handoff, not an email. For a two-stage rehearsal, let the volunteer ask the extra question before deciding. After new requirements arrive the first link is obsolete.
5. Apply **Production Kubernetes + phone** under Mekong or record the actual synthetic reply with the same constraints. Inspect the revised evidence, prepare a new proposal and get fresh consent. Issue a new review privately. In local mode choose **Copy private review link** and paste it into a private window on this Mac for the volunteer. Let the volunteer open it. Give control to the reviewer. Keep private content off the projector and clear any sensitive clipboard contents afterward.
6. The volunteer opens Candidate 1 and chooses Approve, a valid reason such as strong match, then presses **Send** once. Ask them to wait for **Decision recorded**. This confirmation contains no profile data. The profile link closes when the decision is reconciled. Check the desk and board only. **Accepted** is review approval. No hire is created.

## Recovery

If the volunteer clicks twice, the second response can show an expired link. Keep the guest window private. Refresh the recruiter desk and check the status and proposal history for the intended client. Announce acceptance only after the request shows **Accepted**. If the outcome is unclear, leave it pending and continue without retrying.

If an accepted profile becomes ineligible, **Needs review** keeps the reservation in place and removes it from coverage. Check the evidence. If the engineer is eligible again, the original acceptance returns. If the recruiter has authorized a replacement, confirm the release on the desk and choose **Release hold and reopen request**. The old acceptance stays in history. A replacement needs a new proposal and approval.

```bash
bash scripts/scout.sh health
bash scripts/scout.sh up
bash scripts/scout.sh restart
```

Use **up** for missing processes and **restart** to reload changed Python or environment settings. Either preserves the ledger. Use **reset** only to start again. To move the event date run `SCOUT_START=2027-02-01 bash scripts/scout.sh restart`, then reset. To stop only this rehearsal use `bash scripts/scout.sh stop`.

See [troubleshooting](TROUBLESHOOTING.md), [the English script](DEMO_SCRIPT.md), [kịch bản tiếng Việt](DEMO_SCRIPT_VI.md) and [test status](ACCEPTANCE_TESTS.md).
