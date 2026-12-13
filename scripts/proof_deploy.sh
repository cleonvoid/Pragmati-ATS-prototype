#!/usr/bin/env bash
# PROOF-deploy: the hosted-demo override (docker-compose.prod.yml + Caddyfile), run on this machine. Run on the host with
# the dev stack up (scripts/fullapp_up.sh):
#   scripts/proof_deploy.sh
#
# It never touches the dev database (FIX-07, Hoang Dec 12): everything runs in its own Compose project, ats-deployproof,
# with its own volumes and freshly generated random secrets (no placeholder, no dev default: prod refuses those). The dev
# stack is only stopped while the proof holds :8000 and the host's 80/443, and started again unchanged. On exit, pass,
# fail or Ctrl-C, the throwaway project is removed with its volumes (down -v) and its env file deleted.
# Both real hostnames are sent to 127.0.0.1 with curl --resolve, so no /etc/hosts change is needed.
#
#   1. demo_activity.sh on a dev-mode throwaway stack (from the host), and inside the prod network (demo_reset.sh
#      --with-activity): /impact shows the same tiles and figures (timestamps and ms timings aside).
#   2. The password: every path but a guest's answers 401 without it, on both names; http -> https.
#   3. The persona cookie: Domain=prats.uspark.space, Secure; the sims' page needs it.
#   4. Guests: /g/<valid token> works with no password, through to the decision form; /g/<random> -> 404.
#   5. Nothing but Caddy listens on the host: 8000 and 8001 refused.
#   6. Live AI is guarded (SPEC-22): refused without caps or with a placeholder key; with both caps and a fake key the
#      key is in the worker only and the pre-runs are sim-v1; back to sim by env only. Never presses Start.
# Bash 3.2 (macOS) compatible. Prints codes and counts, never a password, token or value.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # refuses if main's stack runs; the dev project stays ats-fullapp

DP=ats-deployproof  # the throwaway project: never the dev one
T=$(mktemp -d); FAILS=0; PASSES=0
export ENV_FILE="$T/env.prod"
DEV=(docker compose -p "$DP" -f docker-compose.yml --env-file "$ENV_FILE")
PROD=(docker compose -p "$DP" -f docker-compose.yml -f docker-compose.prod.yml --env-file "$ENV_FILE")
A=https://prats.uspark.space; SM=https://sims.prats.uspark.space
R=(-k --resolve prats.uspark.space:443:127.0.0.1 --resolve sims.prats.uspark.space:443:127.0.0.1 --resolve prats.uspark.space:80:127.0.0.1)
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
c() { curl -s "${R[@]}" -o /dev/null -w '%{http_code}' "$@"; }
tiles() { grep -E '^  (cb|pa):' "$1" | sed -E 's/header\.oldest=[^ ]+ //; s/_ms=[0-9]+/_ms=N/g'; }
teardown() {
  echo "== Remove the throwaway project ($DP, with its volumes); start the dev stack again"
  "${PROD[@]}" down -v --remove-orphans 2>&1 | tail -1
  rm -rf "$T"
  docker compose -p ats-fullapp start > /dev/null 2>&1
  for _ in $(seq 1 60); do [ "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/healthz)" == 200 ] && break; sleep 0.5; done
}
trap teardown EXIT
trap 'exit 130' INT TERM  # Ctrl-C: exit, so the EXIT trap tears down

echo "== A throwaway env file (random secrets, the superuser's too: a fresh volume)"
PW=$(openssl rand -hex 12)
HASH=$(docker run --rm caddy:2.11.1-alpine caddy hash-password --plaintext "$PW")
{
  for v in POSTGRES_PASSWORD APP_DB_PASSWORD SIM_DB_PASSWORD WORKER_DB_PASSWORD INTEGRATION_DB_PASSWORD GUEST_DB_PASSWORD \
           MASKER_DB_PASSWORD BRANCH_APPROVER_DB_PASSWORD RISK_APPROVER_DB_PASSWORD PANELIST_1_DB_PASSWORD PANELIST_2_DB_PASSWORD \
           ERASER_DB_PASSWORD DEV_JWT_SECRET GUEST_JWT_SECRET \
           PEOPLECORE_API_KEY BENCH_ERP_WEBHOOK_SECRET BENCH_ERP_EVENTS_SECRET; do
    echo "$v='$(openssl rand -hex 16)'"
  done
  echo "APP_HOST='prats.uspark.space'"; echo "SIMS_HOST='sims.prats.uspark.space'"; echo "COOKIE_DOMAIN='prats.uspark.space'"
  echo "BASIC_AUTH_USER='demo'"; echo "BASIC_AUTH_HASH='$HASH'"; echo "CADDY_TEST_OPTIONS='local_certs'"
} > "$ENV_FILE"
check "env file has every variable the override needs" 0 "$("${PROD[@]}" config -q > /dev/null 2>&1; echo $?)"

echo "== Stop the dev stack (unchanged, started again at the end); a leftover throwaway project is removed first"
"${PROD[@]}" down -v --remove-orphans > /dev/null 2>&1
docker compose -p ats-fullapp stop 2>&1 | tail -1
"${DEV[@]}" up --build -d > "$T/dev-up.txt" 2>&1 || { cat "$T/dev-up.txt"; exit 1; }
for _ in $(seq 1 120); do [ "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/healthz)" == 200 ] && break; sleep 0.5; done
check "the throwaway dev-mode stack answers" 200 "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/healthz)"

echo "== 1a. demo_activity.sh on the dev-mode throwaway stack, from the host"
"${DEV[@]}" exec -T app python -m app.seed --reset | tail -1  # the throwaway DB, reset as demo_reset.sh does in 1b
"${DEV[@]}" exec -T app python -m app.seed --demo-pack --start-runs | tail -1  # and the pack + runs, as it does too
DEMO_PROJECT="$DP" scripts/demo_activity.sh > "$T/dev.txt" 2>&1
grep -v '^  ' "$T/dev.txt" | tail -3  # why, if it stopped early (codes and counts only)
check "demo_activity (dev) finished" 1 "$(grep -c '^demo_activity: done' "$T/dev.txt")"

echo "== Swap to the prod override (same throwaway project and volume)"
"${DEV[@]}" down 2>&1 | tail -1
"${PROD[@]}" up --build -d > "$T/up.txt" 2>&1 || { cat "$T/up.txt"; exit 1; }
for _ in $(seq 1 60); do [ "$(c -u "demo:$PW" $A/login)" == 200 ] && break; sleep 0.5; done
check "the app answers through Caddy" 200 "$(c -u "demo:$PW" $A/login)"

echo "== 1b. demo_reset.sh --with-activity (demo_activity.sh inside the compose network)"
DEMO_PROJECT="$DP" scripts/demo_reset.sh --with-activity > "$T/prod.txt" 2>&1
check "demo_reset reseeded" 1 "$(grep -c "^seed loaded: {'candidates': 56" "$T/prod.txt")"
check "demo_reset loaded the pack" 1 "$(grep -c '^demo pack: loaded 11 candidates' "$T/prod.txt")"
check "demo_reset started both runs" 2 "$(grep -c '^demo pack: [a-z_]* run started' "$T/prod.txt")"
for _ in $(seq 1 60); do
  [ "$("${PROD[@]}" exec -T db psql -U postgres -d pragmati -tAc "select count(*) from screening_runs where finished_at is null")" == 0 ] && break
  sleep 1
done
check "both pack runs finished within 60 s" "2 0" "$("${PROD[@]}" exec -T db psql -U postgres -d pragmati -tAc "select count(*), count(*) filter (where finished_at is null) from screening_runs" | tr '|' ' ')"
check "demo_activity (in network) finished" 1 "$(grep -c '^demo_activity: done' "$T/prod.txt")"
check "/impact: same tiles both ways (lines that differ)" 0 "$(diff <(tiles "$T/dev.txt") <(tiles "$T/prod.txt") | grep -c '^[<>]')"
diff <(tiles "$T/dev.txt") <(tiles "$T/prod.txt") | grep '^[<>]' | head -8  # figures only: what differs, if anything
check "/impact: Carbon Bank tiles with no events" "none" "$(sed -n 's/^  cb: tiles with no events yet: //p' "$T/prod.txt")"

echo "== 2. The password"
for p in / /login /pool /docs /impact; do check "app $p, no password" 401 "$(c $A$p)"; done
check "POST /v1/candidates/import, no password" 401 "$(c -X POST $A/v1/candidates/import)"
check "sims page, no password" 401 "$(c $SM/sim/peoplecore)"
check "sims page, wrong password" 401 "$(c -u demo:wrong $SM/sim/peoplecore)"
check "Caddy's challenge, not the app's" 1 "$(curl -s "${R[@]}" -D - -o /dev/null $A/ | grep -ci '^www-authenticate: basic')"
check "http -> https" 308 "$(c http://prats.uspark.space/)"

echo "== 3. The persona cookie"
CK=$(curl -s "${R[@]}" -u "demo:$PW" -o /dev/null -D - -d persona=cb_recruiter $A/login | sed -n 's/^[Ss]et-[Cc]ookie: //p' | tr -d '\r')
check "cookie Domain" 1 "$(echo "$CK" | grep -ci 'domain=prats.uspark.space;')"
check "cookie Secure, HttpOnly" 2 "$(echo "$CK" | tr ';' '\n' | grep -ciE '^ *(secure|httponly)$')"
P=$(echo "$CK" | sed -E 's/;.*//')
check "sims page, password, no persona" 401 "$(c -u "demo:$PW" $SM/sim/peoplecore)"
check "sims page, password + persona" 200 "$(c -u "demo:$PW" -b "$P" $SM/sim/peoplecore)"
check "Bench ERP page, password + persona" 200 "$(c -u "demo:$PW" -b "$P" $SM/sim/bench-erp)"

echo "== 4. Guests"
SL=$(curl -s "${R[@]}" -u "demo:$PW" -b "$P" -o /dev/null -w '%{redirect_url}' -d title=proof-deploy $A/shortlists)
CID=$("${PROD[@]}" exec -T db psql -U postgres -d pragmati -tAc "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' and id not in (select candidate_id from candidate_sources where external_ref like 'demo-pack:%') order by id limit 1")  # a pack candidate may be screened low or held back: 409
check "recruiter adds a candidate" 303 "$(c -u "demo:$PW" -b "$P" -d "candidate_id=$CID" "$SL/items")"
LINK=$(curl -s "${R[@]}" -u "demo:$PW" -b "$P" -d reviewer_label=proof -d lifetime=24h "$SL/links" | grep -o 'https://prats.uspark.space/g/[A-Za-z0-9._-]*' | head -1)
check "guest link is https on the app's name" 1 "$(echo "$LINK" | grep -c '^https://prats.uspark.space/g/')"
check "/g/<valid>, no password" 303 "$(c -c "$T/guest" "$LINK")"
check "/guest with its cookie, no password" 200 "$(c -b "$T/guest" $A/guest)"
check "/static/app.css, no password" 200 "$(c $A/static/app.css)"
REF=$(curl -s "${R[@]}" -b "$T/guest" $A/guest | grep -o '/guest/items/[^"]*' | head -1)
check "guest item page, no password" 200 "$(c -b "$T/guest" "$A$REF")"
ACT=$(curl -s "${R[@]}" -b "$T/guest" "$A$REF" | grep -o 'action="/v1/shortlists/[^"]*/approve"' | head -1 | cut -d'"' -f2)
check "guest decision reaches the app (empty form)" 422 "$(c -b "$T/guest" -X POST "$A$ACT")"
check "/g/<random>, no password" 404 "$(c $A/g/$(openssl rand -hex 20))"
check "/guest, no guest cookie (the app's refusal)" 0 "$(curl -s "${R[@]}" -D - -o /dev/null $A/guest | grep -ci '^www-authenticate')"
for p in /guestbook /v1/shortlists/x /static/../pool; do check "$p, no password" 401 "$(c --path-as-is $A$p)"; done

echo "== 5. Nothing else listens"
check "localhost:8000 refused" 000 "$(curl -s -m 3 -o /dev/null -w '%{http_code}' http://localhost:8000/healthz)"
check "localhost:8001 refused" 000 "$(curl -s -m 3 -o /dev/null -w '%{http_code}' http://localhost:8001/)"

echo "== 6. Live AI is guarded (a fake key; OPENROUTER_URL is the sims' fake model, so nothing can reach the provider; nothing presses Start)"
FAKE="sk-or-v1-proof$(openssl rand -hex 16)"  # real-looking, never a real key
LIVE=(-e AI_SCORING_LIVE=1 -e OPENROUTER_URL=http://sims:8001/sim/openrouter/api/v1)
CAPS=(-e SCORING_CAP_USD=3.00 -e SCORING_DAILY_CAP_USD=0.50)
"${PROD[@]}" run --rm --no-deps -T "${LIVE[@]}" -e OPENROUTER_API_KEY="$FAKE" worker > "$T/w1.txt" 2>&1; WEXIT=$?
check "worker, flag on, a key, no caps: exit" 2 "$WEXIT"
check "worker, no caps: names the variable" 1 "$(grep -c 'refusing to start: AI_SCORING_LIVE=1 in prod needs SCORING_CAP_USD' "$T/w1.txt")"
"${PROD[@]}" run --rm --no-deps -T "${LIVE[@]}" app > "$T/a1.txt" 2>&1
check "app, flag on, no caps: startup failed" 1 "$(grep -c 'Application startup failed' "$T/a1.txt")"
"${PROD[@]}" run --rm --no-deps -T "${LIVE[@]}" "${CAPS[@]}" -e OPENROUTER_API_KEY=sk-or-placeholder-0000000000000000 worker > "$T/w2.txt" 2>&1; WEXIT=$?
check "worker, caps, a placeholder key: exit" 2 "$WEXIT"
check "worker, placeholder key: says why" 1 "$(grep -c 'OPENROUTER_API_KEY is a placeholder' "$T/w2.txt")"
"${PROD[@]}" run --rm --no-deps -T "${LIVE[@]}" "${CAPS[@]}" worker > "$T/w3.txt" 2>&1; WEXIT=$?
check "worker, caps, no key: exit" 2 "$WEXIT"
check "the refusals never print a key" 0 "$(cat "$T"/w?.txt "$T/a1.txt" | grep -cE "$FAKE|sk-or-placeholder")"

echo "== 6b. Live with both caps and the key in the env file, AI_SCORING='sim' as on the server: up -d app worker (RUNBOOK section 9)"
{ echo "AI_SCORING='sim'"; echo "AI_SCORING_LIVE='1'"; echo "SCORING_CAP_USD='3.00'"; echo "SCORING_DAILY_CAP_USD='0.50'"
  echo "OPENROUTER_API_KEY='$FAKE'"; echo "OPENROUTER_URL='http://sims:8001/sim/openrouter/api/v1'"; } >> "$ENV_FILE"
"${PROD[@]}" up -d app worker > "$T/up2.txt" 2>&1 || cat "$T/up2.txt"
for _ in $(seq 1 60); do [ "$(c -u "demo:$PW" $A/login)" == 200 ] && break; sleep 0.5; done
check "live: the app answers" 200 "$(c -u "demo:$PW" $A/login)"
haskey() { "${PROD[@]}" exec -T "$1" sh -c '[ -z "$OPENROUTER_API_KEY" ] && echo absent || echo present' | tr -d '\r'; }
check "live: the key is in the worker, nowhere else (app, sims)" "present absent absent" "$(haskey worker) $(haskey app) $(haskey sims)"
INIT=$("${PROD[@]}" ps -aq init)
check "live: init has no key" 0 "$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' $INIT | grep -c '^OPENROUTER_API_KEY=.')"
for _ in $(seq 1 30); do "${PROD[@]}" logs worker 2>&1 | grep -q 'spend cap' && break; sleep 0.5; done
check "live: the worker is running and logs both caps" "1 1" "$("${PROD[@]}" ps --status running --services | grep -cx worker) $("${PROD[@]}" logs worker 2>&1 | grep -c 'spend cap 3.00 USD, 0.50 USD a day')"
DEMO_PROJECT="$DP" scripts/demo_reset.sh > "$T/reset-live.txt" 2>&1
check "live: demo_reset started both pre-runs" 2 "$(grep -c '^demo pack: [a-z_]* run started' "$T/reset-live.txt")"
psql_dp() { "${PROD[@]}" exec -T db psql -U postgres -d pragmati -tAc "$1" | tr -d '\r'; }
for _ in $(seq 1 60); do [ "$(psql_dp "select count(*) from screening_runs where finished_at is null")" == 0 ] && break; sleep 1; done
check "live: the pre-runs are sim-v1 and finished" "sim-v1 0" "$(psql_dp "select string_agg(distinct model_code, ','), count(*) filter (where finished_at is null) from screening_runs" | tr '|' ' ')"
check "live: 0 requests with the live model" 0 "$(psql_dp "select count(*) from sim_openrouter_requests where body::jsonb ->> 'model' <> 'sim-v1'")"

echo "== 6c. Back to sim by env only: AI_SCORING_LIVE=0 with the key line left in, then without it"
sed -i.bak "s/^AI_SCORING_LIVE='1'$/AI_SCORING_LIVE='0'/" "$ENV_FILE"
"${PROD[@]}" up -d app worker > /dev/null 2>&1
for _ in $(seq 1 60); do [ "$(c -u "demo:$PW" $A/login)" == 200 ] && break; sleep 0.5; done
for _ in $(seq 1 30); do "${PROD[@]}" logs worker 2>&1 | grep -q 'migrations:' && break; sleep 0.5; done
pick() { "${PROD[@]}" exec -T "$1" python -c 'from app.adapters import scoring; print(scoring.select().model_code)' | tr -d '\r'; }
check "sim again: the app answers; app and worker pick sim-v1" "200 sim-v1 sim-v1" "$(c -u "demo:$PW" $A/login) $(pick app) $(pick worker)"
check "sim again: the worker names the unused key, never its value" "1 0" "$("${PROD[@]}" logs worker 2>&1 | grep -c 'OPENROUTER_API_KEY is set but unused') $("${PROD[@]}" logs worker 2>&1 | grep -c "$FAKE")"
sed -i.bak "/^OPENROUTER_API_KEY=/d" "$ENV_FILE"; rm -f "$ENV_FILE.bak"
"${PROD[@]}" up -d app worker > /dev/null 2>&1
for _ in $(seq 1 30); do "${PROD[@]}" logs worker 2>&1 | grep -q 'migrations:' && break; sleep 0.5; done
check "key line removed: worker has no key, no warning" "absent 0" "$(haskey worker) $("${PROD[@]}" logs worker 2>&1 | grep -c 'is set but unused')"
check "no request with the live model all along" 0 "$(psql_dp "select count(*) from sim_openrouter_requests where body::jsonb ->> 'model' <> 'sim-v1'")"

echo "PROOF-deploy: $PASSES PASS / $FAILS FAIL"
[ "$FAILS" == 0 ]
