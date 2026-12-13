#!/usr/bin/env bash
# PROOF-08: real calls against the running ats-fullapp stack for row 08 (the blind CV, GET /candidates/{id}/blind), for the
# PLAN-08 PROOF log. Run on the host after scripts/fullapp_up.sh:   scripts/proof_08.sh   (about two minutes)
#
# It RESETS the demo database before and after (app.seed --reset), like proof_01/03/05/06/07. Do not run it while someone
# is using the demo data. Every case of fixtures/cv_pii/cases.json is imported through POST /v1/candidates/import and read
# back through the blind route; the only SQL here is read-only, run as postgres. It prints status codes, counts, codes and
# PASS/FAIL only, never a planted value (the Python helper reads cases.json and reports how many values it found).
#
# Covers AC-08-01 to 13 (SPEC-08 "Done when"): live for 02 (every demo CV), 03, 04, 05, 07, 08, 09, 10, 13; 01, 06, 11 (no
# core branching) and 12 are code-level, so step 9 runs their pytest files in the app container (test DB, not the demo DB).
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000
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
blind() { curl -s -o "$J/page" -w '%{http_code}' -b "$J/$1" "${@:3}" "$BASE/candidates/$2/blind"; }  # blind <jar> <id> [curl args]
latency() { # latency <candidate id> <since>: n, p95 (nearest rank), median and max of its cv_masked.latency_ms
  sql "select count(*), percentile_disc(0.95) within group (order by (properties->>'latency_ms')::numeric), percentile_disc(0.5) within group (order by (properties->>'latency_ms')::numeric), max((properties->>'latency_ms')::numeric) from events where event_name = 'cv_masked' and properties->>'candidate_id' = '$1' and ts >= '$2'" | tr '|' ' '
}
cv_events() { sql "select count(*) from events where event_name in ('cv_masked', 'cv_mask_withheld')"; }
case_id() { awk -v c="$1" '$1 == c {print $3}' "$J/cases"; }
# py <command> [args]: reads fixtures/cv_pii/cases.json; prints only counts, codes and hashes
py() { python3 - "$@" <<'PY'
import hashlib, html, json, re, sys, unicodedata
cmd, args = sys.argv[1], sys.argv[2:]
CASES = json.load(open("fixtures/cv_pii/cases.json", encoding="utf-8"))["cases"]
sys.path.insert(0, ".")
from scripts.cv_pii_board import LONG  # the long CV's planted name, email and phone (step 6b)
BY_ID = {c["case_id"]: c for c in CASES}

def fold(t):
    t = t.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").casefold()

def contact_like(v):
    return " " in v or any(ch.isdigit() or ch in "@./" for ch in v)

def left(values, text):  # the tests' rule (assert_masked_as_expected): as entered, upper case, folded for names and contacts
    return sum(1 for v in values if v in text or v.upper() in text.upper() or (contact_like(v) and fold(v) in fold(text)))

def own(case):  # the case's own name, email and phone (two forms)
    return [case["name"], case["email"], case["phone"], "+84" + case["phone"][1:]]

LONG_VALUES = own({"name": LONG["name"], "email": LONG["email"], "phone": LONG["phone"]})

def masked_text(raw):
    m = re.search(r'<div[^>]*data-mask="masked"[^>]*>(.*?)</div>', raw, re.S)
    return html.unescape(m.group(1)) if m else ""

if cmd == "cases":  # cases <file of email_norm|id lines> -> "case_id tenant id" per case
    ids = dict(line.split("|") for line in open(args[0]).read().split())
    for c in CASES:
        print(c["case_id"], c["tenant"], ids.get(c["email"].strip().lower(), "missing"))
elif cmd == "count":
    print(len(CASES))
elif cmd == "expect":  # what judge must print for this case
    c = BY_ID[args[0]]
    print(f"mask={c['expect']} reason={c.get('reason', '-')} left=0 own=0 short=0 kept_missing=0 markers=0 cv_lines=0")
elif cmd == "judge":  # judge <case_id> <page file>
    c, raw = BY_ID[args[0]], open(args[1], encoding="utf-8").read()
    page = html.unescape(raw)
    mask = (re.search(r'data-mask="(\w+)"', raw) or [None, "none"])[1]
    reason = (re.search(r'data-withheld-reason="(\w+)"', raw) or [None, "-"])[1]
    text = masked_text(raw) if mask == "masked" else page
    short = sum(1 for k, n in c["placeholders"].items() if text.count(f"[{k}]") < n)
    kept = sum(1 for v in c.get("kept", []) if v not in text) if mask == "masked" else 0
    markers = len(re.findall(r"Trang \d+ / Page \d+", page))
    lines = [l.strip() for l in c["cv_text"].splitlines() if len(l.strip()) >= 8]
    cv_lines = sum(1 for l in lines if l in page) if mask == "withheld" else 0  # a withheld page shows nothing of the CV
    own_left = sum(1 for v in own(c) if re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", page))
    print(f"mask={mask} reason={reason} left={left(c['absent'], text)} own={own_left} short={short} kept_missing={kept} "
          f"markers={markers} cv_lines={cv_lines}")
elif cmd == "long_left":  # long_left <page file>: how many of the long CV's planted values are on the page
    print(left(LONG_VALUES, html.unescape(open(args[0], encoding="utf-8").read())))
elif cmd == "sha":  # the masked text's SHA-256 on a saved page
    print(hashlib.sha256(masked_text(open(args[0], encoding="utf-8").read()).encode()).hexdigest())
elif cmd == "planted":  # planted <file>: how many planted values (every case's absent values and own contacts) are in it
    text = open(args[0], encoding="utf-8", errors="replace").read()
    folded = fold(text)
    # shortcut: a bare year ("1995") is skipped, it collides with ids and timings; tests/scan_logs.py and pytest cover the rest
    values = {v for c in CASES for v in [*c["absent"], *own(c)] if not (v.isdigit() and len(v) < 6)} | set(LONG_VALUES)
    hit = lambda f, hay: re.search(r"(?<!\w)" + re.escape(f) + r"(?!\w)", hay)
    print(sum(1 for v in values if hit(v, text) or hit(v.upper(), text) or (contact_like(v) and hit(fold(v), folded))))
elif cmd == "pins":  # the six existing fixture files against the SHA-256 pinned in tests/test_masking.py
    src = open("tests/test_masking.py", encoding="utf-8").read()
    pins = dict(re.findall(r'"([\w/]+\.\w+)": "([0-9a-f]{64})"', src.split("PINNED = {", 1)[1].split("}", 1)[0]))
    ok = sum(hashlib.sha256(open(f"fixtures/{n}", "rb").read()).hexdigest() == d for n, d in pins.items())
    print(f"{ok}/{len(pins)}")
PY
}

echo "== 0. Reset, sign in the five personas"
reset
login cb cb_recruiter; login hr cb_hr_exec; login pa silico_pod_a; login pb silico_pod_b; login pc silico_pod_c

echo "== 1. Access: the blind route answers exactly as the CV tab (AC-08-08, AC-08-13)"
CB=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' order by full_name limit 1")
L9=$(sql "select id from candidates where confidentiality_tier = 'exec_band_L9' limit 1")
SI=$(sql "select candidate_id from candidate_sources where external_ref = 'ERP-ENG-136'")
check "no cookie: 401" 401 "$(code "$BASE/candidates/$CB/blind")"
check "a bad JWT: 401" 401 "$(code -b 'pragmati_session=not-a-jwt' "$BASE/candidates/$CB/blind")"
check "own tenant first (so a missing route can't pass): 200" 200 "$(blind cb "$CB")"
check "another tenant's candidate: 404" 404 "$(blind cb "$SI")"
check "exec_band_L9 as the recruiter: 404" 404 "$(blind cb "$L9")"
check "exec_band_L9 as the HR exec: 200, masked" "200 1" "$(blind hr "$L9") $(grep -c 'data-mask="masked"' "$J/page")"
check "another Silico pod sees it, as it sees the CV tab: 200" 200 "$(blind pc "$SI")"
DIFF=0; N=0
for who in cb hr pa pb pc; do
  for id in "$CB" "$L9" "$SI" "$(python3 -c 'import uuid; print(uuid.uuid4())')" not-a-uuid; do
    t=$(code -b "$J/$who" "$BASE/candidates/$id?tab=cv"); b=$(code -b "$J/$who" "$BASE/candidates/$id/blind"); N=$((N+1))
    [ "$t" == "$b" ] || DIFF=$((DIFF+1))
  done
done
check "5 personas x 5 kinds ($N pairs): pairs where the CV-tab code differs from the blind code" 0 "$DIFF"

echo "== 2. Import the cases and the three board exports through the API (202)"
python3 scripts/cv_pii_board.py --tenant carbon_bank --out "$J/cv_pii_cb.csv"
python3 scripts/cv_pii_board.py --tenant silico --out "$J/cv_pii_si.csv"
check "cases, Carbon Bank: 202" 202 "$(code -b "$J/cb" -H "Idempotency-Key: proof08-cb-$$" -F board=topdev -F "file=@$J/cv_pii_cb.csv" "$BASE/v1/candidates/import")"
check "cases, Pod A: 202" 202 "$(code -b "$J/pa" -H "Idempotency-Key: proof08-si-$$" -F board=topdev -F "file=@$J/cv_pii_si.csv" "$BASE/v1/candidates/import")"
for f in "itviec itviec_export.json" "topdev topdev_export.csv" "linkedin linkedin_export.csv"; do
  set -- $f
  check "board export $1: 202" 202 "$(code -b "$J/cb" -H "Idempotency-Key: proof08-$1-$$" -F "board=$1" -F "file=@fixtures/$2" "$BASE/v1/candidates/import")"
done
check "the worker completed all 5 imports" 5 "$(wait_sql 5 60 "select count(*) from events where event_name = 'import_completed'")"
sql "select email_norm || '|' || id from candidates where email_norm is not null" > "$J/ids"
py cases "$J/ids" > "$J/cases"
check "every case became one candidate" "$(py count) 0" "$(wc -l < "$J/cases" | tr -d ' ') $(grep -c missing "$J/cases")"

echo "== 3. Every planted case through the blind route, as its tenant (AC-08-03, 04, 05; withheld: 16, 18, 30)"
BEFORE=$(cv_events); VIEWS=0
while read -r case tenant id; do
  st=$(blind "$([ "$tenant" == carbon_bank ] && echo cb || echo pa)" "$id"); [ "$st" == 200 ] && VIEWS=$((VIEWS+1))
  check "$case ($tenant)" "200 $(py expect "$case")" "$st $(py judge "$case" "$J/page")"
done < "$J/cases"
check "one cv_masked or cv_mask_withheld event per view (AC-08-09)" "$VIEWS" "$(( $(cv_events) - BEFORE ))"
check "withheld events by reason: the three cases' codes" "leftover_digits:1 leftover_money:1 leftover_name_part:1" \
  "$(sql "select string_agg(r || ':' || n, ' ' order by r) from (select properties->>'reason' r, count(*) n from events where event_name = 'cv_mask_withheld' group by 1) x")"

echo "== 4. The profile comes from the tenant, never from the request (Hoang, Dec 7; AC-08-04)"
TAMPER=(-G -d profile=silico -d salary=false -d employers=false -d tenant=silico
        -H 'X-Masking-Profile: {"salary": false, "employers": false}' -H 'X-Tenant: silico' -b 'masking=salary=false;employers=false')
check "CV-PII-13 as Carbon Bank, profile asked in query, header and cookie: salary still masked" "200 $(py expect CV-PII-13)" "$(blind cb "$(case_id CV-PII-13)" "${TAMPER[@]}") $(py judge CV-PII-13 "$J/page")"
check "CV-PII-14 as Pod A, profile asked in query, header and cookie: employers still masked" "200 $(py expect CV-PII-14)" "$(blind pa "$(case_id CV-PII-14)" "${TAMPER[@]}") $(py judge CV-PII-14 "$J/page")"

echo "== 5. Deterministic (AC-08-07), and every demo CV masks clean (AC-08-02, live)"
blind cb "$(case_id CV-PII-01)" > /dev/null; A=$(py sha "$J/page"); blind cb "$(case_id CV-PII-01)" > /dev/null; B=$(py sha "$J/page")
check "CV-PII-01 twice: the same masked text (SHA-256)" "$A" "$B"
W=0; M=0; O=0
while read -r id tenant; do
  st=$(blind "$([ "$tenant" == carbon_bank ] && echo hr || echo pa)" "$id")
  if [ "$st" != 200 ]; then O=$((O+1)); elif grep -q 'data-mask="withheld"' "$J/page"; then W=$((W+1)); else M=$((M+1)); fi
done < <(sql "select id, tenant_id from candidates where email_norm is null or email_norm not like 'test.cvpii.%' order by id" | tr '|' ' ')
echo "  ($M demo CVs masked: the seed and the three board exports, both tenants)"
check "every other candidate in the demo DB: withheld, not-200" "0 0" "$W $O"

echo "== 6. Latency: mask() + check, 40 views of the largest fixture CV (AC-08-10)"
read -r BIG BIG_T BIG_LEN <<<"$(sql "select id, tenant_id, length(cv_text) from candidates where email_norm is null or email_norm not like 'test.cvpii.%' order by length(cv_text) desc limit 1" | tr '|' ' ')"
T0=$(sql "select clock_timestamp()")
for _ in $(seq 1 40); do blind "$([ "$BIG_T" == carbon_bank ] && echo hr || echo pa)" "$BIG" > /dev/null; done
read -r LN LP95 LMED LMAX <<<"$(latency "$BIG" "$T0")"
echo "  latency: n=$LN p95=$LP95 ms (nearest rank; median $LMED, max $LMAX) on the largest fixture CV ($BIG_LEN characters)"
check "n = 40 cv_masked events" 40 "$LN"
check "p95 <= 50 ms" yes "$(python3 -c "print('yes' if ${LP95:-999} <= 50 else 'no')")"

echo "== 6b. Latency on a long CV (cv_pii_board.py --long, about 28,000 characters), 40 views (AC-08-10)"
python3 scripts/cv_pii_board.py --tenant carbon_bank --long --out "$J/cv_long.csv"
check "the long CV, Carbon Bank recruiter: 202" 202 "$(code -b "$J/cb" -H "Idempotency-Key: proof08-long-$$" -F board=topdev -F "file=@$J/cv_long.csv" "$BASE/v1/candidates/import")"
check "the worker completed the import" 6 "$(wait_sql 6 60 "select count(*) from events where event_name = 'import_completed'")"
read -r LONG_ID LONG_LEN <<<"$(sql "select id, length(cv_text) from candidates where email_norm = 'test.cvpii.long@example.vn'" | tr '|' ' ')"
T0=$(sql "select clock_timestamp()"); OK=0
for _ in $(seq 1 40); do [ "$(blind cb "$LONG_ID")" == 200 ] && grep -q 'data-mask="masked"' "$J/page" && OK=$((OK+1)); done
check "40 views as the recruiter: 200 and masked" 40 "$OK"
check "the planted name, email and phone (both forms) on the page" 0 "$(py long_left "$J/page")"
read -r LN LP95 LMED LMAX <<<"$(latency "$LONG_ID" "$T0")"
echo "  latency: n=$LN p95=$LP95 ms (nearest rank; median $LMED, max $LMAX) on the long CV ($LONG_LEN characters)"
check "n = 40 cv_masked events" 40 "$LN"
check "p95 <= 50 ms" yes "$(python3 -c "print('yes' if ${LP95:-999} <= 50 else 'no')")"

echo "== 7. Events, outbox and logs hold no planted or personal value (AC-08-09)"
MASKED_KEYS="candidate_id,latency_ms,n_address,n_age,n_birth_date,n_email,n_employer,n_ethnicity,n_gender,n_marital_status,n_name,n_national_id,n_phone,n_referee,n_religion,n_salary,n_url,purpose,rules_version"
keys() { sql "select count(*) from events where event_name = '$1' and (select string_agg(k, ',' order by k) from jsonb_object_keys(properties) k) <> '$2'"; }
check "cv_masked: every event has exactly the allowed keys" 0 "$(keys cv_masked "$MASKED_KEYS")"
check "cv_mask_withheld: every event has exactly the allowed keys" 0 "$(keys cv_mask_withheld "candidate_id,hits,latency_ms,purpose,reason,rules_version")"
check "purpose and rules version: preview and m3 only (m3: FIX-06)" "preview m3" "$(sql "select string_agg(distinct properties->>'purpose', ',') || ' ' || string_agg(distinct properties->>'rules_version', ',') from events where event_name in ('cv_masked', 'cv_mask_withheld')")"
sql "select row_to_json(e)::text from events e" > "$J/events"
sql "select row_to_json(o)::text from outbox o" > "$J/outbox"
docker compose logs --no-color app sims worker > "$J/logs" 2>&1
for f in events outbox logs; do
  check "$f: planted values found (every case's values and own contacts)" 0 "$(py planted "$J/$f")"
  out=$(docker compose exec -T app python tests/scan_logs.py < "$J/$f"); st=$?
  echo "  $f: $out"; check "$f: every name, email, phone and national ID in the demo DB (tests/scan_logs.py)" 0 "$st"
done
check "access log: the blind route's template, and never a raw blind path" "yes 0" \
  "$(grep -q 'route=/candidates/{candidate_id}/blind status=200' "$J/logs" && echo yes || echo no) $(grep -cE '/candidates/[0-9a-f-]{36}/blind' "$J/logs")"

echo "== 8. The six existing fixture files are unchanged (AC-08-02)"
check "SHA-256 equal to the pins in tests/test_masking.py" 6/6 "$(py pins)"

echo "== 9. Code-level ACs: their pytest files in the app container (the test DB, not the demo DB)"
for t in "test_cv_text_paths.py AC-08-01" "test_masking.py AC-08-02,03,05,07,12" "test_leftover_check.py AC-08-06" \
         "test_blind_cv_route.py AC-08-08,13" "test_no_core_branching.py AC-08-11"; do
  set -- $t
  line=$(docker compose exec -T app pytest "tests/$1" -q --no-header -p no:randomly -o addopts="" 2>&1 | tail -1)
  echo "  $1: $line"
  check "$1 ($2): 0 failed" 0 "$(grep -cE 'failed|error' <<<"$line")"
done

echo "== 10. Reset the demo database"
reset
echo; echo "PROOF-08: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-08 live checks: ALL PASS" || echo "PROOF-08 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
