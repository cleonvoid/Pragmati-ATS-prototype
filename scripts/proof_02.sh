#!/usr/bin/env bash
# PROOF-02: real calls against the running stack (app + sims + worker + db), for the PLAN-02 PROOF log.
# Run on the host after `scripts/fullapp_up.sh`:   scripts/proof_02.sh
#
# It runs `app.seed --reset-hires` before and after (never a hand-deleted row). That wipes the hires and the simulator's
# received hires and puts the payroll lock back to `auto`; imports and events stay. Do not run it while someone is
# using the Hires page. It prints counts, ids and status codes only, never a name, email, phone or national ID.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000
SIM=http://localhost:8001/sim/peoplecore
J=$(mktemp -d)
trap 'rm -rf "$J"' EXIT
FAILS=0

reset() { docker compose exec -T app python -m app.seed --reset-hires | tail -1; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -tAc "$1"; }
login() { curl -s -c "$J/$1" -o /dev/null -d "persona=$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
check() { # check "what" expected actual
  if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS + 1)); fi
}
json() { python3 -c "import sys, json; print(json.load(sys.stdin).get('$1'))"; }
status_of() { curl -s -b "$J/$1" "$BASE/v1/hires/$2" | json status; }
wait_status() { # wait_status <jar> <hire> <status> <seconds>: poll /v1/hires until the status is reached
  local s=""
  for _ in $(seq 1 $(($4 * 2))); do
    s=$(status_of "$1" "$2"); [ "$s" == "$3" ] && break; sleep 0.5
  done
  echo "$s"
}
# The seeded hires, by their case in the seed file (the national ID only goes into this SQL, never to the screen).
seeded_hire() { # valid | bad_cccd_11_digits | payroll_lock_demo
  local nid; nid=$(python3 -c "
import json, sys
print(next(h['national_id'] for h in json.load(open('fixtures/seed/carbon_bank.json'))['hires'] if h['case'] == sys.argv[1]))" "$1")
  sql "select id from hires where national_id = '$nid'"
}
fields() { # fields <hire> -> the form body that confirms it as it was seeded (a POST body, never an address)
  sql "select 'national_id=' || national_id || '&branch_code=' || branch_code || '&start_date=' || start_date from hires where id = '$1'"
}
set_lock() { check "lock $1" 303 "$(code -b "$J/cb" -d "mode=$1" "$SIM/lock")"; }
hire_events() { sql "select string_agg(event_name, ' > ' order by id) from events where properties->>'hire_id' = '$1'"; }
sim_records() { sql "select count(*) from sim_peoplecore_workers where hire_ref::text = '$1'"; }

echo "== 0. reset before (hires only), then sign in"; reset
login cb cb_recruiter; login hr cb_hr_exec; login a silico_pod_a
check "lock is auto after the reset" auto "$(sql "select value #>> '{}' from sim_settings where key = 'payroll_lock_override'")"
check "3 seeded hires, all accepted" "accepted 3" "$(sql "select status || ' ' || count(*) from hires group by status")"
VALID=$(seeded_hire valid); BAD=$(seeded_hire bad_cccd_11_digits); LOCKED=$(seeded_hire payroll_lock_demo)

echo "== 1. A valid hire goes out by itself (AC-02-01, 02, 03)"
check "Confirm the valid hire" 200 "$(code -b "$J/cb" -d "$(fields "$VALID")" "$BASE/hires/$VALID/confirm")"
check "it reaches sent" sent "$(wait_status cb "$VALID" sent 20)"
check "GET /v1/hires: outbox done, one attempt" "done 1" "$(curl -s -b "$J/cb" "$BASE/v1/hires/$VALID" | python3 -c "import sys, json; j = json.load(sys.stdin); print(j['outbox_status'], j['attempts'])")"
check "exactly one PeopleCore record" 1 "$(sim_records "$VALID")"
check "events in order" "hire_validated > handoff_sent" "$(hire_events "$VALID")"
check "/v1/hires has five keys and no name or ID" "attempts hire_id outbox_status reason status" "$(curl -s -b "$J/cb" "$BASE/v1/hires/$VALID" | python3 -c "import sys, json; print(' '.join(sorted(json.load(sys.stdin))))")"

echo "== 2. A bad national ID is rejected and never reaches the outbox (AC-02-05)"
body=$(curl -s -b "$J/cb" -d "$(fields "$BAD")" "$BASE/hires/$BAD/confirm")
check "message says what is wrong" 1 "$(grep -c 'National ID must be 12 digits' <<<"$body")"
check "the message does not echo the typed ID" 0 "$(grep -c "class=\"error\">[^<]*$(sql "select national_id from hires where id = '$BAD'")" <<<"$body")"
check "hire is rejected" rejected "$(status_of cb "$BAD")"
check "no outbox row" 0 "$(sql "select count(*) from outbox where payload->>'hire_id' = '$BAD'")"
check "Retry on a rejected hire" 409 "$(code -b "$J/cb" -X POST "$BASE/hires/$BAD/retry")"
check "Retry on a sent hire" 409 "$(code -b "$J/cb" -X POST "$BASE/hires/$VALID/retry")"
check "Cancel the rejected hire" 200 "$(code -b "$J/cb" -X POST "$BASE/hires/$BAD/cancel")"
check "it is cancelled" cancelled "$(status_of cb "$BAD")"
check "Cancel on a sent hire" 409 "$(code -b "$J/cb" -X POST "$BASE/hires/$VALID/cancel")"

echo "== 3. Payroll lock: held, then released by itself (AC-02-04, 21)"
set_lock on
check "Confirm the lock-demo hire" 200 "$(code -b "$J/cb" -d "$(fields "$LOCKED")" "$BASE/hires/$LOCKED/confirm")"
check "it is held" held "$(wait_status cb "$LOCKED" held 20)"
sleep 6   # a few HELD_RETRY_SECONDS rechecks
check "still held, no try counted, outbox held" "held held 0" "$(curl -s -b "$J/cb" "$BASE/v1/hires/$LOCKED" | python3 -c "import sys, json; j = json.load(sys.stdin); print(j['status'], j['outbox_status'], j['attempts'])")"
check "nothing written to PeopleCore while locked" 0 "$(sim_records "$LOCKED")"
check "the page says why, in the client's words" 1 "$(curl -s -b "$J/cb" "$BASE/hires" | grep -c 'Waiting for the payroll lock to lift')"
check "directory reads still work while locked" 200 "$(code -H "Authorization: Bearer $(docker compose exec -T sims printenv PEOPLECORE_API_KEY | tr -d '\r\n')" -H 'Content-Type: application/json' -d '{"national_id":"000000000000","branch_code":"CB-HN-01","hire_ref":""}' "$SIM/api/directory/check")"
set_lock off
T0=$(date +%s)
check "released: sent" sent "$(wait_status cb "$LOCKED" sent 10)"
check "sent within 5 s of the lock lifting (+1 s for this script's own polling)" yes "$([ $(($(date +%s) - T0)) -le 6 ] && echo yes || echo no)"
check "one PeopleCore record, one try" "1 1" "$(sim_records "$LOCKED") $(curl -s -b "$J/cb" "$BASE/v1/hires/$LOCKED" | json attempts)"
check "events: held once, then released and sent" "hire_validated > handoff_held > handoff_released > handoff_sent" "$(hire_events "$LOCKED")"

echo "== 4. The simulator's own doors (AC-02-06)"
check "API with no key" 401 "$(code "$SIM/api/lock")"
check "API with a wrong key" 401 "$(code -H 'Authorization: Bearer wrong' "$SIM/api/lock")"
check "hand-off with no key" 401 "$(code -X POST -H 'Content-Type: application/json' -d '{}' "$SIM/api/hires")"
check "page with no persona cookie" 401 "$(code "$SIM")"
check "toggle with no persona cookie" 401 "$(code -d mode=on "$SIM/lock")"
check "toggle with a bad mode" 422 "$(code -b "$J/cb" -d mode=maybe "$SIM/lock")"
check "the received-hires list masks IDs" 0 "$(curl -s -b "$J/cb" "$SIM" | grep -cE '[0-9]{12}')"

echo "== 5. Break it (AC-02-10, 11)"
echo "  no cookie on every row-02 route:"
check "GET /hires" 401 "$(code "$BASE/hires")"
check "GET /hires/{id}/status" 401 "$(code "$BASE/hires/$VALID/status")"
check "POST confirm" 401 "$(code -X POST "$BASE/hires/$VALID/confirm")"
check "POST retry" 401 "$(code -X POST "$BASE/hires/$VALID/retry")"
check "POST cancel" 401 "$(code -X POST "$BASE/hires/$VALID/cancel")"
check "POST /candidates/{id}/hires" 401 "$(code -X POST "$BASE/candidates/$(sql "select candidate_id from hires where id = '$VALID'")/hires")"
check "GET /v1/hires/{id}" 401 "$(code "$BASE/v1/hires/$VALID")"
echo "  Silico Pod A against a Carbon Bank hire:"
check "GET /v1/hires/{id}" 404 "$(code -b "$J/a" "$BASE/v1/hires/$VALID")"
# Row 02 had no Silico /hires page (404); SPEC-03 FR-03-05 turns it on, so it answers 200 and must not list this hire.
check "GET /hires (Silico's own page)" 200 "$(code -b "$J/a" "$BASE/hires")"
check "the Silico Hires page does not list it" 0 "$(curl -s -b "$J/a" "$BASE/hires" | grep -c "$VALID")"
check "GET /hires/{id}/status" 404 "$(code -b "$J/a" "$BASE/hires/$VALID/status")"
check "POST retry" 404 "$(code -b "$J/a" -X POST "$BASE/hires/$VALID/retry")"
check "POST cancel" 404 "$(code -b "$J/a" -X POST "$BASE/hires/$VALID/cancel")"
echo "  the exec_band_L9 candidate's hire (inserted here as the DB admin; the reset below removes it):"
L9=$(sql "select id from candidates where confidentiality_tier = 'exec_band_L9'")
L9HIRE=$(sql "insert into hires (tenant_id, pod_id, candidate_id, national_id, branch_code, start_date, status) values ('carbon_bank', 'cb-ta', '$L9', '999000000001', 'CB-HN-01', current_date + 7, 'accepted') returning id" | head -1)
check "recruiter: GET /v1/hires/{id}" 404 "$(code -b "$J/cb" "$BASE/v1/hires/$L9HIRE")"
check "recruiter: the Hires page does not list it" 0 "$(curl -s -b "$J/cb" "$BASE/hires" | grep -c "$L9HIRE")"
check "recruiter: POST confirm" 404 "$(code -b "$J/cb" -d 'national_id=999000000001&branch_code=CB-HN-01&start_date=2030-01-01' "$BASE/hires/$L9HIRE/confirm")"
check "HR exec: GET /v1/hires/{id}" 200 "$(code -b "$J/hr" "$BASE/v1/hires/$L9HIRE")"
check "unknown hire id" 404 "$(code -b "$J/cb" "$BASE/v1/hires/00000000-0000-0000-0000-000000000000")"
check "a bad start date is refused and saves nothing" 422 "$(code -b "$J/cb" -d "national_id=999000000003&branch_code=CB-HN-01&start_date=tomorrow" "$BASE/hires/$LOCKED/confirm")"

echo "== 6. No personal data in events, the outbox or the logs (AC-02-10)"
docker compose exec -T app python - <<'PY'
import sys
sys.path[:0] = ["/code", "/code/tests"]
import psycopg
import pii_scan
from app import settings

with psycopg.connect(settings.admin_dsn()) as conn:
    hits = pii_scan.find_pii(conn)
    events = conn.execute("select count(*) from events").fetchone()[0]
    outbox = conn.execute("select count(*) from outbox").fetchone()[0]
print(f"  scanned {events} events and {outbox} outbox rows against every name, email, phone and national ID in the DB "
      f"(including the clinic sheet's): {len(hits)} found")
sys.exit(1 if hits else 0)
PY
[ $? -eq 0 ] || FAILS=$((FAILS + 1))
docker compose logs --no-color app sims worker db | docker compose exec -T app python tests/scan_logs.py | sed 's/^/  /'
[ "${PIPESTATUS[1]}" -eq 0 ] || FAILS=$((FAILS + 1))

echo "== 7. reset after (AC-02-18, 32)"
EVENTS_BEFORE=$(sql "select count(*) from events")
reset
check "3 seeded hires, all accepted again" "accepted 3" "$(sql "select status || ' ' || count(*) from hires group by status")"
check "no hire.handoff outbox rows" 0 "$(sql "select count(*) from outbox where kind = 'hire.handoff'")"
check "no hand-off workers in PeopleCore" 0 "$(sql "select count(*) from sim_peoplecore_workers where hire_ref is not null")"
check "lock is auto" auto "$(sql "select value #>> '{}' from sim_settings where key = 'payroll_lock_override'")"
check "one demo_reset added, no event deleted" "$((EVENTS_BEFORE + 1))" "$(sql "select count(*) from events")"
check "the console starts at the reset" demo_reset "$(curl -s -b "$J/cb" "$BASE/events/recent" | grep -o '<strong>[a-z_]*</strong>' | head -1 | sed 's/<[^>]*>//g')"
check "…and 'show all' is offered" 1 "$(curl -s -b "$J/cb" "$BASE/events/recent" | grep -c 'id="console-all"')"
check "…and ?all=1 still shows the older events" yes "$(curl -s -b "$J/cb" "$BASE/events/recent?all=1" | grep -q 'handoff_sent\|import_completed' && echo yes || echo no)"
echo
if [ "$FAILS" -eq 0 ]; then echo "PROOF-02 live checks: ALL PASS"; else echo "PROOF-02 live checks: $FAILS FAILED"; exit 1; fi
