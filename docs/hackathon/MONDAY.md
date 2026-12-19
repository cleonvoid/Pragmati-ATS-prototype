# Monday Dec 21: three small features, built by Codex

Hoang runs the event and the server. Codex writes the code. An AI agent with a cloud browser uses the hosted ATS as **Silico Pod C**.
None of the three features is built yet. Order: 1, then 2, then 3 only if its gate is met.

## Monday working rules

**1. Start from `hackathon-safe`.** This tag marks the last version tested on the server. Hoang creates it only after **both Claude Duet
test runs** have passed on the server (`scripts/hackathon_reset.sh` before each run). The curl and phone checks alone are not enough.

On the server, read the commit that was tested (nothing is pushed from there):

~~~bash
cd ~/Pragmati-ATS-prototype && git rev-parse HEAD
~~~

On the Mac, put that commit in place of `<commit>`:

~~~bash
cd ~/Development/artifact10
git fetch origin
git tag -a hackathon-safe -m "Both Duet test runs passed on the server" <commit>
git push origin hackathon-safe
~~~

Never move or delete it.

**2. Work on `hackathon-day`, one commit per feature.** Hoang creates the branch once:

~~~bash
git fetch origin --tags
git checkout -b hackathon-day hackathon-safe
~~~

Codex commits there and stops. It never pushes, deploys or touches the server. A feature that fails its checks is not committed.

**3. Test, deploy, go back.** Each brief lists its own fast tests (about 30 seconds). The full suite (about 10 minutes) is optional. The
deploy and the way back are the same for all three features.

Deploy (Hoang, after reading the diff):

~~~bash
# On the Mac
git push -u origin hackathon-day
# On the server
cd ~/Pragmati-ATS-prototype
git fetch origin --tags
git checkout hackathon-day
git pull --ff-only
git log -1 --oneline               # the feature's commit
scripts/check_env_prod.sh          # RESULT: ok
dc up --build -d
scripts/hackathon_reset.sh
~~~

Back to `hackathon-safe` (on the server; no feature has a migration, so nothing else needs undoing):

~~~bash
cd ~/Pragmati-ATS-prototype
git checkout hackathon-safe
dc up --build -d
scripts/hackathon_reset.sh
~~~

To drop one feature and keep the others, on the Mac: `git revert --no-edit <its commit>`, then deploy again.

**4. After every deploy, and after every return to safe:** run `scripts/hackathon_reset.sh` (it is in both blocks above) and open its guest
link on a phone using mobile data. You see "Candidates to review" with one candidate and no sign-in page. Don't press Approve.
The reset wipes the demo, so never deploy while the agent is working.

**5. No new deploys in the last 45 minutes before demos start.** In that time, only the return to `hackathon-safe` is allowed.

## Pre-event checklist

- [ ] Live AI is off and the key is removed (RUNBOOK 9.5: the checks show `absent`, then `sim` and `0`).
- [ ] Both Duet test runs passed, then `hackathon-safe` was created. It exists on GitHub: `git ls-remote --tags origin hackathon-safe` prints a line.
- [ ] `scripts/hackathon_reset.sh` was run on Monday, and its link opens on a phone.
- [ ] The agent can sign in on `/signin` and pick **Silico · Pod C**.

---

## Feature 1: QR code on the "Link ready" box

**Goal.** Someone at the table scans the new guest link instead of typing it.

**Files**
- `requirements.txt`: add `segno==1.6.6`. Approved by Hoang. Checked on PyPI on Dec 19: a pure Python wheel (`py3-none-any`), and its only
  listed dependency is for Python older than 3.10, so nothing else is installed on 3.15. It was not installed or tried here.
- `constraints.txt`: the same pin, as every other package has.
- `app/web/shortlists.py`, `create_link`: make the QR as inline SVG from the same URL already passed in `new_link`.
- `app/web/templates/shortlist.html`, the `data-link-callout` box: show it, with `data-guest-qr` and a text label for screen readers.
- `tests/test_shortlists.py`: the checks below.

**Existing data.** `new_link.url`, in memory for this one response. Nothing is read from or added to the database.

**Acceptance checks**
- Creating a link shows the QR once; reloading the page shows neither the link nor the QR.
- A phone on mobile data scans it from a laptop screen at arm's length and opens the guest list.
- The QR is inside the page as `<svg>`: no image address, no new route, no request to another host, no file written.
- The response keeps `LINK_HEADERS` (`no-store`). `data-guest-url` stays as it is: `hackathon_reset.sh` reads it.
- The token is in no log.

**Fast tests**
~~~bash
scripts/fullapp_up.sh              # rebuilds the image with segno
docker compose -p ats-fullapp exec app pytest tests/test_shortlists.py \
  tests/test_shortlist_contacts.py \
  tests/test_guest_links.py \
  tests/test_white_label_terms.py \
  tests/test_deploy_prod.py
scripts/proof_deploy.sh            # about 2 minutes; worth it here, because the image changes
~~~

**Risks**
- The link is long (about 300 characters), so the code is dense. Use the lowest error correction and a large size (about 330 px or more), and keep the
  white margin. Test with a real phone before the demo.
- The QR is a login, exactly like the link: don't show it on a projector, in a recording or in a screenshot.
- `dc up --build` takes longer than usual this once, because the packages are installed again.

**Commit:** `hackathon: QR code on the Link ready box`

### Prompt to paste into Codex

~~~
Read AGENTS.md, then docs/hackathon/MONDAY.md: "Monday working rules" and "Feature 1: QR code". Build only Feature 1, on branch
hackathon-day, following its brief. segno==1.6.6 is approved; add nothing else. Run the brief's fast tests. If they pass, make one
commit with the brief's message. Then STOP: show me the diff summary and the test results. Do not push or deploy.
~~~

---

## Feature 2: Live Scout Board v1

**Goal.** One page for the audience: a timer and three steps, **shortlist created**, **link opened**, **client approved**. It turns green within a
few seconds of the client tapping Approve, with no refresh.

**The timer is started by hand.** The ATS doesn't know when the client's email was sent, so Hoang presses **Start** at that moment. The
board must say so in small text ("Started by hand when the client's email was sent").

**How it works**
- `/scout-board` shows a **Start** button. Start is a plain link to `/scout-board/start`, which answers with a redirect to
  `/scout-board?since=<the server's time now>`. The start time lives only in the browser's address bar: nothing is stored, a reload keeps
  it, and the server's clock is used at both ends.
- With `since`, the page shows a fragment from `/scout-board/status?since=…` that asks for itself again every 2 seconds. The server works out the
  elapsed time, so no JavaScript is needed. No SSE, no WebSocket.
- Once approved, the timer is the recorded approval time minus `since`, and the fragment has no `hx-trigger`, so polling stops.
  `app/web/templates/_job_row.html` already works this way: copy its pattern.

**Files**
- `app/core/shortlists.py`: one read-only function for the three times.
- `app/web/shortlists.py`: the three GET routes, with `tenant_tx` and `current_persona` like the others.
- `app/web/templates/scout_board.html` (new, a standalone page like `signin.html`: the client sees this screen, so no menu and no event
  console) and `_scout_board.html` (new).
- `tests/test_scout_board.py` (new), and the three routes in `ROUTE_CLASS` in `tests/test_cv_text_paths.py`.
- Leave `base.html` alone: Hoang types the address. That keeps the revert clean.

**Existing data (no migration)**

| Step | Where it is |
| --- | --- |
| Shortlist created | `shortlists.created_at`: this pod's newest shortlist made since `since` |
| Link opened | the first `guest_link_opened` event whose `shortlist_id` is that shortlist |
| Client approved | the earliest `shortlist_decisions.decided_at` with `decision = 'approve'` on that shortlist's links |

**Missing data:** only when the client's email was sent; hence the Start button. Don't use `guest_links.last_used_at` for "opened": it moves on
every guest request.

**Acceptance checks**
- Press Start as Pod C: the timer runs and three steps wait. Create a shortlist, open its link in a private window, approve: each
  step turns green within about 3 seconds, with no refresh.
- After the approval, the time stays fixed and equals the approval time minus the start; the browser's network tab shows no more `/scout-board/status` calls.
- Shortlists made before Start, and another pod's shortlists, never appear. Pod B's backup shortlist doesn't show on Pod C's board.
- No candidate name, contact, id, guest link or pod name on the page or in its source. No event console. Polling writes no event.
- A `since` that isn't a sensible number shows the Start button, not an error. Signed out: the usual 401.

**Fast tests**
~~~bash
docker compose -p ats-fullapp exec app pytest tests/test_shortlists.py \
  tests/test_cv_text_paths.py \
  tests/test_delivery_lead.py \
  tests/test_design_system.py \
  tests/test_white_label_terms.py \
  tests/test_no_core_branching.py \
  tests/test_access_log.py \
  tests/test_scout_board.py
~~~

**Risks**
- **Events can be read by the whole tenant.** Find the shortlist first, through the pod-private `shortlists` table, and only then look up
  events by its id. Never start from `events`.
- "Link opened" means anyone opened it, the agent included. Tell the agent not to open the link it makes.
- A later Reject doesn't turn the board back: it records the first approval.
- If the app restarts while the board is polling, the fragment can be replaced by an error. Reload the page: `since` is still in the address.
- If the agent makes a second shortlist before any approval, the board follows the newest one.

**Commit:** `hackathon: live scout board v1`

### Prompt to paste into Codex

~~~
Read AGENTS.md, then docs/hackathon/MONDAY.md: "Monday working rules" and "Feature 2: Live Scout Board v1". Build only Feature 2, on
branch hackathon-day, following its brief. HTMX polling every 2 seconds, no new dependency, no migration, no stored start time. Run
the brief's fast tests. If they pass, make one commit with the brief's message. Then STOP: show me the diff summary, the test results
and how to try it locally. Do not push or deploy.
~~~

---

## Feature 3: Scout Board v2, who was skipped and why (optional)

**Gate: start only if Feature 2 is committed and the full demo has passed twice.** Otherwise skip it.

**Goal.** Under the three steps, show how many people the agent skipped and why, **without names**: "Candidate 1: already submitted", "Candidate 2:
not available". The client sees this screen and the CVs are meant to be blind.

**Missing data.** The ATS doesn't know who the agent skipped, so the agent must record it. The smallest pod-private way uses what exists:
on the candidate's page, **Notes** tab, the agent saves a note that starts with `Skipped: ` and one of five reasons:
`already submitted`, `not available`, `skills`, `seniority`, `other`. The database already keeps `pod_notes` private to the pod. No new form,
route or table.

**The note's own text never reaches the board.** It is free text, so it could hold a name. The server matches it to the five reasons and
shows its own fixed wording; anything else shows as "other".

**Files**
- `app/core/shortlists.py`: one read-only function: this pod's notes since `since` that start with `Skipped: `,
  as a number and a reason code. Numbers follow the order of each candidate's first skip; a second note on the same candidate doesn't add a line. The function
  returns no name, id or note text, so the page can't show one by mistake.
- `app/web/shortlists.py` and `app/web/templates/_scout_board.html`: show them in the fragment from Feature 2.
- `tests/test_scout_board.py`: the checks below.

**Existing data.** `pod_notes` (`candidate_id`, `body`, `created_at`). No join to `candidates`, so no name is read. No migration.

**Acceptance checks**
- Two people skipped as Pod C show on Pod C's board as "Candidate 1" and "Candidate 2", each with a reason, within about 3 seconds. The same board
  as Pod B doesn't show them.
- **Blind:** the page source holds no candidate name, email, phone, candidate id or link to a candidate page (a test looks for each of them).
- Ordinary notes, and notes from before Start, don't show.
- A note such as `Skipped: <a person's name> <b>x</b>` shows only "other": neither the name nor the HTML appears.

**Fast tests**
~~~bash
docker compose -p ats-fullapp exec app pytest tests/test_shared_pool_web.py \
  tests/test_cv_text_paths.py \
  tests/test_design_system.py \
  tests/test_white_label_terms.py \
  tests/test_no_core_branching.py \
  tests/test_scout_board.py
~~~

**Risks**
- The guest review page also numbers its candidates from 1. Put the list under its own heading, "Skipped", so the client doesn't take the skipped
  "Candidate 1" for the one they approved.
- It depends on the agent following one more instruction. Add this line to the agent's own prompt: "When you skip a candidate, open their page, then Notes,
  and save 'Skipped: ' plus one of: already submitted, not available, skills, seniority, other. Write nothing else."
- Polling stops at the approval, so a skip saved after it shows only after a reload.

**Commit:** `hackathon: scout board v2, skipped candidates`

### Prompt to paste into Codex

~~~
Feature 2 is committed and the full demo has passed twice, so the gate is met. Read AGENTS.md, then docs/hackathon/MONDAY.md: "Monday
working rules" and "Feature 3: Scout Board v2". Build only Feature 3, on branch hackathon-day, following its brief. Use the
existing pod notes: no new form, table or migration. The board is blind: never a candidate name, id or note text. Run the brief's fast tests. If they pass, make one commit with the brief's
message. Then STOP: show me the diff summary and the test results. Do not push or deploy.
~~~
