#!/usr/bin/env bash
# PROOF-10: real calls against the running ats-fullapp stack for row 10 (requisition approval, seat events), for the PLAN-10
# PROOF log. Run on the host after scripts/fullapp_up.sh, with migration 013 on the demo DB:   scripts/proof_10.sh
#
# It RESETS the demo database before and after (app.seed --reset). Do not run it while someone is using the demo data.
# The flows go through HTTP (curl). The SQL runs as postgres and is read-only, except on rows this proof made itself:
#   - the database-level refusals (AC-10-04, 05, 16, 18, 20) are tried as the real roles (set local role ...) and must fail;
#     the few that are allowed (an insert as the app or an approver, to show the DB overrides what is sent) write to the
#     proof's own requisitions;
#   - one requisition's requested_by is set as the owner (exactly 1 row), so its approver is its requester (AC-10-20);
#   - one test-only approval_steps row is added as the owner and removed again (AC-10-19): HTTP can't reach "one actor,
#     two steps" because each persona maps to one step (KL-10-03), so that refusal runs the core in the app container.
# It prints status codes, counts, ids and milliseconds only, never a name, a contact or a requisition title.
# Bash 3.2 (macOS) compatible.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000
ERP=http://localhost:8001/sim/bench-erp
J=$(mktemp -d); trap 'rm -rf "$J"' EXIT; FAILS=0; PASSES=0
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
# asql <role> <tenant> <pod> <app.role> <statement>: one transaction as that DB role with those settings; errors included
asql()  { docker compose exec -T db psql -U postgres -d pragmati -qtAc "set local role $1; set local app.tenant_id = '$2'; set local app.pod_id = '$3'; set local app.role = '$4'; $5" 2>&1; }
refused_by_db() { grep -cE 'ERROR' <<<"$1" | tr -d ' '; }  # 1 if the statement failed
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
events() { sql "select count(*) from events where event_name = '$1'${2:+ and properties->>'requisition_id' = '$2'}"; }
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }
# create <jar> <title> -> RID (from the 303's Location)
create() { RID=$(curl -s -o /dev/null -D - -b "$J/$1" -d "title=$2" -d headcount=2 -d branch_code=CB-HN-01 "$BASE/requisitions" | tr -d '\r' | grep -i '^location: /requisitions/' | sed 's#^[^:]*: /requisitions/##'); }
# decide <jar> <rid> <decision> [reason] -> "<status> <data-refused or ->"
decide() {
  local st; st=$(curl -s -o "$J/dp" -w '%{http_code}' -b "$J/$1" -d "decision=$3" -d "reason=${4:-}" "$BASE/requisitions/$2/decisions")
  echo "$st $(grep -o 'data-refused="[a-z_]*"' "$J/dp" | cut -d'"' -f2 | grep . || echo -)"
}
status_of() { curl -s -b "$J/$1" "$BASE/requisitions/$2" | grep -o 'data-requisition-status="[a-z_]*"' | head -1 | cut -d'"' -f2; }
decisions() { sql "select count(*) from requisition_decisions where requisition_id = '$1'"; }
refusals()  { sql "select coalesce(string_agg(properties->>'code', ' ' order by id), '-') from events where event_name = 'requisition_decision_refused' and properties->>'requisition_id' = '$1'"; }
EV_SECRET=$(docker compose exec -T app printenv BENCH_ERP_EVENTS_SECRET | tr -d '\r\n')
sign() { printf 'sha256=%s' "$(printf '%s.%s.%s' "$2" "$3" "$4" | openssl dgst -sha256 -hmac "$1" -r | cut -d' ' -f1)"; }
uuid() { python3 -c 'import uuid; print(uuid.uuid4())'; }
# post_event <key> <body> [secret] -> "<status> <status or error field>"; the reply in $J/ev.out
post_event() {
  local ts; ts=$(date +%s)
  curl -s -o "$J/ev.out" -w '%{http_code}' -H "X-Pragmati-Timestamp: $ts" -H "X-Pragmati-Signature: $(sign "${3:-$EV_SECRET}" "$ts" "$1" "$2")" \
       -H "Idempotency-Key: $1" -H 'Content-Type: application/json' --data-binary "$2" "$BASE/v1/erp/events"
  echo " $(python3 -c "import json; j = json.load(open('$J/ev.out')); print(j.get('status') or j.get('error'))")"
}
seat() { echo "{\"type\":\"seat.opened\",\"seat_id\":\"$1\",\"pod_id\":\"${2-pod-a}\",\"title\":\"${3-Proof seat}\",\"headcount\":${4-1}}"; }  # ${n-x}: an empty title stays empty

echo "== 0. Migration 013 on the demo DB; reset; sign in"
# 013 applied; no ceiling, or a later row's ceiling (>= 013) while it is unproven
check "schema_migrations: 013 and 014 are applied" 2 "$(sql "select count(*) from schema_migrations where name in ('013_requisitions.sql', '014_approver_tenant_bound.sql')")"
check "app log: no ceiling or one >= 013, applied up to >= 013" yes "$(migrated_to 013 app)"
reset
for p in "cb cb_recruiter" "hr cb_hr_exec" "bm cb_branch_manager" "rk cb_risk_approver" "pa silico_pod_a" "pb silico_pod_b"; do login $p; done
check "the seed: two Carbon Bank requisitions, one with the branch approved" "2 1" "$(sql "select count(*) from requisitions where tenant_id = 'carbon_bank'") $(sql "select count(*) from requisition_decisions")"

echo "== 1. The Carbon Bank flow over HTTP, both orders and a rejection (AC-10-02, 03)"
create cb "Proof branch first"; R1=$RID; check "the recruiter creates a requisition: 303, pending" "36 pending_approval" "${#R1} $(status_of cb "$R1")"
check "branch manager approves: 303, still pending" "303 - pending_approval" "$(decide bm "$R1" approve) $(status_of cb "$R1")"
check "HQ/Risk approves: 303, open" "303 - open" "$(decide rk "$R1" approve) $(status_of cb "$R1")"
create hr "Proof risk first"; R2=$RID; check "the HR exec creates one: 303" 36 "${#R2}"
check "HQ/Risk first, then branch: open" "303 - 303 - open" "$(decide rk "$R2" approve) $(decide bm "$R2" approve) $(status_of cb "$R2")"
check "one requisition_opened each, two decisions each" "1 1 2 2" "$(events requisition_opened "$R1") $(events requisition_opened "$R2") $(decisions "$R1") $(decisions "$R2")"
check "opened_at from the database, after created_at" t "$(sql "select bool_and(opened_at > created_at) from requisitions where id in ('$R1', '$R2')")"
echo "  requisition_opened duration_sec: $(sql "select string_agg(round((properties->>'duration_sec')::numeric, 3)::text, ', ') from events where event_name = 'requisition_opened' and properties->>'requisition_id' in ('$R1', '$R2')") s"
create cb "Proof rejected"; R3=$RID
check "one approval only: still pending" "303 - pending_approval" "$(decide bm "$R3" approve) $(status_of cb "$R3")"
check "reject without a reason: 422 reason_required" "422 reason_required" "$(decide rk "$R3" reject)"
check "reject with a reason: 303, rejected" "303 - rejected" "$(decide rk "$R3" reject headcount_freeze) $(status_of cb "$R3")"
check "after the reject: 409 not_pending, nothing written" "409 not_pending 2" "$(decide rk "$R3" approve) $(decisions "$R3")"
check "the rejected page shows no buttons for the branch manager" 0 "$(curl -s -b "$J/bm" "$BASE/requisitions/$R3" | grep -c 'data-action=')"
curl -s -b "$J/cb" "$BASE/requisitions/$R1" > "$J/r1"
check "the timeline: both steps approved with the DB time, no login role" "2 0" "$(grep -cE 'approved · [0-9]{2} [A-Z][a-z]{2} [0-9]{4} [0-9:]{8} ICT' "$J/r1") $(grep -c 'pragmati_' "$J/r1")"

echo "== 2. Every refusal over HTTP, with its event (AC-10-08, 09)"
create cb "Proof refusals"; R4=$RID
check "the recruiter decides: 403 not_an_approver" "403 not_an_approver" "$(decide cb "$R4" approve)"
check "the HR exec decides: 403 not_an_approver" "403 not_an_approver" "$(decide hr "$R4" approve)"
check "branch approves, then again: 303, 409 already_decided" "303 - 409 already_decided" "$(decide bm "$R4" approve) $(decide bm "$R4" approve)"
check "the refusals' events, in order" "not_an_approver not_an_approver already_decided" "$(refusals "$R4")"
CID=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' limit 1")
for k in bm rk; do
  got=""; for p in / /pool /pool/withdrawn /hires /imports /shortlists /impact "/candidates/$CID"; do got="$got$(code -b "$J/$k" "$BASE$p") "; done
  check "$k: every non-requisition page is 403" "403 403 403 403 403 403 403 403 " "$got"
  check "$k: POST /requisitions is 403 (an approver can't create)" 403 "$(code -b "$J/$k" -d title=x -d headcount=1 -d branch_code=CB-HN-01 "$BASE/requisitions")"
  check "$k: the nav shows only Requisitions and Offers" "offers requisitions" "$(curl -s -b "$J/$k" "$BASE/requisitions" | grep -o 'data-nav="[a-z_-]*"' | cut -d'"' -f2 | sort -u | tr '\n' ' ' | sed 's/ $//')"
done
check "Silico Pod A: Carbon Bank's requisition is 404 and not in its list" "404 0" "$(code -b "$J/pa" "$BASE/requisitions/$R1") $(curl -s -b "$J/pa" "$BASE/requisitions" | grep -c "$R1")"
check "Silico Pod A can't create (no in-app create): 403" 403 "$(code -b "$J/pa" -d title=x -d headcount=1 "$BASE/requisitions")"

echo "== 3. Separation of duties, refused with their events (AC-10-19, 20)"
create cb "Proof requester"; R5=$RID
check "as the owner, make the branch approver this requisition's requester: UPDATE 1" 1 "$(asql pragmati_owner carbon_bank cb-ta - "with u as (update requisitions set requested_by = 'pragmati_branch_approver:branch_manager' where id = '$R5' returning 1) select count(*) from u")"
check "the branch manager (its requester) approves over HTTP: 403 requester_cannot_decide" "403 requester_cannot_decide" "$(decide bm "$R5" approve)"
check "…its event, and no decision" "requester_cannot_decide 0" "$(refusals "$R5") $(decisions "$R5")"
check "another actor (HQ/Risk) still can: 303" "303 -" "$(decide rk "$R5" approve)"
cat > "$J/same_actor.py" <<'PY'
import sys
from app.core import requisitions
from app.db.session import approver_tx
from app.web.auth import Persona

class StepFor:  # the branch role asking for the risk step: the database must refuse it
    def steps(self): return ("branch", "hq_risk")
    def step_for(self, role): return "hq_risk" if role == "branch_manager" else None

with approver_tx(Persona("cb_branch_manager", "carbon_bank", "cb-ta", "branch_manager")) as conn:
    try:
        print(requisitions.decide(conn, StepFor(), sys.argv[1], role="branch_manager", decision="approve", ui_trigger="proof_10"))
    except requisitions.Refused as exc:
        print(exc.code)
PY
create cb "Proof step not allowed"; R10=$RID
# On a fresh requisition: the actor trigger runs before the step policy, so after a branch approval it would refuse first.
check "the branch role asks for the risk step, no approval_steps row: step_not_allowed" step_not_allowed "$(docker compose exec -T app python - "$R10" < "$J/same_actor.py")"
check "…its event, and no decision" "step_not_allowed 0" "$(refusals "$R10") $(decisions "$R10")"
create cb "Proof same actor"; R6=$RID
check "the branch manager approves the branch step: 303" "303 -" "$(decide bm "$R6" approve)"
check "as the owner, a test-only approval_steps row (branch role -> risk step): INSERT 1" 1 "$(asql pragmati_owner carbon_bank cb-ta - "with i as (insert into approval_steps values ('carbon_bank', 'hq_risk', 'pragmati_branch_approver') returning 1) select count(*) from i")"
check "now the same actor approving both steps: same_actor_twice" same_actor_twice "$(docker compose exec -T app python - "$R6" < "$J/same_actor.py")"
check "the test-only row removed: DELETE 1" 1 "$(asql pragmati_owner carbon_bank cb-ta - "with d as (delete from approval_steps where tenant_id = 'carbon_bank' and step = 'hq_risk' and db_role = 'pragmati_branch_approver' returning 1) select count(*) from d")"
check "approval_steps is the seeded two rows again" "carbon_bank:branch:pragmati_branch_approver carbon_bank:hq_risk:pragmati_risk_approver" "$(sql "select string_agg(tenant_id || ':' || step || ':' || db_role, ' ' order by step) from approval_steps")"
check "the refusal's event, and still only the branch decision" "same_actor_twice 1" "$(refusals "$R6") $(decisions "$R6")"
check "a different actor (HQ/Risk) opens it: 303, open" "303 - open" "$(decide rk "$R6" approve) $(status_of cb "$R6")"

echo "== 4. The database's own rules, tried as the real roles (AC-10-04, 05, 16, 17, 18, 20)"
D=$(sql "select id from requisition_decisions where requisition_id = '$R1' and step = 'branch'")
for verb in "update requisition_decisions set reason = 'other' where id = '$D'" "delete from requisition_decisions where id = '$D'"; do
  check "as pragmati_app: ${verb%% *} a decision -> permission denied" 1 "$(asql pragmati_app carbon_bank cb-ta recruiter "$verb" | grep -c 'permission denied')"
  check "as pragmati_owner: ${verb%% *} a decision -> the append-only trigger" 1 "$(asql pragmati_owner carbon_bank cb-ta - "$verb" | grep -c 'append-only')"
  check "as pragmati_branch_approver: ${verb%% *} -> permission denied" 1 "$(asql pragmati_branch_approver carbon_bank cb-ta branch_manager "$verb" | grep -c 'permission denied')"
done
check "the decision is unchanged" "approve " "$(sql "select decision || ' ' || coalesce(reason, '') from requisition_decisions where id = '$D'")"
check "the trigger exists and is enabled (tgenabled O), plus the truncate one" "O O" "$(sql "select string_agg(tgenabled::text, ' ') from pg_trigger where tgname in ('requisition_decisions_no_update_or_delete', 'requisition_decisions_no_truncate')")"
create cb "Proof database rules"; R7=$RID
check "as the risk approver, insert hq_risk sending decided_at 2000 and decided_by forged: allowed" 1 "$(asql pragmati_risk_approver carbon_bank cb-ta risk_approver "with i as (insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision, decided_by, decided_at) values ('carbon_bank', 'cb-ta', '$R7', 'hq_risk', 'approve', 'forged', '2000-01-01') returning 1) select count(*) from i")"
check "…the database set decided_by and decided_at itself" "pragmati_risk_approver true" "$(sql "select decided_by || ' ' || (decided_at > now() - interval '5 minutes') from requisition_decisions where requisition_id = '$R7'")"
check "as pragmati_app, a requisition sending requested_by forged: stored as the login role" "pragmati_app:recruiter" "$(asql pragmati_app carbon_bank cb-ta recruiter "insert into requisitions (tenant_id, pod_id, title, headcount, branch_code, source, status, requested_by) values ('carbon_bank', 'cb-ta', 'Proof forged requester', 1, 'CB-HN-01', 'app', 'pending_approval', 'forged') returning requested_by")"
create cb "Proof wrong step"; R8=$RID
INS="insert into requisition_decisions (tenant_id, pod_id, requisition_id, step, decision) values"
check "branch login role, app.role risk_approver, records hq_risk: refused" 1 "$(refused_by_db "$(asql pragmati_branch_approver carbon_bank cb-ta risk_approver "$INS ('carbon_bank', 'cb-ta', '$R8', 'hq_risk', 'approve')")")"
check "risk login role, app.role branch_manager, records branch: refused" 1 "$(refused_by_db "$(asql pragmati_risk_approver carbon_bank cb-ta branch_manager "$INS ('carbon_bank', 'cb-ta', '$R8', 'branch', 'approve')")")"
check "…nothing written on that requisition" 0 "$(decisions "$R8")"

echo "== 5. Seats from the Bench ERP: the simulator's button, dedupe, bad bodies (AC-10-06, 07, 09, 13, 14)"
SEAT_BEFORE=$(sql "select count(*) from sim_bench_seats")
check "Open seat in the simulator (Pod A's persona cookie): 303" 303 "$(code -b "$J/pa" -d pod_id=pod-a -d 'title=Proof Go engineer' -d headcount=2 "$ERP/seats")"
SEAT=$(sql "select seat_id from sim_bench_seats order by seat_id desc limit 1")
ANSWER=$(sql "select answer from sim_bench_seats where seat_id = '$SEAT'")
check "a new seat, and the page shows the ATS's answer" "$((SEAT_BEFORE + 1)) 1" "$(sql "select count(*) from sim_bench_seats") $(curl -s -b "$J/pa" "$ERP" | grep -A3 "data-seat=\"$SEAT\"" | grep -c '202 in [0-9]* ms')"
echo "  seat latency, the ATS's reply as the ERP measured it: $ANSWER"
check "the worker opens one requisition in Pod A, no branch, source erp" "silico pod-a open erp -" "$(wait_sql "silico|pod-a|open|erp|-" 10 "select tenant_id, pod_id, status, source, coalesce(branch_code, '-') from requisitions where external_ref = '$SEAT'" | tr '|' ' ')"
SR=$(sql "select id from requisitions where external_ref = '$SEAT'")
echo "  seat to open requisition (outbox created -> requisition opened_at): $(sql "select round(extract(epoch from r.opened_at - o.created_at) * 1000) from requisitions r, outbox o where r.external_ref = '$SEAT' and o.kind = 'requisition.seat_opened' and o.payload->>'seat_id' = '$SEAT'") ms"
check "Pod A's list has it; Pod B's doesn't; Pod B's GET is 404" "1 0 404" "$(curl -s -b "$J/pa" "$BASE/requisitions" | grep -q "$SR" && echo 1 || echo 0) $(curl -s -b "$J/pb" "$BASE/requisitions" | grep -q "$SR" && echo 1 || echo 0) $(code -b "$J/pb" "$BASE/requisitions/$SR")"
check "Carbon Bank's recruiter: 404" 404 "$(code -b "$J/cb" "$BASE/requisitions/$SR")"
check "Resend in the simulator (same event id): 303, still one requisition" "303 1" "$(code -b "$J/pa" -X POST "$ERP/seats/$SEAT/send") $(sql "select count(*) from requisitions where external_ref = '$SEAT'")"
K1=$(uuid); B1=$(seat ERP-SEAT-0501)
check "a signed seat event: 202 accepted" "202 accepted" "$(post_event "$K1" "$B1")"
check "the same event id again: 202 duplicate" "202 duplicate" "$(post_event "$K1" "$B1")"
check "the same seat, a new event id: 202 accepted" "202 accepted" "$(post_event "$(uuid)" "$B1")"
check "…one requisition for the seat, one requisition_seat_duplicate" "1 1" "$(wait_sql 1 10 "select count(*) from events where event_name = 'requisition_seat_duplicate' and properties->>'seat_id' = 'ERP-SEAT-0501'") $(sql "select count(*) from requisitions where external_ref = 'ERP-SEAT-0501'")"
check "one outbox row per event id (2 for ERP-SEAT-0501)" 2 "$(sql "select count(*) from outbox where kind = 'requisition.seat_opened' and payload->>'seat_id' = 'ERP-SEAT-0501'")"
check "signed with the wrong secret: 401 bad_signature" "401 bad_signature" "$(post_event "$(uuid)" "$(seat ERP-SEAT-0502)" not-the-secret)"
for bad in "ERP-SEAT-12 pod-a x 1|seat_id" "ERP-SEAT-0503 pod-z x 1|pod_id" "ERP-SEAT-0503 cb-ta x 1|pod_id" "ERP-SEAT-0503 pod-a x 0|headcount" "ERP-SEAT-0503 pod-a x 51|headcount"; do
  set -- ${bad%|*}; field=${bad#*|}
  check "seat $1 $2 headcount $4: 422 naming $field" "422 invalid_event $field" "$(post_event "$(uuid)" "$(seat "$1" "$2" "$3" "$4")") $(python3 -c "import json; print(','.join(json.load(open('$J/ev.out'))['fields']))")"
done
check "an empty title: 422 naming title" "422 invalid_event title" "$(post_event "$(uuid)" "$(seat ERP-SEAT-0503 pod-a '')") $(python3 -c "import json; print(','.join(json.load(open('$J/ev.out'))['fields']))")"
check "an unknown type: 422 naming type" "422 invalid_event type" "$(post_event "$(uuid)" '{"type":"seat.closed","seat_id":"ERP-SEAT-0503"}') $(python3 -c "import json; print(','.join(json.load(open('$J/ev.out'))['fields']))")"
check "nothing stored for ERP-SEAT-0502/0503" 0 "$(sql "select count(*) from outbox where payload->>'seat_id' in ('ERP-SEAT-0502', 'ERP-SEAT-0503')")"
check "the integration role: inserts a seat row, can't see a hand-off" "1 0" "$(asql pragmati_integration silico '' integration "with i as (insert into outbox (tenant_id, kind, idempotency_key, payload) values ('silico', 'requisition.seat_opened', 'erp-event:proof10-integration', '{\"seat_id\": \"ERP-SEAT-0599\", \"pod_id\": \"pod-a\", \"title\": \"Proof\", \"headcount\": 1}') returning 1) select count(*) from i") $(asql pragmati_integration silico '' integration "select count(*) from outbox where kind = 'hire.handoff'")"

echo "== 6. Across tenants, with the tenant setting switched (AC-10-09, 16)"
# The approver roles are tenant-bound for reads too (014): approval_steps on current_user, whatever app.tenant_id says.
for role in "pragmati_branch_approver branch_manager" "pragmati_risk_approver risk_approver"; do
  set -- $role
  check "$1, app.tenant_id switched to silico: 0 Silico requisitions, decisions, requisition events" "0 0 0" \
    "$(asql $1 silico pod-a $2 "select count(*) from requisitions where tenant_id = 'silico'") $(asql $1 silico pod-a $2 "select count(*) from requisition_decisions where tenant_id = 'silico'") $(asql $1 silico pod-a $2 "select count(*) from events where tenant_id = 'silico' and event_name like 'requisition%'")"
done
check "…and those Silico rows exist (as postgres): requisitions, requisition events" "yes yes" "$([ "$(sql "select count(*) from requisitions where tenant_id = 'silico'")" -ge 1 ] && echo yes || echo no) $([ "$(sql "select count(*) from events where tenant_id = 'silico' and event_name like 'requisition%'")" -ge 1 ] && echo yes || echo no)"
check "branch role, app.tenant_id silico, pod-a: a decision on that seat is refused (no Silico step for this role)" 1 "$(refused_by_db "$(asql pragmati_branch_approver silico pod-a branch_manager "$INS ('silico', 'pod-a', '$SR', 'branch', 'approve')")")"
check "branch role, Carbon Bank settings, the Silico requisition's id under Carbon Bank: refused" 1 "$(refused_by_db "$(asql pragmati_branch_approver carbon_bank cb-ta branch_manager "$INS ('carbon_bank', 'cb-ta', '$SR', 'branch', 'approve')")")"
check "risk role, app.tenant_id silico: a Carbon Bank requisition is invisible" 0 "$(asql pragmati_risk_approver silico pod-a risk_approver "select count(*) from requisitions where id = '$R8'")"
check "…no decision on the seat" 0 "$(decisions "$SR")"
check "pragmati_app, app.tenant_id silico pod-a: Carbon Bank's requisitions invisible" 0 "$(asql pragmati_app silico pod-a recruiter "select count(*) from requisitions where tenant_id = 'carbon_bank'")"

echo "== 7. The approver roles read nothing about candidates (AC-10-15)"
for role in pragmati_branch_approver pragmati_risk_approver; do
  n=0; for q in "select 1 from candidates limit 1" "select cv_text from candidates limit 1" "select email from candidates limit 1" \
               "select phone from candidates limit 1" "select 1 from candidate_sources limit 1" "select 1 from hires limit 1" \
               "select 1 from submittals limit 1" "select 1 from pod_notes limit 1" "select 1 from import_rows limit 1" \
               "select 1 from shortlists limit 1" "select 1 from shortlist_items limit 1" "select 1 from guest_links limit 1"; do
    [ "$(asql "$role" carbon_bank cb-ta x "$q" | grep -c 'permission denied')" -ge 1 ] && n=$((n+1))  # not grep -q: pipefail
  done
  check "$role: 12 reads on candidate, CV, contact, hire, note, import and shortlist tables -> permission denied" 12 "$n"
done
check "pragmati_approver's table grants, exactly" "approval_steps:SELECT events:INSERT events:SELECT offer_decisions:INSERT offer_decisions:SELECT offer_templates:SELECT offer_versions:SELECT offers:SELECT requisition_decisions:INSERT requisition_decisions:SELECT requisitions:SELECT" \
  "$(sql "select string_agg(table_name || ':' || privilege_type, ' ' order by table_name, privilege_type) from information_schema.role_table_grants where grantee = 'pragmati_approver'")"
check "…and its column grants: update on requisitions and offers status columns" "offers:closed_at offers:status offers:updated_at requisitions:closed_at requisitions:opened_at requisitions:status" "$(sql "select string_agg(table_name || ':' || column_name, ' ' order by table_name, column_name) from information_schema.column_privileges where grantee = 'pragmati_approver' and privilege_type = 'UPDATE'")"

echo "== 8. Two approvers at the same moment (AC-10-11)"
create cb "Proof race"; R9=$RID
# A held lock on the row (the proof's own), so both approvers' requests are seen waiting; then released.
docker compose exec -T db psql -U postgres -d pragmati -qtAc "begin; select 1 from requisitions where id = '$R9' for update; select pg_sleep(3); commit;" > /dev/null &
HOLD=$!; sleep 0.7
curl -s -o /dev/null -w '%{http_code}' -b "$J/bm" -d decision=approve "$BASE/requisitions/$R9/decisions" > "$J/race_bm" &
curl -s -o /dev/null -w '%{http_code}' -b "$J/rk" -d decision=approve "$BASE/requisitions/$R9/decisions" > "$J/race_rk" &
WAITING=0; for _ in $(seq 1 12); do
  WAITING=$(sql "select count(*) from pg_stat_activity where datname = 'pragmati' and usename in ('pragmati_branch_approver', 'pragmati_risk_approver') and wait_event_type = 'Lock' and cardinality(pg_blocking_pids(pid)) > 0")
  [ "$WAITING" -ge 2 ] && break; sleep 0.15
done
wait
check "both approvers' requests waited on the requisition row (pg_blocking_pids)" 2 "$WAITING"
check "both 303; open; one requisition_opened; two decisions" "303 303 open 1 2" "$(cat "$J/race_bm") $(cat "$J/race_rk") $(status_of cb "$R9") $(events requisition_opened "$R9") $(decisions "$R9")"

echo "== 9. 25 roll-offs + 25 seat events at the same moment, over real HTTP (AC-10-01)"
mkdir -p "$J/burst"; ENGS=($(sql "select external_ref from candidate_sources where board = 'bench_erp' order by external_ref limit 25"))
RELEASE=$(python3 -c "import datetime; print(datetime.date.today() + datetime.timedelta(days=3))"); PODS=(pod-a pod-b pod-c)
: > "$J/burst_keys"
for i in $(seq 0 49); do
  k=$(uuid); echo "$k" >> "$J/burst_keys"; ts=$(date +%s)
  if [ $i -lt 25 ]; then b="{\"type\":\"engineer.rolled_off\",\"erp_id\":\"${ENGS[$i]}\",\"release_date\":\"$RELEASE\"}"
  else b=$(seat "ERP-SEAT-$((7000 + i))" "${PODS[$((i % 3))]}" "Burst seat" 1); fi
  printf '%s' "$b" > "$J/burst/$i.body"
  printf 'X-Pragmati-Timestamp: %s\nX-Pragmati-Signature: %s\nIdempotency-Key: %s\nContent-Type: application/json\n' "$ts" "$(sign "$EV_SECRET" "$ts" "$k" "$b")" "$k" > "$J/burst/$i.h"
done
seq 0 49 | xargs -P 50 -I{} curl -s -o /dev/null -w '%{http_code} %{time_total}\n' -H @"$J/burst/{}.h" --data-binary @"$J/burst/{}.body" "$BASE/v1/erp/events" > "$J/burst_out"
read -r N OK P95 MAX <<<"$(python3 -c '
import math, sys
rows = [l.split() for l in open(sys.argv[1]) if l.strip()]
ms = sorted(float(t) * 1000 for _, t in rows)
print(len(rows), sum(s == "202" for s, _ in rows), round(ms[math.ceil(0.95 * len(ms)) - 1], 1), round(ms[-1], 1))' "$J/burst_out")"
echo "  burst: n=$N, all 202: $OK/$N, p95 $P95 ms, max $MAX ms (curl time_total, 25 roll-offs + 25 seat events, xargs -P 50)"
check "n = 50, every reply 202" "50 50" "$N $OK"
check "every reply under 500 ms (max)" yes "$(python3 -c "print('yes' if $MAX < 500 else 'no')")"
KEYS=$(sed "s/^/'erp-event:/; s/$/'/" "$J/burst_keys" | paste -sd, -)
check "one outbox row per event id, every one done" "50 50" "$(wait_sql 50 60 "select count(*) from outbox where idempotency_key in ($KEYS) and status = 'done'") $(sql "select count(distinct idempotency_key) from outbox where idempotency_key in ($KEYS)")"
check "one completion each: 25 bench_rolloff_received, 25 requisition_opened for the burst seats" "25 25" "$(sql "select count(*) from events e join outbox o on o.id::text = e.properties->>'outbox_id' where e.event_name = 'bench_rolloff_received' and o.idempotency_key in ($KEYS)") $(sql "select count(*) from events e join requisitions r on r.id::text = e.properties->>'requisition_id' where e.event_name = 'requisition_opened' and r.external_ref like 'ERP-SEAT-70%'")"

echo "== 10. The approver's console, events, personal data and logs (AC-10-10, 21)"
curl -s -b "$J/bm" "$BASE/events/recent?all=1" > "$J/console"
check "the branch manager's console: 200, only requisition_* events" "200 0" "$(code -b "$J/bm" "$BASE/events/recent?all=1") $(grep -o '<strong>[a-z_]*</strong>' "$J/console" | grep -vc '<strong>requisition_')"
check "…and it shows some" yes "$([ "$(grep -c '<strong>requisition_' "$J/console")" -ge 1 ] && echo yes || echo no)"
BADKEYS=$(docker compose exec -T app python - <<'PY'
import psycopg

from app import settings
from app.core.events import check_event

bad = 0
with psycopg.connect(settings.admin_dsn(), autocommit=True) as admin:
    for name, trigger, props in admin.execute("select event_name, ui_trigger, properties from events"):
        try:
            check_event(name, trigger, props)
        except ValueError:
            bad += 1
print(bad)
PY
)
check "every event in the demo DB passes its allowlist (check_event)" 0 "$BADKEYS"
check "row 10's events were written" "1 1 1 1 1 1 1" "$(for e in requisition_created requisition_decision_recorded requisition_decision_refused requisition_opened requisition_rejected requisition_seat_duplicate bench_rolloff_received; do [ "$(events $e)" -ge 1 ] && echo -n "1 " || echo -n "0 "; done | sed 's/ $//')"
sql "select row_to_json(e)::text from events e" > "$J/events"
sql "select row_to_json(o)::text from outbox o where kind <> 'requisition.seat_opened'" > "$J/outbox"
docker compose logs --no-color app sims worker > "$J/logs" 2>&1
sql "select title from requisitions" > "$J/titles"
for f in events outbox logs; do
  check "$f: no requisition or seat title" 0 "$(grep -cFf "$J/titles" "$J/$f")"
  out=$(docker compose exec -T app python tests/scan_logs.py < "$J/$f"); st=$?
  echo "  $f: $out"; check "$f: every name, email, phone and national ID in the demo DB (tests/scan_logs.py)" 0 "$st"
done
check "access log: requisition routes as templates" "yes 0" "$(grep -q 'route=/requisitions/{requisition_id}' "$J/logs" && echo yes || echo no) $(grep -cE 'route=/requisitions/[0-9a-f]{8}' "$J/logs")"

echo "== 11. Code-level ACs: their pytest files in the app container (the test DB, not the demo DB)"
for t in "test_approval_port.py AC-10-12" "test_no_core_branching.py AC-10-12" "test_requisitions.py AC-10-02,03,08,09,11,21" \
         "test_requisition_audit.py AC-10-04,05,17-20" "test_approver_role.py AC-10-15,16" "test_seat_events.py AC-10-06,07,13" \
         "test_erp_burst.py AC-10-01" "test_lock_order.py AC-10-11"; do
  set -- $t
  line=$(docker compose exec -T app pytest "tests/$1" -q --no-header -p no:randomly -o addopts="" 2>&1 | tail -1)
  echo "  $1: $line"
  check "$1 ($2): 0 failed" 0 "$(grep -cE 'failed|error' <<<"$line")"
done

echo "== 12. Reset the demo database"
reset
echo; echo "PROOF-10: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-10 live checks: ALL PASS" || echo "PROOF-10 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
