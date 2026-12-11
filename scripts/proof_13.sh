#!/usr/bin/env bash
# PROOF-13: real calls against the running ats-fullapp stack for row 13 (job posting to boards).
# Run on the host after scripts/fullapp_up.sh, with migration 024 on the demo DB:   scripts/proof_13.sh
#
# RESETS the demo database before and after (app.seed --reset). Bash 3.2 (macOS) compatible.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh
source scripts/require_proof_env.sh

BASE=http://localhost:8000
SIMS=http://localhost:8001
J=$(mktemp -d); trap 'rm -rf "$J"' EXIT; FAILS=0; PASSES=0
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
asql()  { docker compose exec -T db psql -U postgres -d pragmati -qtAc "set local role $1; set local app.tenant_id = '$2'; set local app.pod_id = '$3'; set local app.role = '$4'; $5" 2>&1; }
refused_by_db() { grep -cE 'ERROR' <<<"$1" | tr -d ' '; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }
uuid()  { python3 -c 'import uuid; print(uuid.uuid4())'; }
create_cb_req() {
  RID=$(curl -s -o /dev/null -D - -b "$J/cb" -d "title=$1" -d headcount=2 -d branch_code=CB-HN-01 "$BASE/requisitions" \
    | tr -d '\r' | grep -i '^location: /requisitions/' | sed 's#^[^:]*: /requisitions/##')
}
approve_cb_req() {
  curl -s -o /dev/null -b "$J/bm" -d decision=approve "$BASE/requisitions/$1/decisions"
  curl -s -o /dev/null -b "$J/rk" -d decision=approve "$BASE/requisitions/$1/decisions"
}

echo "== 0. Migration 024 applied, no ceiling; reset; sign in"
check "schema_migrations: 030_job_postings.sql is applied" 1 "$(sql "select count(*) from schema_migrations where name = '030_job_postings.sql'")"
check "docker-compose.yml holds no MIGRATIONS_MAX" 0 "$(grep -cE '^\s*MIGRATIONS_MAX:' docker-compose.yml || true)"
reset
for p in "cb cb_recruiter" "hr cb_hr_exec" "bm cb_branch_manager" "rk cb_risk_approver" "pa silico_pod_a" "pb silico_pod_b" "dl silico_delivery_lead"; do login $p; done

echo "== 1. Only open requisitions can be posted; pragmati_app cannot bypass approvals (AC-13-01)"
create_cb_req "Proof 13 Cloud Lead"
CB_REQ="$RID"
check "posting pending requisition: 409" 409 "$(code -b "$J/cb" -d channels=itviec "$BASE/requisitions/$CB_REQ/postings")"
DB_INS=$(asql pragmati_app carbon_bank cb-ta recruiter "insert into job_postings (tenant_id, pod_id, requisition_id, channel, source_tag) values ('carbon_bank', 'cb-ta', '$CB_REQ', 'itviec', 'req-bad00001-itviec')")
check "direct SQL insert into job_postings for pending req refused by trigger" 1 "$(refused_by_db "$DB_INS")"
DB_BYP=$(asql pragmati_app carbon_bank cb-ta recruiter "update requisitions set status = 'open' where id = '$CB_REQ'")
check "direct SQL status='open' by pragmati_app refused by transition trigger" 1 "$(refused_by_db "$DB_BYP")"
approve_cb_req "$CB_REQ"
check "requisition is open after Branch + HQ/Risk approve" open "$(sql "select status from requisitions where id = '$CB_REQ'")"

echo "== 2. Publish to all 4 boards, idempotency, /sim/boards and public /careers (AC-13-02, AC-13-07)"
check "publish to 4 channels: 303" 303 "$(code -b "$J/cb" -d channels=itviec -d channels=topdev -d channels=linkedin -d channels=careers "$BASE/requisitions/$CB_REQ/postings")"
check "worker delivers all 4 postings (live)" 4 "$(wait_sql 4 15 "select count(*) from job_postings where requisition_id = '$CB_REQ' and status = 'live'")"
check "repeat publish same channels: 303" 303 "$(code -b "$J/cb" -d channels=itviec -d channels=topdev -d channels=linkedin -d channels=careers "$BASE/requisitions/$CB_REQ/postings")"
check "still exactly 4 job_postings and 4 sim_board_postings" "4 4" "$(sql "select count(*) from job_postings where requisition_id = '$CB_REQ'") $(sql "select count(*) from sim_board_postings where requisition_ref = '$CB_REQ' and status = 'live'")"
curl -s -o "$J/sim_boards" "$SIMS/sim/boards"
check "sims /sim/boards: 200 and lists Proof 13 Cloud Lead" "200 1" "$(code "$SIMS/sim/boards") $(grep -c 'Proof 13 Cloud Lead' "$J/sim_boards" | awk '{print ($1>=1)?1:0}')"
curl -s -o "$J/careers" "$BASE/careers/carbon_bank"
check "public GET /careers/carbon_bank (no cookie): 200, role shown, 0 pod id, 0 emails" "200 1 0 0" \
  "$(code "$BASE/careers/carbon_bank") $(grep -c 'Proof 13 Cloud Lead' "$J/careers") $(grep -c 'cb-ta' "$J/careers" || true) $(grep -c '@example.vn' "$J/careers" || true)"
check "public GET /careers/unknown_tenant: 404" 404 "$(code "$BASE/careers/unknown_tenant")"

echo "== 3. Tenant channel config, pod isolation, approver & delivery lead refusals (AC-13-03, AC-13-07)"
curl -s -o /dev/null -b "$J/pa" -d "pod_id=pod-a" -d "title=Proof 13 Silico Go" -d "headcount=1" "$SIMS/sim/bench-erp/seats"
check "Bench ERP opens Silico Pod A requisition" 1 "$(wait_sql 1 15 "select count(*) from requisitions where tenant_id = 'silico' and pod_id = 'pod-a' and title = 'Proof 13 Silico Go' and status = 'open'")"
SI_REQ=$(sql "select id::text from requisitions where tenant_id = 'silico' and pod_id = 'pod-a' and title = 'Proof 13 Silico Go' and status = 'open' limit 1")
check "Silico Pod A posting to unconfigured itviec: 422" 422 "$(code -b "$J/pa" -d channels=itviec "$BASE/requisitions/$SI_REQ/postings")"
check "Silico Pod A posting to linkedin + careers: 303" 303 "$(code -b "$J/pa" -d channels=linkedin -d channels=careers "$BASE/requisitions/$SI_REQ/postings")"
check "worker delivers 2 Silico postings" 2 "$(wait_sql 2 15 "select count(*) from job_postings where requisition_id = '$SI_REQ' and status = 'live'")"
check "Silico Pod B on Pod A requisition publish/close: 404 404" "404 404" "$(code -b "$J/pb" -d channels=careers "$BASE/requisitions/$SI_REQ/postings") $(code -b "$J/pb" -X POST "$BASE/requisitions/$SI_REQ/close")"
check "Silico Delivery lead publish/close: 403 403" "403 403" "$(code -b "$J/dl" -d channels=careers "$BASE/requisitions/$SI_REQ/postings") $(code -b "$J/dl" -X POST "$BASE/requisitions/$SI_REQ/close")"
check "Approver publish/close: 403 403" "403 403" "$(code -b "$J/bm" -d channels=itviec "$BASE/requisitions/$CB_REQ/postings") $(code -b "$J/bm" -X POST "$BASE/requisitions/$CB_REQ/close")"
DB_APPV=$(asql pragmati_branch_approver carbon_bank cb-ta branch_manager "select count(*) from job_postings")
check "pragmati_approver denied select on job_postings" 1 "$(refused_by_db "$DB_APPV")"

echo "== 4. Fault injection (503 x3) -> failed -> Retry -> live (AC-13-05)"
create_cb_req "Proof 13 Retry Role"
RETRY_REQ="$RID"
approve_cb_req "$RETRY_REQ"
check "inject topdev 503 x3: 200" 200 "$(code -X POST -H 'Content-Type: application/json' -d '{"count":3,"status_code":503}' "$SIMS/sim/boards/topdev/fail-next")"
check "publish retry role to topdev: 303" 303 "$(code -b "$J/cb" -d channels=topdev "$BASE/requisitions/$RETRY_REQ/postings")"
check "posting fails after 3 attempts (http_503)" "failed http_503" "$(wait_sql "failed http_503" 20 "select status || ' ' || coalesce(last_error, '-') from job_postings where requisition_id = '$RETRY_REQ' and channel = 'topdev'")"
RETRY_PID=$(sql "select id::text from job_postings where requisition_id = '$RETRY_REQ' and channel = 'topdev'")
check "manual Retry posting: 303" 303 "$(code -b "$J/cb" -X POST "$BASE/requisitions/$RETRY_REQ/postings/$RETRY_PID/retry")"
check "after Retry: posting live with round 2" "live 2" "$(wait_sql "live 2" 15 "select status || ' ' || round::text from job_postings where id = '$RETRY_PID'")"

echo "== 5. Source tag attribution flowing back into imports (AC-13-06)"
TOPDEV_EXT=$(sql "select external_id from job_postings where requisition_id = '$CB_REQ' and channel = 'topdev'")
TOPDEV_TAG=$(sql "select source_tag from job_postings where requisition_id = '$CB_REQ' and channel = 'topdev'")
TOPDEV_PID=$(sql "select id::text from job_postings where requisition_id = '$CB_REQ' and channel = 'topdev'")
ITVIEC_TAG=$(sql "select source_tag from job_postings where requisition_id = '$CB_REQ' and channel = 'itviec'")
ITVIEC_PID=$(sql "select id::text from job_postings where requisition_id = '$CB_REQ' and channel = 'itviec'")
# Row-level source_tag via sample export download from sims
curl -s -o "$J/sample.csv" "$SIMS/sim/boards/topdev/jobs/$TOPDEV_EXT/sample-export"
check "sample export carries source_tag" 1 "$(grep -c "$TOPDEV_TAG" "$J/sample.csv" | awk '{print ($1>=1)?1:0}')"
JOB1=$(curl -s -b "$J/cb" -H "Idempotency-Key: $(uuid)" -F board=topdev -F "file=@$J/sample.csv;type=text/csv" "$BASE/v1/candidates/import" | python3 -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')
check "row-level tagged import done" done "$(wait_sql done 15 "select status from import_jobs where id = '$JOB1'")"
check "row-level candidate_sources carries source_tag + posting_id" 1 "$(sql "select count(*) from candidate_sources where source_tag = '$TOPDEV_TAG' and posting_id = '$TOPDEV_PID'")"
# Job-level source_tag via POST /v1/candidates/import
cat > "$J/job_tag.csv" <<'EOF'
topdev_id,full_name,email,phone,skills,years_experience,cv_text
TD-P13-JOB,Le Proof Thirteen,proof13.job@example.vn,0912345613,Python;Go,5,Systems engineer
EOF
JOB2=$(curl -s -b "$J/cb" -H "Idempotency-Key: $(uuid)" -F board=topdev -F "source_tag=$ITVIEC_TAG" -F "file=@$J/job_tag.csv;type=text/csv" "$BASE/v1/candidates/import" | python3 -c 'import json,sys; print(json.load(sys.stdin)["job_id"])')
check "job-level tagged import done" done "$(wait_sql done 15 "select status from import_jobs where id = '$JOB2'")"
check "job-level candidate_sources carries source_tag + posting_id" 1 "$(sql "select count(*) from candidate_sources where source_tag = '$ITVIEC_TAG' and posting_id = '$ITVIEC_PID'")"
CID2=$(sql "select id::text from candidates where full_name = 'Le Proof Thirteen'")
curl -s -b "$J/cb" "$BASE/candidates/$CID2?tab=sources" -o "$J/cand"
check "candidate Sources tab shows data-source-tag" 1 "$(grep -c "data-source-tag=\"$ITVIEC_TAG\"" "$J/cand")"

echo "== 6. Close requisition -> all ads removed from boards and careers page (AC-13-04)"
check "close Carbon Bank requisition: 303" 303 "$(code -b "$J/cb" -X POST "$BASE/requisitions/$CB_REQ/close")"
check "requisition status is closed" closed "$(sql "select status from requisitions where id = '$CB_REQ'")"
check "worker removes all 4 job_postings" 4 "$(wait_sql 4 15 "select count(*) from job_postings where requisition_id = '$CB_REQ' and status = 'removed'")"
check "all 4 sim_board_postings marked removed" 4 "$(sql "select count(*) from sim_board_postings where requisition_ref = '$CB_REQ' and status = 'removed'")"
curl -s -o "$J/careers_after" "$BASE/careers/carbon_bank"
check "closed role gone from public /careers/carbon_bank" 0 "$(grep -c 'Proof 13 Cloud Lead' "$J/careers_after" || true)"
check "posting closed requisition refused: 409" 409 "$(code -b "$J/cb" -d channels=itviec "$BASE/requisitions/$CB_REQ/postings")"

echo "== 7. Zero PII in events and outbox payloads (AC-13-08)"
PII_HITS=$(docker compose exec -T app python - <<'PY'
import sys
sys.path.insert(0, "tests")
import psycopg
from app import settings
import pii_scan
with psycopg.connect(settings.admin_dsn()) as conn:
    print(len(pii_scan.find_pii(conn)))
PY
)
check "pii_scan over events and outbox payloads" 0 "$PII_HITS"

echo "== 8. Reset demo database"
reset
echo
echo "PROOF-13: $PASSES PASS / $FAILS FAIL"
if [ "$FAILS" -eq 0 ]; then
  echo "PROOF-13 live checks: ALL PASS"
  exit 0
else
  echo "PROOF-13 live checks: $FAILS FAILED"
  exit 1
fi
