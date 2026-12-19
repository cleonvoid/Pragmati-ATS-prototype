# RUNBOOK: the hosted demo on a VPS

For: Hoang, at a terminal on the server. Every block is copy-paste. What you should see follows each one.

**What runs:** the full-app stack (`app`, `sims`, `worker`, `db`, one-shot `init`) plus **Caddy** on ports 80/443.
- https://prats.uspark.space → the ATS. https://sims.prats.uspark.space → the simulators (PeopleCore, Bench ERP).
- Both ask for one login (the app's sign-in page, `/signin`; one 24-hour cookie for both names) before anything else, **except a guest review link**: `/g/<token>` and the pages it
  leads to (`/guest…`, the decision form, `/static/…`) skip the login, because the link's own token is the guest's login.
  A wrong or expired token gets the app's own 404/410, never another page. The 7 open guest routes: `GET /g/{token}`,
  `GET /guest`, `GET /guest/items/{item_id}`, `POST /guest/items/{item_id}/feedback`, `POST …/reschedule`,
  `POST …/slots/{slot_id}/pick`, `POST /v1/shortlists/{shortlist_id}/approve`. Plus `/static/*` and the form, `/signin`.
- Nothing else is open to the internet: the app, sims and database publish no port.
- AI screening is **sim** (`AI_SCORING=sim`: the simulators' fake model, free, faults on cue), or **live** only when you
  turn it on with both caps and the key (section 9; the key reaches the worker only).
- **From the freeze on, the server runs `release/final`** (section 7.1), the branch the final recording and demos use.
- Files: `docker-compose.prod.yml` (the override), `Caddyfile`, `.env.prod.example`, `scripts/demo_reset.sh`.

**Checked on the Mac on Dec 10, 2026** by `scripts/proof_deploy.sh` (part of `scripts/run_proofs.sh`): this override, the
real hostnames through `curl --resolve`, Caddy's internal certificates. **On the real server** (Hoang, Dec 10, 2026):
HTTPS and the login box on both names, the persona picker, a guest link opening without the password. The sims' bare
`/` shows the "Pragmati simulators" landing page from row 16 on (B-44; checked on the server by Hoang, Dec 13, 2026, at `7620c29`).

Sized for Ubuntu with 2 vCPU and 2 GB of RAM. The whole stack used about 200 MB idle when tested.

> **Never push a local image anywhere** (no `docker push`, no registry). Images built on the Mac before `.dockerignore`
> existed (Dec 10, 2026) copied `.env` and `.env.live` into the image (`COPY . .`). Rebuild once on the Mac
> (`scripts/fullapp_up.sh` rebuilds) and delete old copies with `docker image prune`. The server always builds its own
> image from the checkout.

---

## 0. The one command to remember

Every Compose command on the server goes through this alias. It goes to the checkout folder and names the project
(`ats-fullapp`), both files and the env file, so nothing falls back to dev defaults.

~~~bash
cat >> ~/.bashrc <<'EOF'
alias dc='cd ~/Pragmati-ATS-prototype && docker compose -p ats-fullapp -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.prod'
EOF
source ~/.bashrc
~~~

---

## 1. A fresh Ubuntu box

### 1.1 DNS (at your DNS provider, before anything else)

Two `A` records under `uspark.space`, both pointing at the server's public IP: **`prats`** and **`sims.prats`**. Check
from your Mac:

~~~bash
dig +short prats.uspark.space sims.prats.uspark.space
~~~

You see the server's IP twice. Caddy can't get certificates until this is right.

The persona cookie is set for `prats.uspark.space`, so it reaches `sims.prats.uspark.space` and nothing else under
`uspark.space` (your other Uspark app never sees it).

### 1.2 Firewall

~~~bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw enable
sudo ufw status
~~~

You see 22, 80, 443 (tcp) and 443/udp allowed. Docker's own published ports skip ufw; only Caddy publishes any.

### 1.3 Add 2 GB of swap (do this before the first build)

~~~bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h
~~~

You see `Swap: 2.0Gi`. The `fstab` line keeps it after a reboot.

### 1.4 Install Docker (official apt repository)

~~~bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER
~~~

Log out and back in (for the `docker` group), then:

~~~bash
docker compose version
~~~

You see `Docker Compose version v2.24` or newer (the override uses `!reset`, which needs 2.24+).

### 1.5 Clone

~~~bash
cd ~
git clone --branch full-app https://github.com/cleonvoid/Pragmati-ATS-prototype.git
cd Pragmati-ATS-prototype
git log -1 --oneline
~~~

If the repository is private, GitHub asks for a username and a **personal access token** (read-only, this repo only)
as the password. Deploy `full-app` (until the final freeze: then `release/final`, section 7.1). The tag
`week3-submission` keeps the graded Week 3 state; `main` is no longer frozen and points at `release/final` from the freeze on.

---

## 2. Create `.env.prod`

~~~bash
cp .env.prod.example .env.prod
chmod 600 .env.prod
~~~

Then open it (`nano .env.prod`) and replace every `change-me` with its own random value (the app and the worker refuse to
start while any secret is still `change-me`, empty or a dev default: FIX-07). Make one with:

~~~bash
openssl rand -hex 24
~~~

Keep the single quotes around each value. Leave `APP_HOST`, `SIMS_HOST` and `COOKIE_DOMAIN` as they are (they match
the DNS names). Leave `AI_SCORING_LIVE='0'` and the key line commented out: live AI is section 9.

`POSTGRES_PASSWORD` is fixed the first time the database starts. Changing it later in `.env.prod` alone locks
`init` out. The other DB passwords are applied again on every start, so they can change.

### 2.1 Set the sign-in password

~~~bash
cd ~/Pragmati-ATS-prototype
docker compose -p ats-fullapp build app
docker run --rm -it pragmati-ats:fullapp python -m app.web.site_login
~~~

It asks for the password twice (nothing shows while you type, at least 12 characters), then prints one line, `SITE_LOGIN_HASH='scrypt:…'`.
Put that line in `.env.prod` (`nano .env.prod`), next to `SITE_LOGIN_USER='demo'`. Only the hash is stored.

Give the plain password to the people watching the demo. Never commit it, and never put it in `.env.prod`. Guests
with a review link don't need it.

To change it later: make a new line the same way, replace the old one, then `dc up -d app`. A new password signs everyone out.

### 2.2 Clear a sign-in block

Ten wrong tries from one address in 10 minutes block new sign-ins from that address (`429`) until the 10 minutes pass. People already
signed in keep working. To clear every block at once (a few seconds of downtime, nobody is signed out):

~~~bash
dc restart app
~~~

### 2.3 Check `.env.prod` before every start

~~~bash
cd ~/Pragmati-ATS-prototype
scripts/check_env_prod.sh
~~~

It prints each secret's **name** and `ok`, `EMPTY`, `PLACEHOLDER`, `SHORT` or `NOT_A_SCRYPT_HASH`, never a value. It also lists variables
that `.env.prod.example` has and `.env.prod` lacks, shows `AI_SCORING` and `DEMO_INSPECTOR` (they must be `sim` and `1`), checks live AI (sim: no key needed, a
leftover key is a warning; live: the key `ok` and both caps in range, section 9), and checks the Caddyfile still filters the search term (`delete q`) and has no access log. It ends with
`RESULT: ok` (exit 0) or `RESULT: fix the lines above` (exit 1). Run it after every `git pull` and before `dc up --build -d`.

To add a missing secret without ever seeing it (nothing prints; the first line adds a newline if the file lacks one):

~~~bash
[ -n "$(tail -c1 .env.prod)" ] && echo >> .env.prod
echo "PANELIST_1_DB_PASSWORD='$(openssl rand -hex 24)'" >> .env.prod
~~~

Use the missing variable's name. For the two flags: `echo "AI_SCORING='sim'" >> .env.prod` and `echo "DEMO_INSPECTOR='1'" >> .env.prod`.
No `ALTER ROLE` and no re-init: the `init` service restates every database login's password from `.env.prod` each time it runs
(`app/db/migrate.py` `ensure_roles`), and `dc up --build -d` runs it. The exception is `POSTGRES_PASSWORD` (section 2).

### 2.4 Go back to the old login (basic auth)

The old setup is kept in `Caddyfile.basic`. It needs the old `BASIC_AUTH_USER` and `BASIC_AUTH_HASH` lines, so leave them in `.env.prod`.

**Only the login** (the new code keeps running, data stays, a few seconds):

~~~bash
cd ~/Pragmati-ATS-prototype
grep -c '^BASIC_AUTH_HASH=' .env.prod                          # 1: the old hash is still there
[ -n "$(tail -c1 .env.prod)" ] && echo >> .env.prod
echo "CADDYFILE='Caddyfile.basic'" >> .env.prod
dc up -d --force-recreate --no-deps caddy
curl -sI https://prats.uspark.space/ | grep -i www-authenticate  # Basic: the old login is back
~~~

To return to the new sign-in page, remove the `CADDYFILE` line from `.env.prod`, then recreate caddy:

~~~bash
cd ~/Pragmati-ATS-prototype
sed -i '/^CADDYFILE=/d' .env.prod
dc up -d --force-recreate --no-deps caddy
~~~

**Everything** (the code from before the hackathon branch; no migration, so data stays):

~~~bash
cd ~/Pragmati-ATS-prototype
sed -i '/^CADDYFILE=/d' .env.prod
git checkout release/final       # or the commit you noted before the deploy
dc up --build -d
dc up -d --force-recreate caddy
curl -sI https://prats.uspark.space/ | grep -i www-authenticate  # Basic
~~~

---

## 3. Start it

~~~bash
dc up --build -d
dc ps -a
~~~

The first build takes a few minutes. You see `init` = `Exited (0)`, and `app`, `sims`, `worker`, `db` (healthy) and
`caddy` = `Up`. A missing value in `.env.prod` stops `up` before anything starts, with
`required variable X is missing a value: set it in .env.prod`.

Watch Caddy get the certificates (about 10 to 30 s):

~~~bash
dc logs caddy | grep -i "certificate obtained"
~~~

You see one line for each name. Then, from your Mac:

~~~bash
curl -s -o /dev/null -w '%{http_code}\n' https://prats.uspark.space/login
curl -s -o /dev/null -w '%{http_code}\n' https://prats.uspark.space/signin
curl -s -o /dev/null -w '%{http_code}\n' https://prats.uspark.space/g/not-a-real-token
~~~

You see `401`, `200` (the form), then `404` (the guest path skips the login; the app refuses the token). In a browser: the
sign-in page, then the persona picker.

---

## 4. Reset the demo data (before each demo or rehearsal)

~~~bash
cd ~/Pragmati-ATS-prototype
scripts/demo_reset.sh
~~~

You see `seed loaded: {'candidates': 56, 'hires': 3, 'submittals': 6, 'pod_notes': 4, 'sim_bench_engineers': 40}`,
then `healthz 200 {"ok":true}` and every service `Up`. Everything typed during the last demo is gone, and `/impact`
starts empty.

It also loads the demo cases pack (12 fake candidates and two open requisitions, `python -m app.seed --demo-pack`) and starts
one screening run per company through the normal Start path; the worker finishes them in a few seconds. You see
`demo pack: loaded 12 candidates, 2 requisitions, 2 submittals`, then `demo pack: carbon_bank run started (5 candidates,
sim-v1)` and the same for `silico` (`standin-v1` if the server runs the stand-in), between `seed loaded` and `healthz`.
Both requisitions' run pages ("Corporate Credit Director", "Principal Java Architect") are then already filled with
evidence cards. If the pack's runs are refused, `demo_reset.sh` stops with the refusal code (HOW-TO 3.25).

**With `/impact` filled** (imports, a payroll-lock hire, a roll-off, a placement; about 30 s):

~~~bash
scripts/demo_reset.sh --with-activity
~~~

Same as above, then `demo_activity.sh` runs in a one-off app container **inside the compose network** (it calls
`http://app:8000` and `http://sims:8001` directly, not through Caddy). You see its steps, ending with `demo_activity:
done` and `cb: tiles with no events yet: none`. Silico's import tile stays empty on purpose (it imports nothing for
Silico). To run it alone on a freshly reset database:

~~~bash
dc run --rm --no-deps -T -e BASE_URL=http://app:8000 -e SIMS_URL=http://sims:8001 app bash scripts/demo_activity.sh
~~~

A second run on the same data stops with `Already run on this database`: reset first.

Lighter, between two takes (only Carbon Bank's hires and the payroll lock go back; imports, notes and Silico stay):

~~~bash
dc exec app python -m app.seed --reset-hires
~~~

### 4.1 Set the stage for the hackathon agent (Silico Pod C)

In a terminal, never with the output sent to a file (the link is a login):

~~~bash
cd ~/Pragmati-ATS-prototype
scripts/hackathon_reset.sh
~~~

It runs `demo_reset.sh` (everything from the last run is gone, guest links too), rolls off `ERP-ENG-111` in the Bench ERP simulator, makes
Pod B's "Backup shortlist" with that engineer, then checks Pod C's search (Go, senior). You see `Pod C sees: La Quang Vinh submitted in
another pod; Dang Thanh Giang available, not shortlisted;` and `Trinh Quoc Khai available from 2027-01-04, not shortlisted` (the second
choice: Go, gRPC, Kubernetes, no pod has submitted them), then the 24-hour guest link as the last line. **Copy it: it is shown once and
stored nowhere.** Run the script again for a new one; the old link stops working. If a check fails you see `hackathon_reset: FAILED: …`,
exit code 1 and no link: fix what it names (often `dc ps`: is the worker up?) and run it again.

**Pre-event checklist**
- [ ] Live AI is off and the key is removed (9.5): the checks there show `absent`, then `sim` and `0`.
- [ ] `scripts/hackathon_reset.sh` ended with a link, less than 24 hours before the demo.

---

## 5. Logs

~~~bash
dc logs -f --tail=100 app worker      # Ctrl+C to stop following
dc logs --tail=50 caddy               # certificates, TLS errors
dc logs --tail=50 sims
~~~

The app logs method, route, status and latency only (no query strings, no names, no guest token). Caddy keeps no
access log. Each container's log stops at 3 files of 10 MB (`docker-compose.prod.yml`), so the disk can't fill up.

---

## 6. Memory and disk

~~~bash
docker stats --no-stream
free -h
df -h /
~~~

`docker stats` lists each container's memory. Idle when tested: app about 60 MB, sims 55 MB, worker 40 MB, db 35 MB,
caddy 15 MB. If `free -h` shows swap in steady use, the box is too small. Old images pile up after updates; clear them
with:

~~~bash
docker image prune -f
~~~

---

## 7. Update to a new commit

~~~bash
cd ~/Pragmati-ATS-prototype
git fetch origin
git checkout full-app
git pull --ff-only
git log -1 --oneline        # or: git checkout <commit> to deploy one exact commit
dc up --build -d
dc ps -a
~~~

`init` runs again and applies any new migration. Data stays. Then run `scripts/demo_reset.sh` if the demo needs a fresh
seed. Run `scripts/check_env_prod.sh` (2.3) first: it lists any variable `.env.prod.example` gained that `.env.prod` lacks.

---

### 7.1 Freeze: the final release (`release/final`)

Done at the final freeze (Dec 14), after the last row. The current checkpoint is whatever `release/final` points at
(`git log -1 release/final`); it moves only with the steps below. From the freeze on the server **tracks `release/final`**, not `full-app`: in section 7 read
`git checkout release/final` for `git checkout full-app`.

On the Mac (after the last row's PROOF is OK'd):

~~~bash
git checkout full-app
git merge --no-ff feat/NN-name          # the last row's branch, as every row is merged
git push origin full-app
git checkout release/final
git merge --ff-only full-app            # a fast-forward: release/final is already inside full-app
git push origin release/final
git log --oneline -1 release/final      # the same commit as full-app
git checkout main
git merge --ff-only release/final       # main points at the final release from the freeze on
git push origin main
git log --oneline -1 main               # the same commit as release/final
~~~

`--ff-only` refuses if `release/final` or `main` ever got a commit of its own: stop and look, don't force it. Never
move or delete the tag `week3-submission` (the graded Week 3 state).

On the server (the check in the second step lists any variable to add to `.env.prod` first; **run it at the freeze**):

~~~bash
cd ~/Pragmati-ATS-prototype
git fetch origin
git checkout release/final
git pull --ff-only
git log -1 --oneline        # the freeze commit
scripts/check_env_prod.sh   # RESULT: ok, or fix what it lists (2.3)
dc up --build -d
dc up -d --force-recreate caddy   # a changed Caddyfile is not seen otherwise (a bind-mounted file); certificates stay
scripts/demo_reset.sh --with-activity
~~~

You see what sections 3 and 4 show. Then click through section 7.2.

### 7.2 After a deploy: click through

On https://prats.uspark.space, after `scripts/demo_reset.sh` (the first dress rehearsal, Dec 13, passed items 1 to 7 and 9, checked by Hoang; 8 has not been run yet; 10 is the cleanup). Sign in with the demo login, then:

1. **Run pages with names.** Carbon Bank · Recruiter → Requisitions → "Corporate Credit Director" → its run: 5 of 5 done, a name on every row and card, one "Held for review: possible hidden contact". Silico · Pod A → Pod Demands → "Principal Java Architect" → its run: names, "possible instructions in CV", no phone or GitHub address in a quote.
2. **Guest link, no sign-in page.** Carbon Bank · Recruiter → Shortlists → add a candidate → Share with hiring manager → open the link in a private window: "Candidates to review" at once. A link with one letter changed: the 404 page.
3. **Spend pill.** Carbon Bank · HR exec: "Platform AI spend (all clients): today $X.XX / $D.DD · total $Y.YY / $T.TT" in the top bar; Silico · Pod A shows none.
4. **Guardrails pause and resume.** Carbon Bank · HR exec: pause → amber "AI Scoring Paused" banner on Carbon Bank pages only; resume → gone. Leave it resumed.
5. **Silico theme and terms.** Silico · Pod A: Pod Demands, Internal Bench (Rolling Off), Placements; Ctrl+F "Pragmati" on Pod Demands, Pool, a run page and a Silico guest link finds nothing; check the tab titles.
6. **Sims landing page.** https://sims.prats.uspark.space/ → the sign-in page if you aren't signed in yet → "Pragmati simulators" with links to PeopleCore and Bench ERP (pick a persona on the app first if a `/sim/…` page answers 401).
7. **Memory.** On the server: `free -h` and `docker stats --no-stream`. Dec 13: about 280 MiB for all containers, 676 MiB of 1.9 GiB used, 76 MiB of swap.
8. **Pre-flight.** Carbon Bank · HR exec → open the FDE Inspector (drawer): **No fault**, "Scorer: sim" (or "Scorer: live" when section 9 is on), "AI screening: On". Same as Silico · Delivery lead. If a fault shows, press **Clear**.
9. **Panelists can sign in.** First, on the server, prove both database logins work (prints role names only):
   `dc exec -T app python -c "import os, psycopg; [print(psycopg.connect(host=os.environ['DB_HOST'], dbname=os.environ['DB_NAME'], user=f'pragmati_panelist_{n}', password=os.environ[f'PANELIST_{n}_DB_PASSWORD']).execute('select current_user').fetchone()[0]) for n in (1, 2)]"`
   You see `pragmati_panelist_1` and `pragmati_panelist_2`. Then in the browser: Carbon Bank · Recruiter → Interviews → create an interview with Branch interviewer and Technical interviewer, offer two slots, **Confirm slot**. Switch to **Carbon Bank · Branch interviewer**: you land on Interviews (no 403), open the interview, see "Submit your scorecard to view the rest of the panel.", submit a scorecard, and both scorecards show. Repeat as **Carbon Bank · Technical interviewer**. The console shows `interview_scorecard_submitted`. A panelist who opens any other page (the home page `/`, say) gets `{"detail":"Panelists see only interviews."}` with a 403: that is the gate working. Go to `/interviews`, or open `/login` to pick another persona.
10. **Clean up.** Item 9 leaves an interview behind: run `scripts/demo_reset.sh` again before a demo.

Any failure: `dc logs --tail=50 app worker caddy` (section 5). A panelist page that answers 500 and a log line with `password authentication failed` means that login's password and the database disagree: run `dc up -d` (the `init` service restates every login) and try again.

### 7.3 Deploy the hackathon version (`hackathon-base`, Sunday Dec 20)

On the Mac: `git push -u origin hackathon-base`. Then on the server:

~~~bash
cd ~/Pragmati-ATS-prototype
git rev-parse --short HEAD | tee ~/before-hackathon.txt      # the commit to go back to
git fetch origin
git checkout hackathon-base
git pull --ff-only
git log -1 --oneline
docker compose -p ats-fullapp build app
docker run --rm -it pragmati-ats:fullapp python -m app.web.site_login   # type the password twice; it prints SITE_LOGIN_HASH='…'
nano .env.prod                                                # add the two lines below; keep the BASIC_AUTH_* lines
~~~

The two lines: `SITE_LOGIN_USER='demo'` and the `SITE_LOGIN_HASH='scrypt:…'` line just printed. In the same edit, turn live AI off and delete the
key line (9.5). Then:

~~~bash
scripts/check_env_prod.sh                    # RESULT: ok (BASIC_AUTH_* listed as "not in the example" is fine)
dc up --build -d
dc up -d --force-recreate caddy              # a changed Caddyfile is not seen otherwise
curl -s -o /dev/null -w '%{http_code}\n' https://prats.uspark.space/pool            # 401
curl -s -o /dev/null -w '%{http_code}\n' https://sims.prats.uspark.space/            # 401
curl -s -o /dev/null -w '%{http_code}\n' https://prats.uspark.space/signin          # 200
curl -s -o /dev/null -w '%{http_code}\n' https://prats.uspark.space/g/not-a-token   # 404: guests still skip the sign-in
scripts/hackathon_reset.sh                   # the guest link is the last line: copy it
~~~

Then by hand: sign in with the password manager; open the guest link on a phone using mobile data; make 10 wrong tries on the laptop and
sign in on the phone (it must work); clear the block with `dc restart app`. Then do the two Claude Duet test
runs, with `scripts/hackathon_reset.sh` before each. Only when **both** pass, create the tag `hackathon-safe`, from the Mac (`docs/hackathon/MONDAY.md`, rule 1).

To go back: 2.4 (only the login, or everything; the commit is in `~/before-hackathon.txt`).

---

## 8. Stop, restart, reboot

~~~bash
dc down          # stop (never -v: it deletes the database and the certificates)
dc up -d         # start again
~~~

After a server reboot everything comes back by itself (`restart: unless-stopped`); `init` runs again and changes
nothing.

---

## 9. Live AI (row 22): add the key, set the caps, switch back, remove the key

The site runs on the simulator unless you turn live on. Live makes real model calls with the course's OpenRouter key and
spends real money, so it needs three things in `.env.prod`: `AI_SCORING_LIVE='1'`, both caps, and the key. Without any
one of them the app and the worker refuse to start, and the message names the variable, never a value. The key reaches
only the `worker` container. Only a person pressing **Start** makes a live run: the pre-runs of `scripts/demo_reset.sh`
stay on the simulator. If the provider fails on 3 different CVs in a row, the rest of that run is scored by the
simulator and says so ("Scored by fallback model").

**One rule for every `.env.prod` change below:** apply it with `dc up -d app worker` (never `dc restart`: it keeps the
old environment), then run these two checks. Neither prints a secret:

~~~bash
dc exec worker sh -c '[ -z "$OPENROUTER_API_KEY" ] && echo absent || echo present'
dc exec worker printenv AI_SCORING AI_SCORING_LIVE
~~~

### 9.0 First, once: the three AI lines (even for sim)

`.env.prod.example` now lists `AI_SCORING_LIVE` and both caps, so `check_env_prod.sh` reports them missing until they are
in `.env.prod`. They are not secrets; adding them changes nothing while `AI_SCORING_LIVE` is `'0'` (each line is added
only if it isn't there yet; the first line adds a newline if the file lacks one):

~~~bash
cd ~/Pragmati-ATS-prototype
[ -n "$(tail -c1 .env.prod)" ] && echo >> .env.prod
grep -q '^AI_SCORING_LIVE=' .env.prod       || echo "AI_SCORING_LIVE='0'" >> .env.prod
grep -q '^SCORING_CAP_USD=' .env.prod       || echo "SCORING_CAP_USD='3.00'" >> .env.prod
grep -q '^SCORING_DAILY_CAP_USD=' .env.prod || echo "SCORING_DAILY_CAP_USD='0.50'" >> .env.prod
scripts/check_env_prod.sh
~~~

You see `AI_SCORING_LIVE=0 (sim: no key, no caps needed)`, `OPENROUTER_API_KEY: absent` and `RESULT: ok`.

### 9.1 Add the key (you do this; nobody else sees the key)

~~~bash
cd ~/Pragmati-ATS-prototype
nano .env.prod
~~~

In nano, at the end of the file:
- `AI_SCORING_LIVE='1'` (change the `'0'`).
- `SCORING_CAP_USD='3.00'` and `SCORING_DAILY_CAP_USD='0.50'` are already there (9.0); change them only if you want other caps (9.3).
- A new line `OPENROUTER_API_KEY='sk-or-…'`: paste the key between the single quotes.
- Leave `AI_SCORING='sim'` as it is: it is the fallback and the pre-runs' scorer.

Save with Ctrl+O, Enter, and leave with Ctrl+X. Typing the key in nano keeps it out of your shell history; never `echo` it.

~~~bash
chmod 600 .env.prod
scripts/check_env_prod.sh
~~~

You see `AI_SCORING_LIVE=1 (live)`, `OPENROUTER_API_KEY  ok` (never the key itself), `SCORING_CAP_USD=3.00`,
`SCORING_DAILY_CAP_USD=0.50` and `RESULT: ok`. Then:

~~~bash
dc up -d app worker
dc exec worker sh -c '[ -z "$OPENROUTER_API_KEY" ] && echo absent || echo present'   # present
dc exec worker printenv AI_SCORING AI_SCORING_LIVE                                     # sim, then 1
dc exec app sh -c '[ -z "$OPENROUTER_API_KEY" ] && echo absent || echo present'      # absent: the app never gets it
dc logs --tail=30 worker | grep -E 'spend cap|refusing'                                 # spend cap 3.00 USD, 0.50 USD a day
~~~

A line `refusing to start: …` names what is wrong (a cap missing or out of range, the key missing or a placeholder):
fix it in `.env.prod` and run `dc up -d app worker` again.

### 9.2 Check it works (one Start, well under a cent per CV)

1. **Carbon Bank · HR exec:** the pill reads "Platform AI spend (all clients): today $0.00 / $0.50 · total $X / $3.00".
2. **Carbon Bank · Recruiter:** a requisition → screen candidates. The confirm panel shows the live estimate and the
   remaining budget (the smaller of today's and the total). Press **Screen N candidates** once, on a filter that matches 5 CVs or fewer.
3. The run page fills with real scores; a card's **Audit metadata** says `model: deepseek/…`. The event console shows
   `screening_evaluated` (the model, `token_cost_usd`) and `screening_run_finished` (`total_cost_usd`). The pill shows two
   decimals, so a run this small doesn't move it: read the ledger instead (numbers only):
   `dc exec db psql -U postgres -d pragmati -c "select spent_usd, reserved_usd, day_usd from scoring_ledger"`. About
   $0.0001 to $0.0002 a CV; `reserved_usd` is back at `0.000000`. (Dec 13, 5 CVs: `0.000467`.)

Every Start spends: don't press it to "see it again". `scripts/demo_reset.sh` keeps the spend ledger, so money already
spent stays counted against the caps.

### 9.3 Set or change the caps

`nano .env.prod` → change `SCORING_CAP_USD` (above 0, at most 5.00) or `SCORING_DAILY_CAP_USD` (above 0, at most the
total) → `scripts/check_env_prod.sh` → `dc up -d app worker` → the two checks → `dc logs --tail=30 worker | grep 'spend cap'`
shows the new amounts.

Over a cap nothing is spent: the app shows the amber banner "AI screening paused: the AI spend limit is reached. Nothing
more is spent; CVs can be retried later." and the CVs that didn't fit show **cap reached** with **Retry**. Retry works
after midnight (Vietnam time) for the daily cap, or once you raise a cap.

### 9.4 Switch back to the simulator (keeps the key in the file)

~~~bash
cd ~/Pragmati-ATS-prototype
nano .env.prod          # AI_SCORING_LIVE='0'
dc up -d app worker
dc exec worker sh -c '[ -z "$OPENROUTER_API_KEY" ] && echo absent || echo present'   # present (still in the file, unused)
dc exec worker printenv AI_SCORING AI_SCORING_LIVE                                     # sim, then 0
dc logs --tail=30 worker | grep -c 'OPENROUTER_API_KEY is set but unused'               # 1: the reminder to remove it
~~~

No migration, reseed or code change. New Starts are simulator runs. `scripts/check_env_prod.sh` shows
`OPENROUTER_API_KEY: present, unused: remove it (warning)` and still ends `RESULT: ok`. To go live again, set `'1'`
and run the same commands.

### 9.5 Remove the key after Dec 19

~~~bash
cd ~/Pragmati-ATS-prototype
nano .env.prod          # delete the OPENROUTER_API_KEY line; AI_SCORING_LIVE='0' (the caps can stay)
chmod 600 .env.prod
scripts/check_env_prod.sh                                                               # OPENROUTER_API_KEY: absent, RESULT: ok
dc up -d app worker
dc exec worker sh -c '[ -z "$OPENROUTER_API_KEY" ] && echo absent || echo present'   # absent
dc exec worker printenv AI_SCORING AI_SCORING_LIVE                                     # sim, then 0
dc logs --tail=30 worker | grep -c 'OPENROUTER_API_KEY is set but unused'               # 0
grep -c 'sk-or' ~/.bash_history                                                          # 0: the key never reached your shell history
~~~

The site keeps running on the simulator. Nothing else on the server holds the key.

---

## Good to know

- **Who can do what:** anyone with the sign-in password can pick any persona (it is the dev picker). The data is fake.
- **Guests:** a review link works for anyone who has it, with no password, until it expires (24 or 72 h) or is revoked.
  It shows that one shortlist, masked (row 09).
- **The persona cookie** is `Domain=prats.uspark.space; Secure; HttpOnly`: it reaches `sims.prats.uspark.space` and
  is only sent over HTTPS.
- **Faults (row 16) are global** and every reset clears them (`demo_reset.sh` and `--reset-hires` too).
- **Live AI is guarded** (section 9). `refusing to start: AI_SCORING_LIVE=1 …` in the worker's or app's log names the cap
  or key that is missing or wrong. A fault set in the FDE Inspector while live is on is answered by the simulator, never
  the provider: it costs nothing.
- **Placeholder secrets are refused.** `refusing to start: DEPLOY_ENV=prod with placeholder secrets: <NAMES>` in the
  worker's or app's log: those variables in `.env.prod` are still `change-me`, empty or a dev default. Set real values
  (section 2) and start again; the message names the variables, never a value.

## How this is tested: `scripts/proof_deploy.sh`

Run on the Mac with the dev stack up (it is the last proof in `scripts/run_proofs.sh`). It never touches the dev database
(FIX-07): it runs in its own Compose project, `ats-deployproof`, with its own volumes and freshly generated random secrets
(the superuser's too; no placeholder, no dev default), in a temp folder (Caddy's `local_certs`, both real names sent to
127.0.0.1 by `curl --resolve`). The dev stack is only stopped while the proof holds :8000 and 80/443, and started again
unchanged. On exit (pass, fail or Ctrl-C) it removes `ats-deployproof` with `down -v`. It checks:
- `demo_activity.sh` from the host on a dev-mode throwaway stack and inside the prod network give the same `/impact` tiles.
- Every route of the app and the sims, tried without signing in: only the guest paths and `/signin` open. A browser is sent to the form, anything else gets `401`. `http://` → `308`. Ports 8000 and 8001 refused.
- Ten wrong tries block the address Caddy sees, whatever forwarded header the client sends; other addresses and people already signed in keep working; `restart app` clears the block. No password, cookie or search term in a log. The old login comes back with `CADDYFILE` (2.4).
- The cookie: `Domain=prats.uspark.space`, `Secure`, `HttpOnly`. The sims need the sign-in and a persona.
- A guest link: `https://prats.uspark.space/g/…`; with no password, the link, the list, an item, the stylesheet and the
  decision form all reach the app. `/g/<random>` → `404`.
- Live AI is guarded: with the flag on and no caps, the worker exits 2 and the app's startup fails; a placeholder key or
  none: the worker exits 2; no key is ever printed. With both caps and a fake key in the env file (`OPENROUTER_URL` pointed
  at the sims, so nothing can reach the provider): the key is in the worker only, the pre-runs are `sim-v1`, and 0
  requests carry the live model. Back to sim by env only: `sim-v1` with the key line left in (the worker names it unused),
  then no key and no warning. It never presses Start.
