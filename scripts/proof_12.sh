#!/usr/bin/env bash
# PROOF-12: live HTTP + Postgres checks for row 12 (offers from templates, immutable versions + diff,
# in-band Branch-only vs out-of-band dual Branch+HQ/Risk sign-off, DB send gate, single hire hand-off
# through existing hires core + PeopleCore lock/unlock, approver PII-free boundary, and erasure scrub).
# Run on the host after scripts/fullapp_up.sh with migration 024 applied:   scripts/proof_12.sh
# Bash 3.2 (macOS) compatible. Prints ids, codes and counts only — never PII or salary text in logs.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh
source scripts/require_proof_env.sh

BASE=http://localhost:8000
PC=http://localhost:8001/sim/peoplecore
J=$(mktemp -d); trap 'curl -s -o /dev/null -b "$J/cb" -d mode=auto "$PC/lock" 2>/dev/null || true; rm -rf "$J"' EXIT
FAILS=0; PASSES=0
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
asql()  { docker compose exec -T db psql -U postgres -d pragmati -qtAc "set local role $1; set local app.tenant_id = '$2'; set local app.pod_id = '$3'; set local app.role = '$4'; $5" 2>&1; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
refused_by_db() { grep -cE 'ERROR' <<<"$1" | tr -d ' '; }
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }
extract_id() { tr -d '\r' | grep -i "^location: $1" | sed "s#^[^:]*: $1##" | head -1; }

echo "== 0. Migration 024 on the demo DB; reset; sign in"
check "schema_migrations: 028_offers.sql is applied" 1 "$(sql "select count(*) from schema_migrations where name = '028_offers.sql'")"
check "app log: no ceiling or >= 024, applied up to >= 024" yes "$(migrated_to 024 app)"
reset
for p in "cb cb_recruiter" "hr cb_hr_exec" "bm cb_branch_manager" "rk cb_risk_approver" "pa silico_pod_a" "pb silico_pod_b" "dl silico_delivery_lead"; do login $p; done

echo "== 1. In-band offer (v1, CL-3 Branch-only fast path) (AC-12-01, AC-12-03)"
C1=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' and id not in (select candidate_id from hires where status <> 'cancelled') order by id limit 1")
C2=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' and id not in (select candidate_id from hires where status <> 'cancelled') order by id offset 1 limit 1")
C3=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' and id not in (select candidate_id from hires where status <> 'cancelled') order by id offset 2 limit 1")
check "unknown branch refused: 422" 422 "$(code -b "$J/cb" -d "candidate_id=$C1" -d "template_code=cb_g6_engineer" -d "base_salary=45000000" -d "branch_code=NO-SUCH-BRANCH" -d "start_date=2027-02-01" "$BASE/offers")"
O1=$(curl -s -o /dev/null -D - -b "$J/cb" -d "candidate_id=$C1" -d "template_code=cb_g6_engineer" -d "base_salary=45000000" -d "allowance=3000000" -d "branch_code=CB-HN-01" -d "start_date=2027-02-01" "$BASE/offers" | extract_id "/offers/")
check "create in-band offer v1: 303 + UUID" 36 "${#O1}"
check "send v1 before Branch approves: 409" 409 "$(code -b "$J/cb" -X POST "$BASE/offers/$O1/send")"
check "Branch approves in-band v1: 303" 303 "$(code -b "$J/bm" -d "decision=approve" "$BASE/offers/$O1/decisions")"
check "in-band v1 moves to approved without HQ/Risk (CL-3)" "approved" "$(sql "select status from offers where id = '$O1'")"
check "send approved in-band v1: 303" 303 "$(code -b "$J/cb" -X POST "$BASE/offers/$O1/send")"

echo "== 2. Out-of-band counter-offer (v2), immutability, compare, dual sign-off (AC-12-02, AC-12-03, AC-12-04)"
check "counter-offer v2 (62M out-of-band): 303" 303 "$(code -b "$J/cb" -d "base_salary=62000000" -d "allowance=4000000" -d "branch_code=CB-HN-01" -d "start_date=2027-02-15" -d "change_reason=candidate_counter" "$BASE/offers/$O1/versions")"
check "v2 resets status to pending_approval" "2 pending_approval" "$(sql "select current_version_no || ' ' || status from offers where id = '$O1'")"
curl -s -b "$J/cb" "$BASE/offers/$O1?left=1&right=2" > "$J/cmp"
check "compare view shows v1, v2 and Out-of-band" "1 1 1" "$(grep -c '45,000,000' "$J/cmp" | awk '{print ($1>=1?1:0)}') $(grep -c '62,000,000' "$J/cmp" | awk '{print ($1>=1?1:0)}') $(grep -c 'Out-of-band' "$J/cmp" | awk '{print ($1>=1?1:0)}')"
V1_ID=$(sql "select id from offer_versions where offer_id = '$O1' and version_no = 1")
check "DB trigger refuses UPDATE on offer_versions (even as superuser)" 1 "$(refused_by_db "$(sql "update offer_versions set base_salary = 999 where id = '$V1_ID'" 2>&1)")"
check "DB trigger refuses DELETE on offer_versions" 1 "$(refused_by_db "$(sql "delete from offer_versions where id = '$V1_ID'" 2>&1)")"

check "out-of-band send with 0 approvals: 409" 409 "$(code -b "$J/cb" -X POST "$BASE/offers/$O1/send")"
check "Branch approves out-of-band v2: 303" 303 "$(code -b "$J/bm" -d "decision=approve" "$BASE/offers/$O1/decisions")"
check "still pending_approval after Branch alone" "pending_approval" "$(sql "select status from offers where id = '$O1'")"
check "out-of-band send with 1 approval: 409" 409 "$(code -b "$J/cb" -X POST "$BASE/offers/$O1/send")"
check "DB trigger refuses SQL UPDATE status=sent on out-of-band with 1 approval" 1 "$(refused_by_db "$(asql pragmati_app carbon_bank cb-ta recruiter "update offers set status = 'sent' where id = '$O1'")")"
check "HQ/Risk approves out-of-band v2: 303" 303 "$(code -b "$J/rk" -d "decision=approve" "$BASE/offers/$O1/decisions")"
check "out-of-band v2 now approved" "approved" "$(sql "select status from offers where id = '$O1'")"
check "send approved out-of-band v2: 303" 303 "$(code -b "$J/cb" -X POST "$BASE/offers/$O1/send")"

# Reverse order (Risk first, then Branch) + Rejection with reason
O2=$(curl -s -o /dev/null -D - -b "$J/cb" -d "candidate_id=$C2" -d "template_code=cb_g6_engineer" -d "base_salary=65000000" -d "branch_code=CB-HN-01" -d "start_date=2027-03-01" "$BASE/offers" | extract_id "/offers/")
check "reverse order: Risk first -> pending_approval" "303 pending_approval" "$(code -b "$J/rk" -d "decision=approve" "$BASE/offers/$O2/decisions") $(sql "select status from offers where id = '$O2'")"
check "reverse order: Branch second -> approved" "303 approved" "$(code -b "$J/bm" -d "decision=approve" "$BASE/offers/$O2/decisions") $(sql "select status from offers where id = '$O2'")"
O3=$(curl -s -o /dev/null -D - -b "$J/cb" -d "candidate_id=$C3" -d "template_code=cb_g6_engineer" -d "base_salary=70000000" -d "branch_code=CB-HN-01" -d "start_date=2027-03-01" "$BASE/offers" | extract_id "/offers/")
check "reject without reason: 422" 422 "$(code -b "$J/rk" -d "decision=reject" "$BASE/offers/$O3/decisions")"
check "reject with reason above_pay_band: 303 rejected" "303 rejected" "$(code -b "$J/rk" -d "decision=reject" -d "reason=above_pay_band" "$BASE/offers/$O3/decisions") $(sql "select status from offers where id = '$O3'")"
D1_ID=$(sql "select id from offer_decisions limit 1")
check "DB trigger refuses UPDATE on offer_decisions (append-only)" 1 "$(refused_by_db "$(sql "update offer_decisions set decision = 'reject', reason = 'other' where id = '$D1_ID'" 2>&1)")"

echo "== 3. Single hire hand-off + concurrent accept + PeopleCore lock/unlock (AC-12-05)"
curl -s -o /dev/null -b "$J/cb" -d mode=on "$PC/lock"
( code -b "$J/cb" -d "national_id=001299012099" "$BASE/offers/$O1/accept" > "$J/acc1" ) &
( code -b "$J/cb" -d "national_id=001299012099" "$BASE/offers/$O1/accept" > "$J/acc2" ) &
wait
ACC_RACE=$(printf "%s\n%s\n" "$(cat "$J/acc1")" "$(cat "$J/acc2")" | sort | tr '\n' ' ' | sed 's/ $//')
check "concurrent accept race: exactly one 303 and one 409" "303 409" "$ACC_RACE"
HIRE_ID=$(sql "select hire_id from offers where id = '$O1'")
check "exactly 1 hire created and linked via offers.hire_id" "1 36" "$(sql "select count(*) from hires where candidate_id = '$C1'") ${#HIRE_ID}"
check "worker holds hire while PeopleCore payroll lock is on" "held" "$(wait_sql held 8 "select status from hires where id = '$HIRE_ID'")"
curl -s -o /dev/null -b "$J/cb" -d mode=off "$PC/lock"
check "worker sends hire within 5s after lock lifts" "sent" "$(wait_sql sent 8 "select status from hires where id = '$HIRE_ID'")"
curl -s -o /dev/null -b "$J/cb" -d mode=auto "$PC/lock"

echo "== 4. Approver PII-free boundary, Silico auto-approve, Pod B & Delivery lead (AC-12-06, AC-12-07)"
C1_NAME=$(sql "select full_name from candidates where id = '$C1'")
curl -s -b "$J/bm" "$BASE/offers/$O1" > "$J/bm_offer"
check "approver reads /offers/O1 with 0 candidate name" 0 "$(grep -cF "$C1_NAME" "$J/bm_offer")"
check "approver cannot POST /offers: 403" 403 "$(code -b "$J/bm" -d "candidate_id=$C2" -d "template_code=cb_g6_engineer" "$BASE/offers")"
check "approver still gets 403 on /pool and /hires" "403 403" "$(code -b "$J/bm" "$BASE/pool") $(code -b "$J/bm" "$BASE/hires")"
check "pragmati_branch_approver switched to silico sees 0 offers" 0 "$(asql pragmati_branch_approver silico pod-a branch_manager "select count(*) from offers")"

SC1=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, phone, phone_norm, cv_text) values ('silico', 'Proof Twelve Erase', 'test.proof12.erase@example.vn', 'test.proof12.erase@example.vn', '+84900001288', '+84900001288', 'CV text (proof 12)') returning id")
SO1=$(curl -s -o /dev/null -D - -b "$J/pa" -d "candidate_id=$SC1" -d "template_code=si_contractor" -d "base_salary=4000" -d "start_date=2027-04-01" "$BASE/offers" | extract_id "/offers/")
check "Silico offer opens approved immediately (0 steps)" "approved" "$(sql "select status from offers where id = '$SO1'")"
check "Silico Pod B gets 404 on Pod A offer" 404 "$(code -b "$J/pb" "$BASE/offers/$SO1")"
check "Silico Delivery lead gets 403 on POST /offers" 403 "$(code -b "$J/dl" -d "candidate_id=$SC1" -d "template_code=si_contractor" "$BASE/offers")"
check "Silico send then decline closes with 0 hires" "303 303 declined 0" "$(code -b "$J/pa" -X POST "$BASE/offers/$SO1/send") $(code -b "$J/pa" -d "status=declined" "$BASE/offers/$SO1/close") $(sql "select status from offers where id = '$SO1'") $(sql "select count(*) from hires where candidate_id = '$SC1'")"

echo "== 5. Erasure scrubs unhired candidate offer_versions while keeping audit events (AC-12-08)"
check "DELETE /v1/candidates/SC1 as silico_delivery_lead: 200" 200 "$(code -b "$J/dl" -X DELETE "$BASE/v1/candidates/$SC1")"
check "offer_versions scrubbed (base_salary=0, allowance=0, clauses='', erased_at set)" "0 0 0 1" "$(sql "select base_salary || ' ' || allowance || ' ' || char_length(clauses) || ' ' || case when erased_at is not null then 1 else 0 end from offer_versions where offer_id = '$SO1'")"
check "offer_created audit event preserved" 1 "$(sql "select count(*) from events where event_name = 'offer_created' and properties->>'offer_id' = '$SO1'")"

echo "== 6. Clean reset"
reset
echo "PROOF-12: $PASSES PASS / $FAILS FAIL"
[ "$FAILS" -eq 0 ]
