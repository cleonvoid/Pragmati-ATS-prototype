#!/usr/bin/env bash
# PROOF-17: real calls against the running ats-fullapp stack for row 17 (First-look UX), for the PLAN-17 PROOF log.
# Run on the host after scripts/fullapp_up.sh, with migration 024 applied on the demo DB:
#   scripts/proof_17.sh
#
# RESETS the demo database before and after (app.seed --reset). Prints status codes, counts, and ids only — never a
# candidate name, contact, or CV line. Bash 3.2 (macOS) compatible.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh
source scripts/require_proof_env.sh

BASE=http://localhost:8000
J=$(mktemp -d); FAILS=0; PASSES=0
trap 'rm -rf "$J"' EXIT
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }

echo "== 0. Migration 024 applied, no ceiling; fresh seed; sign in"
check "schema_migrations: 024_screening_disagreements.sql applied" 1 "$(sql "select count(*) from schema_migrations where name = '024_screening_disagreements.sql'")"
check "docker-compose.yml holds no MIGRATIONS_MAX" 0 "$(grep -c MIGRATIONS_MAX docker-compose.yml)"
reset
for p in "cb cb_recruiter" "hr cb_hr_exec" "bm cb_branch_manager" "pa silico_pod_a" "pb silico_pod_b" "dl silico_delivery_lead"; do login $p; done

echo "== 1. Nav labels, page hints, and Start here (AC-17-01, 03)"
for path in "/" "/pool" "/imports" "/requisitions" "/shortlists" "/hires" "/impact"; do
  curl -s -b "$J/cb" "$BASE$path" > "$J/p"
  check "CB $path: 200 and data-page-hint" "200 1" "$(code -b "$J/cb" "$BASE$path") $(grep -c 'data-page-hint' "$J/p")"
done
curl -s -b "$J/cb" "$BASE/" > "$J/cb_home"
check "CB Start here: data-start-here, 3 tasks, nav labels" "1 3 1 1 1" "$(grep -c 'data-start-here' "$J/cb_home") $(grep -c 'data-task=' "$J/cb_home") $(grep -c '>Start here</a>' "$J/cb_home") $(grep -c '>Board imports</a>' "$J/cb_home") $(grep -c '>Accepted offers</a>' "$J/cb_home")"
curl -s -b "$J/pa" "$BASE/" > "$J/pa_home"
check "Silico Pod A Start here: data-start-here, 3 tasks, Placements nav" "1 3 1" "$(grep -c 'data-start-here' "$J/pa_home") $(grep -c 'data-task=' "$J/pa_home") $(grep -c '>Placements<' "$J/pa_home")"
curl -s -b "$J/dl" "$BASE/" > "$J/dl_home"
check "Delivery lead Start here: 2 tasks, no pod nav" "2 0" "$(grep -c 'data-task=' "$J/dl_home") $(grep -c '>Shortlists<' "$J/dl_home")"
check "Approver: / -> 403, /requisitions -> 200 + data-page-hint" "403 200 1" "$(code -b "$J/bm" "$BASE/") $(code -b "$J/bm" "$BASE/requisitions") $(curl -s -b "$J/bm" "$BASE/requisitions" | grep -c 'data-page-hint')"

echo "== 2. Pool initial load, blank-field wording, and pipeline status (AC-17-02, 04, 05)"
PS0=$(sql "select count(*) from events where event_name = 'pool_search'")
curl -s -b "$J/cb" "$BASE/pool" > "$J/cb_pool_shell"
curl -s -b "$J/cb" "$BASE/pool/results?initial=1" > "$J/cb_pool"
check "GET /pool auto-loads via htmx and initial=1 renders candidates without emitting pool_search" "1 1 $PS0" "$(grep -c 'hx-get="/pool/results?initial=1"' "$J/cb_pool_shell") $([ "$(grep -c 'data-candidate-id=' "$J/cb_pool")" -ge 15 ] && echo 1 || echo 0) $(sql "select count(*) from events where event_name = 'pool_search'")"
check "CB pool: 'Not given by the board', no 'seniority not set', pipeline status + next action" "1 0 1 1" "$([ "$(grep -c 'Not given by the board' "$J/cb_pool")" -ge 15 ] && echo 1 || echo 0) $(grep -ci 'seniority not set' "$J/cb_pool") $([ "$(grep -c 'data-pipeline-status=' "$J/cb_pool")" -ge 15 ] && echo 1 || echo 0) $([ "$(grep -c 'data-next-action=' "$J/cb_pool")" -ge 15 ] && echo 1 || echo 0)"
curl -s -b "$J/pa" "$BASE/pool/results?initial=1" > "$J/pa_pool"
check "Silico pool: 40 engineers, 0 'Not given by the board'" "40 0" "$(grep -c 'data-candidate-id=' "$J/pa_pool") $(grep -c 'Not given by the board' "$J/pa_pool")"

echo "== 3. Shortlist contacts + one-click Share + 0 guest leak (AC-17-06, 07, 12)"
CID=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' and email is not null and phone is not null order by full_name limit 1")
C_EMAIL=$(sql "select email from candidates where id = '$CID'")
C_PHONE=$(sql "select phone from candidates where id = '$CID'")
SL=$(curl -s -o /dev/null -D - -b "$J/cb" -d "title=Proof 17 shortlist" "$BASE/shortlists" | tr -d '\r' | grep -i '^location: /shortlists/' | sed 's#^[^:]*: /shortlists/##')
ADD_LOC=$(curl -s -o /dev/null -D - -b "$J/cb" -d "candidate_id=$CID" "$BASE/shortlists/$SL/items" | tr -d '\r' | grep -i '^location:' | sed 's/^[^:]*: //')
check "Add to shortlist redirects with ?added=<uuid> only (no email/phone)" "1 0 0" "$(echo "$ADD_LOC" | grep -Ec "^/shortlists/$SL\?added=[0-9a-f-]{36}$") $(echo "$ADD_LOC" | grep -Fc "$C_EMAIL") $(echo "$ADD_LOC" | grep -Fc "$C_PHONE")"
curl -s -b "$J/cb" "$BASE$ADD_LOC" > "$J/sl"
check "Internal shortlist shows contact email, phone, copy, added highlight, Share button" "1 1 1 1 1" "$(grep -Fc "data-contact-email=\"$C_EMAIL\"" "$J/sl") $(grep -Fc "data-contact-phone=\"$C_PHONE\"" "$J/sl") $([ "$(grep -c 'data-copy-value=' "$J/sl")" -ge 2 ] && echo 1 || echo 0) $(grep -c 'data-added-item=' "$J/sl") $(grep -c 'Share with hiring manager' "$J/sl")"
check "CB pool now marks shortlisted candidate as shortlisted -> view-shortlist" "1 1" "$(curl -s -b "$J/cb" "$BASE/pool/results" | grep -F "$CID" -A 18 | grep -c 'data-pipeline-status="shortlisted"') $(curl -s -b "$J/cb" "$BASE/pool/results" | grep -F "$CID" -A 18 | grep -c 'data-next-action="view-shortlist"')"

LINK_CODE=$(curl -s -o "$J/link_page" -D "$J/link_hdr" -w '%{http_code}' -b "$J/cb" -X POST "$BASE/shortlists/$SL/links")
TOK=$(grep -o 'data-guest-url="[^"]*/g/[A-Za-z0-9._-]*"' "$J/link_page" | sed 's#.*/g/##; s/"$//' | head -1)
check "One-click Share (no reviewer_label): 200 inline, no-store, callout, token present, default label" "200 1 1 1 Hiring manager" "$LINK_CODE $(grep -ic '^cache-control: no-store' "$J/link_hdr") $(grep -c 'data-link-callout' "$J/link_page") $([ -n "$TOK" ] && echo 1 || echo 0) $(sql "select reviewer_label from guest_links where shortlist_id = '$SL' limit 1")"
check "Reload shortlist never shows token" 0 "$(curl -s -b "$J/cb" "$BASE/shortlists/$SL" | grep -Fc "$TOK")"

curl -sL -c "$J/guest" -b "$J/guest" "$BASE/g/$TOK" > "$J/g_list"
G_ITEM_PATH=$(grep -o '/guest/items/[A-Za-z0-9_-]*' "$J/g_list" | head -1)
curl -s -b "$J/guest" "$BASE$G_ITEM_PATH" > "$J/g_item"
check "Guest list & item contain 0 contact email/phone or contact markers" "0 0 0 0 0" "$(grep -Fc "$C_EMAIL" "$J/g_list") $(grep -Fc "$C_PHONE" "$J/g_list") $(grep -Fc "$C_EMAIL" "$J/g_item") $(grep -Fc "$C_PHONE" "$J/g_item") $(grep -c 'data-contact-' "$J/g_item")"

echo "== 4. Disagree with this score + refusals + erasure (AC-17-08, 09, 10, 11)"
REQ=$(sql "insert into requisitions (tenant_id, pod_id, title, headcount, source, status, opened_at) values ('carbon_bank', 'cb-ta', 'Proof 17 req', 1, 'app', 'open', now()) returning id")
check "Save criteria: 303" 303 "$(code -b "$J/hr" -d "lines=Banking or treasury experience" "$BASE/requisitions/$REQ/criteria")"
RUN=$(curl -s -o /dev/null -D - -b "$J/hr" -d "skill=" -d "seniority=" -d "availability=" -d "confirm=1" "$BASE/requisitions/$REQ/screenings" | tr -d '\r' | grep -i '^location:' | sed 's#.*/screenings/##')
check "Run finishes" t "$(wait_sql t 30 "select finished_at is not null from screening_runs where id = '$RUN'")"
SCORED_CID=$(sql "select candidate_id from screening_results where run_id = '$RUN' and status in ('scored', 'insufficient_evidence') and candidate_id not in (select candidate_id from hires) limit 1")
check "Disagree on scored/insufficient_evidence: 303, badge persists, 1 event" "303 1 1" "$(code -b "$J/cb" -d "reason=missed_experience" "$BASE/requisitions/$REQ/screenings/$RUN/results/$SCORED_CID/disagree") $(curl -s -b "$J/cb" "$BASE/requisitions/$REQ/screenings/$RUN" | grep -c 'data-disagreed="missed_experience"') $(sql "select count(*) from events where event_name = 'screening_disagreed' and properties->>'run_id' = '$RUN' and properties->>'candidate_id' = '$SCORED_CID'")"
check "Repeat disagree is idempotent (303, still 1 row & 1 event)" "303 1 1" "$(code -b "$J/cb" -d "reason=other" "$BASE/requisitions/$REQ/screenings/$RUN/results/$SCORED_CID/disagree") $(sql "select count(*) from screening_disagreements where run_id = '$RUN' and candidate_id = '$SCORED_CID'") $(sql "select count(*) from events where event_name = 'screening_disagreed' and properties->>'run_id' = '$RUN' and properties->>'candidate_id' = '$SCORED_CID'")"
check "Bad reason -> 422; Pod B -> 404; Approver -> 404; Delivery lead -> 403" "422 404 404 403" "$(code -b "$J/cb" -d "reason=free text" "$BASE/requisitions/$REQ/screenings/$RUN/results/$SCORED_CID/disagree") $(code -b "$J/pb" -d "reason=other" "$BASE/requisitions/$REQ/screenings/$RUN/results/$SCORED_CID/disagree") $(code -b "$J/bm" -d "reason=other" "$BASE/requisitions/$REQ/screenings/$RUN/results/$SCORED_CID/disagree") $(code -b "$J/dl" -d "reason=other" "$BASE/requisitions/$REQ/screenings/$RUN/results/$SCORED_CID/disagree")"
check "Erase candidate with disagreement: 200, 0 disagreements left" "200 0" "$(code -b "$J/hr" -X DELETE "$BASE/v1/candidates/$SCORED_CID") $(sql "select count(*) from screening_disagreements where candidate_id = '$SCORED_CID'")"

echo "== 5. PII scan over events and container logs"
PII=$(docker compose exec -T app python - <<'PY'
import sys; sys.path.insert(0, "tests")
import psycopg, pii_scan
from app import settings
with psycopg.connect(settings.admin_dsn()) as conn:
    print(len(pii_scan.find_pii(conn)))
PY
)
check "pii_scan over events and outbox: 0 hits" 0 "$PII"
LOG_SCAN=$(docker compose logs --no-color app sims worker db | docker compose exec -T app python tests/scan_logs.py >/dev/null 2>&1 && echo 0 || echo 1)
check "container log PII scan: clean" 0 "$LOG_SCAN"

reset >/dev/null
echo "PROOF-17: $PASSES PASS / $FAILS FAIL"
if [ "$FAILS" -eq 0 ]; then
  echo "PROOF-17 live checks: ALL PASS"
  exit 0
else
  echo "PROOF-17 live checks: $FAILS FAILED"
  exit 1
fi
