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
#   2. The sign-in: every route but a guest's and /signin is blocked without it, on both names (each app and sims route is
#      tried); the block after 10 wrong tries follows the address Caddy sees, not a header the client sends, and spares
#      people already signed in; `restart app` clears it; nothing secret in a log; the old basic auth comes back by env.
#   3. The persona cookie: Domain=prats.uspark.space, Secure; the sims' page needs it.
#   4. Guests: /g/<valid token> works with no password, through to the decision form; /g/<random> -> 404.
#      4b. hackathon_reset.sh twice in a row: one fresh link each, none in a log; a failed check prints no link.
#      4c. The demo story as Pod C: the first engineer rejected by the guest, the second approved on a new link.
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
signin() { curl -s "${R[@]}" -o /dev/null -D - --data-urlencode "password=$PW" -d username=demo $A/signin | sed -n 's/^[Ss]et-[Cc]ookie: *\(pragmati_site=[^;]*\).*/\1/p'; }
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
HASH=$(docker run --rm caddy:2.11.1-alpine caddy hash-password --plaintext "$PW")  # the old login, for 2c
docker compose -p ats-fullapp build app > "$T/build.txt" 2>&1 || { cat "$T/build.txt"; exit 1; }
SITE_HASH=$(printf %s "$PW" | docker run --rm -i pragmati-ats:fullapp python -c 'import sys; from app.web.site_login import hash_password; print(hash_password(sys.stdin.read()))')
{
  for v in POSTGRES_PASSWORD APP_DB_PASSWORD SIM_DB_PASSWORD WORKER_DB_PASSWORD INTEGRATION_DB_PASSWORD GUEST_DB_PASSWORD \
           MASKER_DB_PASSWORD BRANCH_APPROVER_DB_PASSWORD RISK_APPROVER_DB_PASSWORD PANELIST_1_DB_PASSWORD PANELIST_2_DB_PASSWORD \
           ERASER_DB_PASSWORD DEV_JWT_SECRET GUEST_JWT_SECRET \
           PEOPLECORE_API_KEY BENCH_ERP_WEBHOOK_SECRET BENCH_ERP_EVENTS_SECRET; do
    echo "$v='$(openssl rand -hex 16)'"
  done
  echo "APP_HOST='prats.uspark.space'"; echo "SIMS_HOST='sims.prats.uspark.space'"; echo "COOKIE_DOMAIN='prats.uspark.space'"
  echo "SITE_LOGIN_USER='demo'"; echo "SITE_LOGIN_HASH='$SITE_HASH'"; echo "CADDY_TEST_OPTIONS='local_certs'"
  echo "BASIC_AUTH_USER='demo'"; echo "BASIC_AUTH_HASH='$HASH'"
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
SITE=""; for _ in $(seq 1 60); do SITE=$(signin); [ -n "$SITE" ] && break; sleep 0.5; done
check "the app answers through Caddy" 200 "$(c -b "$SITE" $A/login)"

echo "== 1b. demo_reset.sh --with-activity (demo_activity.sh inside the compose network)"
DEMO_PROJECT="$DP" scripts/demo_reset.sh --with-activity > "$T/prod.txt" 2>&1
check "demo_reset reseeded" 1 "$(grep -c "^seed loaded: {'candidates': 56" "$T/prod.txt")"
check "demo_reset loaded the pack" 1 "$(grep -c '^demo pack: loaded 12 candidates' "$T/prod.txt")"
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

echo "== 2. The sign-in page"
# The check's own 401 says "reload the page to sign in"; any other answer came from behind it.
blocked() { curl -s --path-as-is "${R[@]}" "$@" | grep -c 'reload the page to sign in'; }
for p in / /login /pool /docs /impact; do check "app $p, not signed in" 401 "$(c $A$p)"; done
check "POST /v1/candidates/import, not signed in" 401 "$(c -X POST $A/v1/candidates/import)"
check "sims page, not signed in" 401 "$(c $SM/sim/peoplecore)"
check "sims page, a made-up cookie" 401 "$(c -b pragmati_site=x.y.z $SM/sim/peoplecore)"
for p in /signin/ /signin/check /signinx /signin/../pool /static/../pool /guestbook /guests /g /v1/shortlists/x /v1/shortlists/x/approve/y //pool /%70ool /healthz; do
  check "$p, not signed in: blocked" 1 "$(blocked $A$p)"
done
# Every route both apps have, ids filled in: "<app|sims> <METHOD> <path>".
"${PROD[@]}" exec -T app python - > "$T/routes.txt" <<'PY'
import re
from app.main import app
from app.sims.main import app as sims
def flat(routes):  # FastAPI 0.165 wraps an included router; its routes are on original_router
    for r in routes:
        inner = getattr(r, "original_router", None)
        yield from flat(inner.routes) if inner is not None else [r]
for name, a in (("app", app), ("sims", sims)):
    for r in flat(a.routes):
        for m in sorted(getattr(r, "methods", None) or ()):
            if m != "HEAD":
                print(name, m, re.sub(r"\{[a-z_]+\}", "00000000-0000-4000-8000-000000000000", r.path))
PY
GUEST_RE='^app [A-Z]+ (/signin|/g/[^/]+|/guest|/guest/.*|/v1/shortlists/[^/]+/approve)$'
OPEN=0; SHUT=0; WRONG=""
while read -r site method path; do
  [ "$site" == app ] && base=$A || base=$SM
  if [[ "$site $method $path" =~ $GUEST_RE ]]; then want=0; OPEN=$((OPEN+1)); else want=1; SHUT=$((SHUT+1)); fi
  [ "$(blocked -X "$method" "$base$path" < /dev/null)" == "$want" ] || WRONG="$WRONG $site:$method:$path"
done < "$T/routes.txt"
echo "  tried $((OPEN+SHUT)) routes: $OPEN open (guest, /signin), $SHUT blocked"
check "the route list is real (open, blocked over 100)" "9 1" "$OPEN $([ "$SHUT" -gt 100 ] && echo 1)"
check "every guest route open, every other one blocked: wrong ones" none "${WRONG:-none}"
loc() { curl -s "${R[@]}" -H 'Accept: text/html' -o /dev/null -w '%{http_code} %{redirect_url}' "$1"; }
check "a browser on the app goes to the form (no query string)" "303 $A/signin?site=app&path=%2Fpool" "$(loc "$A/pool?q=zzsearchterm")"
check "a browser on the sims goes to the same form" "303 $A/signin?site=sims&path=%2Fsim%2Fbench-erp" "$(loc $SM/sim/bench-erp)"
check "the form opens" 200 "$(c "$A/signin?site=sims&path=/sim/bench-erp")"
check "signing in goes back to the sims" "303 $SM/sim/bench-erp" "$(curl -s "${R[@]}" -o /dev/null -w '%{http_code} %{redirect_url}' --data-urlencode "password=$PW" -d username=demo -d site=sims -d path=/sim/bench-erp $A/signin)"
SCK=$(curl -s "${R[@]}" -o /dev/null -D - --data-urlencode "password=$PW" -d username=demo $A/signin | grep -i '^set-cookie: pragmati_site' | tr -d '\r')
check "site cookie: Domain, Secure, HttpOnly, SameSite=Lax, 24 h" 5 "$(echo "$SCK" | tr ';' '\n' | grep -ciE '^ *(domain=prats.uspark.space|secure|httponly|samesite=lax|max-age=86400)$')"
check "one sign-in opens both sites (the sims page still needs a persona)" "200 200" "$(c -b "$SITE" $A/login) $(c -b "$SITE" $SM/)"
check "http -> https" 308 "$(c http://prats.uspark.space/)"

echo "== 2b. Ten wrong tries: from two addresses on the compose network (the worker's and the sims' containers)"
# try <container> <password> [curl args]: one sign-in through Caddy, from that container's own address
try() { local from=$1 pw=$2; shift 2; "${PROD[@]}" exec -T "$from" curl -sk --connect-to prats.uspark.space:443:caddy:443 -o /dev/null -w '%{http_code}' --data-urlencode "password=$pw" -d username=demo "$@" $A/signin < /dev/null; }
ip_of() { "${PROD[@]}" exec -T "$1" hostname -i | tr -d '\r\n '; }
check "the two containers have different addresses" 1 "$([ "$(ip_of worker)" != "$(ip_of sims)" ] && echo 1)"
GOT=""; for n in $(seq 1 10); do GOT="$GOT$(try worker wrong -H "X-Forwarded-For: 198.51.100.$n" -H "X-Real-IP: 198.51.100.$n" -H "Forwarded: for=198.51.100.$n") "; done
check "10 wrong tries, each with a new made-up forwarded address" "401 401 401 401 401 401 401 401 401 401 " "$GOT"
check "the 11th, right password, another made-up address: blocked" 429 "$(try worker "$PW" -H 'X-Forwarded-For: 198.51.100.99')"
check "another address signs in" 303 "$(try sims "$PW")"
check "another address claiming to be the blocked one signs in" 303 "$(try sims "$PW" -H "X-Forwarded-For: $(ip_of worker)")"
GOT=""; for n in $(seq 1 10); do GOT="$GOT$(try sims wrong -H 'X-Forwarded-For: 198.51.100.200') "; done
check "wrong tries can't be blamed on someone else: the host still signs in" 303 "$(c --data-urlencode "password=$PW" -d username=demo -H 'X-Forwarded-For: 198.51.100.200' $A/signin)"
SIGNED=$("${PROD[@]}" exec -T worker curl -sk --connect-to prats.uspark.space:443:caddy:443 -o /dev/null -w '%{http_code}' -b "$SITE" $A/login < /dev/null)
check "already signed in, on the blocked address: keeps working" 200 "$SIGNED"
"${PROD[@]}" restart app > /dev/null 2>&1
for _ in $(seq 1 60); do [ "$(c -b "$SITE" $A/login)" == 200 ] && break; sleep 0.5; done
check "restart app: the block is gone, old sessions still work" "303 200" "$(try worker "$PW") $(c -b "$SITE" $A/login)"

echo "== 2c. App down: closed. Logs. The old login comes back by env, and goes away again"
"${PROD[@]}" stop app > /dev/null 2>&1
check "app down: both sites closed" "502 502" "$(c -b "$SITE" "$A/pool?q=zzsearchterm") $(c -b "$SITE" $SM/)"
"${PROD[@]}" start app > /dev/null 2>&1
for _ in $(seq 1 60); do [ "$(c -b "$SITE" $A/login)" == 200 ] && break; sleep 0.5; done
"${PROD[@]}" logs > "$T/all-logs.txt" 2>&1
check "no password, cookie or search term in any log" "0 0 0" "$(grep -cF "$PW" "$T/all-logs.txt") $(grep -cF "${SITE#*=}" "$T/all-logs.txt") $(grep -c zzsearchterm "$T/all-logs.txt")"
echo "CADDYFILE='Caddyfile.basic'" >> "$ENV_FILE"
"${PROD[@]}" up -d --force-recreate --no-deps caddy > /dev/null 2>&1
for _ in $(seq 1 40); do [ "$(c -u "demo:$PW" $A/login)" == 200 ] && break; sleep 0.5; done
check "old login: no password, right password, sims" "401 200 200" "$(c $A/login) $(c -u "demo:$PW" $A/login) $(c -u "demo:$PW" $SM/)"
check "old login: Caddy's own challenge" 1 "$(curl -s "${R[@]}" -D - -o /dev/null $A/ | grep -ci '^www-authenticate: basic')"
sed -i.bak '/^CADDYFILE=/d' "$ENV_FILE"; rm -f "$ENV_FILE.bak"
"${PROD[@]}" up -d --force-recreate --no-deps caddy > /dev/null 2>&1
for _ in $(seq 1 40); do [ "$(c -b "$SITE" $A/login)" == 200 ] && break; sleep 0.5; done
check "back on the sign-in page: signed in, not signed in, no challenge" "200 401 0" "$(c -b "$SITE" $A/login) $(c $A/login) $(curl -s "${R[@]}" -D - -o /dev/null $A/ | grep -ci '^www-authenticate')"

echo "== 3. The persona cookie"
CK=$(curl -s "${R[@]}" -b "$SITE" -o /dev/null -D - -d persona=cb_recruiter $A/login | sed -n 's/^[Ss]et-[Cc]ookie: //p' | tr -d '\r')
check "cookie Domain" 1 "$(echo "$CK" | grep -ci 'domain=prats.uspark.space;')"
check "cookie Secure, HttpOnly" 2 "$(echo "$CK" | tr ';' '\n' | grep -ciE '^ *(secure|httponly)$')"
P=$(echo "$CK" | sed -E 's/;.*//')
check "sims page, signed in, no persona" 401 "$(c -b "$SITE" $SM/sim/peoplecore)"
check "sims page, signed in + persona" 200 "$(c -b "$SITE; $P" $SM/sim/peoplecore)"
check "Bench ERP page, signed in + persona" 200 "$(c -b "$SITE; $P" $SM/sim/bench-erp)"

echo "== 4. Guests"
SL=$(curl -s "${R[@]}" -b "$SITE; $P" -o /dev/null -w '%{redirect_url}' -d title=proof-deploy $A/shortlists)
CID=$("${PROD[@]}" exec -T db psql -U postgres -d pragmati -tAc "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' and id not in (select candidate_id from candidate_sources where external_ref like 'demo-pack:%') order by id limit 1")  # a pack candidate may be screened low or held back: 409
check "recruiter adds a candidate" 303 "$(c -b "$SITE; $P" -d "candidate_id=$CID" "$SL/items")"
LINK=$(curl -s "${R[@]}" -b "$SITE; $P" -d reviewer_label=proof -d lifetime=24h "$SL/links" | grep -o 'https://prats.uspark.space/g/[A-Za-z0-9._-]*' | head -1)
check "guest link is https on the app's name" 1 "$(echo "$LINK" | grep -c '^https://prats.uspark.space/g/')"
check "/g/<valid>, no password" 303 "$(c -c "$T/guest" "$LINK")"
check "/guest with its cookie, no password" 200 "$(c -b "$T/guest" $A/guest)"
check "/static/app.css, no password" 200 "$(c $A/static/app.css)"
REF=$(curl -s "${R[@]}" -b "$T/guest" $A/guest | grep -o '/guest/items/[^"]*' | head -1)
check "guest item page, no password" 200 "$(c -b "$T/guest" "$A$REF")"
ACT=$(curl -s "${R[@]}" -b "$T/guest" "$A$REF" | grep -o 'action="/v1/shortlists/[^"]*/approve"' | head -1 | cut -d'"' -f2)
check "guest decision reaches the app (empty form)" 422 "$(c -b "$T/guest" -X POST "$A$ACT")"
check "/g/<random>, no password" 404 "$(c $A/g/$(openssl rand -hex 20))"
check "/guest, no guest cookie: the app's refusal, not the sign-in's" 0 "$(blocked $A/guest)"

echo "== 4b. hackathon_reset.sh, twice in a row, then with the worker stopped"
for n in 1 2; do
  DEMO_PROJECT="$DP" scripts/hackathon_reset.sh > "$T/hack$n.txt" 2>&1; echo "  run $n: exit $?" | tee "$T/exit$n.txt"
  sed -n '/^== Hackathon stage/,$p' "$T/hack$n.txt" | sed -E 's#/g/.*#/g/<hidden>#; s/^/    /'
  check "run $n: exit 0, one link, as the last line" "1 1 1" "$(grep -c 'exit 0$' "$T/exit$n.txt") $(grep -c '/g/' "$T/hack$n.txt") $(tail -1 "$T/hack$n.txt" | grep -c '^https://prats.uspark.space/g/')"
done
L1=$(tail -1 "$T/hack1.txt"); L2=$(tail -1 "$T/hack2.txt")
check "the first run's link is dead, the second opens with no sign-in" "404 303" "$(c "$L1") $(c -c "$T/guest2" "$L2")"
check "the guest sees one candidate" 1 "$(curl -s "${R[@]}" -b "$T/guest2" $A/guest | grep -o '/guest/items/[^"]*' | sort -u | wc -l | tr -d ' ')"
check "the link lasts 24 h; one shortlist, Pod B's" "24 1 pod-b" "$("${PROD[@]}" exec -T db psql -U postgres -d pragmati -tAc "select round(extract(epoch from l.expires_at - l.created_at) / 3600), count(*) over (), s.pod_id from guest_links l join shortlists s on s.id = l.shortlist_id" | tr '|' ' ')"
"${PROD[@]}" logs > "$T/all-logs2.txt" 2>&1
check "neither link is in any container's log" "0 0" "$(grep -cF "${L1##*/}" "$T/all-logs2.txt") $(grep -cF "${L2##*/}" "$T/all-logs2.txt")"
# Wrong states planted through real routes as Pod C; then only the script's own stage and checks run (no reset first).
stage() { sed -n "/<<'PY'\$/,/^PY\$/p" scripts/hackathon_reset.sh | sed '1d;$d' | "${PROD[@]}" exec -T app python - > "$1" 2>&1; echo $?; }
PC=$(curl -s "${R[@]}" -b "$SITE" -o /dev/null -D - -d persona=silico_pod_c $A/login | sed -n 's/^[Ss]et-[Cc]ookie: *\(pragmati_session=[^;]*\).*/\1/p')
ref_id() { "${PROD[@]}" exec -T db psql -U postgres -d pragmati -tAc "select candidate_id from candidate_sources where external_ref = '$1'" | tr -d '\r'; }
CSL=$(curl -s "${R[@]}" -b "$SITE; $PC" -o /dev/null -w '%{redirect_url}' -d title=planted $A/shortlists)
check "planted: Pod C shortlists the second choice" 303 "$(c -b "$SITE; $PC" -d "candidate_id=$(ref_id demo-pack:si-07)" "$CSL/items")"
check "the check catches it: exit 1, says why, no link" "1 1 0" "$(stage "$T/hack6.txt") $(grep -c "FAILED: Pod C doesn't see Trinh Quoc Khai as available from 2027-01-04 and not shortlisted" "$T/hack6.txt") $(grep -c '/g/' "$T/hack6.txt")"
check "planted: Pod C shortlists the engineer" 303 "$(c -b "$SITE; $PC" -d "candidate_id=$(ref_id ERP-ENG-111)" "$CSL/items")"
check "the check catches it: exit 1, says why, no link" "1 1 0" "$(stage "$T/hack4.txt") $(grep -c "FAILED: Pod C doesn't see Dang Thanh Giang as available and not shortlisted" "$T/hack4.txt") $(grep -c '/g/' "$T/hack4.txt")"
check "planted: Pod C logs contact with La Quang Vinh" 303 "$(c -b "$SITE; $PC" -d acknowledge=yes -d "ack_reason=Planted by the proof" "$A/candidates/$(ref_id demo-pack:si-06)/contact")"
check "the check catches it: exit 1, says why, no link" "1 1 0" "$(stage "$T/hack5.txt") $(grep -c "FAILED: Pod C doesn't see La Quang Vinh" "$T/hack5.txt") $(grep -c '/g/' "$T/hack5.txt")"
"${PROD[@]}" stop worker > /dev/null 2>&1
DEMO_PROJECT="$DP" scripts/hackathon_reset.sh > "$T/hack3.txt" 2>&1; HEXIT=$?
check "worker stopped: exit 1, says why, no link" "1 1 0" "$HEXIT $(grep -c 'FAILED: ERP-ENG-111 is not available' "$T/hack3.txt") $(grep -c '/g/' "$T/hack3.txt")"
"${PROD[@]}" start worker > /dev/null 2>&1

echo "== 4c. The demo story as Pod C, after a fresh hackathon_reset.sh"
DEMO_PROJECT="$DP" scripts/hackathon_reset.sh > "$T/hack7.txt" 2>&1; HEXIT=$?
check "hackathon_reset.sh: exit 0" 0 "$HEXIT"
podc() { curl -s "${R[@]}" -b "$SITE; $PC" "$@"; }
share() {  # share <external ref> <title>: Pod C shortlists that engineer and makes a guest link; sets SL and GL
  SL=$(podc -o /dev/null -w '%{redirect_url}' -d "title=$2" $A/shortlists)
  check "Pod C shortlists $1" 303 "$(c -b "$SITE; $PC" -d "candidate_id=$(ref_id "$1")" "$SL/items")"
  GL=$(podc -d lifetime=24h "$SL/links" | sed -n 's/.*data-guest-url="\([^"]*\)".*/\1/p')
}
decide() {  # decide <jar> <decision> <reason> <comment>: the guest opens GL, reads the one CV and sends the form; prints the code
  curl -s "${R[@]}" -o /dev/null -c "$T/$1" "$GL"
  local ref; ref=$(curl -s "${R[@]}" -b "$T/$1" $A/guest | grep -o '/guest/items/[^"]*' | sort -u)
  curl -s "${R[@]}" -b "$T/$1" "$A$ref" > "$T/$1.page"
  c -b "$T/$1" -d "item_id=${ref##*/}" -d "decision=$2" -d "reason=$3" --data-urlencode "comment=$4" "$A$(grep -o 'action="/v1/shortlists/[^"]*/approve"' "$T/$1.page" | cut -d'"' -f2)"
}
share ERP-ENG-111 "First choice"; L3=$GL
check "the guest rejects: skills gap, with a comment" 303 "$(decide guest3 reject skills_gap 'We need Kubernetes in production.')"
check "the guest read a masked CV that fits a senior: 6 years, Computer Science, no Kubernetes, no name" "1 1 1 0" "$(grep -c 'data-mask="masked"' "$T/guest3.page") $(grep -c 'Years of experience: 6' "$T/guest3.page") $(grep -c 'Computer Science' "$T/guest3.page") $(grep -ciE 'Kubernetes|Đặng Thanh Giang|0900000170|thanh\.giang' "$T/guest3.page")"
podc "$SL" > "$T/first.page"
check "Pod C sees the reason and the comment" "1 1" "$(grep -c 'reject (skills gap)' "$T/first.page") $(grep -cF '<blockquote>We need Kubernetes in production.</blockquote>' "$T/first.page")"
share demo-pack:si-07 "Second choice"
check "the guest approves the second choice on a new link" "303 yes" "$(decide guest4 approve strong_match 'Good match.') $([ "$GL" != "$L3" ] && echo yes || echo no)"
check "the guest saw a masked CV: no name, phone or email" "1 0" "$(grep -c 'data-mask="masked"' "$T/guest4.page") $(grep -cE 'Trịnh Quốc Khải|0912000312|trinh\.quoc' "$T/guest4.page")"
check "Pod C sees the approval" 1 "$(podc "$SL" | grep -c 'approve (strong match)')"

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
for _ in $(seq 1 60); do [ "$(c -b "$SITE" $A/login)" == 200 ] && break; sleep 0.5; done
check "live: the app answers" 200 "$(c -b "$SITE" $A/login)"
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
for _ in $(seq 1 60); do [ "$(c -b "$SITE" $A/login)" == 200 ] && break; sleep 0.5; done
for _ in $(seq 1 30); do "${PROD[@]}" logs worker 2>&1 | grep -q 'migrations:' && break; sleep 0.5; done
pick() { "${PROD[@]}" exec -T "$1" python -c 'from app.adapters import scoring; print(scoring.select().model_code)' | tr -d '\r'; }
check "sim again: the app answers; app and worker pick sim-v1" "200 sim-v1 sim-v1" "$(c -b "$SITE" $A/login) $(pick app) $(pick worker)"
check "sim again: the worker names the unused key, never its value" "1 0" "$("${PROD[@]}" logs worker 2>&1 | grep -c 'OPENROUTER_API_KEY is set but unused') $("${PROD[@]}" logs worker 2>&1 | grep -c "$FAKE")"
sed -i.bak "/^OPENROUTER_API_KEY=/d" "$ENV_FILE"; rm -f "$ENV_FILE.bak"
"${PROD[@]}" up -d app worker > /dev/null 2>&1
for _ in $(seq 1 30); do "${PROD[@]}" logs worker 2>&1 | grep -q 'migrations:' && break; sleep 0.5; done
check "key line removed: worker has no key, no warning" "absent 0" "$(haskey worker) $("${PROD[@]}" logs worker 2>&1 | grep -c 'is set but unused')"
check "no request with the live model all along" 0 "$(psql_dp "select count(*) from sim_openrouter_requests where body::jsonb ->> 'model' <> 'sim-v1'")"

echo "PROOF-deploy: $PASSES PASS / $FAILS FAIL"
[ "$FAILS" == 0 ]
