#!/usr/bin/env bash
# PROOF-07: real calls against the running stack for row 07 (the impact panel, GET /impact), for the PLAN-07 PROOF log.
# Run on the host after `scripts/fullapp_up.sh`:   scripts/proof_07.sh
#
# It RESETS the demo database before and after (`app.seed --reset`), like proof_01/03/05/06: every live check that writes
# runs between two resets. Do not run it while someone is using the demo data. It leaves the stack freshly seeded, so
# run scripts/demo_activity.sh afterwards if /impact should show figures.
# All activity goes through real routes (the import API, Confirm, the simulators' buttons, Record placement); the only
# SQL here is read-only, run as postgres to get the expected figures independently of the page (which reads under RLS).
# It prints status codes, counts and PASS/FAIL only, never a name, contact or national ID.
#
# Covers AC-07-01, 02, 03, 04, 05, 06 (the PII tile reads 0; the planted-value check is pytest, test DB only), 07, 08,
# 09 (and no new migration), 12 (the access log and page scans), 13, 14, 15 (demo_activity.sh and the showcase cases).
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000
SIM=http://localhost:8001/sim/peoplecore
ERP=http://localhost:8001/sim/bench-erp
J=$(mktemp -d); trap 'rm -rf "$J"' EXIT; FAILS=0; PASSES=0
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -tAc "$1"; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
wait_sql() { # wait_sql <expected> <seconds> <sql>: poll until the query returns <expected>; prints what it last got
  local got=""
  for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done
  echo "$got"
}
page() { curl -s -b "$J/$1" "${@:2}" "$BASE/impact" > "$J/page.$1"; }  # page <jar> [curl args]: fetch /impact once
# raw <jar> <key>: the data-raw of that figure on the last fetched page; "empty" for data-empty; "none" if absent
raw() { python3 - "$J/page.$1" "$2" <<'PY'
import re, sys
main = re.search(r"<main>(.*?)</main>", open(sys.argv[1]).read(), re.DOTALL).group(1)
m = re.search(r'<\w+\b([^>]*\bdata-value="%s"[^>]*)>' % re.escape(sys.argv[2]), main)
if not m: print("none")
elif "data-empty" in m.group(1): print("empty")
else: print(re.search(r'data-raw="([^"]*)"', m.group(1)).group(1))
PY
}
# tiles <jar>: "name:empty|filled" for every tile on the last fetched page, in order
tiles() { python3 - "$J/page.$1" <<'PY'
import re, sys
main = re.search(r"<main>(.*?)</main>", open(sys.argv[1]).read(), re.DOTALL).group(1)
print(" ".join(f"{m.group(1)}:{'empty' if 'data-empty' in m.group(0) else 'filled'}"
               for m in re.finditer(r'<section\b[^>]*\bdata-tile="([^"]+)"[^>]*>', main)))
PY
}
main_has() { python3 - "$J/page.$1" "$2" <<'PY'
import re, sys
main = re.search(r"<main>(.*?)</main>", open(sys.argv[1]).read(), re.DOTALL).group(1)
print(len(re.findall(sys.argv[2], main)))
PY
}
header_n()      { sql "select count(*) from events where tenant_id = '$1'"; }
header_oldest() { sql "select coalesce(to_char(min(ts) at time zone 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), 'empty') from events where tenant_id = '$1'"; }  # 'empty': no events, as the page says
lat_sql() { # lat_sql <tenant> <event>: what the page must show for that latency, by n (SPEC-07 FR-07-04; nearest rank,
            # rounded in SQL as the core does): "empty", "n=N p95=X" (N >= 20), "n=1 ms=X", or "n=N median=X max=Y"
  local r; r=$(sql "select count(*) || ' ' || coalesce(round(percentile_disc(0.95) within group (order by (properties->>'latency_ms')::numeric))::text, '-') || ' ' ||
    coalesce(round(percentile_disc(0.5) within group (order by (properties->>'latency_ms')::numeric))::text, '-') || ' ' ||
    coalesce(round(max((properties->>'latency_ms')::numeric))::text, '-') from events where tenant_id = '$1' and event_name = '$2' and properties ? 'latency_ms'")
  read -r n p95 med max <<<"$r"
  if [ "$n" -eq 0 ]; then echo empty; elif [ "$n" -ge 20 ]; then echo "n=$n p95=$p95"; elif [ "$n" -eq 1 ]; then echo "n=1 ms=$max"; else echo "n=$n median=$med max=$max"; fi
}
lat_page() { # lat_page <jar> <key>: the same, read from the page's markers
  local n; n=$(raw $1 "$2_n")
  if [ "$n" == empty ]; then echo empty
  elif [ "$(raw $1 "$2_p95")" != none ]; then echo "n=$n p95=$(raw $1 "$2_p95")"
  elif [ "$(raw $1 "$2_ms")" != none ]; then echo "n=$n ms=$(raw $1 "$2_ms")"
  else echo "n=$n median=$(raw $1 "$2_median") max=$(raw $1 "$2_max")"; fi
}
seeded_hire() { # payroll_lock_demo etc.: the seeded hire's id (its national ID only goes into this SQL)
  local nid; nid=$(python3 -c "
import json, sys
print(next(h['national_id'] for h in json.load(open('fixtures/seed/carbon_bank.json'))['hires'] if h['case'] == sys.argv[1]))" "$1")
  sql "select id from hires where national_id = '$nid'"
}
fields() { sql "select 'national_id=' || national_id || '&branch_code=' || branch_code || '&start_date=' || start_date from hires where id = '$1'"; }
counts() { sql "select (select count(*) from events) || ' ' || (select count(*) from outbox) || ' ' || (select count(*) from hires) || ' ' || (select count(*) from candidates)"; }

echo "== 0. Reset, sign in the five personas"
reset
login cb cb_recruiter; login hr cb_hr_exec; login pa silico_pod_a; login pb silico_pod_b; login pc silico_pod_c

echo "== 1. Fail closed (AC-07-01)"
check "no cookie" 401 "$(code "$BASE/impact")"
check "a bad JWT" 401 "$(code -b 'pragmati_session=not-a-jwt' "$BASE/impact")"
check "no write route: POST /impact" 405 "$(code -b "$J/cb" -X POST "$BASE/impact")"

echo "== 2. Fresh state (AC-07-02, 07, 13, 14)"
for who in cb hr; do
  page $who
  check "$who: tiles from config, all empty" "import:empty handoff:empty pii:empty" "$(tiles $who)"
  check "$who: header N = SQL (0), oldest says no events yet" "$(header_n carbon_bank) empty" "$(raw $who header.events_n) $(raw $who header.oldest)"
  check "$who: no figure shows a 0 on an empty tile" "none none none" "$(raw $who import.merge_pct) $(raw $who handoff.held) $(raw $who pii.found)"
done
page pa
check "pa: tiles from config" "import rolloff pii" "$(tiles pa | sed 's/:[a-z]*//g')"
check "pa: header N and oldest = SQL" "$(header_n silico) $(header_oldest silico)" "$(raw pa header.events_n) $(raw pa header.oldest)"
check "pa: the header says where the figures come from" 1 "$(main_has pa 'On the demo database these come from scripted or demo activity, not real usage.')"

echo "== 3. Activity through real routes"
for f in "itviec itviec_export.json" "topdev topdev_export.csv" "linkedin linkedin_export.csv"; do
  set -- $f
  check "import $1: 202" 202 "$(code -b "$J/cb" -H "Idempotency-Key: proof07-$1-$$" -F "board=$1" -F "file=@fixtures/$2" "$BASE/v1/candidates/import")"
done
check "the worker completed the 3 imports" 3 "$(wait_sql 3 30 "select count(*) from events where tenant_id = 'carbon_bank' and event_name = 'import_completed'")"
LOCKED=$(seeded_hire payroll_lock_demo)
check "lock on" 303 "$(code -b "$J/cb" -d mode=on "$SIM/lock")"
check "Confirm the lock-demo hire" 200 "$(code -b "$J/cb" -d "$(fields "$LOCKED")" "$BASE/hires/$LOCKED/confirm")"
check "it is held" held "$(wait_sql held 20 "select status from hires where id = '$LOCKED'")"
page cb
check "while held: held 1, released 0, still held 1, tries none yet" "1 0 1 empty" "$(raw cb handoff.held) $(raw cb handoff.released) $(raw cb handoff.still_held) $(raw cb handoff.tries)"
check "lock off" 303 "$(code -b "$J/cb" -d mode=off "$SIM/lock")"
check "released and sent" sent "$(wait_sql sent 10 "select status from hires where id = '$LOCKED'")"
check "lock back to auto" 303 "$(code -b "$J/cb" -d mode=auto "$SIM/lock")"
check "Silico: roll off ERP-ENG-137 in the ERP" 303 "$(code -b "$J/pa" -X POST "$ERP/engineers/ERP-ENG-137/roll-off")"
check "the worker made it searchable" 1 "$(wait_sql 1 10 "select count(*) from events where event_name = 'bench_rolloff_received' and properties ? 'latency_ms'")"
C136=$(sql "select candidate_id from candidate_sources where external_ref = 'ERP-ENG-136'")
check "Pod A: Record placement" 303 "$(code -b "$J/pa" -d start_date=2027-01-04 "$BASE/candidates/$C136/hires")"
check "the placement was delivered" 1 "$(wait_sql 1 10 "select count(*) from events where event_name = 'webhook_delivered'")"

echo "== 4. Every figure = a direct SQL count (AC-07-03, 04, 05, 06, 13)"
page cb
read -r JOBS ROWS MERGED REVIEW <<<"$(sql "select count(*), sum((properties->>'rows')::int), sum((properties->>'merged')::int), sum((properties->>'needs_review')::int) from events where tenant_id = 'carbon_bank' and event_name = 'import_completed'" | tr '|' ' ')"
PCT=$(python3 -c "print(f'{100 * $MERGED / $ROWS:.1f}')")
check "import: jobs rows merged needs_review merge%" "$JOBS $ROWS $MERGED $REVIEW $PCT" "$(raw cb import.jobs) $(raw cb import.rows) $(raw cb import.merged) $(raw cb import.needs_review) $(raw cb import.merge_pct)"
echo "  (import: $MERGED of $ROWS rows merged = $PCT %, $REVIEW need review, over $JOBS imports)"
check "import: says 'rows need review' (the import page's word), never 'held'" "1 0" "$(main_has cb 'rows? needs? review\.') $(python3 -c "
import re, sys
main = open('$J/page.cb').read()
print(len(re.findall('(?i)held', re.search(r'<section[^>]*data-tile=\"import\".*?</section>', main, re.S).group(0))))")"
EXPECT_HO=$(sql "select (select count(distinct properties->>'hire_id') from events where tenant_id = 'carbon_bank' and event_name = 'handoff_held') || ' ' ||
  (select count(distinct properties->>'hire_id') from events where tenant_id = 'carbon_bank' and event_name = 'handoff_released') || ' ' ||
  (select count(*) from hires where tenant_id = 'carbon_bank' and status = 'held') || ' ' ||
  (select count(*) from (select 1 from events where tenant_id = 'carbon_bank' and event_name = 'handoff_sent' group by properties->>'hire_id' having count(*) > 1) d)")
check "hand-off: held released still-held duplicate-sends" "$EXPECT_HO" "$(raw cb handoff.held) $(raw cb handoff.released) $(raw cb handoff.still_held) $(raw cb handoff.duplicate_sends)"
check "hand-off: exactly that (1 1 0 0), tries 1x1" "1 1 0 0 1x1" "$EXPECT_HO $(raw cb handoff.tries)"
check "hand-off: no time figure on the tile (only the five counts)" 5 "$(main_has cb 'data-value="handoff\.')"
check "hand-off: the proof_02 line" 1 "$(main_has cb 'After the lock lifts, sent within 5 s — measured in proof_02 \(AC-02-21\)\.')"
check "header N and oldest = SQL (Carbon Bank)" "$(header_n carbon_bank) $(header_oldest carbon_bank)" "$(raw cb header.events_n) $(raw cb header.oldest)"
for who in pa pb; do  # KL-07-01: every pod sees the same tenant-wide figures
  page $who
  check "$who: roll-off → searchable, shown by n" "$(lat_sql silico bench_rolloff_received)" "$(lat_page $who rolloff.searchable)"
  check "$who: placement webhook, shown by n" "$(lat_sql silico webhook_delivered)" "$(lat_page $who rolloff.webhook)"
  check "$who: n < 20, so 'too few for a p95' twice and no p95 figure" "2 0" "$(main_has $who '\(too few for a p95\)') $(main_has $who 'p95 <strong')"
done
echo "  (roll-off → searchable: $(lat_page pa rolloff.searchable); webhook: $(lat_page pa rolloff.webhook))"
check "roll-off: the exact Q-07-01 label and the proof_03 line" "1 1" "$(main_has pa 'roll-off received → worker makes the engineer searchable \(the commit adds a few ms\)') $(main_has pa 'ATS reply to the ERP \(the 202\): p95 19 ms, n = 23 — measured in proof_03\.')"
check "Silico's import tile: no events yet, never 0 %" "import:empty" "$(tiles pa | cut -d' ' -f1)"
for who in cb hr pa; do
  page $who
  check "$who: PII tile found 0, scanned > 0" "0 yes" "$(raw $who pii.found) $([ "$(raw $who pii.scanned)" -gt 0 ] && echo yes || echo no)"
done
page cb; R=$(raw cb pii.scanned); page hr; H=$(raw hr pii.scanned)
check "the HR exec scans more values than the recruiter (exec_band_L9, RLS)" yes "$([ "$H" -gt "$R" ] && echo yes || echo no)"
echo "  (values scanned: recruiter $R, HR exec $H)"

echo "== 5. Isolation, no ids or pod names (AC-07-08)"
for who in cb hr pa pb pc; do
  page $who
  check "$who: no UUID, no pod id, no pod name in the page body" "0 0 0" "$(main_has $who '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}') $(main_has $who '\b(pod-[abc]|cb-ta)\b') $(main_has $who '(?i)\bpod [abc]\b|Talent Acquisition')"
done
page pb; A=$(raw pb rolloff.webhook_n)-$(raw pb pii.scanned)-$(raw pb header.events_n)
page pb -G -d tenant=carbon_bank -d pod=pod-a; B=$(raw pb rolloff.webhook_n)-$(raw pb pii.scanned)-$(raw pb header.events_n)
check "a tenant or pod in the query string changes nothing" "$A" "$B"

echo "== 6. Read-only (AC-07-09)"
BEFORE=$(counts)
for who in cb hr pa pb pc; do page $who; done
check "events, outbox, hires, candidates unchanged by five page loads" "$BEFORE" "$(counts)"
# Row 07's own merge (cf26769, "Merge feat/07-impact-panel") against its first parent: what row 07 itself added. Later rows
# add migrations of their own (row 09: 012), so diffing against main would fail on any of their branches.
ROW07_MERGE=cf26769
check "row 07's merge commit added no migration" "" "$(git diff --name-only "$ROW07_MERGE^1" "$ROW07_MERGE" -- db/migrations)"

echo "== 7. No personal data in logs or pages (AC-07-12)"
EMAIL=$(sql "select email from candidates where tenant_id = 'carbon_bank' and email is not null order by email limit 1")
check "GET /impact?x=<a candidate's email>: 200" 200 "$(code -b "$J/cb" -G --data-urlencode "x=$EMAIL" "$BASE/impact")"
sleep 0.5
LINE=$(docker compose logs --no-color --since 20s app | grep 'route=/impact' | tail -1)
check "its access-log line is the route template only" "1 0 0" "$(grep -c 'method=GET route=/impact status=200' <<<"$LINE") $(grep -c '?' <<<"$LINE") $(grep -cF "$EMAIL" <<<"$LINE")"
docker compose logs --no-color app sims worker | docker compose exec -T app python tests/scan_logs.py | sed 's/^/  logs: /'
[ "${PIPESTATUS[1]}" -eq 0 ] && { echo "  PASS  the container logs hold no personal data"; PASSES=$((PASSES+1)); } || { echo "  FAIL  the container logs hold personal data"; FAILS=$((FAILS+1)); }
for who in cb hr pa pb pc; do
  out=$(curl -s -b "$J/$who" "$BASE/impact" | docker compose exec -T app python tests/scan_logs.py); st=$?
  echo "  $who's /impact: $out"; check "$who's /impact holds no personal data" 0 "$st"
done

echo "== 8. demo_activity.sh on a fresh database, and the showcase cases left intact (AC-07-15)"
check "demo_activity.sh holds no SQL write" 0 "$(grep -ciE 'insert|update|delete' scripts/demo_activity.sh)"
reset
login cb cb_recruiter; login hr cb_hr_exec; login pa silico_pod_a
scripts/demo_activity.sh > "$J/demo1" 2>&1; st=$?
check "first run: exit 0" 0 "$st"
for who in cb hr; do page $who; check "$who: every tile has a figure" "import:filled handoff:filled pii:filled" "$(tiles $who)"; done
page pa
check "pa: roll-off and PII tiles have figures; import says no events yet (no Silico board export exists)" "import:empty rolloff:filled pii:filled" "$(tiles pa)"
check "pa: the import tile's note says why" 1 "$(main_has pa 'No Silico board import in this data \(the fixtures are Carbon Bank board exports\)\.')"
check "pa: roll-off → searchable and webhook each n = 1" "1 1" "$(raw pa rolloff.searchable_n) $(raw pa rolloff.webhook_n)"
check "pii found 0 for cb and pa" "0 0" "$(page cb; raw cb pii.found) $(page pa; raw pa pii.found)"
check "showcase: the seeded payroll-lock hire is still unconfirmed" accepted "$(sql "select status from hires where id = '$(seeded_hire payroll_lock_demo)'")"
check "showcase: the other two seeded hires are still unconfirmed" "accepted accepted" "$(sql "select status from hires where id = '$(seeded_hire valid)'") $(sql "select status from hires where id = '$(seeded_hire bad_cccd_11_digits)'")"
check "showcase: ERP-ENG-136 is still active in Pod A and Pod B, and not placed" "pod-a:active pod-b:active assigned" "$(sql "select string_agg(pod_id || ':' || status, ' ' order by pod_id) from submittals s join candidate_sources c on c.candidate_id = s.candidate_id where c.external_ref = 'ERP-ENG-136'") $(sql "select availability from candidates c join candidate_sources s on s.candidate_id = c.id where s.external_ref = 'ERP-ENG-136'")"
check "showcase: ERP-ENG-111 is still not available (task 3)" assigned "$(sql "select availability from candidates c join candidate_sources s on s.candidate_id = c.id where s.external_ref = 'ERP-ENG-111'")"
check "showcase: ERP-ENG-137 has not rolled off" f "$(sql "select rolled_off from sim_bench_engineers where erp_id = 'ERP-ENG-137'")"
check "showcase: Pod B has no withdrawn submittal (row 06's banner is clean)" 0 "$(sql "select count(*) from submittals where pod_id = 'pod-b' and status = 'withdrawn'")"
check "showcase: the payroll lock is back on auto" auto "$(sql "select value #>> '{}' from sim_settings where key = 'payroll_lock_override'")"
BEFORE=$(counts)
scripts/demo_activity.sh > "$J/demo2" 2>&1; st=$?
check "second run: exit 1, says how to rerun, changes nothing" "1 1 $BEFORE" "$st $(grep -c 'reset with `python -m app.seed --reset`, then run this again' "$J/demo2") $(counts)"

echo "== 9. Reset the demo database"
reset
echo; echo "PROOF-07: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-07 live checks: ALL PASS" || echo "PROOF-07 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
