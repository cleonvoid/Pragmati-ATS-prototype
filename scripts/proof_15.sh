#!/usr/bin/env bash
# PROOF-15: real calls against the running ats-fullapp stack for row 15 (AI screening, stand-in scorer only), for the
# PLAN-15 PROOF log. Run on the host after scripts/fullapp_up.sh, with 015 and 016 on the demo DB:   scripts/proof_15.sh
#
# It RESETS the demo database before and after (app.seed --reset). Do not run it while someone is using the demo data.
# The flows go through HTTP (curl) as the real personas. The SQL runs as postgres and is read-only, except on rows this proof
# made itself: its own requisitions and its obviously fake candidates (name "Proof Fifteen NNNNN", test.proof15.NNNNN@example.vn,
# phone 0955NNNNNN), inserted through app.seed.insert_candidate. It prints status codes, counts, ids and milliseconds only,
# never a name, a contact, a criterion, a quote or a CV line.
#
# The stack runs the stand-in (AI_SCORING_LIVE=0): step 4 shows that no OpenRouter request exists anywhere. The ACs that need
# the live adapter (the fake OpenRouter in sims, a flag on, a second worker, a planted old reservation, a race between two
# connections) cannot run against this stack without turning the flag on, so step 9 runs their pytest files in the app
# container (the test DB; the socket guard is autouse: no test may resolve an OpenRouter host). The injection fixtures are
# loaded into the test DB only (SPEC-15 FR-15-24), so they are there too. The live scripts (AC-15-27, 32) are C-15-009.
# Bash 3.2 (macOS) compatible.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000
J=$(mktemp -d); FAILS=0; PASSES=0
T0=$(date -u +%Y-%m-%dT%H:%M:%SZ)  # the log checks read only this run's lines (proof_16 leaves sim-mode requests in the sims log)
trap 'rm -rf "$J"; docker compose start worker >/dev/null 2>&1' EXIT  # the worker is stopped on purpose in step 3
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
# asql <role> <tenant> <pod> <app.role> <statement>: one transaction as that DB role with those settings; errors included
asql()  { docker compose exec -T db psql -U postgres -d pragmati -qtAc "set local role $1; set local app.tenant_id = '$2'; set local app.pod_id = '$3'; set local app.role = '$4'; $5" 2>&1; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }
mkreq() { sql "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status, opened_at) values ('$1', '$2', 'Proof 15 requisition', 2, $4, 'app', '$3', case when '$3' = 'open' then now() end) returning id"; }
# plant <tenant> <n> <skill> <tier> <base> <cv-kind>: n fake candidates; cv-kind "mixed" (four CV shapes) or "plain"
plant() { docker compose exec -T app python - "$@" <<'PY'
import sys, psycopg
from app import settings
from app.seed import insert_candidate
tenant, n, skill, tier, base, kind = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4], int(sys.argv[5]), sys.argv[6]
SHAPES = [["Experience: Built React dashboards for a logistics company.", "Led code reviews for a team of four engineers.", "Languages: Vietnamese and English."],
          ["Experience: Built React dashboards for a logistics company.", "Languages: Vietnamese and English."],
          ["Led code reviews for a team of four engineers."], ["Hobbies: football"]]
with psycopg.connect(settings.admin_dsn(), autocommit=True) as conn:
    for i in range(n):
        k = base + i
        person = {"name": f"Proof Fifteen {k:05d}", "email": f"test.proof15.{k:05d}@example.vn", "phone": f"0955{k:06d}", "skills": [skill]}
        lines = SHAPES[i % 4] if kind == "mixed" else SHAPES[0]
        person["cv"] = f"Name: {person['name']}\nEmail: {person['email']}\nPhone: {person['phone']}\n" + "\n".join(lines) + "\n"
        insert_candidate(conn, tenant, person, tier=tier, seniority="senior", availability="available" if tenant == "silico" else None)
print(n)
PY
}
setcrit() { curl -s -o /dev/null -w '%{http_code}' -b "$J/$1" -d "lines=$3" -d "lines=${4-}" -d "lines=${5-}" "$BASE/requisitions/$2/criteria"; }
preview() { curl -s -b "$J/$1" -d "skill=$3" -d seniority= -d availability= "$BASE/requisitions/$2/screenings/preview"; }  # the panel or the refusal
# start <jar> <rid> <skill> -> "<status> <run id or ->"; the body goes to $J/start.out
start() { local h; h=$(curl -s -o "$J/start.out" -D - -w '%{http_code}' -b "$J/$1" -d "skill=$3" -d seniority= -d availability= -d confirm=1 "$BASE/requisitions/$2/screenings" | tr -d '\r')
  echo "$(echo "$h" | tail -1) $(echo "$h" | grep -i '^location:' | sed 's#.*/screenings/##' | grep . || echo -)"; }
refused() { grep -o 'data-refused="[a-z_]*"' "$J/start.out" | cut -d'"' -f2; }
runs()    { sql "select count(*) from screening_runs where requisition_id = '$1'"; }
outbox15() { sql "select count(*) from outbox where kind = 'screening.score'"; }
done_run() { wait_sql 0 "$2" "select count(*) from screening_results where run_id = '$1' and status in ('pending', 'running')"; }
page() { curl -s -b "$J/$1" "$BASE/requisitions/$2/screenings/$3${4-}"; }  # page <jar> <rid> <run> [?query]
panel() { preview "$@" | grep -o 'data-candidates="[0-9]*"' | cut -d'"' -f2; }

echo "== 0. 015 and 016 on the demo DB, no ceiling, the stand-in; reset; sign in"
check "schema_migrations: 015 and 016 are applied" 2 "$(sql "select count(*) from schema_migrations where name in ('015_screening.sql', '016_screening_halt_and_citations.sql')")"
check "app and worker logs: no ceiling or one >= 016, applied up to >= 016" yes "$(migrated_to 016 app worker)"
check "app and worker: AI_SCORING_LIVE=0 (the stand-in)" "0 0" "$(docker compose exec -T app printenv AI_SCORING_LIVE | tr -d '\r\n') $(docker compose exec -T worker printenv AI_SCORING_LIVE | tr -d '\r\n')"
reset
LEDGER0=$(sql "select spent_usd + reserved_usd from scoring_ledger where id = 1")  # B-84: PROOF-22 spends and --reset keeps it
for p in "pa silico_pod_a" "pb silico_pod_b" "cb cb_recruiter" "hr cb_hr_exec"; do login $p; done
RA=$(mkreq silico pod-a open null)       # Pod A's seat, no criteria yet
RB=$(mkreq silico pod-b open null)       # Pod B's, for the duplicate checks
RCB=$(mkreq carbon_bank cb-ta open "'CB-HN-01'")
RPEND=$(mkreq carbon_bank cb-ta pending_approval "'CB-HN-01'")
check "four requisitions planted by id" "36 36 36 36" "${#RA} ${#RB} ${#RCB} ${#RPEND}"
plant silico 50 Screenlang15 standard 1 mixed >/dev/null
plant silico 3 Dup15 standard 1000 plain >/dev/null
plant silico 151 Bulk15 standard 2000 plain >/dev/null
plant carbon_bank 3 Screenlang15 standard 5000 plain >/dev/null
plant carbon_bank 1 Screenlang15 exec_band_L9 5100 plain >/dev/null
check "planted: 50 + 3 + 151 Silico CVs, 4 Carbon Bank (one L9)" "50 3 151 4 1" "$(sql "select count(*) from candidates where tenant_id = 'silico' and skills @> array['Screenlang15']") $(sql "select count(*) from candidates where skills @> array['Dup15']") $(sql "select count(*) from candidates where skills @> array['Bulk15']") $(sql "select count(*) from candidates where tenant_id = 'carbon_bank' and skills @> array['Screenlang15']") $(sql "select count(*) from candidates where confidentiality_tier = 'exec_band_L9' and skills @> array['Screenlang15']")"

echo "== 1. Criteria and refusals over HTTP (AC-15-01, 02)"
check "9 criteria: 422" 422 "$(code -b "$J/pa" $(for i in 1 2 3 4 5 6 7 8 9; do printf -- '-d lines=criterion%s ' $i; done) "$BASE/requisitions/$RA/criteria")"
check "a 2-character criterion: 422" 422 "$(setcrit pa "$RA" "ab" "valid criterion" "")"
check "a 121-character criterion: 422" 422 "$(setcrit pa "$RA" "$(printf 'x%.0s' $(seq 1 121))" "" "")"
curl -s -b "$J/pa" -d "lines=reach me at test.proof15.leak@example.vn" "$BASE/requisitions/$RA/criteria" > "$J/c.out"
check "an email in a criterion: refused, the value not in the response" "1 0" "$(grep -c 'data-error="looks_personal"' "$J/c.out") $(grep -c 'proof15.leak' "$J/c.out")"
check "9+ digits in a criterion: 422" 422 "$(setcrit pa "$RA" "id 123456789012 needed" "" "")"
check "a direct DB update past the limits fails the check" 1 "$(sql "update requisitions set criteria = array_fill('abc'::text, array[9]) where id = '$RA'" 2>&1 | grep -c 'violates check constraint')"
check "no criteria were stored by the refusals" 0 "$(sql "select cardinality(criteria) from requisitions where id = '$RA'")"
BEFORE_RUNS=$(sql "select count(*) from screening_runs"); BEFORE_OB=$(outbox15)
echo "$(start pa "$RA" Screenlang15)" > "$J/s1"; check "Start with no criteria: 422 no_criteria" "422 no_criteria" "$(cut -d' ' -f1 "$J/s1") $(refused)"
setcrit pb "$RB" "React production experience" "Leads code reviews" "Vietnamese and English" >/dev/null
setcrit cb "$RPEND" "React production experience" "Leads code reviews" "Vietnamese and English" >/dev/null
echo "$(start cb "$RPEND" Screenlang15)" > "$J/s2"; check "Start on a pending Carbon Bank requisition: 422 requisition_not_open" "422 requisition_not_open" "$(cut -d' ' -f1 "$J/s2") $(refused)"
check "criteria saved: 303" 303 "$(setcrit pa "$RA" "React production experience" "Leads code reviews" "Vietnamese and English")"
echo "$(start pa "$RA" NoSuchSkill15)" > "$J/s3"; check "0 candidates: 422 no_candidates" "422 no_candidates" "$(cut -d' ' -f1 "$J/s3") $(refused)"
echo "$(start pa "$RA" Bulk15)" > "$J/s4"; check "151 candidates: 422 too_many_candidates" "422 too_many_candidates" "$(cut -d' ' -f1 "$J/s4") $(refused)"
check "no run, no outbox row from any refusal" "$BEFORE_RUNS $BEFORE_OB" "$(sql "select count(*) from screening_runs") $(outbox15)"
check "the 4 refusals wrote screening_refused events" 4 "$(sql "select count(*) from events where event_name = 'screening_refused'")"

echo "== 2. The confirm panel (AC-15-03) and the Carbon Bank HR exec's L9 candidate (AC-15-20, 35)"
preview pa "$RA" Screenlang15 > "$J/p.out"
check "Pod A's panel: 50 candidates, stand-in, the words" "50 standin 1" "$(grep -o 'data-candidates="[0-9]*"' "$J/p.out" | cut -d'"' -f2) $(grep -o 'data-scorer="[a-z]*"' "$J/p.out" | cut -d'"' -f2) $(grep -c 'Stand-in scorer: no cost, not AI' "$J/p.out")"
check "no estimate or budget is shown for the stand-in" 0 "$(grep -c 'estimated maximum cost' "$J/p.out")"
setcrit cb "$RCB" "React production experience" "Leads code reviews" "Vietnamese and English" >/dev/null
check "Carbon Bank recruiter's panel: 3 candidates (no L9)" 3 "$(panel cb "$RCB" Screenlang15)"
check "HR exec's panel: 4 candidates (one more)" 4 "$(panel hr "$RCB" Screenlang15)"
echo "$(start hr "$RCB" Screenlang15)" > "$J/s5"; HRRUN=$(cut -d' ' -f2 "$J/s5"); check "HR exec starts a run: 303" 303 "$(cut -d' ' -f1 "$J/s5")"
check "the HR run finishes" 0 "$(done_run "$HRRUN" 30)"
check "stored list, result rows and the panel's count agree: 4 / 4 / 4" "4 4 4" "$(sql "select cardinality(candidate_ids) from screening_runs where id = '$HRRUN'") $(sql "select count(*) from screening_results where run_id = '$HRRUN'") $(sql "select candidates from screening_runs where id = '$HRRUN'")"
check "the L9 candidate: not_screened confidential; no band or score on it" "not_screened confidential 0" "$(sql "select status || ' ' || reason_code from screening_results r join candidates c on c.id = r.candidate_id where run_id = '$HRRUN' and c.confidentiality_tier = 'exec_band_L9'") $(sql "select count(*) from screening_results r join candidates c on c.id = r.candidate_id where run_id = '$HRRUN' and c.confidentiality_tier = 'exec_band_L9' and (band is not null or score is not null)")"
check "the HR exec's page reads 'Not screened: confidential candidate'" 1 "$(page hr "$RCB" "$HRRUN" | grep -c 'Not screened: confidential candidate')"
echo "$(start cb "$RCB" Screenlang15)" > "$J/s6"; CBRUN=$(cut -d' ' -f2 "$J/s6"); done_run "$CBRUN" 30 >/dev/null
check "the recruiter's run holds 3 candidates, none L9; her page lists 3" "3 0 3" "$(sql "select cardinality(candidate_ids) from screening_runs where id = '$CBRUN'") $(sql "select count(*) from candidates c where c.confidentiality_tier = 'exec_band_L9' and c.id in (select unnest(candidate_ids) from screening_runs where id = '$CBRUN')") $(page cb "$RCB" "$CBRUN" | grep -c 'data-result=')"
check "the recruiter looking at the HR exec's run sees 3 rows, never the L9 one" "3 0" "$(page cb "$RCB" "$HRRUN" | grep -c 'data-result=') $(page cb "$RCB" "$HRRUN" | grep -c 'Not screened: confidential')"

echo "== 3. Start twice = one run; a candidate added after Start is not scored (AC-15-04, 36); the worker is stopped on purpose"
docker compose stop worker >/dev/null 2>&1
OB0=$(outbox15)
echo "$(start pb "$RB" Dup15)" > "$J/d1"; D1=$(cut -d' ' -f2 "$J/d1")
check "Start answers 303 without scoring: 1 run, 3 results all pending, 3 outbox rows" "303 1 3 3 3" "$(cut -d' ' -f1 "$J/d1") $(runs "$RB") $(sql "select count(*) from screening_results where run_id = '$D1' and status = 'pending'") $(sql "select count(*) from screening_results where run_id = '$D1'") $(($(outbox15) - OB0))"
echo "$(start pb "$RB" Dup15)" > "$J/d2"
check "a second Start returns the same run: still 1 run, 3 outbox rows" "303 $D1 1 3" "$(cut -d' ' -f1 "$J/d2") $(cut -d' ' -f2 "$J/d2") $(runs "$RB") $(($(outbox15) - OB0))"
plant silico 1 Dup15 standard 1900 plain >/dev/null
docker compose start worker >/dev/null 2>&1
check "the run finishes" 0 "$(done_run "$D1" 30)"
check "the candidate added after Start is not scored: 3 results, 0 pending" "3 0" "$(sql "select count(*) from screening_results where run_id = '$D1'") $(sql "select count(*) from screening_results where run_id = '$D1' and status in ('pending', 'running')")"

echo "== 4. The 50-CV run (AC-15-26, 11, 05, 25)"
echo "$(start pa "$RA" Screenlang15)" > "$J/r1"; R1=$(cut -d' ' -f2 "$J/r1")
check "Start: 303, 50 results at once" "303 50" "$(cut -d' ' -f1 "$J/r1") $(sql "select count(*) from screening_results where run_id = '$R1'")"
check "every row final within 60 s" 0 "$(done_run "$R1" 60)"
check "the run has finished_at" t "$(wait_sql t 10 "select finished_at is not null from screening_runs where id = '$R1'")"
echo "  statuses: $(sql "select string_agg(status || '=' || n, ' ' order by status) from (select status, count(*) n from screening_results where run_id = '$R1' group by status) s")"
check "no row left pending, running, failed or cap_reached" 0 "$(sql "select count(*) from screening_results where run_id = '$R1' and status in ('pending', 'running', 'failed', 'cap_reached')")"
check "every result's model is standin-v1, total cost 0" "standin-v1 t" "$(sql "select string_agg(distinct model_code, ',') from screening_results where run_id = '$R1'") $(sql "select coalesce(sum(cost_usd), 0) = 0 from screening_results where run_id = '$R1'")"
echo "  per-CV latency_ms (n, p50, p95, max): $(sql "select count(*), percentile_disc(0.5) within group (order by (properties->>'latency_ms')::numeric), percentile_disc(0.95) within group (order by (properties->>'latency_ms')::numeric), max((properties->>'latency_ms')::numeric) from events where event_name = 'screening_evaluated' and properties->>'run_id' = '$R1'" | tr '|' ' ')"
echo "  total for the run: $(sql "select round(extract(epoch from finished_at - created_at)::numeric, 2) from screening_runs where id = '$R1'") s"
echo "$(start pa "$RA" Screenlang15)" > "$J/r2"; R2=$(cut -d' ' -f2 "$J/r2")
check "the same set again: a new run, finished" "1 0" "$([ "$R2" != "$R1" ] && echo 1 || echo 0) $(done_run "$R2" 60)"
HITS=$(sql "select count(*) from screening_results where run_id = '$R2' and cache_hit"); COST2=$(sql "select coalesce(sum(cost_usd), 0) = 0 from screening_results where run_id = '$R2'")
echo "  re-run cache hits: $HITS of 50 (target >= 40, expected 50)"
check "re-run: 50 of 50 cache hits, cost 0" "50 t" "$HITS $COST2"
check "re-run events: token_cost_usd 0 and cache_hit true on all 50" 50 "$(sql "select count(*) from events where event_name = 'screening_evaluated' and properties->>'run_id' = '$R2' and (properties->>'token_cost_usd')::numeric = 0 and (properties->>'cache_hit')::boolean")"
setcrit pa "$RA" "React production experience" "Leads code reviews" "Mentors junior engineers" >/dev/null
echo "$(start pa "$RA" Screenlang15)" > "$J/r3"; R3=$(cut -d' ' -f2 "$J/r3"); done_run "$R3" 60 >/dev/null
check "a changed criterion: 0 cache hits" 0 "$(sql "select count(*) from screening_results where run_id = '$R3' and cache_hit")"
SENT0=$(sql "select count(*) from sim_openrouter_requests")
page pa "$RA" "$R3" "?criterion=2&min=50" > "$J/f.page"; page pa "$RA" "$R3" "?criterion=2&sort=criterion" > "$J/s.page"; page pa "$RA" "$R3" > "$J/all.page"
echo "  rows: all $(grep -c 'data-result=' "$J/all.page"), criterion 2 >= 50: $(grep -c 'data-result=' "$J/f.page"), sorted: $(grep -c 'data-result=' "$J/s.page")"
check "the filter keeps fewer rows than the 50; the sort keeps all 50" "yes 50" "$([ "$(grep -c 'data-result=' "$J/f.page")" -lt 50 ] && echo yes || echo no) $(grep -c 'data-result=' "$J/s.page")"
check "filter and sort: 0 requests to the fake endpoint" 0 "$(($(sql "select count(*) from sim_openrouter_requests") - SENT0))"
check "no reject, advance, approve or shortlist control; no hire or submittal form" 0 "$(grep -cE 'data-action="(reject|advance|approve|shortlist)"|action="[^"]*/(hires|submittals|shortlists|decisions)' "$J/all.page")"
check "a criterion with no valid quote reads 'Insufficient evidence: check this CV by hand'" yes "$([ "$(grep -c 'Insufficient evidence: check this CV by hand' "$J/all.page")" -ge 1 ] && echo yes || echo no)"
check "a bad filter value is ignored: 200 and not echoed" "200 0" "$(code -b "$J/pa" "$BASE/requisitions/$RA/screenings/$R3?criterion=%3Cscript%3E&min=x") $(page pa "$RA" "$R3" "?criterion=%3Cscript%3Ealert(1)%3C/script%3E" | grep -c 'alert(1)')"
check "the requisition page lists the 3 past runs" 3 "$(curl -s -b "$J/pa" "$BASE/requisitions/$RA" | grep -c '<li data-run=')"
check "no OpenRouter request in the sims table, none in any service log" "0 0" "$(sql "select count(*) from sim_openrouter_requests") $(docker compose logs --no-color --since "$T0" app worker sims | grep -i 'openrouter' | grep -vc 'StatReload detected changes')"  # a dev reload of openrouter.py is not a request

echo "== 5. Isolation (AC-15-22)"
check "Pod B: Pod A's run page is 404" 404 "$(code -b "$J/pb" "$BASE/requisitions/$RA/screenings/$R1")"
check "Pod B: Pod A's requisition is 404, no run list" "404 0" "$(code -b "$J/pb" "$BASE/requisitions/$RA") $(curl -s -b "$J/pb" "$BASE/requisitions/$RA" | grep -c 'data-run=')"
check "Carbon Bank recruiter: a Silico run is 404" 404 "$(code -b "$J/cb" "$BASE/requisitions/$RA/screenings/$R1")"
check "no cookie: 401" 401 "$(code "$BASE/requisitions/$RA/screenings/$R1")"
check "a made-up run id and a malformed one: 404 404" "404 404" "$(code -b "$J/pa" "$BASE/requisitions/$RA/screenings/00000000-0000-0000-0000-000000000000") $(code -b "$J/pa" "$BASE/requisitions/$RA/screenings/not-a-uuid")"
check "Pod B can't start a run on Pod A's requisition: 404" 404 "$(code -b "$J/pb" -d skill=Screenlang15 -d confirm=1 "$BASE/requisitions/$RA/screenings")"
check "Pod B can't set Pod A's criteria: 404, still 3 criteria" "404 3" "$(code -b "$J/pb" -d lines=hijacked-criterion "$BASE/requisitions/$RA/criteria") $(sql "select cardinality(criteria) from requisitions where id = '$RA'")"
check "as the app role in Pod B: 0 runs and 0 results of Pod A's" "0 0" "$(asql pragmati_app silico pod-b recruiter "select count(*) from screening_runs where requisition_id = '$RA'") $(asql pragmati_app silico pod-b recruiter "select count(*) from screening_results where run_id = '$R1'")"
check "as the app role in Carbon Bank: 0 Silico runs" 0 "$(asql pragmati_app carbon_bank cb-ta recruiter "select count(*) from screening_runs where requisition_id = '$RA'")"
check "as the app role in Pod A: the run is visible (the policy isn't just closed)" 1 "$(asql pragmati_app silico pod-a recruiter "select count(*) from screening_runs where id = '$R1'")"
check "the app role can't select scoring_cache or the ledger" "1 1" "$(asql pragmati_app silico pod-a recruiter "select count(*) from scoring_cache" | grep -c 'permission denied') $(asql pragmati_app silico pod-a recruiter "select count(*) from scoring_ledger" | grep -c 'permission denied')"
check "the app role reads the budget only through scoring_budget()" 1 "$(asql pragmati_app silico pod-a recruiter "select count(*) from scoring_budget()" | grep -c '^1$')"

echo "== 6. Events (AC-15-24)"
check "screening events exist: started, evaluated, finished" yes "$([ "$(sql "select count(distinct event_name) from events where event_name in ('screening_started', 'screening_evaluated', 'screening_run_finished')")" -eq 3 ] && echo yes || echo no)"
check "no screening event carries a band, score, criterion or quote key" 0 "$(sql "select count(*) from events where event_name like 'screening%' and properties ?| array['band', 'score', 'criterion', 'criteria', 'quote', 'quotes', 'per_criterion']")"
check "every screening_evaluated has token_cost_usd and cache_hit" 0 "$(sql "select count(*) from events where event_name = 'screening_evaluated' and not (properties ? 'token_cost_usd' and properties ? 'cache_hit')")"
check "no event holds a criterion's text" 0 "$(sql "select count(*) from events where properties::text ilike '%production experience%' or properties::text ilike '%Mentors junior%'")"

echo "== 7. Personal data (AC-15-19, 24)"
sql "select row_to_json(e)::text from events e" > "$J/events"
sql "select row_to_json(o)::text from outbox o where kind = 'screening.score'" > "$J/outbox"
sql "select body::text from sim_openrouter_requests" > "$J/bodies"
docker compose logs --no-color app sims worker > "$J/logs" 2>&1
check "the fake endpoint received no body at all (stand-in): 0 lines" 0 "$(wc -l < "$J/bodies" | tr -d ' ')"
check "outbox payloads for screening.score: ids only" 0 "$(grep -ciE 'proof fifteen|production experience|hobbies' "$J/outbox")"
for f in events outbox logs; do
  out=$(docker compose exec -T app python tests/scan_logs.py < "$J/$f"); st=$?
  echo "  $f: $out"; check "$f: every name, email, phone and national ID in the demo DB, and no API-key shape (tests/scan_logs.py)" 0 "$st"
done
check "the access log names the run routes as templates, never an id" "yes 0" "$(grep -q 'route=/requisitions/{requisition_id}/screenings' "$J/logs" && echo yes || echo no) $(grep -cE 'route=/requisitions/[0-9a-f]{8}' "$J/logs")"
PII=$(docker compose exec -T app python - <<'PY'
import sys
sys.path.insert(0, "tests")
import psycopg
from app import settings
import pii_scan
with psycopg.connect(settings.admin_dsn()) as conn:
    print(len(pii_scan.find_pii(conn)))
PY
)
check "pii_scan over events and stored payloads: 0 hits" 0 "$PII"

echo "== 8. The tables (AC-15-04, 22)"
check "RLS is forced on the screening tables and the cache and reservations" 4 "$(sql "select count(*) from pg_class where relname in ('screening_runs', 'screening_results', 'scoring_cache', 'scoring_reservations') and relforcerowsecurity")"
check "no reservation is open and the ledger is untouched (the stand-in reserves nothing)" "0 $LEDGER0" "$(sql "select count(*) from scoring_reservations") $(sql "select spent_usd + reserved_usd from scoring_ledger where id = 1")"

echo "== 9. Code-level ACs: their pytest files in the app container (the test DB; the socket guard is autouse)"
for t in "test_screening_criteria.py AC-15-01" \
         "test_screening_runs.py AC-15-02,03,04,35,36" \
         "test_standin_scorer.py AC-15-05,06,07" \
         "test_screening_validate.py AC-15-08,09,10,33,34" \
         "test_openrouter_adapter.py AC-15-10,13,15,29" \
         "test_prompt_injection.py AC-15-29,30,31,33,34(injection-fixtures-EN+VI)" \
         "test_spend_ledger.py AC-15-12(race),13,14,16,17,18,37" \
         "test_screening_worker.py AC-15-04,05,10,11,12,13,16,17,19,20,21,23,24,38,39(halts,2-workers)" \
         "test_screening_isolation.py AC-15-20,22" \
         "test_screening_pages.py AC-15-10,25" \
         "test_no_core_branching.py AC-15-28" \
         "test_migration_015_on_data.py migration-on-data" \
         "test_migration_ceiling.py ceiling-not-leaked" "test_lock_order.py lock-order" "test_zz_no_pii_in_events.py pii-in-events"; do
  set -- $t
  line=$(docker compose exec -T app pytest "tests/$1" -q --no-header -p no:randomly -o addopts="" 2>&1 | tail -1)
  echo "  $1: $line"
  check "$1 ($2): passed, 0 failed" "1 0" "$(grep -c ' passed' <<<"$line") $(grep -cE 'failed|error' <<<"$line")"
done
echo "  not covered here: AC-15-27 and AC-15-32 (the live scripts: C-15-009, run by Hoang with the flag and the key)."

echo "== 10. Reset the demo database"
reset
echo; echo "PROOF-15: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-15 live checks: ALL PASS" || echo "PROOF-15 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
