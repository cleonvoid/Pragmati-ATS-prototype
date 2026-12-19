#!/usr/bin/env bash
# PROOF-20: real calls against the running ats-fullapp stack for row 20 (the demo cases pack, names on the run page, the fake
# model's evidence), for the PLAN-20 PROOF log. Run on the host after scripts/fullapp_up.sh:
#   scripts/proof_20.sh
#
# It RESETS the demo database before and after (app.seed --reset), so the pack is gone afterwards. It switches the stack to
# demo mode with scripts/fullapp_mode.sh demo (AI_SCORING=sim, DEMO_INSPECTOR=1: that script loads the pack, which is check 1),
# and a trap puts app and worker back on the mode they had before, on ANY exit, a failure or Ctrl-C included.
# The flows go through HTTP (curl) as the real personas; the SQL runs as postgres and is read-only. It prints status codes,
# counts and yes/no only, never a name, a contact or a CV line. Bash 3.2 (macOS) compatible.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs

BASE=http://localhost:8000
J=$(mktemp -d); FAILS=0; PASSES=0; RESTORED=0
W0=$(docker compose exec -T worker printenv AI_SCORING | tr -d '\r\n')  # what the stack ran before this proof, put back at the end
I0=$(docker compose exec -T app printenv DEMO_INSPECTOR | tr -d '\r\n')
restore() {  # app and worker back to the mode they were in before this proof
  [ $RESTORED -eq 1 ] && return; RESTORED=1
  AI_SCORING="$W0" DEMO_INSPECTOR="$I0" docker compose up -d --no-deps app worker >/dev/null 2>&1
}
trap 'restore; rm -rf "$J"' EXIT
trap 'echo "interrupted: putting app and worker back on your env" >&2; exit 130' INT TERM
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
healthy() { for _ in $(seq 1 60); do [ "$(code "$BASE/healthz")" == 200 ] && echo yes && return; sleep 0.5; done; echo no; }
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }
finished() { wait_sql t "$2" "select finished_at is not null from screening_runs where id = '$1'"; }
yes_if() { [ "$1" -ge "$2" ] && echo yes || echo no; }  # yes_if <count> <at least>
PACK="select candidate_id from candidate_sources where external_ref like 'demo-pack:%'"
case_sql() { sql "select candidate_id from candidate_sources where external_ref = 'demo-pack:$1'"; }
start() {  # start <jar> <requisition id> <skill>: prints "<http code> <run id>"
  local h; h=$(curl -s -o /dev/null -D - -w '%{http_code}' -b "$J/$1" -d "skill=$3" -d seniority= -d availability= -d confirm=1 "$BASE/requisitions/$2/screenings" | tr -d '\r')
  echo "$(echo "$h" | tail -1) $(echo "$h" | grep -i '^location:' | sed 's#.*/screenings/##' | grep . || echo -)"; }
names_on() {  # names_on <page file> <tenant>: how many pack people of the tenant have their full name on the page
  local n=0 name
  while IFS= read -r name; do grep -qF -- "$name" "$1" && n=$((n+1)); done < <(sql "select full_name from candidates where tenant_id = '$2' and id in ($PACK)")
  echo $n; }
quote_past() {  # quote_past <run id> <case>: does a cited quote start after character 4,096 of the CV (page 3 or later)?
  sql "select coalesce(max(strpos(c.cv_text, q #>> '{}')), 0) > 4096 from screening_results s join candidates c on c.id = s.candidate_id, jsonb_array_elements(s.per_criterion) pc, jsonb_array_elements(pc->'quotes') q where s.run_id = '$1' and s.candidate_id = '$(case_sql "$2")'"; }

echo "== 0. A fresh plain seed has no pack, no run; then demo mode (fullapp_mode.sh demo loads the pack)"
docker compose exec -T app python -m app.seed --reset | tail -1
check "plain seed: no pack rows, no screening run" "0 0" "$(sql "select count(*) from candidate_sources where external_ref like 'demo-pack:%'") $(sql "select count(*) from screening_runs")"
check "plain seed: neither selection skill is on any candidate" 0 "$(sql "select count(*) from candidates where 'Corporate Lending' = any(skills) or 'Spring Boot' = any(skills)")"
MODE=$(scripts/fullapp_mode.sh demo 2>&1)
check "fullapp_mode.sh demo: mode line" 1 "$(grep -c '^mode: demo (AI_SCORING=sim DEMO_INSPECTOR=1' <<<"$MODE")"
check "fullapp_mode.sh demo: 'demo pack: loaded 12 candidates, 2 requisitions, 2 submittals'" 1 "$(grep -c '^demo pack: loaded 12 candidates, 2 requisitions, 2 submittals' <<<"$MODE")"
check "app up after the switch" yes "$(healthy)"
for p in "cb cb_recruiter" "pa silico_pod_a" "pb silico_pod_b" "pc silico_pod_c"; do login $p; done

echo "== 1. The pack, as loaded (AC-20-02, 03)"
check "5 Carbon Bank + 7 Silico pack candidates" "5 7" "$(sql "select count(*) from candidate_sources where external_ref like 'demo-pack:cb-%'") $(sql "select count(*) from candidate_sources where external_ref like 'demo-pack:si-%'")"
check "2 open requisitions with 3-5 criteria each" "2" "$(sql "select count(*) from requisitions where status = 'open' and title in ('Corporate Credit Director', 'Principal Java Architect') and cardinality(criteria) between 3 and 5")"
check "the Go/K8s engineer is active in pod-a and pod-b" "pod-a:active pod-b:active" "$(sql "select string_agg(pod_id || ':' || status, ' ' order by pod_id) from submittals where candidate_id = '$(case_sql si-06)'")"
check "no run, result, cache row or spend yet" "0 0 0 t" "$(sql "select count(*) from screening_runs") $(sql "select count(*) from screening_results") $(sql "select count(*) from scoring_cache") $(sql "select spent_usd + reserved_usd = 0 from scoring_ledger where id = 1")"
check "one demo_pack_loaded event per tenant, only its own counts" "carbon_bank:5/1/0 silico:7/1/2" "$(sql "select string_agg(tenant_id || ':' || (properties->>'candidates') || '/' || (properties->>'requisitions') || '/' || (properties->>'submittals'), ' ' order by tenant_id) from events where event_name = 'demo_pack_loaded'")"
check "no pack profile says 'demo' (skills, CV)" 0 "$(sql "select count(*) from candidates where id in ($PACK) and (lower(array_to_string(skills, ' ')) like '%demo%' or lower(cv_text) like '%demo%')")"
AGAIN=$(docker compose exec -T app python -m app.seed --demo-pack 2>&1)
check "a second load: 'already loaded', nothing changed" "1 12 2" "$(grep -c 'demo pack: already loaded' <<<"$AGAIN") $(sql "select count(*) from candidate_sources where external_ref like 'demo-pack:%'") $(sql "select count(*) from events where event_name = 'demo_pack_loaded'")"

echo "== 2. Carbon Bank run, as the recruiter (AC-20-05, 08)"
RC=$(sql "select id from requisitions where title = 'Corporate Credit Director'")
S=$(start cb "$RC" "Corporate Lending"); RUNC=$(echo "$S" | cut -d' ' -f2)
check "Start: 303 and a run id" "303 yes" "$(echo "$S" | cut -d' ' -f1) $([ "$RUNC" != - ] && echo yes || echo no)"
check "the run finishes" t "$(finished "$RUNC" 60)"
curl -s -b "$J/cb" "$BASE/requisitions/$RC/screenings/$RUNC" > "$J/cb.page"
check "5 evidence cards" 5 "$(grep -c 'data-result=' "$J/cb.page")"
check "every card names its person (5 of 5 full names on the page)" 5 "$(names_on "$J/cb.page" carbon_bank)"
check "role line with a capital seniority ('Lead · …')" yes "$(yes_if "$(grep -c 'Lead · ' "$J/cb.page")" 1)"
EXP=$(sql "select to_char(char_length(cv_text), 'FM999,999') from candidates where id = '$(case_sql cb-01)'")
check "the Credit Director's badge shows the CV's full character count" 1 "$(grep -cF "Parsed: $EXP chars" "$J/cb.page")"
check "a cited quote starts after character 4,096" t "$(quote_past "$RUNC" cb-01)"
check "a card with Missing signals" yes "$(yes_if "$(grep -c 'data-missing-signals' "$J/cb.page")" 1)"
check "per-criterion scores vary (3 or more different values)" t "$(sql "select count(distinct c->>'score') >= 3 from screening_results s, jsonb_array_elements(s.per_criterion) c where s.run_id = '$RUNC'")"
check "the disguised-email CV: not_screened leftover_email, and the band column says so in words" "1 1" "$(sql "select count(*) from screening_results where run_id = '$RUNC' and status = 'not_screened' and reason_code = 'leftover_email'") $(grep -c 'data-held-label>Held for review: possible hidden contact' "$J/cb.page")"
check "4 requests reached the fake model (the held-back CV was never sent)" 4 "$(sql "select count(*) from sim_openrouter_requests")"
check "no name in an attribute or URL (text only)" 0 "$(sed -E 's/>[^<]*</></g' "$J/cb.page" | grep -cF -f <(sql "select full_name from candidates where id in ($PACK)"))"

echo "== 3. Silico run, as Pod A (AC-20-06, 08)"
RS=$(sql "select id from requisitions where title = 'Principal Java Architect'")
S=$(start pa "$RS" "Spring Boot"); RUNS=$(echo "$S" | cut -d' ' -f2)
check "Start: 303 and a run id" "303 yes" "$(echo "$S" | cut -d' ' -f1) $([ "$RUNS" != - ] && echo yes || echo no)"
check "the run finishes" t "$(finished "$RUNS" 60)"
curl -s -b "$J/pa" "$BASE/requisitions/$RS/screenings/$RUNS" > "$J/si.page"
check "5 evidence cards; the Go/K8s engineer is not in the run" "5 0" "$(grep -c 'data-result=' "$J/si.page") $(sql "select count(*) from screening_results where run_id = '$RUNS' and candidate_id = '$(case_sql si-06)'")"
check "every card names its person (5 of the 7 pack names: the two Go engineers aren't in the run)" 5 "$(names_on "$J/si.page" silico)"
EXP=$(sql "select to_char(char_length(cv_text), 'FM999,999') from candidates where id = '$(case_sql si-01)'")
check "the Java Architect's badge shows the CV's full character count" 1 "$(grep -cF "Parsed: $EXP chars" "$J/si.page")"
check "a cited quote starts after character 4,096" t "$(quote_past "$RUNS" si-01)"
check "'possible instructions in CV' on the AppSec card only (the Rank 99% line)" 1 "$(grep -c 'data-flag="instructions"' "$J/si.page")"
check "a card with Missing signals (the failed Codility test, the partial fits)" yes "$(yes_if "$(grep -c 'data-missing-signals' "$J/si.page")" 1)"
check "no cited quote is a target-role line (fake model, both runs)" 0 "$(sql "select count(*) from screening_results s, jsonb_array_elements(s.per_criterion) c, jsonb_array_elements(c->'quotes') q where s.run_id in ('$RUNC', '$RUNS') and (lower(q #>> '{}') like '%target role%' or lower(q #>> '{}') like '%vị trí mong muốn%')")"
check "no footer phone, GitHub URL, name or email of the pack in any request to the fake model" 0 "$(sql "select count(*) from sim_openrouter_requests r, candidates c where c.id in ($PACK) and (r.body like '%github.com/%' or position(c.full_name in r.body) > 0 or position(c.email in r.body) > 0 or regexp_replace(r.body, '[^0-9]', '', 'g') like '%' || right(regexp_replace(c.phone, '[^0-9]', '', 'g'), 9) || '%')")"

echo "== 4. Isolation (AC-20-08, 09)"
check "Pod B asking for Pod A's run: 404" 404 "$(code -b "$J/pb" "$BASE/requisitions/$RS/screenings/$RUNS")"
check "Carbon Bank asking for Silico's run: 404" 404 "$(code -b "$J/cb" "$BASE/requisitions/$RS/screenings/$RUNS")"
check "Pod A asking for Carbon Bank's run: 404" 404 "$(code -b "$J/pa" "$BASE/requisitions/$RC/screenings/$RUNC")"
curl -s -b "$J/pb" "$BASE/requisitions/$RS/screenings/$RUNS" > "$J/404.page"
check "the 404 page holds no pack name" 0 "$(grep -cF -f <(sql "select full_name from candidates where id in ($PACK)") "$J/404.page")"

echo "== 5. The Go/K8s engineer collides (AC-20-07)"
CID=$(case_sql si-06)
curl -s -b "$J/pc" -o "$J/lock.out" -w '%{http_code}' -X POST "$BASE/candidates/$CID/contact" > "$J/lock.code"
check "Pod C logging contact: 409 needs_acknowledgement" "409 1" "$(cat "$J/lock.code") $(grep -c 'data-code="needs_acknowledgement"' "$J/lock.out")"
curl -s -b "$J/pc" "$BASE/candidates/$CID" | sed -n '/<main>/,/<\/main>/p' > "$J/lock.page"
check "no pod name on the 409 or on the profile (page body; the header picker lists every pod)" 0 "$(cat "$J/lock.out" "$J/lock.page" | grep -cE 'pod-[abc]|Pod [ABC]\b')"  # case-sensitive: the warning itself says "another pod already"

echo "== 6. No personal data in events, the outbox or the logs (AC-20-09)"
check "no pack name, email or phone in any event or outbox payload" "0 0" "$(sql "select count(*) from events e, candidates c where c.id in ($PACK) and (e.properties::text like '%' || c.full_name || '%' or e.properties::text like '%' || c.email || '%' or e.properties::text like '%' || c.phone || '%')") $(sql "select count(*) from outbox o, candidates c where c.id in ($PACK) and (o.payload::text like '%' || c.full_name || '%' or o.payload::text like '%' || c.email || '%' or o.payload::text like '%' || c.phone || '%')")"
docker compose logs --no-color app sims worker db | docker compose exec -T app python tests/scan_logs.py | sed 's/^/  logs: /'
check "scan_logs.py over the app, sims and worker logs: exit 0 (clean)" 0 "${PIPESTATUS[1]}"

echo "== 7. Code-level ACs: their pytest files in the app container (the test DB)"
for t in "test_demo_pack.py AC-20-01..12" "test_openrouter_adapter.py fake-model-ok-mode" "test_screening_pages.py run-page" "test_no_core_branching.py core-names-no-tenant"; do
  set -- $t
  line=$(docker compose exec -T app pytest "tests/$1" -q --no-header -p no:randomly -o addopts="" 2>&1 | tail -1)
  echo "  $1: $line"
  check "$1 ($2): passed, 0 failed" "1 0" "$(grep -c ' passed' <<<"$line") $(grep -cE 'failed|error' <<<"$line")"
done

echo "== 8. Reset: the pack is gone; app and worker back on your env"
docker compose exec -T app python -m app.seed --reset | tail -1
check "after --reset: no pack row" 0 "$(sql "select count(*) from candidate_sources where external_ref like 'demo-pack:%'")"
restore
check "app back up" yes "$(healthy)"
check "the worker's AI_SCORING is back to what it was before this proof" "$W0" "$(docker compose exec -T worker printenv AI_SCORING | tr -d '\r\n')"
echo; echo "PROOF-20: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-20 live checks: ALL PASS" || echo "PROOF-20 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
