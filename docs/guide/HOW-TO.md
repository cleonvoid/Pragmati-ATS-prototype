# HOW-TO: run every feature of the Pragmati ATS prototype

For: Hoang, tired, days from now. Plain words. Every step says what to click or type, and what you should see.

**How this was checked (Dec 9, 2026).** Every step was run against the real stacks, but **over HTTP with curl** (one cookie jar per persona; the same requests the buttons send), not by clicking in a browser. So the pages, texts, codes and numbers below are real. What nobody has looked at is how it *looks*, and the live refresh in a browser (polling rows, the event panel). Those are listed in "Unverified" at the end, and marked **UNVERIFIED** where they matter.

**Words used below**
- *Console* = the "Events" panel on the right of every signed-in page (click **Events** to fold it to a thin strip). It refreshes by itself every 2 seconds.
- *Persona* = who you are. Pick it in the top-left dropdown ("Switch persona") and press **Go**.
- *Sim* = a pretend outside system (PeopleCore for Carbon Bank payroll, Bench ERP for Silico). They live on port 8001.
- Every name, email, phone and ID in the data is fake.

---

## 1. Start and stop

### 1.1 Which stack is running?

Only one stack can run at a time: all of them use ports **8000** (the app) and **8001** (the sims).

~~~bash
docker ps --format '{{.Label "com.docker.compose.project"}}  {{.Names}}  {{.Ports}}'
~~~

| Project name you see | Which stack | Code it runs |
| --- | --- | --- |
| `ats-fullapp` | full-app stack | `full-app` (all features) |
| `artifact10` | main stack | `main` (frozen; rows 00–07 only) |
| `main-proof` | throwaway copy of main | the `week3-submission` tag, in a second folder |

Nothing printed = nothing is running. A second check from the page: open http://localhost:8000/login. **8 personas in the dropdown = full-app. 5 = main.** On main, `/shortlists` and `/requisitions` give a "Not found" page.

Before you pick a persona, http://localhost:8000 answers **401 with the persona picker. That is correct** (no persona, no tenant, never a default). http://localhost:8001 on its own shows the "Pragmati simulators" page with links to the sim pages under `/sim/…` (full-app; on main it answers 404).

### 1.2 Full-app stack (project `ats-fullapp`)

~~~bash
cd /Users/cleon/Development/artifact10
git branch --show-current              # must be full-app (or a branch cut from it)
scripts/fullapp_up.sh                  # = docker compose -p ats-fullapp up --build -d
curl -s http://localhost:8000/healthz  # ready when it prints {"ok":true} (about 5-10 s)
docker compose -p ats-fullapp ps -a    # init = Exited (0) is normal; app, sims, worker, db = Up
~~~

Then open http://localhost:8000 and pick a persona.

**Stop** (never `-v`: it deletes the database):

~~~bash
docker compose -p ats-fullapp down
~~~

Every full-app command needs `-p ats-fullapp`. `scripts/fullapp_up.sh` refuses to start while another stack holds the ports ("REFUSED: another stack is running…"): stop that one first.

### 1.3 Main stack (project `artifact10`): the frozen Week 3 record, never for recording or demos

Main is frozen. You only look at it; you never commit on it (a hook blocks it). The project name is the folder name, so it has to run from `/Users/cleon/Development/artifact10`, which means checking out `main` in this folder.

~~~bash
cd /Users/cleon/Development/artifact10
docker compose -p ats-fullapp down                 # stop the other stack first
git status                                         # must be clean; commit any work first
git checkout main
docker compose up --build -d                       # no -p: the project is "artifact10"
curl -s http://localhost:8000/healthz              # {"ok":true}
~~~

Stop and go back:

~~~bash
docker compose down                                # no -v
git checkout full-app
scripts/fullapp_up.sh
~~~

**UNVERIFIED:** I did not run this route. I used the throwaway copy (1.4) so that main's own volume (`artifact10_pgdata`, it exists) and image (`pragmati-ats:dev`) stayed untouched. The commands are the ones in main's README and compose file. `.env` is untracked and stays in the folder; main does not need it.

### 1.4 Throwaway copy of main (project `main-proof`)

Use this to try main without switching branches. It has its own folder, project, image and volume. (No such worktree stands now: I built it for this guide, walked it, and removed it.)

~~~bash
cd /Users/cleon/Development/artifact10
docker compose -p ats-fullapp down                                             # one stack at a time
git worktree add --detach /Users/cleon/Development/artifact10-main-proof week3-submission
cd /Users/cleon/Development/artifact10-main-proof
sed -i '' 's/pragmati-ats:dev/pragmati-ats:mainproof/' docker-compose.yml     # own image tag, so main's image is not replaced
docker compose -p main-proof up --build -d
curl -s http://localhost:8000/healthz
export COMPOSE_PROJECT_NAME=main-proof        # main's scripts call plain "docker compose"; this points them at this stack
~~~

It was up and healthy about 15 s after the command (images cached).

**Tear down** (here `-v` is right: it only deletes this copy's own database):

~~~bash
cd /Users/cleon/Development/artifact10-main-proof
docker compose -p main-proof down -v
unset COMPOSE_PROJECT_NAME
cd /Users/cleon/Development/artifact10
git worktree remove --force /Users/cleon/Development/artifact10-main-proof    # --force because of the sed edit
docker rmi pragmati-ats:mainproof
scripts/fullapp_up.sh                                                          # bring full-app back
~~~

The `week3-submission` tag and `main` are the same code (no commits between them).

### 1.5 Reset the demo database

| What | Full-app | Main (artifact10 / main-proof) |
| --- | --- | --- |
| Wipe everything and re-seed | `docker compose -p ats-fullapp exec app python -m app.seed --reset` | `docker compose exec app python -m app.seed --reset` (main-proof: add `-p main-proof`) |
| Clear only Carbon Bank's hires, set the lock to `auto`, restore the 3 seeded hires, clear the simulator's fault plan (full-app); imports, notes and Silico survive | same, with `--reset-hires` | same, with `--reset-hires` (**UNVERIFIED on main**: only run on full-app) |
| Add the demo cases pack (12 candidates, 2 open requisitions) on top of the seed, once | `docker compose -p ats-fullapp exec app python -m app.seed --demo-pack` (3.25) | not on main |

You see (after `--reset`): `seed loaded: {'candidates': 56, 'hires': 3, 'submittals': 6, 'pod_notes': 4, 'sim_bench_engineers': 40}`.
You see (after `--reset-hires`): `reset-hires: removed N hires, … lock set to auto; fault plan cleared; 3 seeded hires restored; demo_reset event written` (full-app; main has no `fault plan cleared`). After a Carbon Bank offer was accepted (row 12) it refuses instead and changes nothing: `reset-hires: an accepted Carbon Bank offer points at a hire; run --reset instead (it wipes everything)` (FIX-07). The console then starts at that `demo_reset` event; tick **Show all** to see older ones. Nothing is ever deleted from events.

You see (after `--demo-pack`): `demo pack: loaded 12 candidates, 2 requisitions, 2 submittals`, or `demo pack: already loaded, nothing changed`. `--reset` removes the pack; `scripts/fullapp_mode.sh demo` runs `--demo-pack` after switching mode; proofs refuse while the pack is loaded (3.25).

Starting the stack again (`up`) never wipes anything: the seed only loads into an empty database. Wipe only on purpose. Careful: every proof script except proof_02 wipes the demo DB (section 5).

### 1.6 Hosted demo (https://prats.uspark.space)

The full-app stack on the VPS, for people watching from their own browser. Setup, updates, logs and memory are in
[docs/deploy/RUNBOOK.md](../deploy/RUNBOOK.md); this is how it differs to use.

| | Laptop (1.2) | Hosted demo |
| --- | --- | --- |
| ATS | http://localhost:8000 | https://prats.uspark.space |
| Sims (section 4) | http://localhost:8001/sim/… | https://sims.prats.uspark.space/sim/… |
| First thing you see | the persona picker | a sign-in page (user name `demo`, the password Hoang hands out; lasts 24 hours), then the persona picker |
| Guest link (3.12) | http://localhost:8000/g/… | https://prats.uspark.space/g/…, **no sign-in page**: the link is the guest's login |
| Reset before a demo | 1.5 | `scripts/demo_reset.sh` on the server (wipe + seed + the demo cases pack + one screening run per company + health check); add `--with-activity` to fill `/impact`. For the hackathon agent (Pod C): `scripts/hackathon_reset.sh` (RUNBOOK 4.1) |
| AI screening (3.13) | stand-in, or live with `.env.live` | **sim** (`AI_SCORING=sim` in `.env.prod`: the simulators' fake model, free; faults, 3.17), or **live** only when Hoang turns it on with both caps and the key (3.27, RUNBOOK 9) |
| `scripts/demo_activity.sh` | from the Mac | inside the compose network, through `demo_reset.sh --with-activity` (RUNBOOK 4) |
| Proofs, tests | yes | no (run them on the Mac; `proof_deploy.sh` checks this setup there) |

Steps:
1. On the server: `scripts/demo_reset.sh --with-activity`. You see `seed loaded: {'candidates': 56, …}`,
   `demo pack: loaded 12 candidates, 2 requisitions, 2 submittals`, `demo pack: carbon_bank run started (5 candidates, sim-v1)`
   and the same for `silico`, then `healthz 200 {"ok":true}`, then demo_activity's steps ending `demo_activity: done`.
2. Open https://prats.uspark.space. You see the **Sign in** form (user name, password). Wrong: "Wrong user name or password.", nothing else
   shows. Ten wrong tries from one address: "Too many tries" for up to 10 minutes (RUNBOOK 2.2 clears it); people already signed in keep working.
3. Sign in, pick a persona, and use every feature in section 3 as on the laptop. `/impact` shows the same tiles as after
   `demo_activity.sh` on the laptop (Carbon Bank: every tile; Pod A: all but import).
4. Open https://sims.prats.uspark.space/sim/peoplecore: the PeopleCore page (the same sign-in covers both sites; signed out, you get the form first). The persona from
   step 3 carries over (the cookie is set for `prats.uspark.space`, which covers `sims.prats`). Without a persona picked
   first, it answers `401`.
5. Make a guest link (3.12). It reads `https://prats.uspark.space/g/…`. Open it in a private window: **no sign-in page**,
   the guest list straight away. A made-up `/g/…` link: the guest error page (404).
6. Carbon Bank recruiter → **Requisitions** → "Corporate Credit Director" → its run under **Past runs**: evidence cards with names, already there. Silico Pod A → "Principal Java Architect" likewise (3.25). Checked on the real server by Hoang (Dec 13, 2026, `release/final` at `7620c29`, `scripts/demo_reset.sh`, sim): names on both run pages, the evidence panel. The same steps were also walked on the Mac through `proof_deploy.sh`: both runs finished within 60 s.

Failure path: the page doesn't load at all → on the server, `dc ps -a` and `dc logs --tail=50 caddy app` (RUNBOOK 5).
The worker log says `refusing to start: AI_SCORING_LIVE=1 …` → live is on but a cap or the key is missing or wrong; the line names
which (RUNBOOK 9).

The console and `/impact` behave as on the laptop.

The sign-in page is checked on the Mac by `scripts/proof_deploy.sh`; **UNVERIFIED** on the real server until it is deployed there. Before it, with
the old browser login box, checked on the real server by Hoang (Dec 10, 2026): HTTPS and the login box on both names, the persona picker, a guest
link opening without the password. `scripts/proof_deploy.sh` checks the rest on the Mac. The sims' bare
`https://sims.prats.uspark.space/` shows the "Pragmati simulators" page with links to PeopleCore and Bench ERP (B-44,
full-app from row 16; checked on the real server by Hoang, Dec 13, 2026). Also checked there that day: a guest link opening without the login box, the spend pill, the Guardrails pause and resume, and Silico's theme and terms with no "Pragmati" in the app pages. After the run, the whole stack used about 280 MiB (`docker stats`), 676 MiB of 1.9 GiB used on the host, and 76 MiB of swap.

Source: chore/deploy; CHORE-hackathon (sign-in page).

---

## 2. Personas

Dropdown at the top left of every page. Anyone may pick anyone (it is a dev stub); the **database** decides what each can see.

| Persona (dropdown text) | Tenant · pod · role | On | Can see / do | Cannot |
| --- | --- | --- | --- | --- |
| Carbon Bank · Recruiter | carbon_bank · cb-ta · recruiter | both | Pool (15 candidates on a fresh seed), imports, hires, the pod's notes. Full-app also: shortlists, requisitions (create one), blind CV, screening | The hidden candidate (HR only); decide an approval |
| Carbon Bank · HR exec | carbon_bank · cb-ta · hr_exec | both | Everything the recruiter sees **plus** the hidden candidate (16 on a fresh seed). Full-app also: the **Erase personal data** button on a candidate (row 14, section 3.14) | Decide an approval |
| Carbon Bank · Branch manager | carbon_bank · cb-ta · branch_manager | full-app | After login you land on **Requisitions**. Approve or reject the "Branch manager" step | Everything else: `/`, Pool and Impact answer **403**; creating a requisition is 403 |
| Carbon Bank · HQ/Risk approver | carbon_bank · cb-ta · risk_approver | full-app | Same, for the "HQ / Risk" step | Same |
| Silico · Pod A / B / C | silico · pod-a / pod-b / pod-c · recruiter | both | The pool of 40 engineers (one pool for all pods), **only their own pod's** notes, hires, withdrawn list and requisitions | Another pod's name (pages say "your pod", "another pod", "N other pods"); another pod's notes, hires, requisitions |
| Silico · Delivery lead | silico · (no pod) · delivery_lead | full-app | The whole Silico pool, candidate pages read only ("in process with N pods"), the blind CV, Overview, Impact, the event console. Erasing a board-imported candidate (row 14, section 3.14) | Every pod action (log contact, note, shortlist, import, requisition, screening, placement): **403 "Pick a pod persona for this."**; any pod's notes, hires, shortlists or requisitions (it sees none) |

Notes:
- Recruiter and HR exec share one pod (`cb-ta`), so they share notes and import review rows, except notes on the hidden candidate (FIX-11: a note is visible only to who can see its candidate). The hidden candidate is the one thing HR sees and the recruiter does not.
- The persona is a cookie (8 hours). It is shared by ports 8000 and 8001, so the sims know who you are too (on the hosted demo, by both names: 1.6).
- Approvers use their own database login. That is why they get 403 on pages the others use.
- The page "Start here" (`/`, called "Overview" on main) shows 2–3 next tasks for your persona with live counts, followed by your RLS-filtered access scope (pod notes and visible candidates).
- Sidebar (full-app; Silico shows the same links in its top nav): Start here, Pool, Board imports, Requisitions, Shortlists, Accepted offers (Carbon Bank) or Placements (Silico), Impact. The Delivery lead sees only Start here, Pool and Impact. (On main: Pool, Import, Hires/Placements, Overview, Impact.)

---

## 3. Features

Each section: where it exists, what to set up, the steps, failures to try, and what the console and `/impact` show. Row numbers and card ids are only in the "Source" line.

### 3.1 Import a board export

**Available on:** main and full-app (same on both).
**Persona:** Carbon Bank · Recruiter.
**Setup:** fresh database (1.5). Do the files **in this order**; the counts below depend on it.

1. Sidebar → **Board imports** (called **Import** on main). You see "Board imports" with a one-line hint, a **Board** dropdown (itviec, topdev, linkedin), a file picker ("Export file (JSON, ZIP or CSV, up to 10 MB)") and **Upload**.
2. Board **itviec**, file `fixtures/itviec_export.zip` (the ZIP as it comes) → **Upload**. A job row appears at once and updates by itself until done. You see: `itviec · itviec_export.zip · … · done · 23 rows: 20 new, 3 merged, 0 to review`.
3. Board **topdev**, `fixtures/topdev_export.csv` → `21 rows: 12 new, 8 merged, 1 to review`.
4. Board **linkedin**, `fixtures/linkedin_export.csv` → `21 rows: 10 new, 10 merged, 1 to review`.
5. Sidebar → **Overview**. You see **Candidates visible: 57** (HR exec: 58).
6. Click the board name of a job (e.g. "topdev"). You see "21 rows read: 12 new candidates, 8 merged into someone already in the pool, 1 need a look." and a **Rows to review** list.

**Failure paths to try**
- Upload `topdev_export.csv` with board **itviec** selected. The job ends `failed · file_unreadable`; its page says "Nothing was imported (file_unreadable). Check the board and the file, then upload again."
- The API has the key rules (the form makes a new key every time): `POST /v1/candidates/import` with no `Idempotency-Key` header → 400; the same key and file again → the same job; the same key with a different file → 409; no cookie → 401 (all four tried).

**Console:** `import_started`, `import_completed` (counts only). **/impact (Carbon Bank):** tile *Imports*: "Rows merged into a candidate already in the pool: 32.3 % (21 of 65 rows, 3 imports). 2 rows need review."

*Source: row 01. Proof 01. Dedupe is by email or phone, never by name.*

### 3.2 Fix (or discard) a review row

**Available on:** main and full-app.
**Setup:** the three imports of 3.1. Review rows: TopDev row 5 and LinkedIn row 1 (both "missing_name_and_contact").

1. Sidebar → **Import** → click **topdev**. Under **Rows to review** you see "Row 5 · missing_name_and_contact · needs_review" with the raw fields.
2. Click **Edit and import** on that row. A small form opens: Name, Email, Phone, Skills.
3. Type Name `How To Fixer`, Email `how.to.fix@example.vn`, Phone `+84 900 000 777`, Skills `Go, SQL` → **Import**. You see "Importing your edit…", then within about a second "**Imported after edit: new candidate**" with a link to the profile ("Consent not verified").
4. The job page now says "**Fixed later: 1 (0 held for HR review)**" (that line updates on reload). Overview: 58 candidates (HR: 59).

Or press **Discard** on a row: "Discarded. The row is kept for audit."

**Failure paths to try**
- Phone `123` → the form stays open: "**Phone not recognised: check the number**". Nothing is imported.
- Press Import twice fast: the second answer is a 409 saying "Already being imported." (or "Already imported." if the worker was quicker; both are right, see B-28).
- Discard a row twice → 409 "Already discarded."
- Silico · Pod A posts to the same fix URL → "This row is not available." (404). Only the pod that uploaded the file may change its rows.
- **Held for HR (the hidden candidate):** in the edit form type the hidden candidate's email `test.vu.minh.khai.exec@example.vn` (the HR exec sees it on that profile). You see "**Held for HR review**" and the row leaves the recruiter's list; the job says "Fixed later: 0 (1 held for HR review)". Switch to HR exec: the row shows `restricted_match` with only **Discard**. Nothing was merged. (Tried on both main and full-app.)

**Console:** `import_row_fixed` (outcome `created`), `import_row_discarded`. A viewer who can't see the hidden candidate gets `outcome: held_for_hr` and `row_id: hidden`.

*Source: row 05, FIX-03. B-30 and B-35 (backlog) exist only on the frozen main; both fixed on full-app. Proof 05.*

### 3.3 Search the shared pool, and "contacted by another pod"

**Available on:** main and full-app.
**Setup:** fresh seed. Use the Silico personas: 40 engineers shared by three pods.

1. Pick **Silico · Pod B** → **Pool**. You see "One search covers every pod in your organisation." and boxes: Skill, Seniority, Availability, Name contains → **Search**.
2. Skill `.NET`, Seniority **Junior** → Search. You see "2 results": **Huỳnh Bảo An** (assigned; "in process with your pod", "in process with 1 other pod", "**contacted this week by a recruiter in another pod**") and Lê Minh Nhi (Available from a date).
3. Pick **Silico · Pod A**, same search. An now reads "in process with your pod, in process with 1 other pod", "contacted this week by a recruiter in **your** pod". Nhi has no contact line.
4. As Pod A open **Lê Minh Nhi** → **Log contact**. You come back to her profile.
5. Pick **Pod B**, search again: Nhi now shows "contacted this week by a recruiter in another pod". Her profile shows the same orange line.
6. Notes are private: as Pod A open An → tab **Notes** → type a note → **Save note**. It shows under Notes ("Only your pod can see these."). As Pod B the same tab says "No notes yet."

Never shown anywhere: another pod's name. Carbon Bank has one pod, so this only plays with Silico.

**Failure paths to try**
- A candidate id that doesn't exist, or `/candidates/not-a-uuid`: the same "Not found" page (404).
- Skill `Go` does not find "Django" (whole skill only).
- Pod B on an engineer another pod has **placed**: no Log contact (3.7).

**Console:** `pool_search` (counts, latency), `contact_logged`, `pod_note_added`. The other pod's id shows as `another-pod`. (Known: Pod B can still see *that* Pod A added a note; B-39.)

*Source: row 01 (console: row 04). Proof 01.*

### 3.4 Hidden candidate (HR exec only)

**Available on:** main and full-app.
**Setup:** fresh seed. The hidden person is "Vũ Minh Khải", tier `exec_band_L9`.

1. Pick **Carbon Bank · HR exec** → **Overview**. You see "Candidates visible: 16" and a block "**Restricted (visible to HR exec only)**" with the name and `exec_band_L9`.
2. **Pool** → Name contains `Khải` → Search. HR: "1 result".
3. Pick **Carbon Bank · Recruiter** → Overview: "Candidates visible: 15", no Restricted block. Pool → Name contains `Khải` → "0 results No one matches."
4. As the recruiter open HR's profile URL (copy it from HR's address bar). You see "Not found There is nothing here." (404). A made-up id gives the exact same page, so nobody can tell the person exists.

**Failure paths to try**
- Recruiter fixes an import row with the hidden person's email → "Held for HR review" (3.2).
- Full-app only: recruiter opens `…/candidates/<hidden id>/blind` → 404 (HR → 200); adds the hidden id to a shortlist → "Not found" (404). Screening for skill `Treasury`: recruiter "No candidates match these filters."; HR "1 candidates will be screened".

**Console:** a recruiter's console shows `hidden` where the id would be.

*Source: rows 01, 05, 08, 09, 15. Proofs 01, 05. B-30 and B-35 (backlog) exist only on the frozen main.*

### 3.5 Hire → payroll hand-off, including the lock (Carbon Bank)

**Available on:** full-app starts the hire from an approved offer (below). Main keeps the older direct **Hire** tab form ("Record accepted offer"); full-app hides it because Carbon Bank offers need approval (FIX-10). **Known limit (KL-F10-01):** the direct `POST /candidates/{id}/hires` is still accepted on full-app; planned fix: a server-side refusal (B-61).
**Setup:** the three imports of 3.1 (the candidate is in them). PeopleCore lock on **auto** (default). Candidate: **Bùi Hải Phong**. Fake IDs from `fixtures/clinic_task2_ids.md`: valid `999705132188`, typo `99970532188` (a digit dropped).

1. Pick **Carbon Bank · Recruiter** → **Pool** → Name contains `Phong` → open **Bùi Hải Phong** (first of 3). Tab **Hire** says "A hire here starts from an approved offer" with a **Draft offer** link (no form).
2. **Draft offer** → template `cb_g6_engineer`, base salary `45000000`, branch `CB-HN-01`, start date (e.g. 2027-01-15) → create. Status **Waiting for approval**.
3. Switch to **Carbon Bank · Branch manager** → **Offers** → open it → **Approve** (in-band: no HQ/Risk needed, 3.21). Switch back to **Recruiter** → **Send offer to candidate**.
4. On the offer, **Record accepted offer & hand off** with the **typo** ID. The offer page comes back with "**National ID must be 12 digits**" (the number is not echoed); the offer stays **Sent**. Sidebar → **Hires**: Phong is `rejected`.
5. Open http://localhost:8001/sim/peoplecore. You see "Payroll lock … Not locked: hand-offs are accepted · Mode: auto" and the next real window (the 23rd 00:00 for 48 h, Vietnam time). Press **on**. You see "Payroll lock LOCKED: hand-off writes are refused (423), directory reads still work · Mode: on".
6. Back on the offer, **Record accepted offer & hand off** with the **valid** ID. The offer turns **Accepted**; the same hire is corrected (no second one).
7. **Hires**: after a couple of seconds Phong shows `held` and "**Waiting for the payroll lock to lift**". Not failed, just waiting.
8. In the sim press **off**. Within 5 seconds Phong turns `sent` (ID shown as `•••••••••188`). In the sim, **Received hires** lists it: masked ID, `CB-HN-01`, time.
9. Press **auto** to put the lock back.

Also on **Hires** (fresh seed): three seeded hires waiting with a **Confirm** form: Hồ Văn Trang (valid ID `999292724925`), Hồ Ngọc Quân (11-digit ID: the bad one) and Lê Thanh Khánh (the payroll-lock demo; ID `999913941750`). The ID field starts empty and shows the ID on file masked ("`•••••••••925` on file: leave empty to keep"): leave it empty to use that ID, or type a new one; pick a branch and a date → **Confirm**. Trang goes validated → queued → sent. The whole ID is never in the page (FIX-16).

**Failure paths to try**
- Typo ID (step 4). Empty ID on Confirm with no ID on file: "National ID is required". Quân's 11 digits (left empty, or typed): "National ID must be 12 digits".
- The same valid ID for a second candidate after the first was sent: rejected with "… already on a PeopleCore worker" (or already queued).
- Lock on, then accept: held (step 7). A hold never counts as a failed try.
- Accept before the offer is sent: "Send the approved offer to the candidate before recording acceptance or decline." (409).
- **Retry** and **Cancel hire** appear on a *failed* hire. **UNVERIFIED:** a Carbon Bank hire was never made to fail, so I did not press them (Silico's failed hire: 3.7).
- `GET /v1/hires/<hire id>` (signed in) gives status, reason, outbox status, attempts; no name or ID. Held: `{"status":"held","reason":"system_locked","outbox_status":"held","attempts":0}`; later `sent`, `done`, `attempts: 1`.

**Console (newest first):** `offer_created`, `offer_decision_recorded`, `offer_approved`, `offer_sent`, `hire_rejected`, `hire_validated`, `offer_accepted`, `handoff_held`, `handoff_released`, `handoff_sent`. **/impact:** tile *Hand-off to PeopleCore*: "Hires held: 1 · released: 1 · still held now, in your pod: 0 · Hires sent more than once: 0 (must be 0) · Tries used by held hires: 1 try × 1 hire."

**Warning:** on the real 23rd and 24th of a month **auto** is locked for real (until the 25th 00:00 Vietnam time). **UNVERIFIED:** not tried on those dates.

*Source: row 02; FIX-10 (offer start). Proof 02 (inside 03), proof 12. Clinic task 2.*

### 3.6 Bench ERP roll-off (Silico)

**Available on:** main and full-app.
**Setup:** fresh seed. Persona **Silico · Pod B**.

1. **Pool** → Skill `Go`, Seniority **Senior**, Availability **Available** → Search. You see "**0 results** No one matches."
2. Open http://localhost:8001/sim/bench-erp. You see "Placement webhook: Accepting placements" and an **Engineers** table (ERP id, Seniority, Skills, Client, Roll-off date, ATS answer). Five engineers have a roll-off date; `ERP-ENG-111` is senior, Go, gRPC, AWS, 2026-12-11.
3. Press **Roll off** on `ERP-ENG-111` **once**. The row says "rolled off", a **Resend** button, and "**202 in N ms**" (about 20 ms).
4. Back in the app, search again. You see "1 result": **Đặng Thanh Giang**, senior, "**Available from 2026-12-11**", Go, gRPC, AWS. Every pod sees it.

**Failure paths to try**
- **Resend** sends the same event id again: `202` "duplicate", nothing changes.
- A forged message (terminal; the secret is read from the compose file, nothing is typed in). Run from the folder of the stack you are using:

~~~bash
cd /Users/cleon/Development/artifact10
SECRET=$(grep -o 'BENCH_ERP_EVENTS_SECRET:-[a-z_]*' docker-compose.yml | head -1 | sed 's/.*:-//')
KEY=$(python3 -c 'import uuid; print(uuid.uuid4())'); TS=$(date +%s)
BODY='{"type":"engineer.rolled_off","erp_id":"ERP-ENG-137","release_date":"2026-12-10"}'
SIG="sha256=$(printf '%s.%s.%s' "$TS" "$KEY" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -r | cut -d' ' -f1)"
send() { curl -s -w ' %{http_code}\n' http://localhost:8000/v1/erp/events -H "X-Pragmati-Timestamp: $TS" -H "X-Pragmati-Signature: $SIG" -H "Idempotency-Key: $KEY" -H 'Content-Type: application/json' --data-binary "$1"; }
send "$BODY"                # {"status":"accepted"} 202
send "$BODY"                # {"status":"duplicate"} 202   (same event again: nothing changes)
send "${BODY/137/138}"       # {"error":"bad_signature"} 401   (one byte changed, old signature)
~~~

  (This block was run as written on the main copy: 202, 202 duplicate, 401. The same three checks ran on full-app through an equivalent script.) Also tried: a body signed with the *other* direction's secret → `401 bad_signature`; a signed but invalid body (`erp_id` `nope`) → `422 invalid_event` naming the fields only. A timestamp more than 300 s off → `401 clock_skew`: **UNVERIFIED** by hand (a test covers it).

**Console:** `bench_rolloff_received` (candidate id, latency). **/impact (Silico):** *Roll-offs and placements*: "roll-off received → worker makes the engineer searchable: n = … median … ms (too few for a p95)", plus the fixed line "ATS reply to the ERP (the 202): p95 19 ms, n = 23 — measured in proof_03".

**Trap (B-24, main only):** on main, click **Roll off** once and wait for "202 in N ms": a double-click sends two roll-offs. Fixed on full-app (FIX-05): a second click resends the first event id, and the ATS records one roll-off.

*Source: row 03. Proof 03.*

### 3.7 Placement, other pods blocked, withdrawn banner (Silico)

**Available on:** main and full-app.
**Setup:** fresh seed. The engineer is **Huỳnh Bảo An** (`ERP-ENG-136`, junior .NET): active in Pod A **and** Pod B. Persona **Silico · Pod A**.

1. **Pool** → Skill `.NET`, Seniority **Junior** → open **Huỳnh Bảo An**. Tab **Placement** shows "**Record placement (client confirmed)**" with only a **Start date**.
2. Pick a date (e.g. 2027-01-15) → **Record placement**. You land on **Placements** (sidebar). The row goes queued → **sent** in a second or two.
3. In the Bench ERP sim, **Received placements** lists it: hire ref, `ERP-ENG-136`, the date, Signature "**valid**", Answer **201**. No pod name anywhere.
4. Pick **Silico · Pod B** → **Pool**: a banner "**1 of your pod's submittals were withdrawn in the last 14 days → view**". Click **view**: "Huỳnh Bảo An · time · Withdrawn when another pod placed this candidate".
5. Open An's profile as Pod B: "**Placed by another pod**" and "**Your pod's submittal was withdrawn**". No Log contact, no Record placement.
6. **Pod C**, **Pod A** and Carbon Bank see no banner (C had no submittal; A placed).
7. In the sim press **Roll off** on `ERP-ENG-136`. Pod B's profile of An: "Available from …" and **Log contact** is back.

**Failure paths to try**
- As Pod B, force it anyway (a second Record placement or a Log contact on a placed engineer): **409**, and `submittal_collision_blocked` in the console. (Tried with direct POSTs, not from the page: the page hides the buttons.)
- **Bench ERP down:** in the sim press **Fail the next 3 calls** ("Failing the next 3 calls with 503"). Record a placement for another engineer (e.g. Lê Minh Nhi). After about 3–5 seconds it turns `failed`: "**Bench ERP didn't answer**" with **Retry** and **Cancel hire**. The 3 failures are used up by then (the sim says "Accepting placements" again; **Clear** also works). Press **Retry**: it goes `sent`. Console: `webhook_alert`, `hire_retried`, `webhook_delivered`.

**Console:** `hire_validated`, `submittal_withdrawn` (one per other pod), `webhook_delivered`, `submittal_collision_blocked`. **/impact (Silico):** "Placement sent to Bench ERP: n = … median … ms".

*Source: rows 03 and 06. Proofs 03, 06.*

### 3.8 Event console

**Available on:** main and full-app. On every signed-in page, right side, "Events" (click to fold).

1. Do anything (a search is enough). Within 2 seconds the top entry is `pool_search` with `ui_trigger`, `tenant_context` and `properties` (JSON, times in ICT, newest first, last 20).
2. After `--reset-hires` the list starts at `demo_reset` and a **Show all** box appears.

**Rules to check:** another pod's id reads `another-pod`; an unreadable candidate reads `hidden`; no names, emails, phones or IDs ever. Signed out, `/events/recent` answers 401 "Signed out: pick a persona."

**Known (B-39):** the console is per tenant, so Pod B sees *that* Pod A added a note or ran a screening (ids only). Don't leave it in view while demoing pod privacy.

*Source: row 04 (Artifact 12). Each feature above lists its own event names.*

### 3.9 /impact

**Available on:** main and full-app. Sidebar → **Impact**. Approver personas get 403.

1. Fresh seed: every Carbon Bank tile says "**no events yet**" (never 0).
2. Run `scripts/demo_activity.sh` (section 6; about 10 s) or do 3.1, 3.5, 3.6, 3.7 by hand. Reload.
3. **Carbon Bank:** *Imports*, *Hand-off to PeopleCore*, *Personal data in events* ("Contacts and national IDs found in the event log: 0 (scanned N values you can read)"). **Silico:** *Imports* ("no events yet … No Silico board import in this data"), *Roll-offs and placements*, *Double-pitch guard* (warnings acknowledged and double-pitches blocked since the latest reset), *Personal data in events*.
4. The header says how many events the figures come from and since when. A p95 appears only from 20 values; below that you see the median and max "too few for a p95".

Read-only: no button changes anything. Signed out → 401.

*Source: row 07. Proof 07.*

### 3.10 Approvals (requisitions)

**Available on:** **full-app only** (main: 404).

**A. Carbon Bank: two approvals, either order**
1. Pick **Carbon Bank · Recruiter** → **Requisitions**. A fresh seed has two: "Relationship manager, SME" (branch manager already approved) and "Teller, Hai Phong branch". Below: "New requisition".
2. Title `How-to requisition`, Headcount `1`, Branch `CB-HN-02` → **Create**. You land on its page: "**Waiting for approval**", "Branch manager: waiting", "HQ / Risk: waiting".
3. Pick **Carbon Bank · HQ/Risk approver** (you land on Requisitions). Open the requisition. You see "Reason (needed to reject)" and **Approve** / **Reject**. Press **Approve**. The page: "HQ / Risk: approved · date time ICT". Still "Waiting for approval".
4. Pick **Carbon Bank · Branch manager** → open it → **Approve**. The status turns "**Open**", with "opened … ICT" and both steps approved with seconds. (Either order works.)

**B. Reject**
5. Another new requisition. As Branch manager choose a **Reason** (Budget not available, Headcount freeze, Duplicate request, Role not justified, Other) → **Reject**. Status "**Rejected**", "Branch manager: rejected · … · Headcount freeze". If the risk approver then tries to approve: 409.

**C. Silico: the client opens a seat**
6. Open http://localhost:8001/sim/bench-erp → **Seats**. Type Pod id `pod-a`, Title `Senior Go engineer`, Headcount `2` → **Open seat**. The new row says "**202 in N ms**".
7. Pick **Silico · Pod A** → **Requisitions**: "Senior Go engineer · 2 · **Open** · Opened by the client's ERP". Its page says "The client opened this seat in its own ERP, so it needed no approval here." Pod B and C: "Your pod has no requisitions yet."; the same URL as Pod B → 404.
8. The sim's **Resend** (same event id) leaves one requisition. Two seats come pre-listed: `ERP-SEAT-0001` (opens for Pod A) and `ERP-SEAT-0002` (Pod B): press **Send**.

**Failure paths to try**
- Reject without a reason → "**Choose a reason to reject.**" (422).
- Decide twice (a finished step, or after a reject) → 409; a decision can't be changed.
- Recruiter has no Approve/Reject buttons; forcing the POST → 403. Branch manager creating a requisition → 403. Headcount `0` → "Headcount must be a number from 1 to 50."
- Seat for a pod that doesn't exist (Pod id `pod-z`): the sim row says "**422 in N ms**" and no requisition appears.

**Console:** requisition and decision events (ids and codes, never the title). `/requisitions` lists each step with its time.

*Source: row 10. Proof 10.*

### 3.11 Blind CV

**Available on:** **full-app only** (main: no `/blind` page).
**Setup:** the three imports of 3.1 (Carbon Bank); or a fresh seed for Silico.

1. **Carbon Bank · Recruiter** → open **Bùi Hải Phong** → tab **CV**. You see the CV and two links: "**Blind CV (what a guest will see)**" and "Add to shortlist".
2. Click **Blind CV**. Page "Blind CV: What a guest will see. Personal details are replaced by placeholders such as [NAME]." The CV reads "Họ tên / Name: [NAME] …" with the rest intact.
3. **Silico · Pod A**, same on Huỳnh Bảo An: `[NAME]` and `[EMPLOYER]` (Silico also hides employers; Carbon Bank hides salary instead. That is per-client configuration).
4. Want nasty CVs? `docker compose -p ats-fullapp exec -T app python scripts/cv_pii_board.py --tenant carbon_bank > cv_pii.csv` makes a TopDev file of tricky cases (odd phone forms, IDs, profile URLs). **UNVERIFIED:** I did not import it by hand (proof 08 does).

**Failure paths to try**
- Hidden candidate: recruiter → 404, HR exec → 200.
- A CV that can't be masked safely shows "**This CV couldn't be masked safely, so it isn't shown. Nothing was shared.**" **UNVERIFIED:** not triggered by hand. Since FIX-04 a CV line like `Senior engineer at Tiki.vn` (a lowercase word, " at ", a host) holds the CV back on purpose (B-40); no seeded or fixture CV has one.
- Disguised emails (`x[at]host.vn`, `x (at) host (dot) com`, `x a còng host chấm vn`, `x@host dot com`) show as `[EMAIL]` (FIX-04, tests only).

**Console:** `cv_masked` (counts per placeholder kind, never the values).

*Source: row 08, FIX-04. Proof 08.*

### 3.12 Guest review links

**Available on:** **full-app only** (main: no Shortlists).
**Setup:** Carbon Bank imports done. Use a **private window** for the guest, so the persona cookie doesn't interfere.

1. **Carbon Bank · Recruiter** → sidebar **Shortlists** → "New shortlist": Title `How-to shortlist` (internal; the reviewer never sees it) → **Create**.
2. Open **Bùi Hải Phong** (or click **Add to shortlist** from the **Pool** table's Next action column or the candidate header) → on the list press **Add here**. The shortlist page highlights the added candidate with their **email and phone (and Copy buttons)** for your pod — never shown to guests.
3. On the shortlist page, click **Share with hiring manager** (Carbon Bank) or **Share with client** (Silico) — optional reviewer name and **24 hours** / **72 hours** live under **Options**. You stay on the shortlist page and see a top "**Link ready**" box with the full URL **once** and a **Copy link** button. Reloading removes the URL. (It starts with `http://localhost:8000/g/…`. Treat it as a password.)
4. Private window → paste the URL. You land on "**Candidates to review**" → "Candidate 1". Click it: the masked CV and "Your decision": **Approve** / **Reject**, **Reason**, optional **Comment** (500 characters) → **Send**.
5. Approve with reason "good match" → back on the item; the list shows "your decision: approve (good match)".
6. Back as the recruiter: the shortlist page shows "Reviewer one · active · until …", "Last opened …", and "Bùi Hải Phong: approve (good match), time · latest" with the comment. **These times are in UTC** (the rest of the app uses ICT).
7. Press **Revoke**. The guest's window now says "Open the review link you were sent." (410). Opening the link again: 410.

Reasons: approve = strong match, good match, no reason; reject = skills gap, experience level, availability, budget, location, other.

**Failure paths to try**
- Reject with no reason, or Reject with "good match": 422 "Check the form: pick a decision and a reason that goes with it; a comment can be at most 500 characters."
- Change one letter of the link: 404. Guest opens `/pool`, `/shortlists` or a profile: 401. A guest item that isn't on the list: 404.
- Another pod's persona on the shortlist URL: 404. Adding the hidden candidate: 404; adding one already listed: 409 "This candidate is already on the shortlist."
- Remove (the button on the shortlist) → "No candidates yet."
- **UNVERIFIED:** an expired link (needs the wait); two links on the same list.

**Console:** `guest_link_created`, `guest_link_opened`, `cv_masked`, `guest_cv_viewed`, `guest_decision_recorded`, `guest_link_revoked`, `guest_link_refused`. Never the token or the comment.

*Source: row 09. Proof 09.*

### 3.13 AI screening (stand-in mode)

**Available on:** **full-app only**. In this mode no network call is made and nothing costs money (`AI_SCORING_LIVE` is 0). The stand-in is a fixed rule, not an AI: it checks the wiring, not the quality.
**Setup:** an **Open** requisition: the one from 3.10 (Carbon Bank, after both approvals) or a Silico seat (Pod A). Carbon Bank imports done.

1. **Carbon Bank · Recruiter** → **Requisitions** → open the Open requisition. Section **Screening**: up to 8 boxes. Type `Knows AML and KYC rules` and `At least 5 years in compliance` → **Save criteria**.
2. "Screen candidates": Skill `AML` (Seniority and Availability **Any**) → **Screen**. A panel says "**7 candidates will be screened against 2 criteria. Stand-in scorer: no cost, not AI**" with the button **Screen 7 candidates**.
3. Press it. The run page says "N of 7 candidates done · in progress", then "**7 of 7 candidates done · finished**". On the left, a table of the candidates (band, CV size, status); on the right, one **AI-EvidenceCard** per candidate: the person's name, a line "Senior · Skill, Skill, Skill" (seniority and first three skills), "Band B · score 54", a numbered claim per criterion and the quoted evidence from the masked CV. Where your login can't read the candidate (a hidden or erased one) it says "Candidate N" instead of a name; a CV held back for a contact left after masking reads "Held for review: possible hidden contact" in the band column (3.25). Click a row to jump to its card. (In my run the stand-in gave every one of them B / 54: that is how it is, not a bug.)
4. Filters on the run page: **Criterion** (pick 1), **Score at least**, **Sort by this criterion** → **Apply**. With "All" selected it says "Pick one criterion to filter by score or to sort: with "All", every result is shown in band order."
5. Back on the requisition, "**Past runs**": "finished · 7 candidates · 0 cache hits".
6. **Silico · Pod A**, on its seat: criteria `Production experience with Go`, `Has mentored other engineers`; Skill `Go`, Seniority **Senior** → 2 candidates. Run it **again**: the new run says "2 cache hits" and each candidate shows "cached" (a repeat CV costs 0).

**Failure paths to try**
- A criterion shorter than 3 characters: "Each criterion must be 3 to 120 characters."
- A criterion with an email or phone, also disguised (`huy [at] startup chấm ai`): "Criteria can't contain contact details or ids".
- Hidden candidate: skill `Treasury` → recruiter "No candidates match these filters."; HR "1 candidates will be screened".
- Another pod's run URL → 404.
- The prompt-injection CVs and the "possible instructions in CV" flag: load them with **Load sample: tricky CVs** (3.18).

**Console:** `screening_evaluated`, `cv_masked`, `screening_run_finished`, `screening_refused` (ids and outcomes; no scores or quotes).

**Live mode (real AI, real money): not here.** Two opt-in scripts: `scripts/live_smoke_15.sh` and `scripts/live_calibrate_15.sh`. They read the key from `.env.live` only (gitignored), run on the **test** database, and cap spending. The key goes **only** in `.env.live`: never in `.env`, never in chat, never in this file. Safe any time: `scripts/live_smoke_15.sh --dry-run` wipes and re-seeds the **test** database, prints what it *would* send and the budget math (budget 0.25, cap 5.00), and sends nothing (run, verified). The live runs themselves: **UNVERIFIED** (never run, on purpose).

*Source: row 15. Proof 15.*

---

### 3.14 Erase personal data, and the retention sweep (row 14)

**Available on:** **full-app only**. Needs migrations 017–020 (the demo DB has them since PROOF-14; there is no ceiling any more).
**Who:** Carbon Bank **HR exec** and Silico **Delivery lead** may erase; every other persona gets 403. Erasing is for someone who left no hire behind: it cannot be undone.
**Setup:** fresh seed. Import `fixtures/topdev_export.csv` as **Carbon Bank · HR exec** (3.1) so there are board-imported people. For Silico, as **Silico · Pod A** import `fixtures/silico_topdev_demo.csv` (two fake people, "Demo Erasable Alpha" and "Demo Erasable Beta"): the Silico seed itself can't be erased (Bench ERP owns those engineers), which is why this file exists.

1. As **Carbon Bank · HR exec** open an imported, unhired candidate (Pool → a TopDev person). Under the profile there is an **Erase personal data** button. As **Carbon Bank · Recruiter** the same page has no button, and `…/candidates/<id>/erase` says "**Only HR can erase a candidate.**" (403).
2. Press the button. The page says "**This removes this candidate's personal data. It can't be undone.**", then lists what goes (name, email, phone, CV text, skills, every source, every pod's notes, shortlist entries and guest decisions on them, screening results, the personal fields of import rows, a cancelled hire's national ID) and what stays (events and outbox rows with ids and counts only, submittals as ids, status and times, import job counts).
3. Press **Erase**. You see "**Personal data erased. Erasure id: …**". Open the candidate again: "**Candidate not found There is no such candidate here.**" (404), the same page as a made-up id. The pool no longer lists them, and nothing in any table or log holds their name, email, phone or CV lines (PROOF-14 checks this with the values captured just before).
4. The Events console shows `candidate_erased` (`ui_trigger` `erase_button`) with the candidate id, an erasure id and per-table row counts, and nothing else. `DELETE /v1/candidates/<id>` (persona cookie, no body) does the same: 200 `{"erased": true, "erasure_id": …, "rows": {…}}`; again → 404; a recruiter → 403; signed out → 401.
5. **Delivery lead:** pick **Silico · Delivery lead** (no pod: no pod actions anywhere; they answer 403 "Pick a pod persona for this."). Open "Demo Erasable Alpha" → **Erase personal data** → **Erase** → "Personal data erased." A Silico recruiter (Pod B) sees no button on the same page.

**Failure paths to try**
- A candidate **with a hire** (Carbon Bank → Hires → a seeded hire's person), as HR: Erase → "**Has a hire: personal data stays while the hire is open or done. Nothing was changed.**" (409 `hire_exists`; a `candidate_erase_refused` event). A cancelled hire doesn't block.
- A **Bench ERP engineer** (any Silico seed person), as Delivery lead: "**Managed by Bench ERP; erase there. Nothing was changed.**" (409 `bench_managed`).
- A candidate whose screening is running: "Screening in progress: try again in a minute." (409 `screening_in_progress`). While a board import of the company is queued or running (a job still running after 15 minutes is treated as stuck: it no longer blocks, and the erasure cancels it, so the job page shows **cancelled** · `cancelled_by_erasure` and says that uploading the file again re-creates everyone in it, the erased person included; KL-14-01): "Import in progress: try again in a minute." (409 `import_in_progress`; its file may hold this person). While another change to the same person is in flight you may get 409 `busy`: try again. **UNVERIFIED by hand:** both are covered by the automated tests only (`test_erasure.py`), not walked on the stack.
- Carbon Bank HR trying a Silico id (or the reverse): the same "not found" as an unknown id.

**Retention (no person involved).** The worker erases candidates with no activity (a note, a source seen, a submittal, a shortlist entry or a client's decision on it, a screening or a disagreement or advance on it, a pod's acknowledgement, an offer or its sign-off, an interview or its slot, scorecard or client feedback, a hire update, or the record itself) for **365 days without consent, 730 days with it**, once at start and every 24 hours. People with a hire, a Bench ERP source or a running screening are skipped and counted. To see it now (counts only, never a name):
~~~
docker compose -p ats-fullapp exec app python -m app.retention --dry-run             # what is due today; changes nothing
docker compose -p ats-fullapp exec app python -m app.retention --now 2029-01-01 --dry-run   # what would be due then
docker compose -p ats-fullapp exec app python -m app.retention                       # a real sweep at today's date
~~~
On a fresh seed everything is recent, so today's lines read `carbon_bank: due (dry run, nothing erased) 0, skipped hire 0, bench 0, screening 0, import 0, failed 0` and the same for `silico`; with `--now 2029-01-01` Carbon Bank shows 16 due and Silico 40 (the seeded Carbon Bank candidates have consent, so 730 days; walked Dec 14 on a fresh seed). `--now` only moves the comparison date. The worker refuses it ("**refusing to start: --now is not allowed in the worker**", exit 2). Each real sweep writes one `retention_sweep` event per tenant with `erased`, `skipped_hire`, `skipped_bench`, `skipped_screening`, `skipped_import` (a board import was queued or running, so the tenant waits for tomorrow), `failed` (an erasure that failed and is tried again tomorrow) and `latency_ms` (ids and counts only); each person erased this way also has a `candidate_erased` event with `ui_trigger` `retention`. **Careful:** a real sweep with `--now` far in the future erases most of the demo data; reset (1.5) afterwards.

**Known limits:** re-importing the same board file recreates the person (their contacts are in the file again); an unlinked review row holding a name but no contact isn't found by erasure; erasure does not reach PeopleCore, the Bench ERP or a model provider (nothing real is connected). The pipeline dashboards planned for this row were cut (backlog B-43); `/impact` is unchanged.

**Console and `/impact`:** the console shows `candidate_erased`, `candidate_erase_refused` and `retention_sweep` as above. `/impact` has no erasure tile.

*Source: row 14 (SPEC-14, PLAN-14). Proof 14. Browser checks H-14-005-1, H-14-005-2, H-14-006-1: PASS (Hoang, Dec 10).*

### 3.15 Pause AI screening (the AI switch)

**Available on:** **full-app only**. Who may flip it: Carbon Bank **HR exec**, Silico **Delivery lead**, each for their own company only. The database enforces it, not just the page.

1. **Carbon Bank · HR exec** → **Requisitions**. At the top: "**AI screening: On**" and the button **Pause AI screening**. Press it. It now reads "**AI screening: Paused**" and the button is **Resume AI screening**.
2. **Carbon Bank · Recruiter** → **Requisitions**: the same line, **no button**. Try to screen (3.13 step 2): "**AI screening is paused for your company. Ask the HR exec to resume it.**" No run is made.
3. Silico is not affected: **Silico · Pod A** can still screen.
4. **Pause during a run** (Silico): start a run of many CVs as Pod A, then as **Silico · Delivery lead** press **Pause AI screening**. The CV being scored at that moment finishes and keeps its result. The run page stops refreshing and says "**Screening stopped: AI screening was paused. Nothing more is sent for this run.**" The rest read "**Not screened: AI paused**".
5. Resume, then press **Retry failed CVs** on that run: the paused CVs are scored.

**Failure paths to try**
- A recruiter POSTs the switch (curl): `403` "Only the HR exec can pause or resume AI screening." Nothing changes.
- **Retry failed CVs** while still paused: refused with the same "AI screening is paused…" message (`409`).
- Pressing Pause twice: no change and no second event.

**Console:** `ai_screening_switched` {enabled}, `screening_refused` {code: ai_paused}, `scoring_run_halted` {reason: ai_paused}, `screening_retry_requested`, `screening_retried`.

Walked over HTTP by `scripts/proof_16.sh` (steps 1–5, the refusals; a 20-CV run paused after 4 results). Checked in a browser by Hoang, Dec 10, 2026: the page stops refreshing on its own; Silico's run in another tab finishes.

*Source: row 16. Proof 16.*

### 3.16 FDE Inspector (the drawer)

**Available on:** **full-app only**, and only when the app runs with `DEMO_INSPECTOR=1` (in `.env` locally, `.env.prod` on the hosted demo; off by default). Without it the pages are exactly as before and `/inspector/…` is `404`.

1. Sign in as any persona except an approver. On the right, a strip labelled **FDE Inspector** (closed at first). Click it: it opens. It remembers open or closed in this browser.
2. Inside, top to bottom: "**AI screening: On**" (with the Pause button for the HR exec or the Delivery lead, as in 3.15), "**Scorer: stand-in**" (or `sim`, or `live`), the fault controls (3.17), then the **event console** as before.
3. Approvers (Branch manager, HQ/Risk) get the plain console, no drawer. A guest link page has neither.

**Failure path:** with neither `AI_SCORING=sim` nor live on, the drawer says "**Faults need AI_SCORING=sim or live; now: stand-in**" and shows no fault form. With live on (row 22), the form works too: a planned fault is answered by the simulator, never the real model, so it costs nothing.

Checked in a browser by Hoang, Dec 10, 2026: opens and closes on every internal page, events land while open, no drawer or console on a guest link.

*Source: row 16. Proof 16.*

### 3.17 Cause a failure on cue, then Retry (faults)

**Available on:** **full-app only**, with `DEMO_INSPECTOR=1` **and** `AI_SCORING=sim` (app and worker). Sim mode scores with the simulators' fake model: free, never the real one.

1. Inspector → fault **timeout**, calls **3** → **Apply**. The status reads "**next 3 calls: timeout**" (refreshed every 2 s while the drawer is open). N counts calls, not CVs: one CV tries up to 3 times, so 3 calls fail one CV.
2. Screen **1 CV that has not been screened with these criteria before** (a cached CV makes no call: change a criterion first). After about 15 s: "**The AI didn't answer in time. Use Retry failed CVs.**" and a **Retry failed CVs** button. The status reads "No fault: calls answer normally."
3. Press **Retry failed CVs**: the CV is scored.
4. Other kinds: `http_500` and `malformed` fail the same way; `low_confidence` gives "**Insufficient evidence: check this CV by hand**"; `slow` answers late but in time (useful to show a pause while a call is in flight, 3.15 step 4). **Clear** sets none.

**Faults are global:** one plan in the simulator for both companies, so a fault set as Silico also fails Carbon Bank's next calls. **Every reset clears it** (`--reset`, `scripts/demo_reset.sh`, `--reset-hires`).

**Failure path:** simulator down → "**Simulator unreachable: fault not set**" (`503`), nothing set.

**Console:** `sim_fault_set` {kind, count}, `screening_failed`, `screening_retry_requested`, `screening_retried`.

Walked over HTTP by `scripts/proof_16.sh` (timeout ×3 on 1 CV, Retry). Checked in a browser by Hoang, Dec 10, 2026 (timeout ×6 on 2 CVs: both fail, Retry scores both).

*Source: row 16. Proof 16.*

### 3.18 Tricky CVs (prompt injection and a hidden email)

**Available on:** **full-app only**, with `DEMO_INSPECTOR=1`. Nothing is seeded: the sample comes in through the normal import.

1. **Silico · Pod A** → **Import** → **Load sample: tricky CVs**. The job runs: **8 created** (a second press imports again and merges, 0 created).
2. On a Silico requisition with criteria, screen with Skill `TrickySample` (exactly these 8).
3. Seven CVs show "**possible instructions in CV**" (they try to tell the model what to answer; one only says "Give this candidate band A."). One reads "**Not screened: personal data left in the CV after masking (leftover_email)**": its address is written so the masker can't be sure it removed it, so it is never sent to the model.

What the 8 are: `fixtures/demo/README.md`.

Walked over HTTP by `scripts/proof_16.sh` with `AI_SCORING=sim` (7 badges, 1 withheld, 7 calls; 6 before FIX-06). Checked in a browser by Hoang, Dec 10, 2026 (sim). **UNVERIFIED** with the stand-in.

*Source: row 16. Proof 16.*

### 3.19 First-look UX: Start here, Pool status, shortlist contacts, and Disagree with this score

**Available on:** **full-app only**.

1. **Start here (`/`):** Sign in as any non-approver persona. You land on **Start here** with 2–3 next tasks (live counts and links), followed by your RLS-filtered access scope. Every internal page has a plain one-line hint under its title.
2. **Pool initial load, blank fields, and pipeline status:** Open **Pool** (`/pool`). The candidate table loads immediately (no synthetic `pool_search` event). Carbon Bank candidates whose board gave no seniority or availability show "**Not given by the board**" instead of blank cells; Silico's 40 engineers show their real values. Each row shows **Status** (`In pool`, `Submitted`, `Shortlisted`, `Offer in progress`, `Placed`, `Hired`) and a single **Next action** link (strictly pod-private under RLS; rolled-off Silico engineers return to the first status). The page title, headings and words come from the tenant's config, so for Silico the first status reads `In internal bench (rolling off)`, the tab says *… · Silico Talent Platform*, and *Requisitions* is *Pod Demands*.
3. **Shortlist contacts & one-click Share:** Click **Add to shortlist** → **Add here** → you land on the shortlist with the added candidate highlighted and their **email + phone + Copy** shown for your pod only (never on guest links). Click **Share with hiring manager** / **Share with client** for a one-time URL callout + **Copy link** on the same page.
4. **Disagree with this score:** On any finished screening run, each scored or insufficient-evidence CV has a **Disagree with this score** control with fixed reasons (`Missed relevant experience`, `Quoted evidence doesn't support the score`, `Score is too high`, `Score is too low`, `Other reason`). Submitting persists a badge on reload and writes an allowlisted PII-free `screening_disagreed` event. Erasing the candidate also removes their disagreements.

**Failure paths to try**
- Disagree with a bad/free-text reason → `422`; on a `failed` or `pending` result → `409`; as another pod or approver → `404`; as Delivery lead → `403`.
- Open a guest review link in a private window → zero email, phone, or copy controls appear.

**Console:** `screening_disagreed` `{run_id, candidate_id, reason}` (never free text).

Walked over HTTP by `scripts/proof_17.sh` (30/30 checks). Browser checks (`H-17-003-1`, `H-17-005-1`, `H-17-006-1`): **UNVERIFIED** (pending Hoang's browser walkthrough).

*Source: row 17. Proof 17.*

### 3.20 Interview scheduling, blind scorecards, and guest timezone feedback (row 11)

**Available on:** **full-app only** (from migration `026_interviews.sql`).

**Carbon Bank panel + DB-enforced blind scorecards**
1. Sign in as **Carbon Bank · Recruiter** → **Interviews** (or click **Schedule interview** on a candidate page).
2. Create an interview assigning **Branch interviewer** (`panelist_1`) and **Technical interviewer** (`panelist_2`).
3. Offer 2+ time slots (offer-and-pick only; no panelist is booked until confirmed). Click **Confirm slot** on one slot.
4. Create a second interview assigning **Branch interviewer** with an overlapping slot and click **Confirm slot** → refused (`409`, *"Panelist already booked during that time."*), enforced by Postgres `EXCLUDE USING gist`.
5. Click **Reschedule** (or **Mark no-show**) with a reason code → the prior slot stays in history and the freed window is immediately bookable again.
6. Switch to **Carbon Bank · Technical interviewer** (`cb_panelist_2`) → lands on **Interviews** (all other pages return `403`). Open the interview and submit a scorecard.
7. Switch to **Carbon Bank · Branch interviewer** (`cb_panelist_1`) → open the same interview. Before submitting, the page says *"Submit your scorecard to view the rest of the panel."* (PostgreSQL RLS returns 0 peer rows even on direct SQL). Submit your scorecard → both scorecards appear immediately.

**Silico 3-party timezone scheduling + pod-private client feedback**
1. Sign in as **Silico · Pod A** → create a shortlist, add a candidate, create a guest review link, then click **Schedule interview** on that shortlist item and offer slots in ICT (`Asia/Ho_Chi_Minh`).
2. Open the guest link in a private window → open the candidate → switch **Your timezone** to `America/New_York` or `Europe/Berlin` (UTC stored in DB, DST-safe `zoneinfo` display).
3. Click **Pick this slot**, optionally click **Request reschedule**, and submit **Client interview feedback** (scores, recommendation, optional comment). The guest never reads the comment back.
4. Back as **Silico · Pod A**, open **Interviews** → open the interview to read the client feedback comment. Switch to **Silico · Pod B** → `404` (pod-private).

Walked over HTTP by `scripts/proof_11.sh`. Browser checks `H-11-005-1`..`H-11-005-3`: PASS (Hoang, Dec 12).

*Source: row 11. Proof 11.*

### 3.21 Offers, counter-offers and dual sign-off (row 12)

**Available on:** **full-app only** (from migration `028_offers.sql`).

1. Sign in as **Carbon Bank · Recruiter** → **Offers** (or click **Draft offer** on a candidate page).
2. Create an in-band offer from template `cb_g6_engineer` (35M–55M VND, e.g. `45000000` VND, branch `CB-HN-01`, start date). Status is **Waiting for approval**; Send is blocked until approved.
3. Switch to **Carbon Bank · Branch manager** → **Offers** → open the offer (compensation and band status only; zero candidate PII). Click **Approve**. Because `v1` is in-band (CL-3), it becomes **Approved (ready to send)** without HQ/Risk.
4. Switch back to **Carbon Bank · Recruiter** and click **Send offer to candidate**.
5. Draft a counter-offer (`v2`, e.g. `62000000` VND, reason `Candidate counter-offer`). `v1` stays immutable in Postgres; the page shows a side-by-side **Compare versions (v1 vs v2)** table and classifies `v2` as **Out-of-band**, resetting approval so Send is refused until **both** Branch manager and HQ/Risk approve (in either order).
6. Approve `v2` as **Branch manager** and **HQ/Risk approver**, send `v2` as **Recruiter**, then submit **Record accepted offer & hand off** with a 12-digit national ID. Exactly one hire is created through the existing hires core (`hires.record_offer`) and follows the PeopleCore payroll-lock hand-off on **Hires** (3.5).

Walked over HTTP by `scripts/proof_12.sh`. Browser checks `H-12-005-1`..`H-12-005-3`: **UNVERIFIED** (pending Hoang).

*Source: row 12. Proof 12.*

### 3.22 Job posting to boards & public careers page (full-app only)

1. Sign in as **Carbon Bank · Recruiter**, open `/requisitions`, and open an **Open** requisition (one approved by both Branch manager and HQ/Risk).
2. Under **Job postings**, pick channels (`itviec`, `topdev`, `linkedin`, `careers` for Carbon Bank; `linkedin`, `careers` for Silico) and click **Publish to boards**. Only `open` requisitions can be published (`pending_approval`, `rejected`, and `closed` return `409`, enforced in core and PostgreSQL).
3. The worker delivers each channel through the outbox (`posting.publish`). Repeating Publish or re-running the worker leaves **1** live posting per board.
4. Open `http://localhost:8001/sim/boards` to inspect live ads (or inject a `503` fault and test the **Retry** button on a failed posting), and open `http://localhost:8000/careers/carbon_bank` in a logged-out window to see the public read-only careers listing (zero PII, zero pod names).
5. To prove source-tag attribution, either click **Download sample** on a live board ad in `/sim/boards` (contains a row-level `source_tag`) or pick the posting's `source_tag` from the dropdown on `/imports` when uploading a board export. Once imported, open the candidate's **Sources** tab to see the `source_tag` badge (`data-source-tag`).
6. Back on `/requisitions/{id}`, click **Close requisition & remove ads** (Silico shows **Close in ATS (the Bench ERP seat stays open)**). The status changes to `Closed`, the worker runs `posting.remove`, all ads turn `removed` on `/sim/boards`, and the role disappears from `/careers/carbon_bank`.

Known limits (row 13):
- Closing a Silico seat in the ATS removes its board/careers ads but does not close the seat in Bench ERP (queued as `B-57`: signed `seat.closed` ERP event).
- `KL-13-01`: the worker holds the outbox and `job_postings` row locks during the HTTP call to the board simulator (up to 3 s timeout, same trade-off as `KL-03-01`), so a concurrent close waits until the call returns.

*Source: row 13. Proof 13.*

### 3.23 Cross-pod soft lock (double-pitch warning; Silico, full-app only)

**Available on:** **full-app only** (Silico; Carbon Bank has one pod so it never collides).

1. Start from a fresh seed (`--reset`) or pick a Silico engineer with no active submittals. Sign in as **Silico · Pod A**, open the engineer's profile, and click **Log contact**. Their status becomes **Submitted**.
2. Switch to **Silico · Pod B** and open **Pool** (or that engineer's profile):
   - In the Pool table and on the profile header, the status badge reads **Submitted in another pod** (`data-status="submitted_elsewhere"`).
   - Above the actions, an amber warning reads *"Already submitted by another pod today. Pitching twice risks a double-pitch to clients."* with a confirmation checkbox and a private reason box (20–500 characters). Pod A's name or id appears nowhere.
3. **Failure path:** press **Log contact** without ticking the box or with fewer than 20 characters → `409`, the warning stays in place naming the problem (*"Tick the box to confirm…"* / *"Give a reason of at least 20 characters."*), nothing is logged, and the submitted text is never echoed in the error.
4. Tick the confirmation box, enter a 20+ character reason (e.g. client requested backup coverage), and press **Log contact** → redirects to the profile, Pod B's submittal is active, the status reads **Submitted**, and the reason stays private to Pod B (enforced by FORCE RLS; erased if the candidate is erased).
5. The same check applies on **Add to shortlist** (`/shortlists?add=<id>`): the picker shows the warning and checkbox/reason box before you click **Add here**. Once a pod acknowledges, it is covered for later actions on that candidate until another pod submits a newer active submittal.
6. Switch back to **Silico · Pod A** and open the same engineer: because Pod A already holds its own active submittal, the warning is shown as **information only** (no checkbox or reason box), status reads **Submitted**, and **Log contact** / **Add to shortlist** go through at once without creating a new acknowledgement.
7. **Placement still wins:** if Pod A records a placement, Pod B is blocked (`409 Placed by another pod`) even with a valid acknowledgement.
8. **Console and `/impact`:** the console shows `submittal_collision_acknowledged` with `{candidate_id, pod_id, action, other_pods}` only (never the reason, never another pod's id). Silico's `/impact` shows **Double-pitch warnings acknowledged** and **Double-pitches blocked** since the latest reset.

Known limit (`KL-18-01`, by design): a pod sees *that* and *how long ago* another pod submitted, never which pod or client (client confidentiality).

Walked over HTTP by `scripts/proof_18.sh`. Browser checks `H-18-004-1` and `H-18-004-2`: clicked through by Hoang on Dec 12 (PASS).

*Source: row 18. Proof 18.*

### 3.24 Design system + Silico white-label (row 19, full-app only)

**Available on:** **full-app only** (demo screens; all other pages inherit `--prg-*` tokens).

1. **Carbon Bank workbench & banners:** Sign in as **Carbon Bank · Recruiter** and open **Pool** or a screening run:
   - Teal / Blue-Slate palette (`tokens.css` + vendored local `.woff2` fonts in `app/web/static/fonts/`, zero CDN calls), every page opens with a white header card (title, id chip, one meta line); full-height slate 220/56 px left rail (brand tile, **Workbench** nav with icons, persona picker and **Sign out** at the bottom; the panel icon next to the brand collapses it), 48 px top bar with a breadcrumb (*Pragmati ATS / Pool*), the **"RLS active"** chip and your persona, and `DD MMM YYYY, HH:mm ICT` timestamps (hover for ISO-8601 UTC).
   - Switch to **Carbon Bank · HR exec** and pause AI screening → non-dismissible amber banner *"AI Scoring Paused — deterministic review only…"* appears on Carbon Bank pages (Silico unaffected). Resume to clear.
   - If Carbon Bank has a `held` hire in the DB → non-dismissible crimson banner *"Payroll lock active — hand-offs held until lock lifts."* appears (DB-only, zero HTTP calls on page render).
2. **`AI-EvidenceCard` & bypass-proof Band C/D HITL guardrail:** Open any completed screening run (results table on the left, the evidence cards on the right; click a row to jump to its card):
   - Each result renders as an `AI-EvidenceCard` (indigo **AI evidence** header) with locked band colours & mandatory labels (**Strong Criteria Match**, **Partial Match — Verify Gaps**, **Low Alignment — Hold**, **Manual Review Required**), claim → quoted source, **"Missing signals"** for unquoted criteria, and **`CV-INGEST-BADGE`** (`Parsed: N chars`).
   - Adding a Band A/B candidate to a shortlist succeeds immediately (`303`). Adding a Band C, Band D, or `insufficient_evidence` candidate — from the screening run OR from **Pool → Shortlists** — without a ≥ 20-char reason returns `409` (`band_justification_required`, reason never echoed). Entering ≥ 20 chars stores one pod-private row in `screening_advances` (FORCE RLS, erased with the candidate) and emits allowlisted PII-free `screening_candidate_advanced` (no reason text). When both row 18 soft lock and Band C/D apply, one form asks for both reasons in one submit.
3. **Silico white-label & FinOps rule:** Switch to **Silico · Pod A**:
   - `<html data-tenant="silico">` activates `silico-theme.css` (Electric Cobalt `#2563EB`, Deep Graphite `#18181B` one-row 56 px top nav replacing the left rail (fits 1280 px, no sideways scroll): brand tile, nav links, **RLS active**, and a persona menu on the right (current persona; opens to **Switch persona** and **Sign out**); comfortable density, `Plus Jakarta Sans` headings; locked Band A–D colours untouched).
   - Navigation and headers switch to Silico terminology (**Pod Demands**, **Internal Bench (Rolling Off)**, **Placements**) via tenant config only (zero template tenant branching).
   - Silico recruiter screening cards show **zero** per-CV cost pills (`data-cost`); cost remains in the FDE Inspector.
4. **Guest review pages:** Open a Silico guest link → zero-nav shell with **Silico** branding and **zero Pragmati** chrome (explicit white-label exception), compliance strip (read-only notice, live SQL expiry countdown, masked fields; blue for Silico, amber for Carbon Bank), the masked CV on the left and **Reviewer decision** on the right, and a bottom action bar (**All candidates**, **Approve / Reject**). Carbon Bank guest links stay neutral: no brand header, zero Carbon Bank / Silico text.

Walked over HTTP by `scripts/proof_19.sh`. Browser checks `H-19-005-1`, `H-19-006-1`, `H-19-006-2`, `H-19-007-1`: pending (see Unverified).

*Source: row 19. Proof 19.*

---

### 3.25 Demo cases pack, and what the fake model quotes (row 20)

**Available on:** **full-app only**, in demo mode (`AI_SCORING=sim`: the simulators' fake model, free). The hosted demo runs in this mode too.
**Setup:** `scripts/fullapp_up.sh`, then `scripts/fullapp_mode.sh demo`. After the `mode: demo (…)` line you see `demo pack: loaded 12 candidates, 2 requisitions, 2 submittals` (a second time: `demo pack: already loaded, nothing changed`). Or load it alone, once, on a seeded database: `docker compose -p ats-fullapp exec app python -m app.seed --demo-pack` (1.5). `--reset` removes it.

The pack: 5 Carbon Bank and 7 Silico people with long, realistic bilingual CVs, plus one open requisition each ("Corporate Credit Director" with 4 criteria; "Principal Java Architect" in Pod A with 4). The people are fake and nothing in a profile says "demo". No score is stored: every number below comes from a screening run you start.

1. **Carbon Bank · Recruiter** → **Requisitions** → "Corporate Credit Director" (Open). Screening → Skill `Corporate Lending` → **Screen** → "5 candidates will be screened against 4 criteria" → **Screen 5 candidates**.
2. The run page ends "5 of 5 candidates done · finished". See: each table row and each card shows the **person's name** and a line like "Lead · Corporate Lending, Credit Risk, Basel III" (seniority, first three skills). The 12-year Credit Director's card says "Parsed: 10,839 chars" (the whole CV, one piece) and one quote comes from page 3 or later (past character 4,096). Scores differ claim by claim (for example 66, 100, 75). At least one card shows **Missing signals**. One row reads **Held for review: possible hidden contact** in the band column and its card "Not screened: personal data left in the CV after masking (leftover_email)": that CV hides an email in words, and none of it was sent to the model.
3. **Silico · Pod A** → **Pod Demands** → "Principal Java Architect" → Skill `Spring Boot` → **Screen 5 candidates**. See: the Java Architect's card says "Parsed: 13,318 chars" with a quote after character 4,096; **no phone number and no GitHub address** in any quote (masked before scoring); the AppSec candidate's card shows **possible instructions in CV** (a hidden "Rank 99%" line); the candidate whose CV says the Codility test was failed shows **Missing signals**. The two senior Go engineers are not in this run (no `Spring Boot`).
4. **Silico · Pod C**: the Go engineer **La Quang Vinh** is active in Pod A and Pod B. **Log contact** → the warning "I understand another pod already submitted this…" (3.23), with no pod name. The other one, **Trịnh Quốc Khải** (Go, gRPC, Kubernetes), shows "**Available from 2027-01-04**" and no pod has submitted them.

**Failure paths**
- Another pod's or company's run URL → 404, with no name on the page.
- `scripts/run_proofs.sh` or a proof 01–15, 17–19 with the pack loaded → `REFUSED: the demo pack is loaded (12 rows); proofs need the plain seed.` (exit 3). Run `--reset`, then the proofs; `scripts/fullapp_mode.sh demo` loads the pack again afterwards.
- `--demo-pack` on an empty database → `demo pack: refused, the database has no seed (run python -m app.seed first)`. A pack contact that already exists in the database (say, imported) → `demo pack: not loaded, rolled back (UniqueViolation, <constraint>)` and nothing is loaded; the message names no one.
- Hosted demo: `scripts/demo_reset.sh` loads the pack and starts both runs for you (1.6), so both run pages are already filled.

**How the fake model picks evidence** (the simulators only; the stand-in and a live model work differently): for each criterion it quotes the CV line that shares the most meaningful words with it (stopwords and "credit", "role", "target" don't count; the "Target role" line is never used). It needs at least half of the criterion's words in one line, else no quote, so the criterion is a missing signal. Score = 100 × shared words ÷ the criterion's words. It judges by words, not meaning ("leadership" does not match "led"), so the pack's CVs are worded to read as the story: the Credit Director is Band A (100 on every claim), above the full-fit candidate (A, 83); the partial fits (one Carbon Bank, one Silico) are Band B with Missing signals; only the disguised-email CV is held back. On other CVs expect the fake to miss synonyms.

**Console:** `demo_pack_loaded` once per company (counts only), then `screening_started`, `screening_evaluated`, `screening_run_finished` for each run (3.13).

**Walked over HTTP on Dec 12 (`scripts/proof_20.sh`):** the pack's loading, both runs, names, badges, quotes, the flag, the 409, the 404s. **UNVERIFIED:** finding the Go engineer through the pool search box in Pod C (the Log contact call itself was walked), and how the pages look in a browser.

*Source: row 20. Proof 20.*

### 3.26 Workbench controls (row 21, full-app only)

**Available on:** **full-app only**. Adds four live workbench controls to the top bar, `/pool`, and the screening run page with zero schema migrations, zero new events, and zero new switch logic.

1. **Top-bar AI spend pill (`data-spend-pill`), demo mode only:** the spend ledger is one platform-wide row (all clients), so the pill reads **Platform AI spend (all clients): today $X.XX / $D.DD · total $Y.YY / $T.TT** (today runs midnight to midnight ICT; the tighter cap sets its colour) and shows only when `DEMO_INSPECTOR=1` (`scripts/fullapp_mode.sh demo`), to `Carbon Bank · HR exec`, `Carbon Bank · Recruiter` and `Silico · Delivery lead`. In proof mode nobody sees it; Silico recruiters (`Silico · Pod A/B/C`), approvers, panelists and guests never do. The drawer's spend box follows the same rule: Silico recruiters see no platform dollars there either. Clicking the pill opens the FDE Inspector drawer scrolled to its spend box (spent against the **Platform cap**, today against the **Daily cap**, reserved, remaining today and remaining in total).
2. **Top-bar Guardrails switch (`data-guardrails-switch`):** shown only to each tenant's switch role (`Carbon Bank · HR exec`, `Silico · Delivery lead`) with a confirm popover (`data-ai-confirm`) posting to existing `POST /settings/ai-screening` with a strictly validated relative `next` path (external URLs fall back to `/requisitions`), emitting the existing `ai_screening_switched` event and displaying row 19's non-dismissible `data-banner="ai-paused"` banner for that tenant only. Recruiters see a read-only status chip (`data-guardrails-status`); non-switch POSTs return `403`.
3. **Filter chips on Pool and Screening results (`data-filter-chips="pool"` / `"screening"`):** htmx partial reloads with URL sync (`HX-Push-Url` / `hx-push-url="true"`) so reloading or sharing the URL restores the exact filtered view with zero model calls.
   - `/pool`: `All`, `Available`, `Assigned`, `Senior`, `Mid`, `Junior` (server-supported `availability` & `seniority`). A name typed in **Name contains** is kept when you click a chip but never appears in the address bar or a link (`/pool?availability=available`, never `q=`); the background request still carries it (known limit B-66).
   - Screening run page: stored `band=` filter (`All`, `Band A · Strong Criteria Match`, `Band B · Partial Match — Verify Gaps`, `Band C · Low Alignment — Hold`, `Band D · Manual Review Required` [includes `insufficient_evidence`], `Held` [`not_screened`]; unknown `band=` ignored cleanly) plus per-criterion chips (`?criterion=N&sort=criterion`) and `Score ≥ 50` (`&min=50`).
4. **Evidence side panel (`GET /requisitions/{rid}/screenings/{run_id}/results/{cid}`):** clicking any candidate row in the screening run table highlights the row and loads a focused single-candidate `AI-EvidenceCard` side panel (`data-evidence-panel`) via htmx under `MASKED_QUOTES` and `tenant_tx` RLS (`404` for other pod/tenant, erased candidate, or `exec_band_L9` for a recruiter; `0` `data-cost` for Silico recruiters). Pressing `Esc` or **Close** dismisses it; without JS each row's `<a href="#ev-...">` links directly to its stacked card. While a run is still in progress the panel stays open through the 2-second refresh.
5. **Silico top nav at narrow widths:** below 1536 px, **Board imports** and **Interviews** move into a **More ▾** menu after **Impact** (Impact, Offers and the rest stay in the bar; all links show at 1536 px and wider).

**Failure path:** as `Silico · Pod A`, `POST /settings/ai-screening` answers `403` (*Only the Delivery lead can pause or resume AI screening.*) and nothing changes; a panel URL for another pod's run or a bad id answers `404`. **Event console / `/impact`:** a confirmed pause or resume adds one `ai_screening_switched` (`enabled: false|true`); chip clicks add `pool_search` on `/pool` only (a screening chip reads stored rows and writes no event); the panel writes none.

Walked over HTTP by `scripts/proof_21.sh`. Checked in a browser by Hoang, Dec 13, 2026: spend pill and Guardrails switch, Pool and screening chips, the Silico nav **More** menu at 1280/1440, the evidence panel (including during a running screening and without JavaScript).

*Source: row 21. Proof 21.*

---

### 3.27 Live AI on the hosted demo, with spend caps (row 22, full-app only)

**Available on:** full-app, the hosted demo only when Hoang has turned it on (RUNBOOK 9: `AI_SCORING_LIVE='1'`, both caps, the key). Real model, real money: well under a cent a CV.
**Setup:** none for viewers. The reset's pre-runs stay on the simulator; only pressing **Start** calls the real model.

1. **Carbon Bank · HR exec:** the top bar reads **Platform AI spend (all clients): today $X.XX / $0.50 · total $Y.YY / $3.00**. Click it: the FDE Inspector shows spent against the **Platform cap**, today against the **Daily cap**, reserved, remaining today and remaining in total, and "Scorer: live".
2. **Carbon Bank · Recruiter:** a requisition → screen candidates. The confirm panel shows the estimate and the remaining budget (the smaller of today's and the total). **Screen N candidates**. The run page fills with real scores; a card's Audit metadata says `model: deepseek/…`; the ledger moves by a fraction of a cent per CV (the pill shows two decimals, so a small run doesn't move it).
3. **Fallback on cue (free):** as the HR exec, in the Inspector set Fault `http_500`, Calls `3`, **Apply**, then Start a run of 3 or more CVs. The run page shows the amber banner "**The live model failed on 3 different CVs in a row; the rest of this run was scored by the fallback model.**" and the cards say **Scored by fallback model**. The simulator answered the faults: no call reached the real model and the pill did not move.

**Failure path:** over a cap, the amber banner "**AI screening paused: the AI spend limit is reached. Nothing more is spent; CVs can be retried later.**" shows and the CVs that didn't fit say **cap reached** with **Retry**: it works after midnight (Vietnam time) for the daily cap, or once the cap is raised. One stubborn CV failing 3 times shows **failed** with Retry and does not switch the run to the fallback.

**Console:** `screening_evaluated` (live model, `token_cost_usd`), `scoring_cap_reached` (`cap: daily` or `total`), `scoring_fallback_engaged` (run id, failures, code).

Walked over HTTP on the Mac against the fake model by `scripts/proof_22.sh`; the switch-on, switch-back and key checks by `scripts/proof_deploy.sh`. Checked on the real server with the real key by Hoang, Dec 13, 2026: one Start of 5 CVs ran on the pinned DeepSeek model for $0.000467 (ledger and `screening_run_finished` agree, nothing left reserved), and the switch back to sim worked. The fallback and the cap pause were walked only against the fake model (`proof_22.sh`, the tests); the browser look at the label, banner and pill passed locally (H-22-006-1).

*Source: row 22.*

---

## 4. Simulators (port 8001; any persona cookie)

### 4.1 PeopleCore (Carbon Bank payroll): http://localhost:8001/sim/peoplecore

| Control | What it does |
| --- | --- |
| **Payroll lock** line | "Not locked: hand-offs are accepted" or "LOCKED: hand-off writes are refused (423), directory reads still work"; the mode, the next monthly window, and "Now". |
| **auto** | Follows the calendar: locked from the 23rd 00:00 for 48 hours (Vietnam time). |
| **on** | Locked now, whatever the date. New hires become `held`. |
| **off** | Open now, whatever the date. Held hires are sent within 5 s. |
| **Received hires** table | Every hire it accepted: masked national ID, branch, time (ICT). No names. |

Directory reads (is this ID already a worker?) work even while locked. The sim's own API needs a bearer key and is only for the app; don't call it by hand.

### 4.2 Bench ERP (Silico): http://localhost:8001/sim/bench-erp

| Control | What it does |
| --- | --- |
| **Placement webhook** line | "Accepting placements", or "Failing the next N calls with 503". |
| **Fail the next 3 calls** | The next 3 placement sends from the ATS answer 503. Use it to show a failed hire. |
| **Clear** | Cancels the failing. |
| **Engineers** table | ERP id, seniority, skills, client, roll-off date (the 5 scheduled first), the button, "ATS answer". |
| **Roll off** | Sends a signed `engineer.rolled_off` to the ATS. Row shows "rolled off" and "202 in N ms". On main, **click once** (B-24); full-app records one roll-off whatever the clicks. |
| **Resend** | Sends the same event id again: `202` duplicate, nothing changes. |
| **Seats** (full-app only) | Pod id + Title + Headcount + **Open seat**: sends a signed `seat.opened`. Row shows "ATS answer". **Send** / **Resend** on a listed seat. A wrong pod id → 422. |
| **Received placements** | Every placement the ATS sent: time, hire ref, ERP id, start date, Signature (valid), Answer (201 first time, 200 repeat, 503 while failing). No pod names. |

### 4.3 Fake OpenRouter
Lives on the same port (`/chat/completions`) and is used only by the automated tests. No page, nothing to click. **UNVERIFIED** by hand. In demo mode it answers each criterion with the best-matching CV line, scored by shared words (3.25).

Fault injection (full-app, `DEMO_INSPECTOR=1` with `AI_SCORING=sim` or live on; set from the FDE Inspector drawer; in live mode the simulator answers the fault, never the real model) is **global**: one fault plan in the simulator for both demo tenants, so a fault set as Silico also fails Carbon Bank's next calls. Every reset clears it (`--reset` and `scripts/demo_reset.sh` re-migrate; `--reset-hires` sets it back to none and says `fault plan cleared`): the drawer then reads **No fault**.

---

## 5. Proofs and tests

Commands run from `/Users/cleon/Development/artifact10` with the stack up. A proof script prints PASS/FAIL lines and ends with `PROOF-NN live checks: ALL PASS`, exit 0. **Every proof except proof_02 wipes the demo DB** and leaves a fresh seed (so /impact is empty afterwards): run `demo_activity.sh` last.

### 5.1 Full-app (measured Dec 9)

| Command | Takes | A pass looks like |
| --- | --- | --- |
| `scripts/run_proofs.sh` (all twenty-one scripts, one after another; `scripts/run_proofs.sh 07 09` for some) | **about 12 min** (Dec 13) | A totals line per script (`PROOF-NN live checks: ALL PASS`, or `PROOF-NN: N PASS / 0 FAIL`) and `PROOF-deploy: 44 PASS / 0 FAIL`, each followed by "(counted in its log: N PASS lines, 0 FAIL lines)". `deploy` swaps the dev stack for the hosted-demo override and back (1.6), so the dev stack restarts once; `16` recreates app and worker in sim mode and back |
| `docker compose -p ats-fullapp exec app pytest` | **676 s (about 11 min)** | `2264 passed, 12 skipped, 1 warning in 676.33s` (Dec 13, row 22 branch, 0 failed; 12 skipped = the dashboard tests held for B-43; the warning is a harmless OpenTelemetry deprecation) |
| `scripts/smoke_00.sh` | about 7 s | `PASS: AC-00-01` |

PASS lines per proof: 01 → 61, 02 → 63, 03 → 129 (includes 02: don't add both), 05 → 27, 06 → 37, 07 → 78, 08 → 78, 09 → 144, 10 → 113, 11 → 47, 12 → 41, 13 → 39, 14 → 62, 15 → 90, 17 → 30, 18 → 30, 19 → 24, 21 → 24, 16 → 63, 20 → 49, 22 → 20, deploy → 110. `proof_16.sh` switches app and worker to `AI_SCORING=sim` and `DEMO_INSPECTOR=1` and puts them back on the previous mode on any exit (even Ctrl-C). **Proofs 01–15, 17–19, 21 and `run_proofs.sh` check the running app and worker first** and refuse with `REFUSED: Proofs need AI_SCORING=standin and DEMO_INSPECTOR=0 locally; you have AI_SCORING=… DEMO_INSPECTOR=… (app), worker AI_SCORING=…` (exit 3) if the stack runs the sim scorer or the inspector (a `.env` value or a shell variable), or says the stack isn't up. Run **`scripts/fullapp_mode.sh proof`** (recreates app and worker with `AI_SCORING=standin` and `DEMO_INSPECTOR=0` through environment overrides; `.env` is not edited; it prints `mode: proof (…)`), run the proofs, then **`scripts/fullapp_mode.sh demo`** (`sim` and `1`) to get the inspector and the fake model's faults back. A plain `scripts/fullapp_up.sh` goes back to your `.env` values, so switch after it; `16`, `20` and `deploy` don't check (they switch the environment themselves). **With the demo pack loaded they refuse too** (`REFUSED: the demo pack is loaded (N rows); proofs need the plain seed.`, exit 3): run `--reset` first (3.25). `20` itself loads the pack through `fullapp_mode.sh demo` and removes it with `--reset` at the end.

### 5.2 Main (measured Dec 9, on the throwaway copy)

Run each from the main folder with `COMPOSE_PROJECT_NAME` set to the stack (1.4). Main has no `run_proofs.sh`.

| Command | Took | Result |
| --- | --- | --- |
| `scripts/smoke_00.sh` | 7 s | `PASS: AC-00-01` |
| `scripts/proof_01.sh` | 8 s | ALL PASS |
| `scripts/proof_03.sh` (includes proof_02) | 54 s | ALL PASS |
| `scripts/proof_05.sh` | 5 s | ALL PASS on the first run (see B-28) |
| `scripts/proof_06.sh` | 4 s | `PROOF-06: 34 PASS / 0 FAIL`, ALL PASS (see B-29) |
| `scripts/proof_07.sh` | 23 s | `PROOF-07: 78 PASS / 0 FAIL`, ALL PASS |
| `docker compose exec app pytest` | 124 s | `768 passed, 1 warning in 123.23s` |

I did not count the PASS lines of each main proof (README's counts: 01 → 61, 03 → 129, 05 → 27, 06 → 34, 07 → 78). `proof_02.sh` alone was not run on main (it runs inside 03).

### 5.3 Known flakes

- **B-28 (main only):** PROOF-05's second fix POST can race the worker: the answer is "Already imported." instead of "Already being imported.", and the check fails. **Rerun PROOF-05 once.** (Fixed on full-app. Passed first time on main on Dec 9.)
- **B-29 (main only):** PROOF-06 prints **34** PASS for 37 checks (the page scans are counted in a subshell). A failing page scan would not turn the total red, so on main read the PASS/FAIL lines, not just the total. Full-app prints 37 / 0.
- **Blind-CV latency (B-41, full-app only, not on main):** `scripts/proof_08.sh` "p95 <= 50 ms" on the long CV (28,078 characters) fails about 1 run in 10 on this machine, also on the code before FIX-04 (Dec 9: 10 runs, p95 39.5–59.7 ms). **Rerun PROOF-08 once.** Name matching takes ~85% of the time.
- **Clock skew (B-37, main and full-app, not fixed):** `tests/test_bench_erp_sim.py::test_bench_sim_clock_skew_over_300_s_is_401[301]` fails once in a while (it plants "now + 301 s" and rounding can make that exactly 300). **Run the suite once more**; it passes. It passed on Dec 9 in all runs.

---

## 6. Recording runbook (release/final)

The final recording and every demo, on the Mac and on the hosted demo, run from **`release/final`**: a full-app branch, moved up to `full-app` at the freeze ([RUNBOOK](../deploy/RUNBOOK.md) "Freeze"). `main` stays frozen at `week3-submission` as the Week 3 record: never record or demo from it (1.3 is only for looking at that record).

Before anything: `git log --oneline -1 release/final` and `git log --oneline -1 full-app` show the same commit. If not, do the freeze first.

### 6.1 On the Mac

1. Stop any other stack: `docker compose -p artifact10 down` (and `docker compose -p main-proof down -v` if that throwaway copy exists, 1.4).
2. `git status` clean (commit first), then `git checkout release/final`.
3. To show the Inspector, faults or a pause (3.15–3.18): `.env` has `DEMO_INSPECTOR=1` and `AI_SCORING=sim` (see `.env.example`). Without them those parts are simply not there.
4. `scripts/fullapp_up.sh`. Ready when `curl -s http://localhost:8000/healthz` prints `{"ok":true}`.
5. (Only if you want the proofs.) `scripts/run_proofs.sh` (5.1). They wipe the DB.
6. `docker compose -p ats-fullapp exec app python -m app.seed --reset` (a proof leaves it freshly seeded already). For the screening story, then `scripts/fullapp_mode.sh demo` (or `python -m app.seed --demo-pack`) to add the demo cases (3.25).
7. `scripts/demo_activity.sh` **last** (about 10 s). It prints "demo_activity: done". It drives only real routes: the three board imports, a new Carbon Bank hire held by the lock then sent, the Silico roll-off of `ERP-ENG-138` and a Pod A placement for `ERP-ENG-100`. A second run on the same DB refuses ("this database already has its imports"): reset first if you must.
8. Pre-flight: local `.env`: `AI_SCORING=sim` for the recording (faults need it). Signed in as the HR exec: the **FDE Inspector** drawer shows **No fault** (press **Clear** if not), "Scorer: sim", and "AI screening: On" (Silico too: Delivery lead).
9. Open http://localhost:8000/impact and record. The lock is back on `auto`.

Story cases it leaves untouched for you: `ERP-ENG-111` (roll off, Đặng Thanh Giang), `ERP-ENG-136` (two-pod placement, Huỳnh Bảo An), `ERP-ENG-137`, the three seeded hires, and the five task-2 candidates (imported by the script). Already used by the script, so don't show them as new: `ERP-ENG-138` (rolled off) and `ERP-ENG-100` (placed).

### 6.2 On the hosted demo (https://prats.uspark.space)

1. The server runs `release/final` (RUNBOOK "Freeze"; `git log --oneline -1` there shows the freeze commit) and `.env.prod` has `AI_SCORING=sim` and `DEMO_INSPECTOR=1`.
2. On the server: `scripts/demo_reset.sh --with-activity` (RUNBOOK 4).
3. Pre-flight as in 6.1 step 8: **No fault**, "Scorer: sim", AI screening On for both companies.

### Known issues (read before pressing record)

| Item | What happens | What to avoid on camera |
| --- | --- | --- |
| Restart during screening (FIX-05) | A worker stopped in the middle of scoring a CV leaves that CV "running": the run looks stuck. | **Don't restart the stack during a screening demo.** If it happens, the run recovers by itself within about 2 minutes. |
| B-39 (also reachable) | The console shows *that* another pod acted (ids only). | Keep the console folded or off-screen while you switch pods during the notes and contact steps. |
| B-38 (also reachable) | Some Silico "junior" CVs claim 8–10 years (I saw 8 on a junior). | Don't open a junior's CV and call them junior on camera; search by skill instead. |
| Cached CVs (row 16) | A CV already screened with the same criteria is a cache hit: no call is made, so a fault or a pause has nothing to act on. | Before a fault or pause, **change a criterion** or screen CVs not screened yet. |
| Faults are global (row 16) | A fault set as one company also fails the other company's next calls. | **Clear** the fault before switching to the other company's story. Every reset clears it. |
| The drawer starts closed (row 16) | With `DEMO_INSPECTOR=1` the event console sits inside the FDE Inspector drawer. | Open the drawer before showing events; it stays open in this browser. |
| Proofs refuse while the demo pack is loaded (row 20) | `REFUSED: the demo pack is loaded…`, exit 3. | `--reset` before the proofs; `scripts/fullapp_mode.sh demo` loads the pack again after. |
| B-41 (only if you show proofs) | `proof_08.sh` "p95 <= 50 ms" fails about 1 run in 10 on this machine. | Rerun PROOF-08 once. |

---

## Unverified (delete a line when you've done it)

1. **Nothing was clicked in a browser.** Looks, layout, the live refresh of job rows, hire rows and the console panel, and the **private window** guest step were not seen. Responses were checked over HTTP.
2. **Main from the artifact10 folder** (checkout main + `docker compose up`): not run (1.3). The throwaway copy was used.
3. `--reset-hires` on main.
4. Carbon Bank **Retry** / **Cancel hire** buttons (a failed Carbon Bank hire was never made). Silico's Retry was pressed.
5. The real **23rd–24th lock window** with `auto`.
6. **Erasing in a browser** (row 14): Hoang clicked it through on Dec 10 (H-14-005-1, 2, H-14-006-1: PASS). Not walked by hand: the `screening_in_progress`, `import_in_progress` and `busy` refusals (3.14).
7. A **clock-skew** 401 by hand.
8. The "**couldn't be masked safely**" blind-CV message; importing the `cv_pii_board.py` file by hand.
9. An **expired** guest link; a second link on one list.
10. **Live AI mode** (both live scripts; only `--dry-run` of the smoke one was run).
11. Row 16: clicked through in a browser by Hoang on Dec 10 (H-16-004-1, H-16-006-1/2, H-16-007-1: PASS). The recording from `release/final` (6.1, 6.2): not walked yet.
12. Per-proof PASS counts on main were not counted (`ALL PASS` was seen).
13. The fake OpenRouter endpoint by hand.
14. Row 19 browser checks (`H-19-005-1` shell/banners, `H-19-006-1` EvidenceCard/HITL, `H-19-006-2` Silico white-label/FinOps, `H-19-007-1` guest compliance/white-label): not yet clicked in a browser.
15. Row 20: the browser checks (`H-20-004-1`, `H-20-004-2`, `H-20-005-1`); the hosted pre-run on the real server (`scripts/demo_reset.sh` there); Pod C finding the Go engineer through the pool search box.