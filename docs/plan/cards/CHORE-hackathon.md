# CHORE-hackathon: ready for the hackathon on Monday Dec 21 (5 cards)

**Status:** done (Cards 1 to 5; 1 to 4 deployed; next: Hoang deploys Card 5, RUNBOOK 7.3)  <!-- todo → doing → done -->
**Plan:** none (chore, no roadmap row; asked by Hoang Dec 19) · **Serves:** n/a · **Branch:** `hackathon-base`, cut from `full-app`

## Why
An AI agent with a cloud browser (Claude Duet on Sunday, a ChatGPT dot on Monday) uses the hosted ATS as Silico Pod C.
Caddy's basic auth is a browser dialog, not a page, so an agent or a password manager may not be able to fill it in.

## Card 1: login page (opus: access)

**Do**
- `app/web/site_login.py` (new): `GET /signin` (form), `POST /signin`, `GET /signin/check` (Caddy asks it), and the password hasher
  `python -m app.web.site_login` (asks twice, hidden, prints the hash). `/login` stays the persona picker.
- `signin.html` (new, standalone): `<form method="post">`, labelled inputs, `autocomplete="username"` and `"current-password"`.
- **Hash:** `hashlib.scrypt` (standard library, random salt), written with `:` so there are no `$` signs to quote. The bcrypt hash
  used today can't be checked without a new package, so the password is set once more (it may be the same one).
- **Cookie** `pragmati_site`: JWT, HS256 pinned, `typ: site`, 24 h in the token and in Max-Age, HttpOnly, Secure, SameSite=Lax,
  Domain `COOKIE_DOMAIN`. The key is derived from `DEV_JWT_SECRET` and the password hash, so a new password ends every session,
  the sims (which hold only the first) can't mint one, and a persona or guest token is never accepted here.
- **Attempts:** 10 failed tries per IP in 10 minutes, then `429` with Retry-After, even for the right password. The IP is the one
  Caddy sees on the connection; a forwarded header sent by the client is overwritten, never trusted. Tries are checked one at a
  time, so parallel guesses all count; success clears them. Only `POST /signin` looks at the block: people already signed in keep
  working. In memory (one app process), so `dc restart app` clears every block and signs nobody out.
- **Redirects:** the form carries `site` (`app` or `sims`) and a `path` starting with `/`, never a URL. The target is always
  `https://` + one of our two hosts + the path. The query string is dropped, so a name search never enters a URL.
- **`/signin/check`:** `204` with a valid cookie. Without: `303` to the form for a page load (GET that accepts HTML), `401` for
  everything else (curl, POST, htmx), so the login page never lands inside a polled panel.
- `Caddyfile`: `forward_auth app:8000` on both hosts instead of `basic_auth`. The guest matcher is unchanged; the one new open path is
  exactly `/signin`. If the app is down, both hosts fail closed (502).
- **Easy way back:** today's Caddyfile is kept as `Caddyfile.basic`. `CADDYFILE='Caddyfile.basic'` in `.env.prod` brings the old login
  back with the new code still running (exact commands in the RUNBOOK; the proof runs it).
- `docker-compose.prod.yml`, `.env.prod.example`, `.env.example`, `check_env_prod.sh`: `SITE_LOGIN_USER` and `SITE_LOGIN_HASH`
  replace `BASIC_AUTH_*`; only `app` gets them.
- `POD_FREE_WRITES` (routes.py) and the route list in `tests/test_cv_text_paths.py`: add the new routes.
- RUNBOOK, HOW-TO 1.6: the new login.

**Done-check**
- `tests/test_site_login.py`: right, wrong and unknown user; expired, tampered, persona and guest tokens refused; cookie flags; 429
  (also in parallel); hostile `site` and `path` values stay on our hosts; htmx gets 401.
- `scripts/proof_deploy.sh` through real Caddy: every guest path opens with no login; every other path on both hosts is blocked
  (303 for a browser, 401 otherwise); one sign-in opens both hosts; no password, token or search term in any log.
- Full suite once (a shared script changes).

**Human checks**
- H-hack-1: the password manager offers to save and fill the form. Result:
- H-hack-2 (on the server): after 10 wrong tries on the laptop, a phone on mobile data can still sign in. Result:

## Card 2: `scripts/hackathon_reset.sh` (opus: guest link)

**Do**
1. Run `scripts/demo_reset.sh` (wipes everything, so every run starts the same; older guest links stop working).
2. In the app container, call real routes only: as Pod C, `POST /sim/bench-erp/engineers/ERP-ENG-111/roll-off`; poll up to 30 s
   until Dang Thanh Giang is `available`.
3. As Pod B: create "Backup shortlist", add the engineer, create a 24 h link.
4. As Pod C, read `/pool/results` with skill=Go, seniority=senior: La Quang Vinh is `submitted_elsewhere` ("Submitted in another pod");
   Dang Thanh Giang is available and `in_pool`. Anything else: exit 1, naming the failed check, no link printed.
5. Print the link once, last, on `https://$APP_HOST`. It runs through `docker compose exec`, whose output never enters container logs
   (`run` would). No file, no `set -x`.

**Done-check:** `proof_deploy.sh` runs it twice in a row: both exit 0, one link each, the new link opens with no login, the first run's link
is refused, 0 tokens in any container's log. A planted wrong state exits 1.

## Card 3: Codex handover (sonnet: docs only)

**Do**
- `AGENTS.md`: short; points to CLAUDE.md and `.claude/rules/`, with the key commands and hard rules by name.
- `docs/hackathon/MONDAY.md`: one brief per feature (goal, files, data, acceptance checks, risks, one commit, revert).
  Known now, to go in the briefs:
  1. **QR:** `segno`, approved by Hoang if it is still pure Python with no dependencies (check at Card 3). Pin the version in the
     brief; Codex installs it on Monday, not Claude.
  2. **Board v1:** the data exists with no migration: `shortlists.created_at`, the `guest_link_opened` event (`last_used_at` moves on
     every request, so it isn't the first open), `shortlist_decisions.decided_at`. **Missing:** when the client's email went out, so
     Hoang presses a **Start** button by hand. The start stays in the browser (no new stored data); the timer stops at the recorded
     approval time. The brief says it is started by hand.
  3. **Board v2:** optional. Smallest pod-private way: the agent adds a pod note ("Skipped: <reason>") with the existing form;
     `pod_notes` is already pod-private in the database.

**Changed at approval (Hoang, Dec 19):** the tag only after both Duet runs, made on the Mac; board v2 shows "Candidate 1" and a fixed reason,
never a name or the note's text.

**Done-check:** every path and command named in both files exists; the diff holds no feature code.

## Card 4: a second-choice engineer (opus: data only)

**Do**
- Demo pack case `si-07`, Trịnh Quốc Khải (made up): senior, Go, gRPC, Kubernetes, available from 2027-01-04, no submittals, bilingual CV.
  In the pack, not the plain seed, whose counts the proofs rely on. The loader now passes on a case's optional `availability` and
  `available_from`; no migration.
- `hackathon_reset.sh` also checks that Pod C sees this engineer as available from 2027-01-04 and not shortlisted.

**Done-check:** `proof_deploy.sh` 4b catches a planted wrong state; 4c walks the story as Pod C: shortlist Giang, the guest rejects (skills gap,
with a comment), Pod C sees both, shortlist the second engineer, the guest approves on a new link. `proof_20.sh` and `tests/test_demo_pack.py`.

## Card 5: the first choice's CV fits a senior (opus: data only)

**Do**
- `ERP-ENG-111` (Đặng Thanh Giang) is senior, but the random CV said 2 years and a Finance degree (an agent noticed in testing). A hand-written
  CV in both languages: 6 years of Go, gRPC and AWS, Computer Science 2016–2020, jobs 2020–2023 and 2023–now, no Kubernetes. Name, contacts,
  skills and ERP id stay.
- `scripts/make_fixtures.py` sets it after every random draw, so no other fixture moves. `tests/test_masking.py` pins the new hash of
  `silico.json`; SPEC-08 Q1 notes the exception.

**Done-check:** regenerating changes only this CV; it masks clean; `proof_deploy.sh` 4c checks what the guest reads.

## Deploy and rollback (only on Hoang's OK)
- **Deploy:** RUNBOOK 7.3. **Clear a sign-in block:** `dc restart app` (2.2). **Rollback:** 2.4. No migration, so nothing to undo in the database.

## Pre-event checklist
- [ ] Live AI is off and the key is removed (RUNBOOK 9.5; check `absent`, then `sim` and `0`).

## Risks
- With live AI on, an agent pressing Start spends real money (checklist above).
- Anyone signed in can pick any persona. "Pod C only" is an instruction to the agent, not a lock.
