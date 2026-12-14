#!/usr/bin/env bash
# PROOF-03: real calls against the running stack (app + sims + worker + db), for the PLAN-03 PROOF log.
# Run on the host after `scripts/fullapp_up.sh`:   scripts/proof_03.sh
#
# It RESETS the demo database before and after (`app.seed --reset`), as PLAN-01 "Verification plan" decided on Dec 4 and
# PLAN-03 repeats (the Silico reset is parked, so `--reset-hires` is not enough): every live check that writes runs
# between two resets. Do not run it while someone is using the demo data. It leaves the stack freshly seeded.
# It prints counts, ids, status codes and milliseconds only, never a name, email, phone or national ID.
#
# What it does, in one run:
#   1. runs scripts/proof_02.sh (row 02's live checks; Carbon Bank's flow must be unchanged)
#   2. SPEC-03 flows 1-7 and the full bench cycle (roll off, search, place, blocked, roll off, available again)
#   3. a timed loop: 20 placements, each followed by a roll-off, then max / p95 of
#        - the ATS's reply to a roll-off (as the ERP simulator measured it, "202 in N ms"; the target is under 500 ms)
#        - the placement webhook's latency_ms (from the worker's log lines)
#   4. the signature by hand with openssl (the README's example), and the doors that must stay shut
#   5. the personal-data scans (events, outbox, simulator log; the container logs; the simulator page and a console)
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000
ERP=http://localhost:8001/sim/bench-erp
J=$(mktemp -d)
trap 'rm -rf "$J"' EXIT
FAILS=0

reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -tAc "$1"; }
login() { curl -s -c "$J/$1" -o /dev/null -d "persona=$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
check() { # check "what" expected actual
  if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS + 1)); fi
}
json() { python3 -c "import sys, json; print(json.load(sys.stdin).get('$1'))"; }
yesno() { [ "$1" -eq 0 ] && echo yes || echo no; }
status_of() { curl -s -b "$J/$1" "$BASE/v1/hires/$2" | json status; }
wait_status() { # wait_status <jar> <hire> <status> <seconds>: poll /v1/hires until the status is reached
  local s=""
  for _ in $(seq 1 $(($4 * 4))); do
    s=$(status_of "$1" "$2"); [ "$s" == "$3" ] && break; sleep 0.25
  done
  echo "$s"
}
cid_of()  { sql "select candidate_id from candidate_sources where external_ref = '$1' limit 1"; }
hire_of() { sql "select id from hires where candidate_id = '$1' order by created_at desc limit 1"; }
avail()   { sql "select availability from candidates where id = '$1'"; }
wait_avail() { # wait_avail <candidate> <availability> <seconds>
  local a=""
  for _ in $(seq 1 $(($3 * 4))); do a=$(avail "$1"); [ "$a" == "$2" ] && break; sleep 0.25; done
  echo "$a"
}
subs()    { sql "select string_agg(pod_id || ':' || status, ',' order by pod_id) from submittals where candidate_id = '$1'"; }
n_events() { sql "select count(*) from events where event_name = '$1' and properties->>'candidate_id' = '$2'"; }

# A page's <main>, saved to $J/main.html (no header with its persona picker, which lists every pod, and no console).
page_main() { # page_main <jar> <path>
  curl -s -b "$J/$1" "$BASE$2" | python3 -c "
import re, sys
m = re.search(r'<main>(.*?)</main>', sys.stdin.read(), re.S)
print(m.group(1) if m else '')" > "$J/main.html"
}
has() { grep -c -E -e "$1" "$J/main.html"; }   # how many lines of the saved page match (ERE); counts only, never printed text
has_any() { [ "$(has "$1")" -gt 0 ] && echo yes || echo no; }

# A search result for one engineer: "Available from 2026-12-07", "assigned", "placed", or "absent". Never the name.
pool_row() { # pool_row <jar> <candidate> <query terms...>
  local jar=$1 cid=$2; shift 2
  curl -s -b "$J/$jar" -G "$BASE/pool/results" "$@" -o "$J/results.html"
  python3 - "$J/results.html" "$cid" <<'PY'
import re, sys
# Read the result's data-* markers, never its text or layout (a restyle broke the old text match on Dec 5).
page = open(sys.argv[1], encoding="utf-8").read()
m = re.search(r'data-candidate-id="%s"([^>]*)>' % re.escape(sys.argv[2]), page)
if not m:
    print("absent"); sys.exit()
attrs = dict(re.findall(r'data-([a-z-]+)="([^"]*)"', m.group(1)))
availability, since = attrs.get("availability", ""), attrs.get("available-from", "")
print(f"Available from {since}" if availability == "available" and since else (availability or "listed"))
PY
}
wait_pool_row() { # wait_pool_row <jar> <candidate> <seconds> <query terms...>: poll the search until the engineer is in it
  local jar=$1 cid=$2 secs=$3; shift 3
  local r=absent
  for _ in $(seq 1 $((secs * 4))); do r=$(pool_row "$jar" "$cid" "$@"); [ "$r" != absent ] && break; sleep 0.25; done
  echo "$r"
}
GO_SENIOR=(-d skill=Go -d seniority=senior -d availability=available)

# Roll off in the ERP simulator (the real button); the ATS's answer time is what the ERP measured: "202 in N ms".
roll_off() { # roll_off <erp_id>  -> ROLL_CODE (the button's status), ROLL_MS (the ATS's reply time), and a line in the sample file
  local ans re='^202 in ([0-9]+) ms$'
  ROLL_CODE=$(code -b "$J/a" -X POST "$ERP/engineers/$1/roll-off")
  ans=$(sql "select rolloff_answer from sim_bench_engineers where erp_id = '$1'")
  ROLL_MS=""
  if [[ $ans =~ $re ]]; then ROLL_MS=${BASH_REMATCH[1]}; echo "$ROLL_MS" >> "$J/rolloff_ms"; fi
}
place() { # place <jar> <candidate>  -> the status code of Record placement (a start date only)
  code -b "$J/$1" -d "start_date=$START" "$BASE/candidates/$2/hires"
}

START=$(python3 -c "import datetime; print(datetime.date.today() + datetime.timedelta(days=14))")
TODAY_ICT=$(python3 -c "import datetime as d; print(d.datetime.now(d.timezone(d.timedelta(hours=7))).date())")
: > "$J/rolloff_ms"

echo "== 0. reset before, sign in, the starting state"; reset
login cb cb_recruiter; login a silico_pod_a; login b silico_pod_b; login c silico_pod_c
check "40 Silico engineers in the ATS" 40 "$(sql "select count(*) from candidates where tenant_id = 'silico'")"
check "8 available, 32 assigned" "assigned 32 available 8" "$(sql "select string_agg(availability || ' ' || n, ' ' order by availability) from (select availability, count(*) n from candidates where tenant_id = 'silico' group by 1) t")"
check "5 roll-offs scheduled in the ERP" 5 "$(sql "select count(*) from sim_bench_engineers where rolloff_date is not null")"
check "no placement received by the ERP yet" 0 "$(sql "select count(*) from sim_webhook_log")"
check "the Fail toggle is 0" 0 "$(sql "select value #>> '{}' from sim_settings where key = 'bench_fail_next'")"

echo "== 1. proof_02.sh in this run (row 02 live checks: Carbon Bank's hand-off must behave exactly as before)"
scripts/proof_02.sh > "$J/proof_02.out" 2>&1; P2=$?
sed 's/^/    | /' "$J/proof_02.out"
check "proof_02.sh exit status" 0 "$P2"
check "proof_02.sh: its last line says ALL PASS" 1 "$(grep -c 'PROOF-02 live checks: ALL PASS' "$J/proof_02.out")"
echo "  proof_02.sh ran $(grep -c '  PASS' "$J/proof_02.out") passing checks and $(grep -c '  FAIL' "$J/proof_02.out") failing"

echo "== 2. Flow 1 + the bench cycle: Senior Go engineer ERP-ENG-111 (AC-03-01, 02, 20; AC-03-09 roll-off part)"
C111=$(cid_of ERP-ENG-111); SCHEDULED=$(sql "select rolloff_date from sim_bench_engineers where erp_id = 'ERP-ENG-111'")
check "Pod B searches Go / senior / available: 111 is not there (assigned)" absent "$(pool_row b "$C111" "${GO_SENIOR[@]}")"
roll_off ERP-ENG-111
check "Roll off 111: the button answers 303" 303 "$ROLL_CODE"
check "the ATS answered 202 (the ERP's own measure: $ROLL_MS ms)" yes "$([ -n "$ROLL_MS" ] && echo yes || echo no)"
check "Pod B's search shows 111 within 5 s, with the ERP's release date" "Available from $SCHEDULED" "$(wait_pool_row b "$C111" 5 "${GO_SENIOR[@]}")"
check "it is the only result" 1 "$(grep -c 'data-candidate-id' "$J/results.html")"
check "bench_rolloff_received is in the events once, with a latency" "1 1" "$(sql "select count(*) || ' ' || count(*) filter (where properties ? 'latency_ms') from events where event_name = 'bench_rolloff_received' and properties->>'candidate_id' = '$C111'")"
check "the console (Pod C) shows it" 1 "$(curl -s -b "$J/c" "$BASE/events/recent" | grep -c 'bench_rolloff_received')"

echo "  -- Pod A places 111 (the engineer is on the bench, so the client confirmed)"
check "Pod A: Record placement" 303 "$(place a "$C111")"
H111=$(hire_of "$C111")
check "the hire reaches sent" sent "$(wait_status a "$H111" sent 10)"
check "the ERP has one 201 for it" 1 "$(sql "select count(*) from sim_webhook_log where hire_ref::text = '$H111' and status_code = 201")"
check "111 is placed" placed "$(avail "$C111")"
check "Pod B's search (available) no longer lists 111" absent "$(pool_row b "$C111" "${GO_SENIOR[@]}")"
page_main b "/candidates/$C111"
check "Pod B's profile says Placed by another pod" 1 "$(has 'Placed by another pod')"
check "…with no Log contact and no Record placement" "0 0" "$(has 'Log contact') $(has 'Record placement')"
check "…and no pod's name" 0 "$(has 'Pod [ABC]|pod-[abc]')"
page_main a "/candidates/$C111"
check "Pod A's profile says Placed by your pod" 1 "$(has 'Placed by your pod')"

echo "  -- roll off again: the engineer is available again"
roll_off ERP-ENG-111
check "second roll-off: 303, ATS answered 202 ($ROLL_MS ms)" "303 yes" "$ROLL_CODE $([ -n "$ROLL_MS" ] && echo yes || echo no)"
check "Pod B's search lists 111 again, available from today (ICT)" "Available from $TODAY_ICT" "$(wait_pool_row b "$C111" 5 "${GO_SENIOR[@]}")"
check "111 is available in the ATS" available "$(wait_avail "$C111" available 5)"
check "Pod A's placed submittal ended" "ended" "$(sql "select status from submittals where candidate_id = '$C111' and pod_id = 'pod-a'")"
page_main b "/candidates/$C111"
check "Pod B's profile: no longer placed, Log contact is back" "0 1" "$(has 'Placed by another pod') $(has 'Log contact')"

echo "== 3. Flows 2, 3, 6: ERP-ENG-136, active in Pod A and Pod B (AC-03-03, 08, 09)"
C136=$(cid_of ERP-ENG-136)
check "seeded: active in Pod A and Pod B" "pod-a:active,pod-b:active" "$(subs "$C136")"
page_main a "/candidates/$C136"
check "Pod A's form asks for a start date only (no national ID, no branch)" "1 0 0" "$(has 'name="start_date"') $(has 'National ID') $(has 'name="branch_code"')"
check "…and its nav says Placements" Placements "$(curl -s -b "$J/a" "$BASE/hires" | python3 -c 'import re, sys; m = re.search(r"<a [^>]*data-nav=\"hires\"[^>]*>([^<]*)</a>", sys.stdin.read()); print(m.group(1).strip() if m else "absent")')"
out=$(curl -s -o /dev/null -w '%{http_code} %{redirect_url}' -b "$J/a" -d "start_date=$START" "$BASE/candidates/$C136/hires")
check "Pod A: Record placement answers 303 to /hires" "303 $BASE/hires" "$out"
H136=$(hire_of "$C136")
check "same transaction: Pod A placed, Pod B withdrawn, engineer placed" "pod-a:placed,pod-b:withdrawn placed" "$(subs "$C136") $(avail "$C136")"
check "one submittal_withdrawn event" 1 "$(n_events submittal_withdrawn "$C136")"
check "one outbox row for the hire" 1 "$(sql "select count(*) from outbox where kind = 'hire.handoff' and payload->>'hire_id' = '$H136'")"
check "the hire reaches sent" sent "$(wait_status a "$H136" sent 10)"
check "GET /v1/hires: outbox done, one attempt" "done 1" "$(curl -s -b "$J/a" "$BASE/v1/hires/$H136" | python3 -c "import sys, json; j = json.load(sys.stdin); print(j['outbox_status'], j['attempts'])")"
check "the ERP has exactly one record, signature valid" "1 true" "$(sql "select count(*) || ' ' || bool_and(signature_ok) from sim_webhook_log where hire_ref::text = '$H136' and status_code = 201")"
check "webhook_delivered: attempts 1, with a latency_ms" "1 1" "$(sql "select (properties->>'attempts') || ' ' || (properties ? 'latency_ms')::int from events where event_name = 'webhook_delivered' and properties->>'hire_id' = '$H136'")"
page=$(curl -s -b "$J/a" "$ERP")
check "the simulator page lists the hire, and shows no pod name" "1 0" "$(grep -c "$H136" <<<"$page") $(grep -ciE 'pod[ -][abc]' <<<"$page")"

echo "  -- Flow 3: Pod B and Pod C are blocked"
page_main b "/candidates/$C136"
check "Pod B: Placed by another pod, and its submittal was withdrawn" "1 1" "$(has 'Placed by another pod') $(has "Your pod's submittal was withdrawn")"
check "Pod B: no Log contact, no Record placement, no pod name" "0 0 0" "$(has 'Log contact') $(has 'Record placement') $(has 'Pod [ABC]|pod-[abc]')"
page_main c "/candidates/$C136"
check "Pod C: Placed by another pod, nothing was withdrawn for it" "1 0" "$(has 'Placed by another pod') $(has "submittal was withdrawn")"
check "Pod B's direct Log contact POST" 409 "$(code -b "$J/b" -X POST "$BASE/candidates/$C136/contact")"
check "Pod B's direct Record placement POST" 409 "$(place b "$C136")"
check "two submittal_collision_blocked events" 2 "$(n_events submittal_collision_blocked "$C136")"
check "nothing else changed: still one hire, one outbox row" "1 1" "$(sql "select (select count(*) from hires where candidate_id = '$C136') || ' ' || (select count(*) from outbox where payload->>'hire_id' = '$H136')")"

echo "  -- Flow 6: the ERP rolls 136 off, the lock lifts"
roll_off ERP-ENG-136
check "roll-off: 303, ATS answered 202 ($ROLL_MS ms)" "303 yes" "$ROLL_CODE $([ -n "$ROLL_MS" ] && echo yes || echo no)"
check "136 is available again" available "$(wait_avail "$C136" available 5)"
check "Pod A's submittal ended, Pod B's stays withdrawn" "pod-a:ended,pod-b:withdrawn" "$(subs "$C136")"
page_main b "/candidates/$C136"
check "Pod B sees Log contact and Record placement again" "1 yes" "$(has 'Log contact') $(has_any 'Record placement')"
check "Pod B's Log contact works" 303 "$(code -b "$J/b" -X POST "$BASE/candidates/$C136/contact")"

echo "== 4. Flows 4 and 5: the ERP is down (toggle on), ERP-ENG-100; then Retry (AC-03-05, 06, 10)"
check "Fail the next 3 calls" 303 "$(code -b "$J/a" -d mode=on "$ERP/fail-next")"
check "the toggle shows 3" 3 "$(sql "select value #>> '{}' from sim_settings where key = 'bench_fail_next'")"
C100=$(cid_of ERP-ENG-100)
check "Pod A: Record placement" 303 "$(place a "$C100")"
H100=$(hire_of "$C100")
check "three tries, then the hire is failed" failed "$(wait_status a "$H100" failed 15)"
check "outbox dead after 3 attempts" "dead 3" "$(sql "select status || ' ' || attempts from outbox where payload->>'hire_id' = '$H100'")"
check "the hire's reason" retries_exhausted "$(curl -s -b "$J/a" "$BASE/v1/hires/$H100" | json reason)"
check "webhook_alert: attempts 3, retries_exhausted, ids only" "3 retries_exhausted" "$(sql "select (properties->>'attempts') || ' ' || (properties->>'reason') from events where event_name = 'webhook_alert' and properties->>'hire_id' = '$H100'")"
check "the ERP saw three 503s and no record" "503,503,503 0" "$(sql "select string_agg(status_code::text, ',' order by id) || ' ' || count(*) filter (where status_code = 201) from sim_webhook_log where idempotency_key like 'handoff:$H100:%'")"
offsets=$(sql "select string_agg(round(extract(epoch from received_at - first)::numeric, 1)::text, ' ' order by received_at) from (select received_at, min(received_at) over () first from sim_webhook_log where idempotency_key like 'handoff:$H100:%') t")
echo "  the tries reached the ERP at (seconds from the first): $offsets"
check "tries at about 0 s, 1 s and 3 s" yes "$(echo "$offsets" | awk '{print ($2 >= 0.9 && $2 < 2.0 && $3 >= 2.9 && $3 < 4.5) ? "yes" : "no"}')"
check "the toggle ran out" 0 "$(sql "select value #>> '{}' from sim_settings where key = 'bench_fail_next'")"
OB100=$(sql "select id from outbox where payload->>'hire_id' = '$H100'")
docker compose logs --no-color worker > "$J/worker.log"
check "the worker log has a latency_ms for each of the 3 attempts" 3 "$(grep -cE "hire\.handoff $OB100 (failed, will retry|dead) \(attempt [123], http_503, latency_ms=[0-9]+\)" "$J/worker.log")"

echo "  -- Flow 4: Pod B while Pod A's placement is failed (the engineer stays held)"
page_main b "/candidates/$C100"
check "Pod B's profile: Placed by another pod" 1 "$(has 'Placed by another pod')"
check "Pod B can't see the hire: /v1/hires, /hires/{id}/status, retry, cancel" "404 404 404 404" "$(code -b "$J/b" "$BASE/v1/hires/$H100") $(code -b "$J/b" "$BASE/hires/$H100/status") $(code -b "$J/b" -X POST "$BASE/hires/$H100/retry") $(code -b "$J/b" -X POST "$BASE/hires/$H100/cancel")"
check "…and the Placements page doesn't list it" 0 "$(curl -s -b "$J/b" "$BASE/hires" | grep -c "$H100")"
curl -s -b "$J/b" -d "start_date=$START" -o "$J/blocked.html" -w '%{http_code}' "$BASE/candidates/$C100/hires" > "$J/blocked.code"
check "Pod B's Record placement POST" 409 "$(cat "$J/blocked.code")"
check "…the text says In progress in another pod, with no hire id and no pod" "1 0 0" "$(grep -c 'In progress in another pod' "$J/blocked.html") $(grep -c "$H100" "$J/blocked.html") $(grep -ciE 'pod[ -][abc]' "$J/blocked.html")"
check "…and a submittal_collision_blocked event" 1 "$(n_events submittal_collision_blocked "$C100")"
console=$(curl -s -b "$J/b" "$BASE/events/recent?all=1")
check "Pod B's console shows neither Pod A's hire id nor pod-a" "0 0" "$(grep -c "$H100" <<<"$console") $(grep -c 'pod-a' <<<"$console")"

echo "  -- Flow 5: the ERP is back, Pod A presses Retry"
check "Retry" 200 "$(code -b "$J/a" -X POST "$BASE/hires/$H100/retry")"
check "the hire reaches sent" sent "$(wait_status a "$H100" sent 10)"
check "the ERP has exactly one record for it" 1 "$(sql "select count(*) from sim_webhook_log where hire_ref::text = '$H100' and status_code = 201")"
check "one webhook_delivered, attempts 1" "1 1" "$(sql "select count(*) || ' ' || max(properties->>'attempts') from events where event_name = 'webhook_delivered' and properties->>'hire_id' = '$H100'")"
check "events for the hire, in order" "webhook_alert > hire_retried > webhook_delivered" "$(sql "select string_agg(event_name, ' > ' order by id) from events where properties->>'hire_id' = '$H100' and event_name in ('webhook_alert', 'hire_retried', 'webhook_delivered')")"

echo "== 5. Flow 7: Cancel lifts the lock, ERP-ENG-102 (AC-03-12)"
C102=$(cid_of ERP-ENG-102)
check "seeded: active in Pod C" pod-c:active "$(subs "$C102")"
check "Fail the next 3 calls" 303 "$(code -b "$J/a" -d mode=on "$ERP/fail-next")"
check "Pod A: Record placement" 303 "$(place a "$C102")"
H102=$(hire_of "$C102")
check "the hire fails after three tries" failed "$(wait_status a "$H102" failed 15)"
check "while failed, the engineer is still placed, and Pod B's Log contact is refused" "placed 409" "$(avail "$C102") $(code -b "$J/b" -X POST "$BASE/candidates/$C102/contact")"
check "Pod A: Cancel" 200 "$(code -b "$J/a" -X POST "$BASE/hires/$H102/cancel")"
check "the hire is cancelled" cancelled "$(status_of a "$H102")"
check "the engineer is back to what it was, and Pod A's placed submittal is withdrawn" "available pod-a:withdrawn" "$(avail "$C102") $(sql "select pod_id || ':' || status from submittals where candidate_id = '$C102' and pod_id = 'pod-a'")"
check "Pod B's Log contact works again" 303 "$(code -b "$J/b" -X POST "$BASE/candidates/$C102/contact")"
check "the toggle ran out" 0 "$(sql "select value #>> '{}' from sim_settings where key = 'bench_fail_next'")"

echo "== 6. Timed loop: 20 placements, each followed by a roll-off (AC-03-14, 19)"
LOOP_FAIL=0
for i in $(seq 1 20); do
  erp="ERP-ENG-$((104 + (i - 1) % 4))"; c=$(cid_of "$erp")
  [ "$(place a "$c")" == 303 ] || LOOP_FAIL=$((LOOP_FAIL + 1))
  h=$(hire_of "$c")
  [ "$(wait_status a "$h" sent 10)" == sent ] || LOOP_FAIL=$((LOOP_FAIL + 1))
  roll_off "$erp"; { [ "$ROLL_CODE" == 303 ] && [ -n "$ROLL_MS" ]; } || LOOP_FAIL=$((LOOP_FAIL + 1))
  [ "$(wait_avail "$c" available 5)" == available ] || LOOP_FAIL=$((LOOP_FAIL + 1))
done
check "20 times: placed, sent, rolled off and available again, with no step failing" 0 "$LOOP_FAIL"
check "the ERP holds 23 records: 111, 136, 100 (after Retry) and the loop's 20" 23 "$(sql "select count(*) from sim_webhook_log where status_code = 201")"

echo "== 7. The numbers (nearest-rank percentiles; every roll-off and every delivered placement in this run)"
summary() { # summary <file> <which: max|p95> <limit ms>  ->  n min median p95 max within-limit(yes|no)
  python3 - "$@" <<'PY'
import math, statistics, sys
xs = sorted(float(x) for x in open(sys.argv[1]).read().split())
if not xs:
    print("0 0 0 0 0 no"); sys.exit()
p95 = xs[math.ceil(0.95 * len(xs)) - 1]
value = xs[-1] if sys.argv[2] == "max" else p95
print(len(xs), f"{xs[0]:g}", f"{statistics.median(xs):g}", f"{p95:g}", f"{xs[-1]:g}", "yes" if value < float(sys.argv[3]) else "no")
PY
}
read -r n lo med p95 hi ok <<<"$(summary "$J/rolloff_ms" max 500)"
echo "  inbound roll-off, the ATS's reply (202) as the ERP measured it: n=$n min=$lo median=$med p95=$p95 MAX=$hi ms"
check "at least 10 roll-offs timed" yes "$([ "$n" -ge 10 ] && echo yes || echo no)"
check "every reply under 500 ms (Week 2 risk R6; max $hi ms)" yes "$ok"

docker compose logs --no-color worker > "$J/worker.log"
OBIDS=$(sql "select id from outbox where tenant_id = 'silico' and kind = 'hire.handoff'" | paste -sd'|' -)
grep -E "hire\.handoff ($OBIDS) done \(attempt [0-9]+, latency_ms=[0-9]+\)" "$J/worker.log" | sed -E 's/.*latency_ms=([0-9]+)\).*/\1/' > "$J/webhook_ms"
read -r n lo med p95 hi ok <<<"$(summary "$J/webhook_ms" p95 500)"
echo "  outbound placement webhook, latency_ms per delivered attempt (worker log): n=$n min=$lo median=$med p95=$p95 MAX=$hi ms"
check "at least 10 deliveries measured" yes "$([ "$n" -ge 10 ] && echo yes || echo no)"
check "p95 under 500 ms (the handout's target; max $hi ms is reported, not gated)" yes "$ok"
check "one worker log line per delivery = one webhook_delivered event" "$n" "$(sql "select count(*) from events where event_name = 'webhook_delivered'")"
DELIVERED=$n
# AC-03-19 says every attempt: the delivered ones above, plus the failed ones of Flows 4 and 7 (3 tries each, retried or dead).
grep -E "hire\.handoff ($OBIDS) (done|failed, will retry|dead) \(attempt [0-9]+(, [A-Za-z0-9_]+)?, latency_ms=[0-9]+\)" "$J/worker.log" | sed -E 's/.*latency_ms=([0-9]+)\).*/\1/' > "$J/attempt_ms"
read -r n lo med p95 hi ok <<<"$(summary "$J/attempt_ms" p95 500)"
echo "  outbound placement webhook, EVERY attempt (delivered and failed): n=$n min=$lo median=$med p95=$p95 MAX=$hi ms"
check "every attempt has a latency_ms: $DELIVERED deliveries + 6 failed attempts" "$((DELIVERED + 6))" "$n"
check "p95 of every attempt under 500 ms" yes "$ok"
sql "select (properties->>'latency_ms')::int from events where event_name = 'bench_rolloff_received' and properties ? 'latency_ms'" > "$J/lag_ms"
read -r n lo med p95 hi ok <<<"$(summary "$J/lag_ms" max 5000)"
echo "  roll-off to searchable, the worker's own measure (bench_rolloff_received.latency_ms): n=$n min=$lo median=$med p95=$p95 MAX=$hi ms"
check "every roll-off reached the search within 5 s (AC-03-01)" yes "$ok"

echo "== 8. The signature by hand, and the doors that stay shut (AC-03-02, 16; README's openssl example)"
EV_SECRET=$(docker compose exec -T app printenv BENCH_ERP_EVENTS_SECRET | tr -d '\r\n')
WH_SECRET=$(docker compose exec -T app printenv BENCH_ERP_WEBHOOK_SECRET | tr -d '\r\n')
sign() { # sign <secret> <timestamp> <key> <body>   (the same four lines as the README)
  printf 'sha256=%s' "$(printf '%s.%s.%s' "$2" "$3" "$4" | openssl dgst -sha256 -hmac "$1" -r | cut -d' ' -f1)"
}
post_event() { # post_event <timestamp> <key> <signature> <body>  -> "<status> <error or status field>"
  curl -s -o "$J/ev.out" -w '%{http_code}' -H "X-Pragmati-Timestamp: $1" -H "X-Pragmati-Signature: $3" -H "Idempotency-Key: $2" \
       -H 'Content-Type: application/json' --data-binary "$4" "$BASE/v1/erp/events"
  echo " $(python3 -c "import json; j = json.load(open('$J/ev.out')); print(j.get('status') or j.get('error'))")"
}
C137=$(cid_of ERP-ENG-137); RELEASE=$(python3 -c "import datetime; print(datetime.date.today() + datetime.timedelta(days=2))")
KEY=$(python3 -c "import uuid; print(uuid.uuid4())"); TS=$(date +%s)
BODY="{\"type\":\"engineer.rolled_off\",\"erp_id\":\"ERP-ENG-137\",\"release_date\":\"$RELEASE\"}"
SIG=$(sign "$EV_SECRET" "$TS" "$KEY" "$BODY")
check "signed by hand with openssl: 202 accepted" "202 accepted" "$(post_event "$TS" "$KEY" "$SIG" "$BODY")"
check "…and the engineer is available from that date within 5 s" "available $RELEASE" "$(wait_avail "$C137" available 5) $(sql "select available_from from candidates where id = '$C137'")"
check "the same event again: duplicate" "202 duplicate" "$(post_event "$TS" "$KEY" "$SIG" "$BODY")"
check "one bench_rolloff_received for it" 1 "$(n_events bench_rolloff_received "$C137")"
check "same signature, another key" "401 bad_signature" "$(post_event "$TS" "$(python3 -c "import uuid; print(uuid.uuid4())")" "$SIG" "$BODY")"
check "same signature, another body" "401 bad_signature" "$(post_event "$TS" "$KEY" "$SIG" "${BODY/137/138}")"
OLD=$((TS - 301)); KEY2=$(python3 -c "import uuid; print(uuid.uuid4())")
check "signed correctly but 301 s old" "401 clock_skew" "$(post_event "$OLD" "$KEY2" "$(sign "$EV_SECRET" "$OLD" "$KEY2" "$BODY")" "$BODY")"
check "signed with the other direction's secret" "401 bad_signature" "$(post_event "$TS" "$KEY2" "$(sign "$WH_SECRET" "$TS" "$KEY2" "$BODY")" "$BODY")"
check "no signature headers at all" "401 bad_signature" "$(curl -s -o "$J/ev.out" -w '%{http_code}' -d "$BODY" "$BASE/v1/erp/events") $(json error < "$J/ev.out")"
BAD="{\"type\":\"engineer.rolled_off\",\"erp_id\":\"not an id\",\"release_date\":\"$RELEASE\"}"
check "signed, but erp_id is not an id: 422, and the value is not echoed" "422 invalid_event 0" "$(post_event "$TS" "$KEY2" "$(sign "$EV_SECRET" "$TS" "$KEY2" "$BAD")" "$BAD") $(grep -c 'not an id' "$J/ev.out")"
KEY3=$(python3 -c "import uuid; print(uuid.uuid4())"); UNKNOWN="{\"type\":\"engineer.rolled_off\",\"erp_id\":\"ERP-ENG-999\",\"release_date\":\"$RELEASE\"}"
check "an engineer the ATS doesn't know: 202, and nothing changes" "202 accepted" "$(post_event "$TS" "$KEY3" "$(sign "$EV_SECRET" "$TS" "$KEY3" "$UNKNOWN")" "$UNKNOWN")"

echo "== 9. Break it (AC-03-10, 13, 16)"
echo "  no cookie:"
check "GET /hires" 401 "$(code "$BASE/hires")"
check "GET /v1/hires/{id}" 401 "$(code "$BASE/v1/hires/$H136")"
check "POST Record placement" 401 "$(code -d "start_date=$START" "$BASE/candidates/$C136/hires")"
check "POST retry / cancel" "401 401" "$(code -X POST "$BASE/hires/$H136/retry") $(code -X POST "$BASE/hires/$H136/cancel")"
check "the simulator page and its toggle" "401 401" "$(code "$ERP") $(code -d mode=on "$ERP/fail-next")"
echo "  Pod B on Pod A's sent hire (136):"
check "GET /v1/hires, /hires/{id}/status, retry, cancel" "404 404 404 404" "$(code -b "$J/b" "$BASE/v1/hires/$H136") $(code -b "$J/b" "$BASE/hires/$H136/status") $(code -b "$J/b" -X POST "$BASE/hires/$H136/retry") $(code -b "$J/b" -X POST "$BASE/hires/$H136/cancel")"
check "Pod B's Placements page doesn't list it" 0 "$(curl -s -b "$J/b" "$BASE/hires" | grep -c "$H136")"
echo "  the Carbon Bank recruiter on Silico's data:"
check "Silico's engineer profile" 404 "$(code -b "$J/cb" "$BASE/candidates/$C136")"
check "Silico's hire: /v1/hires, status, retry, cancel" "404 404 404 404" "$(code -b "$J/cb" "$BASE/v1/hires/$H136") $(code -b "$J/cb" "$BASE/hires/$H136/status") $(code -b "$J/cb" -X POST "$BASE/hires/$H136/retry") $(code -b "$J/cb" -X POST "$BASE/hires/$H136/cancel")"
check "Record placement on a Silico engineer" 404 "$(code -b "$J/cb" -d "national_id=999000000009&branch_code=CB-HN-01&start_date=$START" "$BASE/candidates/$C136/hires")"
check "the Hires page lists none of Silico's hires" 0 "$(curl -s -b "$J/cb" "$BASE/hires" | grep -c -e "$H136" -e "$H100")"
echo "  the simulator's placement API:"
PB="{\"type\":\"placement.confirmed\",\"hire_ref\":\"$H136\",\"candidate_id\":\"$C136\",\"erp_id\":\"ERP-ENG-136\",\"pod_id\":\"pod-a\",\"start_date\":\"$START\"}"
check "unsigned placement" 401 "$(code -H 'Content-Type: application/json' --data-binary "$PB" "$ERP/api/placements")"
check "placement signed with the roll-off secret" 401 "$(code -H "X-Pragmati-Timestamp: $TS" -H "X-Pragmati-Signature: $(sign "$EV_SECRET" "$TS" "k-1" "$PB")" -H 'Idempotency-Key: k-1' -H 'Content-Type: application/json' --data-binary "$PB" "$ERP/api/placements")"

echo "== 10. No personal data anywhere (AC-03-14)"
docker compose exec -T app python - <<'PY'
import sys
sys.path[:0] = ["/code", "/code/tests"]
import psycopg
import pii_scan
from app import settings

with psycopg.connect(settings.admin_dsn()) as conn:
    hits = pii_scan.find_pii(conn)
    counts = {t: conn.execute(f"select count(*) from {t}").fetchone()[0] for t in ("events", "outbox", "sim_webhook_log")}
print(f"  scanned {counts['events']} events, {counts['outbox']} outbox rows and {counts['sim_webhook_log']} simulator log rows "
      f"against every name, email, phone and national ID in the DB: {len(hits)} found")
sys.exit(1 if hits else 0)
PY
[ $? -eq 0 ] || FAILS=$((FAILS + 1))
docker compose logs --no-color app sims worker db | docker compose exec -T app python tests/scan_logs.py | sed 's/^/  logs: /'
[ "${PIPESTATUS[1]}" -eq 0 ] || FAILS=$((FAILS + 1))
# What an outside system's page and the console show must hold no personal data. The Placements page is the control:
# it shows a pod its own hires by name (that is its job), so the scan must find those, or a clean result means nothing.
scan_page() { # scan_page <label> <expected: clean|names>  (the page text on stdin)
  local out; out=$(docker compose exec -T app python tests/scan_logs.py); local st=$?
  echo "  $1: $out"
  if [ "$2" == clean ]; then check "$1 holds no personal data" 0 "$st"; else check "$1 does show names, and the scan sees them (the control)" 1 "$st"; fi
}
# Not "curl | scan_page": the last part of a pipeline runs in a subshell, so a FAIL there never reached FAILS (B-29).
scan_page "the ERP simulator page" clean < <(curl -s -b "$J/a" "$ERP")
scan_page "Pod B's event console" clean < <(curl -s -b "$J/b" "$BASE/events/recent?all=1")
scan_page "Pod A's event console" clean < <(curl -s -b "$J/a" "$BASE/events/recent?all=1")
scan_page "Pod A's Placements page" names < <(curl -s -b "$J/a" "$BASE/hires")

echo "== 11. reset after: the stack is left freshly seeded"
reset
check "no outbox rows, no events, no ERP log" "0 0 0" "$(sql "select (select count(*) from outbox) || ' ' || (select count(*) from events) || ' ' || (select count(*) from sim_webhook_log)")"
check "the Silico seed again: 8 available, 32 assigned" "assigned 32 available 8" "$(sql "select string_agg(availability || ' ' || n, ' ' order by availability) from (select availability, count(*) n from candidates where tenant_id = 'silico' group by 1) t")"
check "5 roll-offs scheduled, none sent" "5 0" "$(sql "select count(*) filter (where rolloff_date is not null) || ' ' || count(*) filter (where rolled_off) from sim_bench_engineers")"
check "only the 3 seeded Carbon Bank hires, accepted" "carbon_bank accepted 3" "$(sql "select tenant_id || ' ' || status || ' ' || n from (select tenant_id, status, count(*) n from hires group by tenant_id, status) t")"
check "6 seeded submittals, all active" "active 6" "$(sql "select status || ' ' || count(*) from submittals group by status")"
check "the lock is auto and the Fail toggle is 0" "auto 0" "$(sql "select (select value #>> '{}' from sim_settings where key = 'payroll_lock_override') || ' ' || (select value #>> '{}' from sim_settings where key = 'bench_fail_next')")"
scripts/smoke_00.sh 2>&1 | sed 's/^/  smoke_00: /'
[ "${PIPESTATUS[0]}" -eq 0 ] || FAILS=$((FAILS + 1))
echo
if [ "$FAILS" -eq 0 ]; then echo "PROOF-03 live checks: ALL PASS"; else echo "PROOF-03 live checks: $FAILS FAILED"; exit 1; fi
