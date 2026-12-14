#!/usr/bin/env bash
# PROOF-01: real calls against the running stack (app + worker + db), for the PLAN-01 PROOF log.
# Run on the host after `scripts/fullapp_up.sh`:   scripts/proof_01.sh
#
# It RESETS the demo database before and after (`app.seed --reset`), as PLAN-01 "Verification plan" decided on Dec 4:
# every live check that writes runs between two resets. Do not run it while someone is using the demo data.
# It prints counts, ids and status codes only, never a name, email, phone or national ID.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000
J=$(mktemp -d)
trap 'rm -rf "$J"' EXIT
FAILS=0

reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -tAc "$1"; }
login() { curl -s -c "$J/$1" -o /dev/null -d "persona=$2" "$BASE/login"; }
check() { # check "what" expected actual
  if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS + 1)); fi
}
json() { python3 -c "import sys, json; print(json.load(sys.stdin).get('$1'))"; }

# upload <jar> <board> <file> <key>  ->  sets CODE, SECS, JOB
upload() {
  local out; out=$(curl -s -b "$J/$1" -o "$J/body" -w "%{http_code} %{time_total}" -H "Idempotency-Key: $4" -F "board=$2" -F "file=@$3" "$BASE/v1/candidates/import")
  CODE=${out% *}; SECS=${out#* }; JOB=$(json job_id < "$J/body" 2>/dev/null || echo "")
}
wait_done() { # wait_done <jar> <job>: poll until done / failed (30 s), print the counts
  for _ in $(seq 1 60); do
    curl -s -b "$J/$1" "$BASE/v1/imports/$2" > "$J/job"
    local s; s=$(json status < "$J/job")
    [ "$s" == "done" ] || [ "$s" == "failed" ] && break
    sleep 0.5
  done
  python3 -c "import json; j = json.load(open('$J/job')); print('{}/{}/{}'.format(j['created'], j['merged'], j['needs_review']), j['status'], j['error_code'])"
}

echo "== 0. reset before"; reset

echo "== 1. Import: three exports as the Carbon Bank recruiter (202 at once, then the worker)"
login cb cb_recruiter
# (bash 3.2 on macOS has no associative arrays, so these are functions)
want() { case $1 in itviec) echo "20/3/0";; topdev) echo "12/8/1";; linkedin) echo "10/10/1";; esac; }
file_of() { case $1 in itviec) echo fixtures/itviec_export.zip;; topdev) echo fixtures/topdev_export.csv;; linkedin) echo fixtures/linkedin_export.csv;; esac; }
for board in itviec topdev linkedin; do
  upload cb "$board" "$(file_of "$board")" "proof-$board"
  check "$board upload status" 202 "$CODE"
  check "$board 202 in under 1.2 s" yes "$(python3 -c "print('yes' if $SECS < 1.2 else 'no ($SECS s)')")"
  echo "  $board: job $JOB, reply in ${SECS}s"
  result=$(wait_done cb "$JOB"); check "$board created/merged/needs_review" "$(want "$board") done None" "$result"
  [ "$board" == "itviec" ] && ITVIEC_JOB=$JOB
  [ "$board" == "topdev" ] && TOPDEV_JOB=$JOB
done
check "recruiter sees (15 seeded + 42 new)" 57 "$(sql "select count(*) from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard'")"

echo "== 2. Idempotency and bad requests"
upload cb itviec fixtures/itviec_export.zip "proof-itviec"; check "same key + same file: 202" 202 "$CODE"
check "same key + same file: same job_id" "$ITVIEC_JOB" "$JOB"
upload cb itviec fixtures/itviec_export.json "proof-itviec"; check "same key + different file" 409 "$CODE"
check "no key" 400 "$(curl -s -b "$J/cb" -o /dev/null -w '%{http_code}' -F board=itviec -F file=@fixtures/topdev_export.csv "$BASE/v1/candidates/import")"
check "bad board" 422 "$(curl -s -b "$J/cb" -o /dev/null -w '%{http_code}' -H 'Idempotency-Key: k1' -F board=indeed -F file=@fixtures/topdev_export.csv "$BASE/v1/candidates/import")"
head -c 10500000 /dev/zero > "$J/big.bin"
check "file over 10 MB" 413 "$(curl -s -b "$J/cb" -o /dev/null -w '%{http_code}' -H 'Idempotency-Key: k2' -F board=topdev -F "file=@$J/big.bin" "$BASE/v1/candidates/import")"
check "no cookie" 401 "$(curl -s -o /dev/null -w '%{http_code}' -H 'Idempotency-Key: k3' -F board=topdev -F file=@fixtures/topdev_export.csv "$BASE/v1/candidates/import")"

echo "== 3. A 150-row file (the case's '25 CVs gives 504' problem)"
python3 - "$J/big150.csv" <<'PY'
import csv, sys
with open(sys.argv[1], "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["topdev_id", "full_name", "email", "phone", "skills", "years_experience", "cv_text"])
    for n in range(150):
        w.writerow([f"PROOF-{n}", f"Proof Person {n}", f"proof{n}@example.vn", f"+84911{n:06d}", "Go;SQL", 5, "cv"])
PY
upload cb topdev "$J/big150.csv" "proof-150"; check "150 rows: status" 202 "$CODE"
check "150 rows: 202 in under 1.2 s" yes "$(python3 -c "print('yes' if $SECS < 1.2 else 'no ($SECS s)')")"
check "150 rows: created/merged/needs_review" "150/0/0 done None" "$(wait_done cb "$JOB")"

echo "== 4. Search, profile, notes (Silico)"
login a silico_pod_a; login b silico_pod_b; login c silico_pod_c
count() { grep -o 'data-candidate-id' | wc -l | tr -d ' '; }
check "Pod B: Go + senior + available" 0 "$(curl -s -b "$J/b" "$BASE/pool/results?skill=Go&seniority=senior&availability=available" | count)"
check "Pod B: Go (every pod)" 8 "$(curl -s -b "$J/b" "$BASE/pool/results?skill=Go" | count)"
check "pool_search.pods_covered" 3 "$(sql "select properties->>'pods_covered' from events where event_name = 'pool_search' and tenant_id = 'silico' order by id desc limit 1")"
COLLISION=$(curl -s -b "$J/b" "$BASE/pool/results?skill=.NET" | grep -o 'data-candidate-id="[^"]*"' | head -1 | cut -d'"' -f2)
NOTE="proof-note-$RANDOM"
check "Pod A adds a note" 303 "$(curl -s -b "$J/a" -o /dev/null -w '%{http_code}' -d "body=$NOTE" "$BASE/candidates/$COLLISION/notes")"
check "Pod A sees its note" 1 "$(curl -s -b "$J/a" "$BASE/candidates/$COLLISION" | grep -c "$NOTE")"
check "Pod B does not see Pod A's note" 0 "$(curl -s -b "$J/b" "$BASE/candidates/$COLLISION" | grep -c "$NOTE")"
check "empty note" 422 "$(curl -s -b "$J/a" -o /dev/null -w '%{http_code}' -d "body=" "$BASE/candidates/$COLLISION/notes")"
check "Pod C Log contact (acknowledged collision)" 303 "$(curl -s -b "$J/c" -o /dev/null -w '%{http_code}' -d 'acknowledge=yes' --data-urlencode 'ack_reason=Pod C client requested backup coverage for .NET role.' "$BASE/candidates/$COLLISION/contact")"
# Counts the contacted flags on one search result, by its data-* markers (never the text or the layout: a restyle broke
# the old text match on Dec 5).
result_flags() { # result_flags <candidate>  (the results page on stdin) -> how many contacted-by flags that result has
  python3 -c '
import sys
cid, page = sys.argv[1], sys.stdin.read()
blocks = [b for b in page.split("data-candidate-id=\"")[1:] if b.startswith(cid + "\"")]
print(blocks[0].count("data-flag=\"contacted-by-") if blocks else 0)' "$1"
}
check "Pod C sees 'by your pod' and 'by another pod'" 2 "$(curl -s -b "$J/c" "$BASE/pool/results?skill=.NET" | result_flags "$COLLISION")"
check "no pod name in Pod B's profile and search" 0 "$( (curl -s -b "$J/b" "$BASE/candidates/$COLLISION"; curl -s -b "$J/b" "$BASE/pool/results?skill=.NET") | sed -n '/<main>/,/<\/main>/p' | grep -ciE '\bpod[ -]?[ac]\b')"

echo "== 5. Break it"
L9=$(sql "select id from candidates where confidentiality_tier = 'exec_band_L9'")
login hr cb_hr_exec
check "recruiter: L9 profile" 404 "$(curl -s -b "$J/cb" -o /dev/null -w '%{http_code}' "$BASE/candidates/$L9")"
check "recruiter: unknown id" 404 "$(curl -s -b "$J/cb" -o /dev/null -w '%{http_code}' "$BASE/candidates/00000000-0000-0000-0000-000000000000")"
check "HR exec: L9 profile" 200 "$(curl -s -b "$J/hr" -o /dev/null -w '%{http_code}' "$BASE/candidates/$L9")"
check "Silico Pod A: a Carbon Bank candidate" 404 "$(curl -s -b "$J/a" -o /dev/null -w '%{http_code}' "$BASE/candidates/$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' limit 1")")"
check "Silico: a Carbon Bank import job (JSON)" 404 "$(curl -s -b "$J/a" -o /dev/null -w '%{http_code}' "$BASE/v1/imports/$TOPDEV_JOB")"
check "Silico: a Carbon Bank import job (page)" 404 "$(curl -s -b "$J/a" -o /dev/null -w '%{http_code}' "$BASE/imports/$TOPDEV_JOB")"
check "recruiter: notes on L9" 404 "$(curl -s -b "$J/cb" -o /dev/null -w '%{http_code}' -d 'body=x' "$BASE/candidates/$L9/notes")"
for path in /pool "/pool/results?skill=Go" "/candidates/$L9" /imports; do
  check "no cookie: GET $path" 401 "$(curl -s -o /dev/null -w '%{http_code}' "$BASE$path")"
done
FORGED=$(docker compose exec -T app python -c "
import jwt
from app import settings
import time
now = int(time.time())
# everything valid (signature, expiry, a real persona key) except the role
print(jwt.encode({'tenant_id': 'carbon_bank', 'pod_id': 'cb-ta', 'role': 'system', 'persona': 'cb_recruiter', 'iat': now, 'exp': now + 600}, settings.jwt_secret(), algorithm='HS256'))")
check "a correctly signed JWT with role=system" 401 "$(curl -s -o /dev/null -w '%{http_code}' -b "pragmati_session=$FORGED" "$BASE/pool/results")"
check "recruiter's search for the L9 name finds nobody" 0 "$(curl -s -b "$J/cb" -G --data-urlencode "q=$(sql "select full_name from candidates where id = '$L9'")" "$BASE/pool/results" | count)"

echo "== 6. Database roles (AC-01-22)"
docker compose exec -T app python - <<'PY'
import sys
import psycopg
from app import settings

fails = 0
def check(what, expected, actual):
    global fails
    ok = expected == actual
    fails += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {what} (= {actual})" if ok else f"  FAIL  {what}: expected {expected}, got {actual}")

def count(dsn, tenant, role, query):
    with psycopg.connect(dsn) as conn:  # one transaction: set_config(..., true) lasts until it ends
        if tenant is not None:
            conn.execute("select set_config('app.tenant_id', %s, true)", (tenant,))
        if role is not None:
            conn.execute("select set_config('app.role', %s, true)", (role,))
        return conn.execute(query).fetchone()[0]

L9 = "select count(*) from candidates where confidentiality_tier = 'exec_band_L9'"
with psycopg.connect(settings.admin_dsn()) as admin:
    flags = admin.execute("select rolsuper, rolbypassrls from pg_roles where rolname = 'pragmati_worker'").fetchone()
    owned = admin.execute("select count(*) from pg_tables where schemaname = 'public' and tableowner = 'pragmati_worker'").fetchone()[0]
check("pragmati_worker superuser / bypassrls", (False, False), flags)
check("tables owned by pragmati_worker", 0, owned)
check("pragmati_app + app.role=system: L9 rows", 0, count(settings.app_dsn(), "carbon_bank", "system", L9))
check("pragmati_app + hr_exec: L9 rows", 1, count(settings.app_dsn(), "carbon_bank", "hr_exec", L9))
check("pragmati_worker + carbon_bank + system: L9 rows", 1, count(settings.worker_dsn(), "carbon_bank", "system", L9))
check("pragmati_worker with no tenant: candidates", 0, count(settings.worker_dsn(), None, "system", "select count(*) from candidates"))
for table in ("candidates", "candidate_sources", "submittals", "pod_notes", "import_jobs", "import_rows", "outbox", "events", "hires"):
    check(f"pragmati_worker + carbon_bank + system: silico rows in {table}", 0,
          count(settings.worker_dsn(), "carbon_bank", "system", f"select count(*) from {table} where tenant_id = 'silico'"))
sys.exit(1 if fails else 0)
PY
[ $? -eq 0 ] || FAILS=$((FAILS + 1))

echo "== 7. No personal data outside the candidate record (AC-01-11, AC-00-18)"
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
print(f"  scanned {events} events and {outbox} outbox rows against every name, email, phone and national ID in the DB: {len(hits)} found")
sys.exit(1 if hits else 0)
PY
[ $? -eq 0 ] || FAILS=$((FAILS + 1))
docker compose logs --no-color app worker db | docker compose exec -T app python tests/scan_logs.py | sed 's/^/  /'
[ "${PIPESTATUS[1]}" -eq 0 ] || FAILS=$((FAILS + 1))
APP_LOGS=$(docker compose logs --no-color app)
check "app log: uvicorn access lines (INFO: ... \"GET ...\")" 0 "$(grep -c 'INFO: .*"\(GET\|POST\) ' <<<"$APP_LOGS")"
check "app log: a query string" 0 "$(grep -c 'access: .*?' <<<"$APP_LOGS")"
check "app log: the search route is logged as a template" yes "$(grep -q 'route=/pool/results status=200' <<<"$APP_LOGS" && echo yes || echo no)"

echo "== 8. reset after"; reset
echo
if [ "$FAILS" -eq 0 ]; then echo "PROOF-01 live checks: ALL PASS"; else echo "PROOF-01 live checks: $FAILS FAILED"; exit 1; fi
