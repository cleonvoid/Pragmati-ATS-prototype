#!/usr/bin/env bash
# PROOF-22: guarded live AI against the running ats-fullapp stack, with the sims' fake model as the "provider": a fake
# key and OPENROUTER_URL=http://sims:8001/..., so nothing can reach OpenRouter and nothing costs money. Run on the host
# after scripts/fullapp_up.sh, with migration 038 on the demo DB (no MIGRATIONS_MAX):
#   scripts/proof_22.sh
#
# It RESETS the demo database before and after (app.seed --reset; the spend ledger is kept, as every reset keeps it, so
# the fake model's pretend cents stay counted locally). It recreates app and worker in live mode against the fake, and a
# trap puts both back on your normal env on ANY exit; the last checks read that back (no key, live off).
# Covers, over HTTP as the real personas: the pill and the Inspector in live mode (AC-22-09, 15), demo faults that never
# reach the provider and trip the fallback with its banner and labels (AC-22-06, 07, 15), a normal live run that spends
# and reserves through the ledger (AC-22-03), and the switch back by env (AC-22-14). Caps over the limit (AC-22-05) and the
# day rollover are in tests/test_live_guard.py. Prints codes, counts and ids only. Bash 3.2 (macOS) compatible.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs

BASE=http://localhost:8000
J=$(mktemp -d); FAILS=0; PASSES=0; RESTORED=0
W0=$(docker compose exec -T worker printenv AI_SCORING | tr -d '\r\n')
I0=$(docker compose exec -T app printenv DEMO_INSPECTOR | tr -d '\r\n')
FAKE="sk-or-v1-proof$(openssl rand -hex 16)"  # real-looking, never a real key; it only ever reaches the sims
restore() {  # app and worker back on .env (live off, no key), in the mode they were in before this proof
  [ $RESTORED -eq 1 ] && return; RESTORED=1
  AI_SCORING="$W0" DEMO_INSPECTOR="$I0" docker compose up -d --no-deps app worker >/dev/null 2>&1
}
trap 'restore; rm -rf "$J"' EXIT
trap 'echo "interrupted: putting app and worker back on your env" >&2; exit 130' INT TERM
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }
healthy() { for _ in $(seq 1 60); do [ "$(code "$BASE/healthz")" == 200 ] && echo yes && return; sleep 0.5; done; echo no; }
mkreq() { sql "insert into requisitions (tenant_id, pod_id, title, headcount, source, status, opened_at) values ('silico', 'pod-a', 'Proof 22 requisition', 2, 'app', 'open', now()) returning id"; }
plant() { docker compose exec -T app python - "$@" <<'PY'
import sys, psycopg
from app import settings
from app.seed import insert_candidate
n, skill, base = int(sys.argv[1]), sys.argv[2], int(sys.argv[3])
with psycopg.connect(settings.admin_dsn(), autocommit=True) as conn:
    for k in range(base, base + n):
        p = {"name": f"Proof Twentytwo {k:05d}", "email": f"test.proof22.{k:05d}@example.vn", "phone": f"0957{k:06d}", "skills": [skill]}
        p["cv"] = f"Name: {p['name']}\nEmail: {p['email']}\nPhone: {p['phone']}\nExperience: Built React dashboards for a logistics company.\nLed code reviews for a team of four engineers.\n"
        insert_candidate(conn, "silico", p, seniority="senior", availability="available")
PY
}
setcrit() { code -b "$J/pa" -d "lines=React production experience" -d "lines=Leads code reviews" "$BASE/requisitions/$1/criteria"; }
start() { local h; h=$(curl -s -o "$J/start.out" -D - -w '%{http_code}' -b "$J/pa" -d "skill=$2" -d seniority= -d availability= -d confirm=1 "$BASE/requisitions/$1/screenings" | tr -d '\r')
  echo "$(echo "$h" | tail -1) $(echo "$h" | grep -i '^location:' | sed 's#.*/screenings/##' | grep . || echo -)"; }
finished() { wait_sql t "$2" "select finished_at is not null from screening_runs where id = '$1'"; }
page()  { curl -s -b "$J/pa" "$BASE/requisitions/$1/screenings/$2"; }
hooks() { grep -o "$1" | wc -l | tr -d ' '; }
live_reqs() { sql "select count(*) from sim_openrouter_requests where body::jsonb ->> 'model' <> 'sim-v1'"; }
books() { sql "select spent_usd || ' ' || reserved_usd from scoring_ledger where id = 1"; }
fault() { curl -s -b "$J/pa" -d "kind=$1" -d "count=${2-}" "$BASE/inspector/faults"; }
haskey() { docker compose exec -T "$1" sh -c '[ -z "$OPENROUTER_API_KEY" ] && echo absent || echo present' | tr -d '\r'; }

echo "== 0. Migration 038 on the demo DB, no ceiling; app and worker live against the fake model; reset; sign in"
check "schema_migrations: 038 is applied" 1 "$(sql "select count(*) from schema_migrations where name = '038_live_ai_guard.sql'")"
check "docker-compose.yml holds no MIGRATIONS_MAX" 0 "$(grep -c MIGRATIONS_MAX docker-compose.yml)"
AI_SCORING=sim DEMO_INSPECTOR=1 AI_SCORING_LIVE=1 OPENROUTER_URL=http://sims:8001/sim/openrouter/api/v1 OPENROUTER_API_KEY="$FAKE" \
  SCORING_CAP_USD=3.00 SCORING_DAILY_CAP_USD=0.50 docker compose up -d --no-deps app worker >/dev/null 2>&1
check "app up in live mode" yes "$(healthy)"
for _ in $(seq 1 30); do docker compose logs worker 2>&1 | grep -q 'spend cap 3.00 USD, 0.50 USD a day' && break; sleep 0.5; done
check "worker: live, logs both caps, never the key" "1 present 0" "$(docker compose logs worker 2>&1 | grep -c 'spend cap 3.00 USD, 0.50 USD a day' | tr -d ' ') $(haskey worker) $(docker compose logs app worker 2>&1 | grep -c "$FAKE" | tr -d ' ')"
reset
for p in "pa silico_pod_a" "hr cb_hr_exec"; do login $p; done
curl -s -b "$J/hr" "$BASE/" > "$J/home"
present() { [ "$(grep -c "$1" "$J/home")" -ge 1 ] && echo 1 || echo 0; }  # the pill is in the page twice (both top bars): at least once
check "HR exec: pill with today and total; Inspector says live and offers the fault form" "1 1 1 1" "$(present 'data-day-cap-usd="0.50"') $(present 'data-cap-usd="3.00"') $(present 'data-scorer="live"') $(present 'data-form="faults"')"

echo "== 1. Demo faults on a live run: a 500 for 3 calls, 3 CVs (AC-22-06, 07, 15)"
RA=$(mkreq); setcrit "$RA" >/dev/null
plant 3 Fault22 1 >/dev/null
check "Inspector: fault http_500 x 3" 1 "$(fault http_500 3 | grep -c 'data-fault-remaining="3"')"
L0=$(live_reqs); B0=$(books)
S=$(start "$RA" Fault22); RUN=$(echo "$S" | cut -d' ' -f2); check "Start: 303" 303 "$(echo "$S" | cut -d' ' -f1)"
check "the run finishes within 30 s" t "$(finished "$RUN" 30)"
check "the run is a live run (not sim-v1)" t "$(sql "select model_code <> 'sim-v1' from screening_runs where id = '$RUN'")"
check "0 requests with the live model; the ledger did not move" "$L0 $B0" "$(live_reqs) $(books)"
check "the fallback engaged once, with http_500, after 3 different CVs" "t 1 3" "$(sql "select fallback_at is not null from screening_runs where id = '$RUN'") $(sql "select count(*) from events where event_name = 'scoring_fallback_engaged' and properties ->> 'run_id' = '$RUN'") $(sql "select properties ->> 'failures' from events where event_name = 'scoring_fallback_engaged' and properties ->> 'run_id' = '$RUN'")"
page "$RA" "$RUN" > "$J/run1"
check "run page: the banner, and 3 cards 'Scored by fallback model'" "1 3" "$(hooks 'data-run-fallback' < "$J/run1") $(hooks 'data-fallback[ >]' < "$J/run1")"
check "fault plan used up" 0 "$(sql "select remaining from sim_openrouter_faults")"

echo "== 2. A normal live run: 2 CVs to the fake provider, reserved and settled through the ledger (AC-22-03)"
plant 2 Live22 101 >/dev/null
L1=$(live_reqs); S1=$(sql "select spent_usd from scoring_ledger where id = 1")
S=$(start "$RA" Live22); RUN2=$(echo "$S" | cut -d' ' -f2); check "Start: 303" 303 "$(echo "$S" | cut -d' ' -f1)"
check "the run finishes within 30 s" t "$(finished "$RUN2" 30)"
check "2 requests with the live model; every row scored by it" "$((L1 + 2)) 0" "$(live_reqs) $(sql "select count(*) from screening_results where run_id = '$RUN2' and model_code = 'sim-v1'")"
check "spent went up, nothing left reserved, today counted" "t t t" "$(sql "select spent_usd > $S1 from scoring_ledger where id = 1") $(sql "select reserved_usd = 0 from scoring_ledger where id = 1") $(sql "select day_usd > 0 from scoring_ledger where id = 1")"
page "$RA" "$RUN2" > "$J/run2"
check "run page: no banner, no fallback label" "0 0" "$(hooks 'data-run-fallback' < "$J/run2") $(hooks 'data-fallback[ >]' < "$J/run2")"

echo "== 3. Back to the normal env (live off, no key), then reset"
restore
check "app back up" yes "$(healthy)"
check "worker: no key, AI_SCORING_LIVE off" "absent 0" "$(haskey worker) $(docker compose exec -T worker printenv AI_SCORING_LIVE | tr -d '\r\n')"
reset

echo "PROOF-22: $PASSES PASS / $FAILS FAIL"
[ "$FAILS" == 0 ] && echo "PROOF-22 live checks: ALL PASS" || echo "PROOF-22 live checks: $FAILS FAILED"
[ "$FAILS" == 0 ]
