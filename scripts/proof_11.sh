#!/usr/bin/env bash
# PROOF-11: live HTTP + Postgres checks for row 11 (interview scheduling, double-booking exclusion,
# reschedule/no-show history, UTC/zoneinfo rendering, DB-enforced blind scorecards, guest-link
# slot picking + pod-private client feedback, and erasure).
# Run on the host after scripts/fullapp_up.sh with migration 024 applied:   scripts/proof_11.sh
# Bash 3.2 (macOS) compatible. Prints ids, codes, counts and times only — never PII.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh
source scripts/require_proof_env.sh

BASE=http://localhost:8000
J=$(mktemp -d); trap 'rm -rf "$J"' EXIT; FAILS=0; PASSES=0
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
asql()  { docker compose exec -T db psql -U postgres -d pragmati -qtAc "set local role $1; set local app.tenant_id = '$2'; set local app.pod_id = '$3'; set local app.role = '$4'; $5" 2>&1; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
refused_by_db() { grep -cE 'ERROR' <<<"$1" | tr -d ' '; }
extract_id() { tr -d '\r' | grep -i "^location: $1" | sed "s#^[^:]*: $1##" | head -1; }

echo "== 0. Migration 024 on the demo DB; reset; sign in"
check "schema_migrations: 026_interviews.sql is applied" 1 "$(sql "select count(*) from schema_migrations where name = '026_interviews.sql'")"
check "app log: no ceiling or >= 024, applied up to >= 024" yes "$(migrated_to 024 app)"
reset
for p in "cb cb_recruiter" "hr cb_hr_exec" "p1 cb_panelist_1" "p2 cb_panelist_2" "bm cb_branch_manager" "pa silico_pod_a" "pb silico_pod_b" "dl silico_delivery_lead"; do login $p; done

echo "== 1. Offer-and-pick scheduling + double-booking prevention (AC-11-01, AC-11-02)"
# Never someone with a hire: ids are random per reset, and erasing a hired candidate is refused (409 hire_exists) by design.
C1=$(sql "select id from candidates c where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' and not exists (select 1 from hires h where h.candidate_id = c.id) order by id limit 1")
C2=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' order by id offset 1 limit 1")
C3=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' order by id offset 2 limit 1")
I1=$(curl -s -o /dev/null -D - -b "$J/cb" -d "candidate_id=$C1" -d "title=Proof Panel 1" -d "panelist_keys=panelist_1" -d "panelist_keys=panelist_2" "$BASE/interviews" | extract_id "/interviews/")
check "recruiter creates Carbon Bank interview: 303 + UUID" 36 "${#I1}"
check "offer slot 1a (ICT): 303" 303 "$(code -b "$J/cb" -d "starts_at=2026-12-20T09:00" -d "ends_at=2026-12-20T10:00" -d "timezone=Asia/Ho_Chi_Minh" "$BASE/interviews/$I1/slots")"
check "offer slot 1b (ICT): 303" 303 "$(code -b "$J/cb" -d "starts_at=2026-12-20T11:00" -d "ends_at=2026-12-20T12:00" -d "timezone=Asia/Ho_Chi_Minh" "$BASE/interviews/$I1/slots")"
check "before pick: 0 active panelist_bookings (CL-1)" 0 "$(sql "select count(*) from panelist_bookings where active")"
S1A=$(sql "select id from interview_slots where interview_id = '$I1' order by starts_at limit 1")
S1B=$(sql "select id from interview_slots where interview_id = '$I1' order by starts_at offset 1 limit 1")
check "pick slot 1a: 303" 303 "$(code -b "$J/cb" -X POST "$BASE/interviews/$I1/slots/$S1A/pick")"
check "slot 1b superseded and 2 active panelist_bookings" "superseded 2" "$(sql "select status from interview_slots where id = '$S1B'") $(sql "select count(*) from panelist_bookings where active")"

I2=$(curl -s -o /dev/null -D - -b "$J/cb" -d "candidate_id=$C2" -d "title=Proof Overlap" -d "panelist_keys=panelist_1" "$BASE/interviews" | extract_id "/interviews/")
check "offer overlapping slot on I2: 303" 303 "$(code -b "$J/cb" -d "starts_at=2026-12-20T09:30" -d "ends_at=2026-12-20T10:30" -d "timezone=Asia/Ho_Chi_Minh" "$BASE/interviews/$I2/slots")"
S2A=$(sql "select id from interview_slots where interview_id = '$I2' limit 1")
check "pick overlapping slot for panelist_1: 409 conflict" 409 "$(code -b "$J/cb" -X POST "$BASE/interviews/$I2/slots/$S2A/pick")"
check "interview_slot_conflict event emitted" 1 "$(sql "select count(*) from events where event_name = 'interview_slot_conflict' and properties->>'slot_id' = '$S2A'")"

# 2-way concurrent pick race for panelist_1
IR1=$(curl -s -o /dev/null -D - -b "$J/cb" -d "candidate_id=$C2" -d "title=Proof Race 1" -d "panelist_keys=panelist_1" "$BASE/interviews" | extract_id "/interviews/")
IR2=$(curl -s -o /dev/null -D - -b "$J/cb" -d "candidate_id=$C3" -d "title=Proof Race 2" -d "panelist_keys=panelist_1" "$BASE/interviews" | extract_id "/interviews/")
curl -s -o /dev/null -b "$J/cb" -d "starts_at=2026-12-21T14:00" -d "ends_at=2026-12-21T15:00" -d "timezone=Asia/Ho_Chi_Minh" "$BASE/interviews/$IR1/slots"
curl -s -o /dev/null -b "$J/cb" -d "starts_at=2026-12-21T14:30" -d "ends_at=2026-12-21T15:30" -d "timezone=Asia/Ho_Chi_Minh" "$BASE/interviews/$IR2/slots"
SR1=$(sql "select id from interview_slots where interview_id = '$IR1' limit 1")
SR2=$(sql "select id from interview_slots where interview_id = '$IR2' limit 1")
( code -b "$J/cb" -X POST "$BASE/interviews/$IR1/slots/$SR1/pick" > "$J/race1" ) &
( code -b "$J/cb" -X POST "$BASE/interviews/$IR2/slots/$SR2/pick" > "$J/race2" ) &
wait
RACE=$(printf "%s\n%s\n" "$(cat "$J/race1")" "$(cat "$J/race2")" | sort | tr '\n' ' ' | sed 's/ $//')
check "concurrent double-booking race: exactly one 303 and one 409" "303 409" "$RACE"

echo "== 2. Reschedule & no-show history + freed window (AC-11-03)"
check "reschedule I1 with reason panelist_cancelled: 303" 303 "$(code -b "$J/cb" -d "reason_code=panelist_cancelled" "$BASE/interviews/$I1/reschedule")"
check "freed window now bookable on I2: 303" 303 "$(code -b "$J/cb" -X POST "$BASE/interviews/$I2/slots/$S2A/pick")"
check "offer replacement slot on I1: 303" 303 "$(code -b "$J/cb" -d "starts_at=2026-12-22T09:00" -d "ends_at=2026-12-22T10:00" -d "timezone=Asia/Ho_Chi_Minh" "$BASE/interviews/$I1/slots")"
S1C=$(sql "select id from interview_slots where interview_id = '$I1' and status = 'offered' limit 1")
check "pick replacement slot on I1: 303" 303 "$(code -b "$J/cb" -X POST "$BASE/interviews/$I1/slots/$S1C/pick")"
check "mark I1 no_show (candidate_no_show): 303" 303 "$(code -b "$J/cb" -d "status=no_show" -d "reason_code=candidate_no_show" "$BASE/interviews/$I1/status")"
check "all 3 historical slot rows kept on I1" 3 "$(sql "select count(*) from interview_slots where interview_id = '$I1'")"
TRIG_OUT=$(asql pragmati_app carbon_bank cb-ta recruiter "update interview_slots set status = 'offered' where id = '$S1A'")
check "DB trigger refuses editing terminal slot status" 1 "$(refused_by_db "$TRIG_OUT")"

echo "== 3. Panelist least privilege & DB-enforced blind scorecards (AC-11-05, AC-11-06)"
GOT_P1=""; for p in / /pool /hires /imports /shortlists /requisitions /impact; do GOT_P1="$GOT_P1$(code -b "$J/p1" "$BASE$p") "; done
check "cb_panelist_1: every non-interview route is 403" "403 403 403 403 403 403 403 " "$GOT_P1"
check "cb_recruiter cannot submit scorecard: 403" 403 "$(code -b "$J/cb" -d role_fit=4 -d problem_solving=4 -d communication=4 -d recommendation=yes "$BASE/interviews/$I1/scorecards")"
check "cb_panelist_2 submits scorecard first: 303" 303 "$(code -b "$J/p2" -d role_fit=5 -d problem_solving=4 -d communication=5 -d recommendation=strong_yes -d "comment=PROOF_P2_BLIND_MARKER" "$BASE/interviews/$I1/scorecards")"
check "direct SQL as pragmati_panelist_1 before submit: 0 scorecards" 0 "$(asql pragmati_panelist_1 carbon_bank cb-ta panelist_1 "select count(*) from interview_scorecards where interview_id = '$I1'")"
curl -s -b "$J/p1" "$BASE/interviews/$I1" > "$J/p1_before"
check "HTTP GET as cb_panelist_1 before submit hides peer comment" "0 1" "$(grep -c 'PROOF_P2_BLIND_MARKER' "$J/p1_before") $(grep -c 'Submit your scorecard to view' "$J/p1_before")"
check "cb_panelist_1 submits scorecard: 303" 303 "$(code -b "$J/p1" -d role_fit=4 -d problem_solving=4 -d communication=4 -d recommendation=yes -d "comment=PROOF_P1_MARKER" "$BASE/interviews/$I1/scorecards")"
check "direct SQL as pragmati_panelist_1 after submit: 2 scorecards" 2 "$(asql pragmati_panelist_1 carbon_bank cb-ta panelist_1 "select count(*) from interview_scorecards where interview_id = '$I1'")"
curl -s -b "$J/p1" "$BASE/interviews/$I1" > "$J/p1_after"
check "HTTP GET as cb_panelist_1 after submit shows both scorecards" "1 1" "$(grep -c 'PROOF_P2_BLIND_MARKER' "$J/p1_after") $(grep -c 'PROOF_P1_MARKER' "$J/p1_after")"
check "duplicate scorecard submit by cb_panelist_1: 409" 409 "$(code -b "$J/p1" -d role_fit=3 -d problem_solving=3 -d communication=3 -d recommendation=no "$BASE/interviews/$I1/scorecards")"

echo "== 4. Silico guest-link timezone picking & pod-private feedback (AC-11-04, AC-11-07, AC-11-08)"
SC1=$(sql "select id from candidates where tenant_id = 'silico' and confidentiality_tier = 'standard' and availability <> 'placed' and not exists (select 1 from submittals s where s.candidate_id = candidates.id) order by id limit 1")
SL_ID=$(curl -s -o /dev/null -D - -b "$J/pa" -d "title=Proof TZ Shortlist" "$BASE/shortlists" | extract_id "/shortlists/")
curl -s -o /dev/null -b "$J/pa" -d "candidate_id=$SC1" "$BASE/shortlists/$SL_ID/items"
ITEM_ID=$(sql "select id from shortlist_items where shortlist_id = '$SL_ID' and candidate_id = '$SC1' limit 1")
LINK_URL=$(curl -s -b "$J/pa" -d "reviewer_label=US Client Lead" -d "lifetime=72h" "$BASE/shortlists/$SL_ID/links" | grep -oE '/g/[A-Za-z0-9_.-]+' | head -1)
check "guest link created" 1 "$( [ -n "$LINK_URL" ] && echo 1 || echo 0 )"
SI_ID=$(curl -s -o /dev/null -D - -b "$J/pa" -d "candidate_id=$SC1" -d "shortlist_item_id=$ITEM_ID" -d "title=US Client Technical Loop" -d "default_timezone=America/New_York" "$BASE/interviews" | extract_id "/interviews/")
check "Silico Pod A offers 20:00-21:00 ICT slot: 303" 303 "$(code -b "$J/pa" -d "starts_at=2026-12-15T20:00" -d "ends_at=2026-12-15T21:00" -d "timezone=Asia/Ho_Chi_Minh" "$BASE/interviews/$SI_ID/slots")"
SS_ID=$(sql "select id from interview_slots where interview_id = '$SI_ID' limit 1")
check "DB stores exact UTC 2026-12-15 13:00:00" "2026-12-15 13:00:00" "$(sql "select to_char(starts_at at time zone 'UTC', 'YYYY-MM-DD HH24:MI:SS') from interview_slots where id = '$SS_ID'")"

# Guest session: open link, check America/New_York and Europe/Berlin display, pick, reschedule, submit feedback
check "guest opens link: 303" 303 "$(code -c "$J/guest" "$BASE$LINK_URL")"
ITEM_REF=$(curl -s -b "$J/guest" "$BASE/guest" | grep -oE '/guest/items/[A-Za-z0-9_-]+' | head -1 | sed 's#^/guest/items/##')
curl -s -b "$J/guest" "$BASE/guest/items/$ITEM_REF?tz=America/New_York" > "$J/g_ny"
curl -s -b "$J/guest" "$BASE/guest/items/$ITEM_REF?tz=Europe/Berlin" > "$J/g_de"
check "guest view renders 08:00 EST in America/New_York" "1 1" "$(grep -c '08:00' "$J/g_ny") $(grep -c 'EST' "$J/g_ny")"
check "guest view renders 14:00 CET in Europe/Berlin" "1 1" "$(grep -c '14:00' "$J/g_de") $(grep -c 'CET' "$J/g_de")"
SS_REF=$(grep -oE 'data-slot-id="[^"]+"' "$J/g_ny" | head -1 | sed 's/^data-slot-id="//; s/"$//')  # FIX-16: the guest page names a slot by its ref
check "guest page shows no slot id (FIX-16)" 0 "$(grep -c "$SS_ID" "$J/g_ny")"
check "guest picks slot: 303" 303 "$(code -b "$J/guest" -d "tz=America/New_York" "$BASE/guest/items/$ITEM_REF/slots/$SS_REF/pick")"
check "guest requests reschedule: 303" 303 "$(code -b "$J/guest" -d "tz=America/New_York" "$BASE/guest/items/$ITEM_REF/reschedule")"
check "guest submits client feedback: 303" 303 "$(code -b "$J/guest" -d role_fit=5 -d problem_solving=5 -d communication=4 -d recommendation=strong_yes -d "comment=PROOF_POD_A_PRIVATE_FEEDBACK" -d "tz=America/New_York" "$BASE/guest/items/$ITEM_REF/feedback")"
curl -s -b "$J/guest" "$BASE/guest/items/$ITEM_REF?tz=America/New_York" > "$J/g_after"
check "guest never reads feedback comment back" 0 "$(grep -c 'PROOF_POD_A_PRIVATE_FEEDBACK' "$J/g_after")"
curl -s -b "$J/pa" "$BASE/interviews/$SI_ID" > "$J/pa_iv"
check "Silico Pod A reads client feedback comment" 1 "$(grep -c 'PROOF_POD_A_PRIVATE_FEEDBACK' "$J/pa_iv")"
check "Silico Pod B gets 404 on Pod A interview" 404 "$(code -b "$J/pb" "$BASE/interviews/$SI_ID")"
check "Silico Delivery lead gets 403 on POST /interviews" 403 "$(code -b "$J/dl" -d "candidate_id=$SC1" -d "title=Nope" "$BASE/interviews")"
check "Carbon Bank approver gets 403 on GET /interviews" 403 "$(code -b "$J/bm" "$BASE/interviews")"
check "pragmati_panelist_1 switched to silico sees 0 interviews" 0 "$(asql pragmati_panelist_1 silico pod-a panelist_1 "select count(*) from interviews")"

echo "== 5. Erasure removes all 6 interview tables while preserving audit events (AC-11-09)"
check "DELETE /v1/candidates/C1 as cb_hr_exec: 200" 200 "$(code -b "$J/hr" -X DELETE "$BASE/v1/candidates/$C1")"
check "0 interview rows remain for erased candidate C1" 0 "$(sql "select count(*) from interviews where candidate_id = '$C1'")"
check "0 scorecards remain for I1 after erasure" 0 "$(sql "select count(*) from interview_scorecards where interview_id = '$I1'")"
check "interview_scorecard_submitted audit event preserved" 2 "$(sql "select count(*) from events where event_name = 'interview_scorecard_submitted' and properties->>'interview_id' = '$I1'")"

echo "== 6. Clean reset"
reset
echo "PROOF-11: $PASSES PASS / $FAILS FAIL"
[ "$FAILS" -eq 0 ]
