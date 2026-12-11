#!/usr/bin/env bash
# PROOF-deploy: the hosted-demo override (docker-compose.prod.yml + Caddyfile), run on this machine. Run on the host with
# the dev stack up (scripts/fullapp_up.sh):
#   scripts/proof_deploy.sh
#
# It RESETS the demo database several times and swaps the dev stack for the prod override and back. On exit, pass or fail,
# the prod override is stopped, the dev stack is started again and reseeded. Nothing is written into the checkout: the
# throwaway .env.prod (random values, Caddy's internal certificates) lives in a temp folder and is deleted at the end.
# Both real hostnames are sent to 127.0.0.1 with curl --resolve, so no /etc/hosts change is needed.
#
#   1. demo_activity.sh on the dev stack (from the host), and inside the prod network (demo_reset.sh --with-activity):
#      /impact shows the same tiles and figures (timestamps and ms timings aside).
#   2. The password: every path but a guest's answers 401 without it, on both names; http -> https.
#   3. The persona cookie: Domain=prats.uspark.space, Secure; the sims' page needs it.
#   4. Guests: /g/<valid token> works with no password, through to the decision form; /g/<random> -> 404.
#   5. Nothing but Caddy listens on the host: 8000 and 8001 refused.
#   6. A live AI key or flag: the worker and the app refuse to start.
# Bash 3.2 (macOS) compatible. Prints codes and counts, never a password, token or value.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs

T=$(mktemp -d); FAILS=0; PASSES=0
export ENV_FILE="$T/env.prod"
PROD=(docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file "$ENV_FILE")
A=https://prats.uspark.space; SM=https://sims.prats.uspark.space
R=(-k --resolve prats.uspark.space:443:127.0.0.1 --resolve sims.prats.uspark.space:443:127.0.0.1 --resolve prats.uspark.space:80:127.0.0.1)
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
c() { curl -s "${R[@]}" -o /dev/null -w '%{http_code}' "$@"; }
tiles() { grep -E '^  (cb|pa):' "$1" | sed -E 's/header\.oldest=[^ ]+ //; s/_ms=[0-9]+/_ms=N/g'; }
back_to_dev() {
  echo "== Back to the dev stack"
  "${PROD[@]}" down 2>&1 | tail -1
  scripts/fullapp_up.sh > /dev/null 2>&1
  for _ in $(seq 1 60); do [ "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/healthz)" == 200 ] && break; sleep 0.5; done
  docker compose exec -T app python -m app.seed --reset | tail -1
  rm -rf "$T"
}
trap back_to_dev EXIT

echo "== A throwaway env file"
PW=$(openssl rand -hex 12)
HASH=$(docker run --rm caddy:2.11.1-alpine caddy hash-password --plaintext "$PW")
{
  echo "POSTGRES_PASSWORD='${POSTGRES_PASSWORD:-postgres_dev_only}'"  # fixed when the volume was made: keep the dev one
  for v in APP_DB_PASSWORD SIM_DB_PASSWORD WORKER_DB_PASSWORD INTEGRATION_DB_PASSWORD GUEST_DB_PASSWORD MASKER_DB_PASSWORD \
           BRANCH_APPROVER_DB_PASSWORD RISK_APPROVER_DB_PASSWORD PANELIST_1_DB_PASSWORD PANELIST_2_DB_PASSWORD \
           ERASER_DB_PASSWORD DEV_JWT_SECRET GUEST_JWT_SECRET \
           PEOPLECORE_API_KEY BENCH_ERP_WEBHOOK_SECRET BENCH_ERP_EVENTS_SECRET; do
    echo "$v='$(openssl rand -hex 16)'"
  done
  echo "APP_HOST='prats.uspark.space'"; echo "SIMS_HOST='sims.prats.uspark.space'"; echo "COOKIE_DOMAIN='prats.uspark.space'"
  echo "BASIC_AUTH_USER='demo'"; echo "BASIC_AUTH_HASH='$HASH'"; echo "CADDY_TEST_OPTIONS='local_certs'"
} > "$ENV_FILE"
check "env file has every variable the override needs" 0 "$("${PROD[@]}" config -q > /dev/null 2>&1; echo $?)"

echo "== 1a. demo_activity.sh on the dev stack, from the host"
docker compose exec -T app python -m app.seed --reset | tail -1
scripts/demo_activity.sh > "$T/dev.txt" 2>&1
check "demo_activity (dev) finished" 1 "$(grep -c '^demo_activity: done' "$T/dev.txt")"

echo "== Swap to the prod override"
docker compose down 2>&1 | tail -1
"${PROD[@]}" up --build -d > "$T/up.txt" 2>&1 || { cat "$T/up.txt"; exit 1; }
for _ in $(seq 1 60); do [ "$(c -u "demo:$PW" $A/login)" == 200 ] && break; sleep 0.5; done
check "the app answers through Caddy" 200 "$(c -u "demo:$PW" $A/login)"

echo "== 1b. demo_reset.sh --with-activity (demo_activity.sh inside the compose network)"
scripts/demo_reset.sh --with-activity > "$T/prod.txt" 2>&1
check "demo_reset reseeded" 1 "$(grep -c "^seed loaded: {'candidates': 56" "$T/prod.txt")"
check "demo_activity (in network) finished" 1 "$(grep -c '^demo_activity: done' "$T/prod.txt")"
check "/impact: same tiles both ways (lines that differ)" 0 "$(diff <(tiles "$T/dev.txt") <(tiles "$T/prod.txt") | grep -c '^[<>]')"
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
CID=$(docker compose exec -T db psql -U postgres -d pragmati -tAc "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' order by id limit 1")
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

echo "== 6. A live AI key or flag"
"${PROD[@]}" run --rm --no-deps -T -e OPENROUTER_API_KEY=sk-or-proof worker > "$T/w.txt" 2>&1; WEXIT=$?
check "worker with a key: exit" 2 "$WEXIT"
check "worker with a key: says why" 1 "$(grep -c 'refusing to start: DEPLOY_ENV=prod' "$T/w.txt")"
check "worker with a key: never prints it" 0 "$(grep -c 'sk-or-proof' "$T/w.txt")"
"${PROD[@]}" run --rm --no-deps -T -e AI_SCORING_LIVE=1 app > "$T/a.txt" 2>&1
check "app with the flag: startup failed" 1 "$(grep -c 'Application startup failed' "$T/a.txt")"

echo "PROOF-deploy: $PASSES PASS / $FAILS FAIL"
[ "$FAILS" == 0 ]
