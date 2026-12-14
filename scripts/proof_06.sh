#!/usr/bin/env bash
# PROOF-06: real calls against the running stack for row 06 (show a pod its withdrawn submittals), for the PLAN-06 PROOF log.
# Run on the host after `scripts/fullapp_up.sh`:   scripts/proof_06.sh
#
# It RESETS the demo database before and after (`app.seed --reset`), like proof_01/03/05: every live check that writes runs
# between two resets. Do not run it while someone is using the demo data. It leaves the stack freshly seeded.
# Everything goes through real routes: Pod A places the collision engineer (ERP-ENG-136) through POST /candidates/{id}/hires,
# never a database plant. The "restore" cases can't happen through the app (CL-10) and are covered by pytest.
# It prints status codes, counts and PASS/FAIL only, never a candidate's name.
#
# Covers AC-06-01, 02, 03, 06b (the pod from the request is ignored), 08 (no id in the HTML, no event written, route
# templates in the log, the personal-data scan). AC-06-04 to 07, 11 to 13 are pytest ACs.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000; J=$(mktemp -d); trap 'rm -rf "$J"' EXIT; FAILS=0; PASSES=0
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql() { docker compose exec -T db psql -U postgres -d pragmati -Atc "$1"; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code() { curl -s -o "$J/body" -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
count() { grep -c "$1" "$J/body" || true; }
# rows <jar> [curl args]: the number of data-withdrawn-row elements on /pool/withdrawn
rows() { local jar=$1; shift; curl -s -b "$J/$jar" "$@" "$BASE/pool/withdrawn" | grep -c 'data-withdrawn-row' || true; }
# banner <jar> [curl args]: the banner's data-count on /pool, or "none"
banner() { local jar=$1; shift; curl -s -b "$J/$jar" "$@" "$BASE/pool" | python3 -c "
import re, sys
m = re.search(r'data-withdrawn-banner[^>]*data-count=\"(\d+)\"', sys.stdin.read())
print(m.group(1) if m else 'none')"; }

reset
login pa silico_pod_a; login pb silico_pod_b; login pc silico_pod_c; login cb cb_recruiter; login hr cb_hr_exec

echo "== Before any placement: nobody has a banner (AC-06-03, 08)"
for who in pa pb pc cb hr; do
  check "$who: no banner on /pool" none "$(banner $who)"
done
check "Pod B: /pool/withdrawn -> 200, 0 rows, says so" "200 0 1" "$(code -b "$J/pb" "$BASE/pool/withdrawn") $(count 'data-withdrawn-row') $(count 'No withdrawn submittals.')"

echo "== Pod A places the collision engineer through the app (AC-06-01, 02)"
CID=$(sql "select candidate_id from candidate_sources where external_ref = 'ERP-ENG-136'")
check "Pod B has an active submittal for ERP-ENG-136 (the case)" "active" "$(sql "select status from submittals where candidate_id = '$CID' and pod_id = 'pod-b'")"
EVENTS_BEFORE=$(sql "select count(*) from events")
check "Pod A: Record placement -> 303" 303 "$(code -b "$J/pa" -d start_date=2027-01-04 "$BASE/candidates/$CID/hires")"
SID=$(sql "select id from submittals where candidate_id = '$CID' and pod_id = 'pod-b'")
HID=$(sql "select id from hires where candidate_id = '$CID' order by created_at desc limit 1")
check "Pod B's submittal is now withdrawn, in the same step" withdrawn "$(sql "select status from submittals where id = '$SID'")"
check "one submittal_withdrawn event for it" 1 "$(sql "select count(*) from events where event_name = 'submittal_withdrawn' and properties->>'submittal_id' = '$SID'")"
for _ in $(seq 1 40); do [ "$(sql "select status from hires where id = '$HID'")" = sent ] && break; sleep 0.25; done
check "the worker delivered the placement (so no later event can move the count)" sent "$(sql "select status from hires where id = '$HID'")"
EVENTS_AFTER_PLACE=$(sql "select count(*) from events")
check "the placement wrote exactly 3 events (withdrawn, validated, delivered)" 3 "$((EVENTS_AFTER_PLACE - EVENTS_BEFORE))"

check "Pod B: banner count 1" 1 "$(banner pb)"
PAGE=$(curl -s -b "$J/pb" "$BASE/pool")
check "Pod B: banner text and link" "1 1" "$(grep -c "1 of your pod's submittals were withdrawn in the last 14 days" <<<"$PAGE") $(grep -c 'href="/pool/withdrawn"' <<<"$PAGE")"
BANNER=$(grep 'data-withdrawn-banner' <<<"$PAGE")
check "the banner has no hx-* attribute (rendered on page load, no polling)" 0 "$(grep -c 'hx-' <<<"$BANNER")"

check "Pod B: /pool/withdrawn -> 200, 1 row, links to the candidate" "200 1 1" "$(code -b "$J/pb" "$BASE/pool/withdrawn") $(count 'data-withdrawn-row') $(count "href=\"/candidates/$CID\"")"
WHEN=$(sql "select to_char(ts at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI') from events where event_name = 'submittal_withdrawn' and properties->>'submittal_id' = '$SID'")
check "the row shows the event's time (Vietnam time)" 1 "$(count "$WHEN")"
check "the Why column is the tenant's configured text" 1 "$(count 'Withdrawn when another pod placed this candidate')"
check "the profile link works" 200 "$(code -b "$J/pb" "$BASE/candidates/$CID")"

echo "== Nobody else sees it (AC-06-03)"
for who in pa pc cb hr; do
  check "$who: no banner, 0 rows" "none 0" "$(banner $who) $(rows $who)"
done

echo "== The pod and the window come from the session and the config only (AC-06-06b)"
check "Pod B with ?pod_id=pod-a&pod=pod-a and X-Pod-Id: pod-a -> still banner 1" 1 "$(banner pb -H 'X-Pod-Id: pod-a' -G -d pod_id=pod-a -d pod=pod-a)"
check "Pod B /pool/withdrawn with the same -> still 1 row" 1 "$(rows pb -H 'X-Pod-Id: pod-a' -G -d pod_id=pod-a)"
check "Pod A with ?pod_id=pod-b -> still no banner, 0 rows" "none 0" "$(banner pa -G -d pod_id=pod-b -d pod=pod-b) $(rows pa -G -d pod_id=pod-b)"
check "?days=1&since_days=1 can't change the window (text still says 14 days)" 1 "$(curl -s -b "$J/pb" "$BASE/pool?days=1&since_days=1" | grep -c 'in the last 14 days')"

echo "== No cookie, no ids, no pod names, no event written (AC-06-08)"
check "no cookie: /pool -> 401, /pool/withdrawn -> 401" "401 401" "$(code "$BASE/pool") $(code "$BASE/pool/withdrawn")"
for path in /pool /pool/withdrawn; do
  curl -s -b "$J/pb" "$BASE$path" > "$J/page.html"
  PROBLEMS=$(python3 - "$J/page.html" "$CID" "$SID" "$HID" <<'PY'
import re, sys
page, cid, sid, hid = open(sys.argv[1]).read(), *sys.argv[2:5]
page = re.sub(r'<select id="persona-picker".*?</select>', '', page, flags=re.DOTALL)  # the dev persona picker, on every page since row 00
bad = []
if sid in page: bad.append("submittal id")
if hid in page: bad.append("hire id")
bad += [f"id {u}" for u in set(re.findall(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', page)) if u != cid]
if re.search(r'\bpod-[abc]\b', page): bad.append("a pod id")
if re.search(r'\bpod [abc]\b', page, re.IGNORECASE): bad.append("a pod name")
for name, value in re.findall(r'\b(hx-[\w:-]+|data-[\w-]+)="([^"]*)"', page):
    if name != "data-count" and re.search(r'[0-9a-f]{8}-[0-9a-f]{4}|pod-', value): bad.append(f"{name} holds an id")
if re.search(r'<input[^>]*type="hidden"', page): bad.append("a hidden input")
print(",".join(bad) or "none")
PY
)
  check "Pod B $path: no submittal, hire or pod id and no pod name in the whole HTML" none "$PROBLEMS"
done
check "opening the pages (all the checks above) wrote no event" "$EVENTS_AFTER_PLACE" "$(sql "select count(*) from events")"

echo "== Logs: route templates, no query string, no personal data (AC-06-08)"
code -b "$J/pb" "$BASE/pool/withdrawn?pod_id=pod-a&days=1" >/dev/null
APP_LOGS=$(docker compose logs --no-color app)
check "app log: /pool and /pool/withdrawn logged as route templates" "yes yes" "$(grep -q 'route=/pool status=200' <<<"$APP_LOGS" && echo yes || echo no) $(grep -q 'route=/pool/withdrawn status=200' <<<"$APP_LOGS" && echo yes || echo no)"
check "app log: a query string, a pod id from the request" "0 0" "$(grep -c 'access: .*?' <<<"$APP_LOGS") $(grep -c 'pod_id=pod-a' <<<"$APP_LOGS")"
docker compose logs --no-color app sims worker db | docker compose exec -T app python tests/scan_logs.py | sed 's/^/  logs: /'
[ "${PIPESTATUS[1]}" -eq 0 ] && { echo "  PASS  the container logs hold no personal data"; PASSES=$((PASSES+1)); } || { echo "  FAIL  the container logs hold personal data"; FAILS=$((FAILS+1)); }
scan_page() { # scan_page <label> <expected: clean|names>  (the page text on stdin)
  local out; out=$(docker compose exec -T app python tests/scan_logs.py); local st=$?
  echo "  $1: $out"
  if [ "$2" == clean ]; then check "$1 holds no personal data" 0 "$st"; else check "$1 does show the name, and the scan sees it (the control)" 1 "$st"; fi
}
# Not "curl | scan_page": the last part of a pipeline runs in a subshell, so its PASSES/FAILS were lost (34 counted of 37; B-29).
scan_page "Pod B's /pool (the banner: a count only)" clean < <(curl -s -b "$J/pb" "$BASE/pool")
scan_page "Pod B's /pool/withdrawn (it names the engineer: its job)" names < <(curl -s -b "$J/pb" "$BASE/pool/withdrawn")
scan_page "Pod C's /pool/withdrawn" clean < <(curl -s -b "$J/pc" "$BASE/pool/withdrawn")

echo "== Reset the demo database"
reset
echo; echo "PROOF-06: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-06 live checks: ALL PASS" || echo "PROOF-06 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
