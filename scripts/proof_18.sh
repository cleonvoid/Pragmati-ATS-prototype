#!/usr/bin/env bash
# PROOF-18: real calls against the running ats-fullapp stack for row 18 (Cross-pod soft lock), for the PLAN-18 PROOF log.
# Run on the host after scripts/fullapp_up.sh, with migration 036 applied on the demo DB:
#   scripts/proof_18.sh
#
# RESETS the demo database before and after (app.seed --reset). Prints status codes, counts, and ids only — never a
# candidate name, contact, or reason text. Bash 3.2 (macOS) compatible.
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
main_of() {
  python3 -c "import re, sys; m = re.search(r'<main>(.*?)</main>', sys.stdin.read(), re.S); print(m.group(1) if m else '')"
}
shortlist() {
  SL=$(curl -s -o /dev/null -D - -b "$J/$1" -d "title=$2" "$BASE/shortlists" | tr -d '\r' | grep -i '^location: /shortlists/' | sed 's#^[^:]*: /shortlists/##')
}
impact_raw() {
  python3 - "$1" "$2" <<'PY'
import re, sys
main = re.search(r"<main>(.*?)</main>", open(sys.argv[1]).read(), re.DOTALL).group(1)
m = re.search(r'<\w+\b([^>]*\bdata-value="%s"[^>]*)>' % re.escape(sys.argv[2]), main)
if not m: print("none")
elif "data-empty" in m.group(1): print("empty")
else: print(re.search(r'data-raw="([^"]*)"', m.group(1)).group(1))
PY
}

echo "== 0. Migration 036 applied, no ceiling; fresh seed; sign in"
check "schema_migrations: 036_submittal_acknowledgements.sql applied" 1 "$(sql "select count(*) from schema_migrations where name = '036_submittal_acknowledgements.sql'")"
check "docker-compose.yml holds no MIGRATIONS_MAX" 0 "$(grep -c MIGRATIONS_MAX docker-compose.yml)"
reset
for p in "cb cb_recruiter" "hr cb_hr_exec" "pa silico_pod_a" "pb silico_pod_b" "pc silico_pod_c"; do login $p; done

echo "== 1. Pod A logs contact; Pod B sees warning + submitted_elsewhere; 409 then acknowledged 303 (AC-18-01..03, 06, 08)"
FREE=($(sql "select c.id from candidates c where c.tenant_id = 'silico' and c.availability = 'available' and not exists (select 1 from submittals s where s.candidate_id = c.id) and not exists (select 1 from hires h where h.candidate_id = c.id) order by c.full_name limit 2"))
C1=${FREE[0]}
C2=${FREE[1]}
check "Pod A Log contact on free engineer C1: 303" 303 "$(code -b "$J/pa" -X POST "$BASE/candidates/$C1/contact")"

curl -s -b "$J/pb" "$BASE/pool/results" > "$J/pb_pool"
curl -s -b "$J/pb" "$BASE/candidates/$C1" | main_of > "$J/pb_prof"
check "Pod B pool row has data-status=submitted_elsewhere and label" "1 1" "$(grep -F "$C1" -A 10 "$J/pb_pool" | grep -c 'data-status="submitted_elsewhere"') $(grep -F "$C1" -A 10 "$J/pb_pool" | grep -c 'Submitted in another pod')"
check "Pod B profile has submitted_elsewhere, warning ask, inputs" "1 1 1 1" "$(grep -c 'data-status="submitted_elsewhere"' "$J/pb_prof") $(grep -c 'data-collision-warning="ask"' "$J/pb_prof") $(grep -c 'name="acknowledge"' "$J/pb_prof") $(grep -c 'name="ack_reason"' "$J/pb_prof")"

C409=$(curl -s -b "$J/pb" -o "$J/pb_409" -w '%{http_code}' -X POST "$BASE/candidates/$C1/contact")
check "Pod B plain Log contact: 409 needs_acknowledgement, nothing written" "409 1 1 0 0" "$C409 $(grep -c 'data-needs-acknowledgement' "$J/pb_409") $(grep -c 'data-code="needs_acknowledgement"' "$J/pb_409") $(sql "select count(*) from submittals where candidate_id = '$C1' and pod_id = 'pod-b'") $(sql "select count(*) from submittal_acknowledgements where candidate_id = '$C1'")"

SHORT="ShortSecret19Chars!"
C409_SHORT=$(curl -s -b "$J/pb" -o "$J/pb_409_short" -w '%{http_code}' -d 'acknowledge=yes' --data-urlencode "ack_reason=$SHORT" "$BASE/candidates/$C1/contact")
check "Pod B 19-char reason: 409, reason not echoed" "409 0" "$C409_SHORT $(grep -Fc "$SHORT" "$J/pb_409_short")"

REASON="Client requested a backend Go specialist with prior fintech delivery."
C303=$(code -b "$J/pb" -d 'acknowledge=yes' --data-urlencode "ack_reason=$REASON" "$BASE/candidates/$C1/contact")
check "Pod B valid acknowledgement: 303, submittal active, 1 ack row, 1 event without reason" "303 1 1 1 0" "$C303 $(sql "select count(*) from submittals where candidate_id = '$C1' and pod_id = 'pod-b' and status = 'active'") $(sql "select count(*) from submittal_acknowledgements where candidate_id = '$C1' and pod_id = 'pod-b' and action = 'log_contact'") $(sql "select count(*) from events where event_name = 'submittal_collision_acknowledged' and properties->>'candidate_id' = '$C1'") $(sql "select count(*) from events where properties::text like '%fintech delivery%'")"
curl -s -b "$J/pb" "$BASE/candidates/$C1" | main_of > "$J/pb_prof_after"
check "Pod B profile after acknowledged Log contact: status submitted" "1 0" "$(grep -c 'data-status="submitted"' "$J/pb_prof_after") $(grep -c 'Submitted in another pod' "$J/pb_prof_after")"

echo "== 2. Own submittal skips ask + info-only warning (AC-18-13)"
shortlist pa "Proof 18 Pod A"; SL_A=$SL
curl -s -b "$J/pa" "$BASE/candidates/$C1" | main_of > "$J/pa_prof"
check "Pod A profile: warning info-only, no inputs, status submitted" "1 0 0 1" "$(grep -c 'data-collision-warning="info"' "$J/pa_prof") $(grep -c 'name="ack_reason"' "$J/pa_prof") $(grep -c 'name="acknowledge"' "$J/pa_prof") $(grep -c 'data-status="submitted"' "$J/pa_prof")"
check "Pod A Log contact and shortlist add succeed without ack, no Pod A ack row" "303 303 0 1" "$(code -b "$J/pa" -X POST "$BASE/candidates/$C1/contact") $(code -b "$J/pa" -d "candidate_id=$C1" "$BASE/shortlists/$SL_A/items") $(sql "select count(*) from submittal_acknowledgements where candidate_id = '$C1' and pod_id = 'pod-a'") $(sql "select count(*) from events where event_name = 'submittal_collision_acknowledged' and properties->>'candidate_id' = '$C1'")"

echo "== 3. Shortlist add soft lock + Q2 cover (AC-18-04)"
check "Pod A Log contact on C2: 303" 303 "$(code -b "$J/pa" -X POST "$BASE/candidates/$C2/contact")"
shortlist pb "Proof 18 Pod B 1"; SL_B1=$SL
shortlist pb "Proof 18 Pod B 2"; SL_B2=$SL
curl -s -b "$J/pb" "$BASE/shortlists?add=$C2" | main_of > "$J/pb_picker"
check "Pod B shortlist picker shows collision warning ask" "1 1" "$(grep -c 'data-collision-warning="ask"' "$J/pb_picker") $(grep -c 'name="ack_reason"' "$J/pb_picker")"
SL409=$(curl -s -b "$J/pb" -o "$J/sl_409" -w '%{http_code}' -d "candidate_id=$C2" "$BASE/shortlists/$SL_B1/items")
main_of < "$J/sl_409" > "$J/sl_409_main"
check "Pod B shortlist add without ack: 409 needs_acknowledgement, 0 items" "409 1 0" "$SL409 $(grep -c 'data-code="needs_acknowledgement"' "$J/sl_409_main") $(sql "select count(*) from shortlist_items where shortlist_id = '$SL_B1'")"
check "Pod B shortlist add with ack: 303, 1 item, 1 ack row" "303 1 1" "$(code -b "$J/pb" -d "candidate_id=$C2" -d 'acknowledge=yes' --data-urlencode "ack_reason=$REASON" "$BASE/shortlists/$SL_B1/items") $(sql "select count(*) from shortlist_items where shortlist_id = '$SL_B1'") $(sql "select count(*) from submittal_acknowledgements where candidate_id = '$C2' and action = 'shortlist_add'")"
check "Pod B second shortlist add covered (Q2): 303, still 1 ack row" "303 1" "$(code -b "$J/pb" -d "candidate_id=$C2" "$BASE/shortlists/$SL_B2/items") $(sql "select count(*) from submittal_acknowledgements where candidate_id = '$C2'")"

echo "== 4. Placed wins over soft lock (AC-18-05)"
check "Pod A places C1: 303" 303 "$(code -b "$J/pa" -d 'start_date=2027-01-04' "$BASE/candidates/$C1/hires")"
ACK_BEFORE=$(sql "select count(*) from submittal_acknowledgements where candidate_id = '$C1'")
P409=$(curl -s -b "$J/pb" -o "$J/placed_409" -w '%{http_code}' -d 'acknowledge=yes' --data-urlencode "ack_reason=$REASON" "$BASE/candidates/$C1/contact")
check "Pod B Log contact on placed C1 with ack: 409 placed, no new ack row" "409 1 0 $ACK_BEFORE" "$P409 $(grep -c 'Placed by another pod' "$J/placed_409") $(grep -c 'needs_acknowledgement' "$J/placed_409") $(sql "select count(*) from submittal_acknowledgements where candidate_id = '$C1'")"

echo "== 5. Carbon Bank unaffected (AC-18-11)"
CB_CID=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' order by full_name limit 1")
shortlist hr "Proof 18 CB"; SL_CB=$SL
check "Carbon Bank Log contact (recruiter + HR exec) and shortlist add: 303 303 303" "303 303 303 0" "$(code -b "$J/cb" -X POST "$BASE/candidates/$CB_CID/contact") $(code -b "$J/hr" -X POST "$BASE/candidates/$CB_CID/contact") $(code -b "$J/hr" -d "candidate_id=$CB_CID" "$BASE/shortlists/$SL_CB/items") $(sql "select count(*) from submittal_acknowledgements where tenant_id = 'carbon_bank'")"

echo "== 6. Anonymity grep (AC-18-06)"
curl -s -b "$J/pb" "$BASE/events/recent?all=1" > "$J/pb_console"
for f in "$J/pb_prof" "$J/pb_pool" "$J/pb_409" "$J/pb_picker" "$J/sl_409_main" "$J/pb_console"; do
  check "no pod-a / Pod A in $(basename "$f")" 0 "$(grep -ciE '\bpod[ -]?a\b' "$f")"
done

echo "== 7. RLS and role grants (AC-18-07)"
RLS_RES=$(docker compose exec -T app python - <<'PY'
import psycopg
from psycopg import errors
from app import settings

def ok():
    with psycopg.connect(settings.app_dsn()) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.tenant_id', 'silico', true), set_config('app.pod_id', 'pod-c', true), set_config('app.role', 'recruiter', true)")
            pod_c = conn.execute("select count(*) from submittal_acknowledgements").fetchone()[0]
        with conn.transaction():
            no_tenant = conn.execute("select count(*) from submittal_acknowledgements").fetchone()[0]
        upd_denied = del_denied = False
        try:
            with conn.transaction():
                conn.execute("select set_config('app.tenant_id', 'silico', true), set_config('app.pod_id', 'pod-b', true), set_config('app.role', 'recruiter', true)")
                conn.execute("update submittal_acknowledgements set reason = repeat('x', 25)")
        except errors.InsufficientPrivilege:
            upd_denied = True
        try:
            with conn.transaction():
                conn.execute("select set_config('app.tenant_id', 'silico', true), set_config('app.pod_id', 'pod-b', true), set_config('app.role', 'recruiter', true)")
                conn.execute("delete from submittal_acknowledgements")
        except errors.InsufficientPrivilege:
            del_denied = True
    guest_denied = masker_denied = False
    for dsn, name in ((settings.guest_dsn(), "guest"), (settings.masker_dsn(), "masker")):
        with psycopg.connect(dsn) as conn:
            try:
                with conn.transaction():
                    conn.execute("select count(*) from submittal_acknowledgements")
            except errors.InsufficientPrivilege:
                if name == "guest": guest_denied = True
                else: masker_denied = True
    print(f"{pod_c} {no_tenant} {int(upd_denied)} {int(del_denied)} {int(guest_denied)} {int(masker_denied)}")

ok()
PY
)
check "RLS & grants (pod_c=0, no_tenant=0, upd/del/guest/masker denied)" "0 0 1 1 1 1" "$RLS_RES"

echo "== 8. /impact pitch tile (AC-18-09)"
curl -s -b "$J/pa" "$BASE/impact" > "$J/impact_si"
curl -s -b "$J/cb" "$BASE/impact" > "$J/impact_cb"
EXP_ACK=$(sql "select count(*) from events where tenant_id = 'silico' and event_name = 'submittal_collision_acknowledged' and id > coalesce((select max(id) from events where tenant_id = 'silico' and event_name = 'demo_reset'), 0)")
EXP_BLK=$(sql "select count(*) from events where tenant_id = 'silico' and event_name = 'submittal_collision_blocked' and id > coalesce((select max(id) from events where tenant_id = 'silico' and event_name = 'demo_reset'), 0)")
check "Silico /impact pitch counts match SQL ($EXP_ACK acknowledged, $EXP_BLK blocked)" "$EXP_ACK $EXP_BLK" "$(impact_raw "$J/impact_si" pitch.acknowledged) $(impact_raw "$J/impact_si" pitch.blocked)"
check "Carbon Bank /impact has no pitch tile" 0 "$(grep -c 'data-tile="pitch"' "$J/impact_cb")"

echo "== 9. PII scan over DB and container logs (AC-18-10)"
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

echo "== 10. Reset the demo database"
reset >/dev/null
echo "PROOF-18: $PASSES PASS / $FAILS FAIL"
if [ "$FAILS" -eq 0 ]; then
  echo "PROOF-18 live checks: ALL PASS"
  exit 0
else
  echo "PROOF-18 live checks: $FAILS FAILED"
  exit 1
fi
