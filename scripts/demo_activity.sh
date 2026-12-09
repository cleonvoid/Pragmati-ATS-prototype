#!/usr/bin/env bash
# Demo activity for the impact panel (row 07, SPEC-07 FR-07-10). Run on the host, after the proof scripts:
#   scripts/fullapp_up.sh
#   scripts/demo_activity.sh
# then open http://localhost:8000/impact as any persona.
# Hosted demo (docs/deploy/RUNBOOK.md): inside the compose network, from a one-off app container (no docker there, so
# the SQL reads go through psycopg as the DB superuser, like psql here):
#   dc run --rm --no-deps -e BASE_URL=http://app:8000 -e SIMS_URL=http://sims:8001 app bash scripts/demo_activity.sh
#
# It drives REAL routes only (the import API, Record accepted offer, the simulators' buttons, Record placement), so every
# figure on /impact comes from events the product wrote itself. The SQL here only reads. It never resets, so the figures stay.
#
# It never touches the cases a reviewer replays (README "Try it", fixtures/clinic_task2_ids.md, the seeded hires):
#   reserved: ERP-ENG-111 (task 3 roll-off), ERP-ENG-136 (two-pod placement), ERP-ENG-137 (the README's curl example),
#             the three seeded Carbon Bank hires (incl. the payroll-lock demo hire) and the five task 2 candidates.
# It uses instead:
#   - Carbon Bank: the three board exports (ITviec, TopDev, LinkedIn), then a NEW accepted offer for one imported candidate
#     who is not on the task 2 sheet and has no hire, with a fresh fake national ID: payroll lock on → held → lock off
#     after about 5 s → sent. The lock goes back to `auto` at the end.
#   - Silico: ERP-ENG-138 rolls off in the Bench ERP simulator; Pod A records a placement for ERP-ENG-100 (its only
#     submittal is Pod A's own, so no other pod's submittal is withdrawn and row 06's banner stays clean).
# Run it once per fresh database. A second run checks first and stops without changing anything.
# It prints status codes, counts and figures only, never a name, contact or national ID.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs

BASE=${BASE_URL:-http://localhost:8000}
SIMS=${SIMS_URL:-http://localhost:8001}
SIM=$SIMS/sim/peoplecore
ERP=$SIMS/sim/bench-erp
ROLLOFF=ERP-ENG-138
PLACE=ERP-ENG-100
KEY=demo-activity   # the import's Idempotency-Key prefix: how a second run recognises the first
J=$(mktemp -d); trap 'rm -rf "$J"' EXIT
sql() {
  if command -v docker >/dev/null; then docker compose exec -T db psql -U postgres -d pragmati -tAc "$1"; return; fi
  python3 -c 'import sys, psycopg
from app import settings
with psycopg.connect(settings.admin_dsn()) as c:  # prints like psql -tA: "|" between columns, t/f, NULL as ""
    for row in c.execute(sys.argv[1]).fetchall():
        print("|".join("" if v is None else {True: "t", False: "f"}.get(v, v) if isinstance(v, bool) else str(v) for v in row))' "$1"
}
# The persona cookie as a plain "name=value" string, not a jar: a jar would hold back the hosted demo's cookie
# (Domain=prats.uspark.space; Secure) from http://app:8000.
login() { curl -s -o /dev/null -D - -d persona="$2" "$BASE/login" | sed -n 's/^[Ss]et-[Cc]ookie: *\(pragmati_session=[^;]*\).*/\1/p' > "$J/$1"; }
jar()   { cat "$J/$1"; }
code()  { curl -s -o /dev/null -w '%{http_code}' "$@"; }
step()  { echo "  $1"; }
fail()  { echo "demo_activity: $1" >&2; exit 1; }
refuse() {
  echo "demo_activity: $1" >&2
  echo "Already run on this database: reset with \`python -m app.seed --reset\`, then run this again (from the host: \`docker compose -p ats-fullapp exec app python -m app.seed --reset\`)." >&2
  exit 1
}
wait_sql() { # wait_sql <expected> <seconds> <sql>: poll until the query returns <expected>; prints what it last got
  local got=""
  for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done
  echo "$got"
}

echo "== Checks before anything changes"
[ "$(code "$BASE/healthz")" == 200 ] || fail "the app is not answering on $BASE: run scripts/fullapp_up.sh first"
[ "$(sql "select count(*) from import_jobs where idempotency_key like '$KEY-%'")" == 0 ] || refuse "this database already has its imports."
[ "$(sql "select availability from candidates c join candidate_sources s on s.candidate_id = c.id where s.external_ref = '$ROLLOFF'")" == assigned ] \
  || refuse "$ROLLOFF is no longer assigned (already rolled off)."
[ "$(sql "select rolled_off from sim_bench_engineers where erp_id = '$ROLLOFF'")" == f ] || refuse "$ROLLOFF already rolled off in the Bench ERP."
C100=$(sql "select candidate_id from candidate_sources where external_ref = '$PLACE'")
[ -n "$C100" ] || fail "$PLACE is not in the database (is it seeded?)"
[ "$(sql "select count(*) from hires where candidate_id = '$C100'")" == 0 ] || refuse "$PLACE already has a placement."
[ "$(sql "select value #>> '{}' from sim_settings where key = 'payroll_lock_override'")" == auto ] \
  || fail "the payroll lock is not on auto: set it back to auto in the PeopleCore simulator first"
step "ok: nothing of this script's is in the database yet"

login cb cb_recruiter; login pa silico_pod_a
[ -s "$J/cb" ] && [ -s "$J/pa" ] || fail "login on $BASE gave no session cookie"

echo "== Carbon Bank: the three board exports"
for f in "itviec itviec_export.json" "topdev topdev_export.csv" "linkedin linkedin_export.csv"; do
  set -- $f
  step "import $1: $(code -b "$(jar cb)" -H "Idempotency-Key: $KEY-$1" -F "board=$1" -F "file=@fixtures/$2" "$BASE/v1/candidates/import")"
done
DONE=$(wait_sql 3 60 "select count(*) from import_jobs where idempotency_key like '$KEY-%' and status = 'done'")
[ "$DONE" == 3 ] || fail "the worker finished $DONE of 3 imports in 60 s"
step "3 imports done"

echo "== Carbon Bank: a new accepted offer, held by the payroll lock, then sent"
# One imported candidate: standard tier, from a board export, no hire, and not on the task 2 sheet (names compared in SQL
# only). The names come from the sheet's table, column 2.
NAMES=$(python3 - <<'PY'
import re
rows = [l.split("|") for l in open("fixtures/clinic_task2_ids.md", encoding="utf-8") if re.match(r"\|\s*\d+\s*\|", l)]
print(",".join("'" + r[2].strip().replace("'", "''") + "'" for r in rows))
PY
)
[ -n "$NAMES" ] || fail "could not read the task 2 sheet's names"
CID=$(sql "select c.id from candidates c
            where c.tenant_id = 'carbon_bank' and c.confidentiality_tier = 'standard'
              and exists (select 1 from candidate_sources s where s.candidate_id = c.id and s.board in ('itviec', 'topdev', 'linkedin'))
              and not exists (select 1 from hires h where h.candidate_id = c.id)
              and c.full_name not in ($NAMES)
            order by c.id limit 1")
[ -n "$CID" ] || fail "no imported Carbon Bank candidate without a hire is left"
# A fresh, obviously fake 12-digit ID (888…): not in PeopleCore and not on any hire.
NID=""
for n in $(seq 1 50); do
  try=$(printf '888%09d' "$n")
  [ "$(sql "select (select count(*) from hires where national_id = '$try') + (select count(*) from sim_peoplecore_workers where national_id = '$try')")" == 0 ] && { NID=$try; break; }
done
[ -n "$NID" ] || fail "no free fake national ID in 888000000001..050"
BRANCH=$(sql "select code from branches where tenant_id = 'carbon_bank' order by code limit 1")
step "payroll lock on: $(code -b "$(jar cb)" -d mode=on "$SIM/lock")"
step "Record accepted offer: $(code -b "$(jar cb)" -d "national_id=$NID&branch_code=$BRANCH&start_date=2027-01-04" "$BASE/candidates/$CID/hires")"
HID=$(sql "select id from hires where candidate_id = '$CID'")
[ -n "$HID" ] || fail "the offer made no hire"
[ "$(wait_sql held 20 "select status from hires where id = '$HID'")" == held ] || fail "the hire was not held (status: $(sql "select status from hires where id = '$HID'"))"
step "held; the lock stays on for about 5 s"
sleep 5
step "payroll lock off: $(code -b "$(jar cb)" -d mode=off "$SIM/lock")"
[ "$(wait_sql sent 15 "select status from hires where id = '$HID'")" == sent ] || fail "the hire was not sent after the lock lifted"
step "sent"
step "payroll lock back to auto: $(code -b "$(jar cb)" -d mode=auto "$SIM/lock")"

echo "== Silico: a roll-off in the Bench ERP, then a placement"
C138=$(sql "select candidate_id from candidate_sources where external_ref = '$ROLLOFF'")
step "Roll off $ROLLOFF: $(code -b "$(jar pa)" -X POST "$ERP/engineers/$ROLLOFF/roll-off")"
[ "$(wait_sql available 15 "select availability from candidates where id = '$C138'")" == available ] || fail "$ROLLOFF did not become available"
step "$ROLLOFF is available in every search"
step "Pod A, Record placement for $PLACE: $(code -b "$(jar pa)" -d start_date=2027-01-04 "$BASE/candidates/$C100/hires")"
H100=$(sql "select id from hires where candidate_id = '$C100'")
[ "$(wait_sql sent 15 "select status from hires where id = '$H100'")" == sent ] || fail "the placement was not sent to the Bench ERP"
step "placement sent to the Bench ERP"

echo "== What /impact shows now"
for who in cb pa; do
  curl -s -b "$(jar "$who")" "$BASE/impact" | python3 -c "
import re, sys
main = re.search(r'<main>(.*?)</main>', sys.stdin.read(), re.DOTALL).group(1)
print('  $who:', ' '.join(f'{k}={v}' for k, v in re.findall(r'data-value=\"([^\"]+)\" data-raw=\"([^\"]*)\"', main)))
print('  $who: tiles with no events yet:', ' '.join(re.findall(r'<section\b[^>]*data-tile=\"([^\"]+)\"[^>]*data-empty', main)) or 'none')"
done
echo "demo_activity: done. Open $BASE/impact. The README's Try-it cases are untouched."
