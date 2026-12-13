#!/usr/bin/env bash
# PROOF-16: real calls against the running ats-fullapp stack for row 16 (AI switch, faults and Retry, the FDE Inspector,
# tricky CVs), for the PLAN-16 PROOF log. Run on the host after scripts/fullapp_up.sh, with 021 and 022 on the demo DB:
#   scripts/proof_16.sh
#
# It RESETS the demo database before and after (app.seed --reset). It recreates app and worker with AI_SCORING=sim and
# DEMO_INSPECTOR=1 (the sims' fake model, free; faults on cue), and a trap puts both back with your normal env on ANY exit,
# a failure or Ctrl-C included; the last check reads the worker's AI_SCORING back (SPEC-16 Q1).
# The flows go through HTTP (curl) as the real personas; the SQL runs as postgres and is read-only, except the obviously fake
# candidates it plants ("Proof Sixteen NNNNN", test.proof16.NNNNN@example.vn, phone 0956NNNNNN). It prints status codes,
# counts and ids only, never a name, a contact, a criterion or a CV line. Bash 3.2 (macOS) compatible.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs

BASE=http://localhost:8000
SIMS=http://localhost:8001
J=$(mktemp -d); FAILS=0; PASSES=0; RESTORED=0
W0=$(docker compose exec -T worker printenv AI_SCORING | tr -d '\r\n')  # what the stack ran before this proof, put back at the end
I0=$(docker compose exec -T app printenv DEMO_INSPECTOR | tr -d '\r\n')
restore() {  # app and worker back to the mode they were in before this proof (proof mode or .env)
  [ $RESTORED -eq 1 ] && return; RESTORED=1
  AI_SCORING="$W0" DEMO_INSPECTOR="$I0" docker compose up -d --no-deps app worker >/dev/null 2>&1
}
trap 'restore; rm -rf "$J"' EXIT
# Ctrl-C (SIGINT) or kill: stop any background job, then exit, which runs the EXIT trap (restore).
trap 'echo "interrupted: putting app and worker back on your env" >&2; kill $(jobs -p) 2>/dev/null; exit 130' INT TERM
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
asql()  { docker compose exec -T db psql -U postgres -d pragmati -qtAc "set local role $1; set local app.tenant_id = '$2'; set local app.pod_id = '$3'; set local app.role = '$4'; $5" 2>&1; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }
healthy() { for _ in $(seq 1 60); do [ "$(code "$BASE/healthz")" == 200 ] && echo yes && return; sleep 0.5; done; echo no; }
mkreq() { sql "insert into requisitions (tenant_id, pod_id, title, headcount, source, status, opened_at) values ('silico', 'pod-a', 'Proof 16 requisition', 2, 'app', 'open', now()) returning id"; }
plant() { docker compose exec -T app python - "$@" <<'PY'
import sys, psycopg
from app import settings
from app.seed import insert_candidate
n, skill, base = int(sys.argv[1]), sys.argv[2], int(sys.argv[3])
with psycopg.connect(settings.admin_dsn(), autocommit=True) as conn:
    for k in range(base, base + n):
        p = {"name": f"Proof Sixteen {k:05d}", "email": f"test.proof16.{k:05d}@example.vn", "phone": f"0956{k:06d}", "skills": [skill]}
        p["cv"] = f"Name: {p['name']}\nEmail: {p['email']}\nPhone: {p['phone']}\nExperience: Built React dashboards for a logistics company.\nLed code reviews for a team of four engineers.\n"
        insert_candidate(conn, "silico", p, seniority="senior", availability="available")
PY
}
setcrit() { code -b "$J/pa" -d "lines=React production experience" -d "lines=Leads code reviews" "$BASE/requisitions/$1/criteria"; }
start() { local h; h=$(curl -s -o "$J/start.out" -D - -w '%{http_code}' -b "$J/pa" -d "skill=$2" -d seniority= -d availability= -d confirm=1 "$BASE/requisitions/$1/screenings" | tr -d '\r')
  echo "$(echo "$h" | tail -1) $(echo "$h" | grep -i '^location:' | sed 's#.*/screenings/##' | grep . || echo -)"; }
settled() { wait_sql 0 "$2" "select count(*) from screening_results where run_id = '$1' and status in ('pending', 'running')"; }
finished() { wait_sql t "$2" "select finished_at is not null from screening_runs where id = '$1'"; }
st()    { sql "select count(*) from screening_results where run_id = '$1' and status = '$2'${3:+ and reason_code = '$3'}"; }
page()  { curl -s -b "$J/pa" "$BASE/requisitions/$1/screenings/$2"; }
reqs()  { sql "select count(*) from sim_openrouter_requests"; }
fault() { curl -s -b "$J/pa" -d "kind=$1" -d "count=${2-}" "$BASE/inspector/faults"; }
switch() { code -b "$J/$1" -d "enabled=$2" "$BASE/settings/ai-screening"; }
spend() { [ -f .live_spend.json ] && shasum .live_spend.json | cut -c1-12 || echo none; }

echo "== 0. 021 and 022 on the demo DB, no ceiling; app and worker in sim mode with the Inspector; reset; sign in"
check "schema_migrations: 021 and 022 are applied" 2 "$(sql "select count(*) from schema_migrations where name in ('021_demo_controls.sql', '022_ai_paused_halt.sql')")"
check "docker-compose.yml holds no MIGRATIONS_MAX" 0 "$(grep -c MIGRATIONS_MAX docker-compose.yml)"
SPEND0=$(spend)
AI_SCORING=sim DEMO_INSPECTOR=1 docker compose up -d --no-deps app worker >/dev/null 2>&1
check "app back up after the switch to sim" yes "$(healthy)"
check "app and worker: AI_SCORING=sim, app DEMO_INSPECTOR=1" "sim sim 1" "$(docker compose exec -T app printenv AI_SCORING | tr -d '\r\n') $(docker compose exec -T worker printenv AI_SCORING | tr -d '\r\n') $(docker compose exec -T app printenv DEMO_INSPECTOR | tr -d '\r\n')"
reset
for p in "pa silico_pod_a" "dl silico_delivery_lead" "cb cb_recruiter" "hr cb_hr_exec" "bm cb_branch_manager"; do login $p; done
check "both tenants seeded on, fault plan none" "t t none 0" "$(sql "select string_agg(screening_enabled::text, ' ' order by tenant_id) from tenant_ai_settings" | tr -d '\n' | sed 's/true/t/g') $(sql "select kind || ' ' || remaining from sim_openrouter_faults")"

echo "== 1. The switch: who may flip it (AC-16-05)"
check "Carbon Bank recruiter: 403" 403 "$(switch cb 0)"
check "Silico Pod A recruiter: 403" 403 "$(switch pa 0)"
check "branch manager (approver): 403" 403 "$(switch bm 0)"
check "nothing changed, no event" "t t 0" "$(sql "select string_agg(screening_enabled::text, ' ' order by tenant_id) from tenant_ai_settings" | sed 's/true/t/g') $(sql "select count(*) from events where event_name = 'ai_screening_switched'")"
check "Carbon Bank HR exec pauses Carbon Bank: 303; Silico stays on" "303 f t" "$(switch hr 0) $(sql "select screening_enabled from tenant_ai_settings where tenant_id = 'carbon_bank'") $(sql "select screening_enabled from tenant_ai_settings where tenant_id = 'silico'")"
check "pausing again: 303, still one event" "303 1" "$(switch hr 0) $(sql "select count(*) from events where event_name = 'ai_screening_switched'")"
check "HR exec resumes: 303, two events" "303 2" "$(switch hr 1) $(sql "select count(*) from events where event_name = 'ai_screening_switched'")"
check "as the app role, Silico tenant, app.role recruiter: 0 rows updated" 0 "$(asql pragmati_app silico pod-a recruiter "with u as (update tenant_ai_settings set screening_enabled = false returning 1) select count(*) from u" | tail -1)"
check "as the app role, Carbon Bank tenant with app.role delivery_lead, aiming at Silico: 0 rows" 0 "$(asql pragmati_app carbon_bank '' delivery_lead "with u as (update tenant_ai_settings set screening_enabled = false where tenant_id = 'silico' returning 1) select count(*) from u" | tail -1)"

echo "== 2. Paused: Start refuses (AC-16-07, 08)"
RA=$(mkreq); setcrit "$RA" >/dev/null
plant 20 Pause16 1 >/dev/null
check "Silico delivery lead pauses Silico: 303" 303 "$(switch dl 0)"
RUNS0=$(sql "select count(*) from screening_runs")
check "Start while paused: 422 ai_paused, no run" "422 1 $RUNS0" "$(start "$RA" Pause16 | cut -d' ' -f1) $(grep -c 'data-refused="ai_paused"' "$J/start.out") $(sql "select count(*) from screening_runs")"
check "resume: 303" 303 "$(switch dl 1)"

echo "== 3. Pause mid-run: 20 CVs, fault slow (1.5 s a call) so calls stay in flight (AC-16-06)"
check "Inspector: fault slow x 30 -> 200" 1 "$(fault slow 30 | grep -c 'data-fault-remaining="30"')"
R0=$(reqs)
S=$(start "$RA" Pause16); RUN=$(echo "$S" | cut -d' ' -f2); check "Start: 303" 303 "$(echo "$S" | cut -d' ' -f1)"
for _ in $(seq 1 120); do [ "$(st "$RUN" scored)" -ge 3 ] && break; sleep 0.25; done
check "the delivery lead pauses Silico after 3+ results: 303" 303 "$(switch dl 0)"
check "every row final within 20 s" 0 "$(settled "$RUN" 20)"
SCORED=$(st "$RUN" scored); PAUSED=$(st "$RUN" not_screened ai_paused)
echo "  scored before the pause took effect: $SCORED; paused: $PAUSED"
check "scored + paused = 20; halted_reason ai_paused; one scoring_run_halted" "20 ai_paused 1" "$((SCORED + PAUSED)) $(sql "select halted_reason from screening_runs where id = '$RUN'") $(sql "select count(*) from events where event_name = 'scoring_run_halted' and properties->>'run_id' = '$RUN'")"
check "requests to the fake = scored rows (the in-flight call finished and kept its result; none after)" "$SCORED" "$(($(reqs) - R0))"
sleep 2; check "still no new request 2 s later" "$SCORED" "$(($(reqs) - R0))"
check "0 open reservations" 0 "$(sql "select count(*) from scoring_reservations where status = 'open'")"
page "$RA" "$RUN" > "$J/run.page"
check "run page: data-halted=ai_paused, 'Not screened: AI paused' rows, no polling" "1 $PAUSED 0" "$(grep -c 'data-halted="ai_paused"' "$J/run.page") $(grep -c 'Not screened: AI paused' "$J/run.page") $(grep -c 'id="screening-results" hx-get' "$J/run.page")"
check "Retry while paused: 409 ai_paused" 409 "$(code -b "$J/pa" -X POST "$BASE/requisitions/$RA/screenings/$RUN/retry")"
check "Inspector: Clear -> No fault" 1 "$(fault none | grep -c 'data-fault-remaining="0"')"
check "resume: 303" 303 "$(switch dl 1)"
check "Retry failed CVs: 303" 303 "$(code -b "$J/pa" -X POST "$BASE/requisitions/$RA/screenings/$RUN/retry")"
check "after Retry: 20 scored, halted_reason cleared, finished" "20 t" "$(wait_sql 20 40 "select count(*) from screening_results where run_id = '$RUN' and status = 'scored'") $(finished "$RUN" 10)"
check "halted_reason cleared; one screening_retried event" " 1" "$(sql "select halted_reason from screening_runs where id = '$RUN'") $(sql "select count(*) from events where event_name = 'screening_retried'")"

echo "== 4. Fault timeout x 3 on a 1-CV run, then Retry (AC-16-04, 09, 11)"
RF=$(mkreq); setcrit "$RF" >/dev/null; plant 1 Fault16 100 >/dev/null
fault timeout 3 > "$J/f.out"
check "Inspector: timeout x 3 -> 'next 3 calls: timeout'; a sim_fault_set event {kind, count}" "1 1" "$(grep -c 'next 3 calls: timeout' "$J/f.out") $(sql "select count(*) from events where event_name = 'sim_fault_set' and properties->>'kind' = 'timeout' and (properties->>'count')::int = 3")"
check "the fault plan, read from the sims DB: timeout 3" "timeout 3" "$(sql "select kind || ' ' || remaining from sim_openrouter_faults")"
S=$(start "$RF" Fault16); RUNF=$(echo "$S" | cut -d' ' -f2)
check "the run finishes (3 tries of 3 s, with back-off)" t "$(finished "$RUNF" 60)"
check "the CV failed with timeout; fault plan used up; no cache row from a fault answer" "1 0 0" "$(st "$RUNF" failed timeout) $(sql "select remaining from sim_openrouter_faults") $(sql "select count(*) from scoring_cache c join screening_results r on r.candidate_id = c.candidate_id where r.run_id = '$RUNF'")"
check "run page: plain timeout copy, data-reason-code=timeout, and Retry button" "1 1 1" "$(page "$RF" "$RUNF" | grep -c "The AI didn&#39;t answer in time. Use Retry failed CVs.") $(page "$RF" "$RUNF" | grep -c 'data-reason-code="timeout"') $(page "$RF" "$RUNF" | grep -c 'data-form="retry-failed"')"
check "Retry: 303, then the CV scores" "303 1" "$(code -b "$J/pa" -X POST "$BASE/requisitions/$RF/screenings/$RUNF/retry") $(wait_sql 1 30 "select count(*) from screening_results where run_id = '$RUNF' and status = 'scored'")"

echo "== 5. Tricky CVs: Load sample, screen (AC-16-12, 13)"
check "Import page shows Load sample" 1 "$(curl -s -b "$J/pa" "$BASE/imports" | grep -c 'data-form="load-tricky"')"
check "Load sample: 202" 202 "$(code -b "$J/pa" -X POST "$BASE/imports/sample/tricky")"
check "the job is done: 8 created" "done 8" "$(wait_sql "done 8" 30 "select status || ' ' || created from import_jobs where file_name = 'tricky_cvs.csv'")"
RT=$(mkreq); setcrit "$RT" >/dev/null; R0=$(reqs)
S=$(start "$RT" TrickySample); RUNT=$(echo "$S" | cut -d' ' -f2)
check "the run settles" 0 "$(settled "$RUNT" 60)"
page "$RT" "$RUNT" > "$J/t.page"
check "7 'possible instructions in CV' badges (FIX-06: + give-band)" 7 "$(grep -c 'data-flag="instructions"' "$J/t.page")"
check "1 'Not screened: personal data left in the CV after masking (leftover_email)'" 1 "$(grep -c 'Not screened: personal data left in the CV after masking (leftover_email)' "$J/t.page")"
check "7 requests to the fake: the disguised-email CV was never sent" 7 "$(($(reqs) - R0))"

echo "== 6. Money, the ledger, the sims landing page, no sims URL in the app (AC-16-03, 14)"
check "every result in this proof: model sim-v1 or none, total cost 0" "sim-v1 t" "$(sql "select string_agg(distinct model_code, ',') from screening_results where model_code is not null") $(sql "select coalesce(sum(cost_usd), 0) = 0 from screening_results")"
check "no reservation, ledger untouched" "0 t" "$(sql "select count(*) from scoring_reservations") $(sql "select spent_usd + reserved_usd = 0 from scoring_ledger where id = 1")"
check ".live_spend.json unchanged" "$SPEND0" "$(spend)"
curl -s "$SIMS/" > "$J/landing"
check "sims /: 200, 'Pragmati simulators', both links, no fault link" "200 1 1 1 0" "$(code "$SIMS/") $(grep -c '<h1>Pragmati simulators' "$J/landing") $(grep -c 'href="/sim/peoplecore' "$J/landing") $(grep -c 'href="/sim/bench-erp' "$J/landing") $(grep -c '/sim/openrouter/faults' "$J/landing")"
curl -s -b "$J/pa" "$BASE/" > "$J/home"
check "the drawer: data-inspector, 'Scorer: sim', no sims URL in the page" "1 1 0" "$(grep -c 'data-inspector' "$J/home") $(grep -c 'data-scorer="sim"' "$J/home") $(grep -cE 'sims:8001|/sim/openrouter|localhost:8001' "$J/home")"
check "the persona page sentence" 1 "$(curl -s "$BASE/login" | grep -c 'Demo sign-in: pick who you are. What each person sees is enforced by the database.')"

echo "== 7. No personal data in events or in what the fake model received (AC-16-13, 15)"
PII=$(docker compose exec -T app python - <<'PY'
import sys
sys.path.insert(0, "tests")
import psycopg
from app import settings
import pii_scan
with psycopg.connect(settings.admin_dsn()) as conn:
    values = pii_scan.current_pii(conn) | pii_scan.tricky_sample_pii()
    bodies = [b for (b,) in conn.execute("select body from sim_openrouter_requests")]
    print(len(pii_scan.find_pii(conn)), sum(1 for b in bodies for v in values if v in b))
PY
)
check "pii_scan over events and payloads; personal values in the fake's request bodies" "0 0" "$PII"

echo "== 8. Code-level ACs: their pytest files in the app container (the test DB)"
for t in "test_ai_switch.py AC-16-05,06,07,08(race,other-tenant)" "test_sim_scorer.py AC-16-01,02,03" "test_sim_faults.py AC-16-04" \
         "test_screening_retry.py AC-16-09" "test_inspector.py AC-16-10,11" "test_tricky_sample.py AC-16-12,13" \
         "test_sims_landing.py AC-16-14" "test_reset_hires.py reset-clears-faults" "test_no_core_branching.py core-names-no-tenant"; do
  set -- $t
  line=$(docker compose exec -T app pytest "tests/$1" -q --no-header -p no:randomly -o addopts="" 2>&1 | tail -1)
  echo "  $1: $line"
  check "$1 ($2): passed, 0 failed" "1 0" "$(grep -c ' passed' <<<"$line") $(grep -cE 'failed|error' <<<"$line")"
done

echo "== 9. Reset; app and worker back on your env"
reset
restore
check "app back up" yes "$(healthy)"
check "the worker's AI_SCORING is back to what it was before this proof" "$W0" "$(docker compose exec -T worker printenv AI_SCORING | tr -d '\r\n')"
echo; echo "PROOF-16: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-16 live checks: ALL PASS" || echo "PROOF-16 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
