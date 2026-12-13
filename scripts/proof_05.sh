#!/usr/bin/env bash
# PROOF-05: real calls against the running stack for row 05 (edit and import a needs-review row), for the PLAN-05 PROOF log.
# Run on the host after `scripts/fullapp_up.sh`:   scripts/proof_05.sh
#
# It RESETS the demo database before and after (`app.seed --reset`), like proof_01/03: every live check that writes runs
# between two resets. Do not run it while someone is using the demo data.
# It prints status codes, counts and PASS/FAIL only, never a typed value, name or phone (the typed values are fakes).
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000; J=$(mktemp -d); trap 'rm -rf "$J"' EXIT; FAILS=0
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql() { docker compose exec -T db psql -U postgres -d pragmati -Atc "$1"; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code() { curl -s -o "$J/body" -w '%{http_code}' "$@"; }
wait_job() { for _ in $(seq 1 40); do [ "$(sql "select status from import_jobs where id = '$1'")" = done ] && return; sleep 0.25; done; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
reset
login cb cb_recruiter; login hr cb_hr_exec; login pa silico_pod_a; login pb silico_pod_b

echo "== Fix: CB recruiter, the TopDev fixture's review row (AC-05-01, 02, 03, 11)"
JOB=$(curl -s -b "$J/cb" -H "Idempotency-Key: proof05-topdev" -F board=topdev -F file=@fixtures/topdev_export.csv "$BASE/v1/candidates/import" | python3 -c "import json,sys; print(json.load(sys.stdin)['job_id'])")
wait_job "$JOB"
ROW=$(sql "select id from import_rows where job_id = '$JOB' and reason = 'missing_name_and_contact'")
COUNTS_BEFORE=$(sql "select rows || ' ' || created || ' ' || merged || ' ' || needs_review || ' ' || held_for_hr from import_jobs where id = '$JOB'")
check "the job page offers Edit and import on the row" 1 "$(curl -s -b "$J/cb" "$BASE/imports/$JOB" | grep -c "hx-post=\"/imports/$JOB/rows/$ROW/fix\"")"
TYPED=(--data-urlencode "full_name=Proof Five Person" --data-urlencode "email=proof.five@example.vn" --data-urlencode "phone=0999000555" --data-urlencode "skills=Go;SQL")
check "fix POST -> 200 and a polling fragment" "200 1" "$(code -b "$J/cb" "${TYPED[@]}" "$BASE/imports/$JOB/rows/$ROW/fix") $(grep -c 'hx-trigger="every 1s"' "$J/body")"
# Either 409 is right: "Already being imported." while the fix is queued, "Already imported." once the worker has done it
# (it can finish between the two POSTs; B-28).
check "the same fix again -> 409 Already (being) imported" "409 1" "$(code -b "$J/cb" "${TYPED[@]}" "$BASE/imports/$JOB/rows/$ROW/fix") $(grep -cE 'Already (being )?imported\.' "$J/body")"
check "one outbox row for the fix" 1 "$(sql "select count(*) from outbox where kind = 'import.fix_row' and payload->>'row_id' = '$ROW'")"
for _ in $(seq 1 20); do [ "$(sql "select status from import_row_status where row_id = '$ROW'")" = imported_after_edit ] && break; sleep 0.25; done
check "status poll -> 200, Imported after edit, polling stopped" "200 1 0" "$(code -b "$J/cb" "$BASE/imports/$JOB/rows/$ROW/status") $(grep -c 'Imported after edit' "$J/body") $(grep -c 'hx-trigger' "$J/body")"
CID=$(sql "select candidate_id from import_rows where id = '$ROW'")
check "the row is imported_after_edit / created" "imported_after_edit|created" "$(sql "select status || '|' || fix_outcome from import_rows where id = '$ROW'")"
check "consent not invented" "|board_export_unverified" "$(sql "select coalesce(consent_at::text, '') || '|' || consent_source from candidates where id = '$CID'")"
check "the profile link works and says Consent not verified" "200 1" "$(code -b "$J/cb" "$BASE/candidates/$CID") $(grep -c 'Consent not verified' "$J/body")"
check "the job page: Fixed later: 1 (0 held for HR review)" 1 "$(curl -s -b "$J/cb" "$BASE/imports/$JOB" | grep -c 'Fixed later: 1 (0 held for HR review)')"
check "the job's original counts unchanged by the fix ($COUNTS_BEFORE)" "$COUNTS_BEFORE" "$(sql "select rows || ' ' || created || ' ' || merged || ' ' || needs_review || ' ' || held_for_hr from import_jobs where id = '$JOB'")"

echo "== Held for HR (AC-05-07, 08)"
JOB2=$(curl -s -b "$J/cb" -H "Idempotency-Key: proof05-linkedin" -F board=linkedin -F file=@fixtures/linkedin_export.csv "$BASE/v1/candidates/import" | python3 -c "import json,sys; print(json.load(sys.stdin)['job_id'])")
wait_job "$JOB2"
ROW2=$(sql "select id from import_rows where job_id = '$JOB2' and status = 'needs_review' and reason <> 'restricted_match' limit 1")
L9PHONE=$(sql "select phone from candidates where confidentiality_tier = 'exec_band_L9' limit 1")
L9BEFORE=$(sql "select md5(c::text) from candidates c where confidentiality_tier = 'exec_band_L9'")
N0=$(sql "select count(*) from candidates")
check "fix with the L9 candidate's phone -> 200" 200 "$(code -b "$J/cb" --data-urlencode "First Name=Proof" --data-urlencode "Last Name=Held" --data-urlencode "Email Address=" --data-urlencode "Phone Number=$L9PHONE" --data-urlencode "Skills=" "$BASE/imports/$JOB2/rows/$ROW2/fix")"
for _ in $(seq 1 20); do [ "$(sql "select status from import_row_status where row_id = '$ROW2'")" = held_for_hr ] && break; sleep 0.25; done
check "status poll -> Held for HR review, polling stopped, no reason or tier" "200 1 0 0" "$(code -b "$J/cb" "$BASE/imports/$JOB2/rows/$ROW2/status") $(grep -c 'Held for HR review' "$J/body") $(grep -c 'hx-trigger' "$J/body") $(grep -ciE 'restricted|exec_band' "$J/body")"
check "no candidate created, the L9 record unchanged" "$N0 $L9BEFORE" "$(sql "select count(*) from candidates") $(sql "select md5(c::text) from candidates c where confidentiality_tier = 'exec_band_L9'")"
P=$(curl -s -b "$J/cb" "$BASE/imports/$JOB2")
check "recruiter's page: the row is gone, Fixed later: 0 (1 held for HR review)" "0 1" "$(echo "$P" | grep -c "$ROW2") $(echo "$P" | grep -c 'Fixed later: 0 (1 held for HR review)')"
P=$(curl -s -b "$J/hr" "$BASE/imports/$JOB2")
check "HR exec's page: the row with restricted_match, no Edit action" "1 0" "$(echo "$P" | grep -c 'restricted_match' | awk '{print ($1>0)}') $(echo "$P" | grep -c "/rows/$ROW2/fix")"

echo "== Silico: another pod, another tenant, no cookie, changed ids (AC-05-09, 10, 15; break-it)"
printf 'topdev_id,full_name,email,phone,skills,years_experience,cv_text\nTD-P0001,,,,Go,3,proof\n' > "$J/si.csv"
JOB3=$(curl -s -b "$J/pa" -H "Idempotency-Key: proof05-silico" -F board=topdev -F file=@"$J/si.csv" "$BASE/v1/candidates/import" | python3 -c "import json,sys; print(json.load(sys.stdin)['job_id'])")
wait_job "$JOB3"
ROW3=$(sql "select id from import_rows where job_id = '$JOB3'")
check "Pod B: fix -> 404" 404 "$(code -b "$J/pb" --data-urlencode "full_name=X" "$BASE/imports/$JOB3/rows/$ROW3/fix")"
check "Pod B: discard -> 404" 404 "$(code -b "$J/pb" -X POST "$BASE/imports/$JOB3/rows/$ROW3/discard")"
check "Pod B: job page 200, counts only, no row id" "200 0 1" "$(code -b "$J/pb" "$BASE/imports/$JOB3") $(grep -c "$ROW3" "$J/body") $(grep -c 'Only the pod that uploaded this file sees its rows' "$J/body")"
check "CB recruiter (another tenant): fix -> 404, job page -> 404" "404 404" "$(code -b "$J/cb" --data-urlencode "full_name=X" "$BASE/imports/$JOB3/rows/$ROW3/fix") $(code -b "$J/cb" "$BASE/imports/$JOB3")"
check "no cookie: fix -> 401, status -> 401" "401 401" "$(code --data-urlencode "full_name=X" "$BASE/imports/$JOB3/rows/$ROW3/fix") $(code "$BASE/imports/$JOB3/rows/$ROW3/status")"
check "changed ids: unknown row, row under another job, malformed id" "404 404 422" "$(code -b "$J/pa" --data-urlencode "full_name=X" "$BASE/imports/$JOB3/rows/00000000-0000-0000-0000-000000000000/fix") $(code -b "$J/pa" --data-urlencode "full_name=X" "$BASE/imports/$JOB/rows/$ROW3/fix") $(code -b "$J/pa" --data-urlencode "full_name=X" "$BASE/imports/$JOB3/rows/not-a-uuid/fix")"
check "nothing written by those attempts" "needs_review 0" "$(sql "select status from import_rows where id = '$ROW3'") $(sql "select count(*) from outbox where kind = 'import.fix_row' and payload->>'row_id' = '$ROW3'")"
check "Pod A: fix -> 200" 200 "$(code -b "$J/pa" --data-urlencode "full_name=Proof Five Silico" --data-urlencode "email=proof.five.si@example.vn" --data-urlencode "phone=0999000556" --data-urlencode "skills=Go" "$BASE/imports/$JOB3/rows/$ROW3/fix")"
for _ in $(seq 1 20); do [ "$(sql "select status from import_row_status where row_id = '$ROW3'")" = imported_after_edit ] && break; sleep 0.25; done
check "Pod B: status of Pod A's fixed row -> 404" 404 "$(code -b "$J/pb" "$BASE/imports/$JOB3/rows/$ROW3/status")"
check "console: Pod A sees the row id, Pod B sees hidden" "1 0 1" "$(curl -s -b "$J/pa" "$BASE/events/recent" | grep -c "$ROW3" | awk '{print ($1>0)}') $(curl -s -b "$J/pb" "$BASE/events/recent" | grep -c "$ROW3") $(curl -s -b "$J/pb" "$BASE/events/recent" | python3 -c "import html,sys; print(int(chr(34)+'row_id'+chr(34)+': '+chr(34)+'hidden'+chr(34) in html.unescape(sys.stdin.read())))")"

echo "== Personal data (AC-05-13)"
check "typed values in events, outbox payloads or import_row_status" 0 "$(sql "select count(*) from (select properties::text t from events union all select tenant_context::text from events union all select payload::text from outbox union all select s::text from import_row_status s) x where t ~ '(Proof Five|proof\.five|0999000555|0999000556|Proof)'")"
check "import_row_fixed carries job_id, row_id, outcome only" 0 "$(sql "select count(*) from events where event_name = 'import_row_fixed' and (select array_agg(k order by k) from jsonb_object_keys(properties) k) <> array['job_id','outcome','row_id']")"
echo "== Reset the demo database"
reset
echo; [ $FAILS -eq 0 ] && echo "PROOF-05 live checks: ALL PASS" || echo "PROOF-05 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
