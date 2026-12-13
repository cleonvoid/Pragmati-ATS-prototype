# CHORE-deploy: hosted demo on a VPS (files and runbook only)

**Status:** done  <!-- todo → doing → done -->
**Plan:** none (chore, no roadmap row; asked by Hoang Dec 10) · **Serves:** n/a

## Why
A public demo at prats.uspark.space (sims at sims.prats.uspark.space) on Hoang's VPS (Ubuntu, 2 vCPU, 2 GB), behind a
login, stand-in AI only. Claude doesn't touch the server: it writes the files and the runbook.

## Do
- `docker-compose.prod.yml`: override. No `--reload`, no code mount, no published ports on app/sims/db, every secret
  required (`:?`), `restart: unless-stopped`, log rotation, `DEPLOY_ENV=prod`, a `caddy` service on 80/443.
- `Caddyfile`: both names behind one basic auth (hash from `.env.prod`), automatic HTTPS. Guest paths skip it:
  `/g/*`, `/guest`, `/guest/*`, `/v1/shortlists/*/approve`, `/static/*` (the link's token is the guest's login).
- `.env.prod.example` (dummy values, no AI key); `.env.prod` gitignored; `.dockerignore` keeps every env file out of the
  image (`COPY . .`).
- `app/adapters/scoring/__init__.py` `refuse_live_in_prod()`: under `DEPLOY_ENV=prod`, a live flag or any key refuses to
  start; called by `select()` (the worker, at startup) and the app's lifespan.
- `app/web/routes.py`: the persona cookie gets `Domain=$COOKIE_DOMAIN` (`prats.uspark.space`, never `.uspark.space`)
  and `Secure` in prod, so `sims.prats` sees it. Unset on a laptop: unchanged.
- `Dockerfile`: `curl` (apt), so `demo_activity.sh` runs in a one-off app container inside the compose network.
  `demo_activity.sh`: `BASE_URL` / `SIMS_URL`, SQL through psycopg where there is no docker, the persona cookie sent as a
  string (a jar would hold back the `Secure`, `prats.uspark.space` cookie from `http://app:8000`).
- `scripts/demo_reset.sh [--with-activity]`, `scripts/proof_deploy.sh` (in `run_proofs.sh`), `docs/deploy/RUNBOOK.md`,
  HOW-TO 1.6 "Hosted demo".

## Done-check
- `pytest tests/test_deploy_prod.py tests/test_standin_scorer.py`: all pass. Full suite: no failure.
- `scripts/proof_deploy.sh`: `PROOF-deploy: N PASS / 0 FAIL` (both demo_activity runs give the same `/impact` tiles; the
  password on both names; the cookie; guests without the password; `/g/<random>` 404; `/` 401; a live key refused).
- `scripts/run_proofs.sh`: every proof passes.

## Human checks (browser)
1. H-deploy-1: on the server after RUNBOOK 3, open https://prats.uspark.space: the login box, then the picker; the
   padlock shows a Let's Encrypt certificate. Result: PASS (Hoang, Dec 10, real server: HTTPS, login box, persona picker)
2. H-deploy-2: pick a persona, then open https://sims.prats.uspark.space/sim/peoplecore: the page, no 401. Result: PASS (Hoang, Dec 10, real server: HTTPS, login box). Note: the sims' `/` answers raw JSON
   `{"detail":"Not Found"}` (backlog B-44)
3. H-deploy-3: make a guest link, open it in a private window: no login box, the guest list. Result: PASS (Hoang, Dec 10, real server: opens without the password)
