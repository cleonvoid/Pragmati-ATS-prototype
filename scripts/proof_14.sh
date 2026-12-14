#!/usr/bin/env bash
# PROOF-14: real calls against the running ats-fullapp stack for row 14 (erasure, retention, events append-only), for the
# PLAN-14 PROOF log. Run on the host after scripts/fullapp_up.sh, with 017-020 on the demo DB and no ceiling:
#   scripts/proof_14.sh
#
# It RESETS the demo database before and after (app.seed --reset). Do not run it while someone is using the demo data.
# Flows go through HTTP (curl) as the real personas; SQL runs as postgres. The personal values of each person erased here are
# captured just before the erasure (tests/pii_scan.person_values) and searched for afterwards in every text, text[] and jsonb
# column of every table we own and in the container logs. It prints counts, ids, status codes and table.column names only,
# never a value. Dashboards were cut from row 14 (B-43), so there are no tile checks here.
# Bash 3.2 (macOS) compatible.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs
source scripts/require_proof_env.sh  # refuses unless the stack runs AI_SCORING=standin and DEMO_INSPECTOR=0

BASE=http://localhost:8000
J=$(mktemp -d); FAILS=0; PASSES=0
trap 'rm -rf "$J"' EXIT
check() { if [ "$2" == "$3" ]; then echo "  PASS  $1 (= $3)"; PASSES=$((PASSES+1)); else echo "  FAIL  $1: expected $2, got $3"; FAILS=$((FAILS+1)); fi; }
sql()   { docker compose exec -T db psql -U postgres -d pragmati -qtAc "$1"; }
login() { curl -s -o /dev/null -c "$J/$1" -d persona="$2" "$BASE/login"; }
code()  { curl -s -o "$J/body" -w '%{http_code}' "$@"; }
reset() { docker compose exec -T app python -m app.seed --reset | tail -1; }
wait_job() { for _ in $(seq 1 60); do [ "$(sql "select status from import_jobs where id = '$1'")" = done ] && return; sleep 0.25; done; }
job_id() { python3 -c "import json,sys; print(json.load(sys.stdin)['job_id'])"; }
# The scan helper (python in the app container; `capture` and `find` below). Two kinds of value:
#   IDENTIFIERS (name, email, phone in every form, national ID, source/board ids, raw-row names and ids) are never dropped. If
#   another live candidate holds the same identifier, the scan still looks for it and only skips that other candidate's rows
#   (by candidate id), never the value.
#   LINES (CV text and import text over 20 characters that are not an identifier) are dropped only if another candidate's CV
#   or another import row holds the same line (boilerplate like "--- Trang 1 / Page 1 ---").
IFS= read -r -d '' SCAN_PY <<'PY'
import sys, os, json, collections, psycopg
sys.path.insert(0, "/code/tests")
import pii_scan
from app import settings

RAW_ID_KEYS = ("topdev_id", "itviec_id", "Profile URL")

def identifiers(c, cid):
    ids = set()
    name, email, phone, email_norm, phone_norm = c.execute(
        "select full_name, email, phone, email_norm, phone_norm from candidates where id = %s", (cid,)).fetchone()
    ids |= {name, email, email_norm}
    pii_scan._add_phone(ids, phone, phone_norm)
    for ref, email, phone, en, pn in c.execute(
            "select external_ref, email, phone, email_norm, phone_norm from candidate_sources where candidate_id = %s", (cid,)):
        ids |= {ref, email, en}
        pii_scan._add_phone(ids, phone, pn)
    for (nid,) in c.execute("select national_id from hires where candidate_id = %s", (cid,)):
        ids.add(nid)
    for raw, edited in c.execute("select raw, edited from import_rows where candidate_id = %s", (cid,)):
        for fields in (raw, edited):
            ids |= pii_scan._raw_row_pii(fields)
            if isinstance(fields, dict):
                ids |= {fields[k] for k in RAW_ID_KEYS if isinstance(fields.get(k), str)}
    return {v for v in ids if v}

def holders(c, cid, v):
    """Other candidates that hold this identifier themselves."""
    return sorted({r[0] for r in c.execute(
        """select id::text from candidates where id <> %(c)s and (lower(full_name) = lower(%(v)s) or lower(email) = lower(%(v)s)
               or email_norm = lower(%(v)s) or phone = %(v)s or phone_norm = %(v)s)
           union select candidate_id::text from candidate_sources where candidate_id <> %(c)s and (lower(email) = lower(%(v)s)
               or email_norm = lower(%(v)s) or phone = %(v)s or phone_norm = %(v)s or external_ref = %(v)s)
           union select candidate_id::text from hires where candidate_id <> %(c)s and national_id = %(v)s""", {"c": cid, "v": v})})

def shared_line(c, cid, v):
    return c.execute(
        "select exists (select 1 from candidates where id <> %(c)s and position(lower(%(v)s) in lower(cv_text)) > 0)"
        " or exists (select 1 from import_rows where candidate_id is distinct from %(c)s and"
        " position(lower(%(v)s) in lower(raw::text || coalesce(edited::text, ''))) > 0)", {"c": cid, "v": v}).fetchone()[0]

def capture(c, cid):
    everything = pii_scan.person_values(c, cid)
    ids = identifiers(c, cid)
    lines = everything - ids
    dropped = sorted(v for v in lines if shared_line(c, cid, v))
    kept = (ids | lines) - set(dropped)
    exclude = {v: h for v in sorted(ids) if (h := holders(c, cid, v))}
    print(f"    capture {cid[:8]}: values captured {len(ids) + len(lines)} (identifiers {len(ids)}, CV/import lines {len(lines)}), "
          f"dropped {len(dropped)} shared lines, scanned {len(kept)}; identifiers also held by another candidate: {len(exclude)}", file=sys.stderr)
    for line in dropped:
        print(f"      dropped line: {line}", file=sys.stderr)
    print(json.dumps({"values": sorted(kept), "exclude": exclude}))

def find(c, data, use_exclude):
    cols = pii_scan.owned_text_columns(c)
    with_cid = {t for (t,) in c.execute("select table_name from information_schema.columns "
                                         "where table_schema = 'public' and column_name = 'candidate_id'")}
    hits = collections.Counter()
    for table, column in cols:
        owner = "id::text" if table == "candidates" else "candidate_id::text" if table in with_cid else "null::text"
        rows = [(t.lower(), who) for t, who in c.execute(
            f'select "{column}"::text, {owner} from "{table}" where "{column}" is not null')]
        for v in data["values"]:
            skip = set(data["exclude"].get(v, [])) if use_exclude else set()
            n = sum(1 for text, who in rows if v.lower() in text and who not in skip)
            if n:
                hits[f"{table}.{column}"] += n
    print(len(data["values"]), sum(hits.values()), ",".join(sorted(hits)) or "-")

with psycopg.connect(settings.admin_dsn(), autocommit=True) as c:
    if sys.argv[1] == "capture":
        capture(c, sys.argv[2])
    else:
        find(c, json.load(sys.stdin), not os.environ.get("NOEXCL"))
PY
# capture <candidate id> > file.json: the JSON to scan for (before erasure); the report of what was dropped goes to stderr
capture() { docker compose exec -T app python -c "$SCAN_PY" capture "$1"; }
# find_db < file.json: "<values scanned> <hits> <table.column list>" (counts and columns only; NOEXCL=1 turns the exclusion off)
find_db() { docker compose exec -T -e NOEXCL="${NOEXCL:-}" app python -c "$SCAN_PY" find; }
# vals <file.json>: the scanned values as a JSON list (for the log scan)
vals() { python3 -c "import json,sys; print(json.dumps(json.load(open(sys.argv[1]))['values']))" "$1"; }
# find_logs <values json>: how many of the values appear in the logs of app, worker and sims (the count only)
find_logs() { docker compose logs --no-color app worker sims | docker compose exec -T -e VALS="$1" app python -c '
import os, sys, json
text = sys.stdin.read().lower()
print(sum(1 for v in json.loads(os.environ["VALS"]) if v.lower() in text))
'; }
# plant <n> <tag>: n fake Silico candidates, no consent, no sources; prints their ids
plant() { docker compose exec -T app python - "$@" <<'PY'
import sys, psycopg
from app import settings
from app.seed import insert_candidate
n, tag = int(sys.argv[1]), sys.argv[2]
with psycopg.connect(settings.admin_dsn(), autocommit=True) as conn:
    for i in range(n):
        k = 14000 + i
        person = {"name": f"Proof Fourteen {tag}{i}", "email": f"test.proof14.{tag}{i}@example.vn", "phone": f"0966{k:06d}",
                  "skills": ["Proof14"], "cv": f"Proof Fourteen {tag}{i} kept a very long private line of CV text here\n"}
        print(insert_candidate(conn, "silico", person, seniority="senior", availability="available"))
PY
}
events_hash() { sql "select md5(coalesce(string_agg(id::text || event_name || properties::text, ',' order by id), '')) from events where id <= $1"; }

echo "== 0. 017-020 on the demo DB, no ceiling, nothing failing at start; reset; sign in"
check "schema_migrations: 017, 018, 019 and 020 are applied" 4 "$(sql "select count(*) from schema_migrations where name in ('017_events_append_only.sql', '018_erasure.sql', '019_eraser_locks.sql', '020_dashboards_and_activity.sql')")"
check "app and worker logs: no ceiling or one >= 020, applied up to >= 020" yes "$(migrated_to 020 app worker)"
check "docker-compose.yml: no MIGRATIONS_MAX line" 0 "$(grep -c '^ *MIGRATIONS_MAX:' docker-compose.yml)"
check "worker log: a retention sweep ran at start and none failed" "yes 0" "$([ "$(docker compose logs --no-color worker | grep -c 'worker: retention sweep carbon_bank')" -ge 1 ] && echo yes || echo no) $(docker compose logs --no-color worker | grep -c 'retention sweep failed')"
reset
login hr cb_hr_exec; login rec cb_recruiter; login lead silico_delivery_lead; login pa silico_pod_a; login pb silico_pod_b

echo "== 1. Erase as Carbon Bank HR exec, over HTTP (AC-14-02, 03, 05)"
JOB=$(curl -s -b "$J/hr" -H "Idempotency-Key: proof14-topdev" -F board=topdev -F file=@fixtures/topdev_export.csv "$BASE/v1/candidates/import" | job_id)
wait_job "$JOB"
CB=$(sql "select c.id from candidates c join candidate_sources s on s.candidate_id = c.id where c.tenant_id = 'carbon_bank' and s.board = 'topdev' and c.confidentiality_tier = 'standard' and not exists (select 1 from hires h where h.candidate_id = c.id) order by c.created_at desc limit 1")
check "an imported, unhired Carbon Bank candidate was found" 36 "${#CB}"
capture "$CB" > "$J/v_cb"
check "before: the scan finds this person (values / hits > 0)" yes "$(set -- $(find_db < "$J/v_cb"); [ "$1" -gt 0 ] && [ "$2" -gt 0 ] && echo yes || echo "no: $*")"
MAXEV=$(sql "select max(id) from events"); H0=$(events_hash "$MAXEV")
check "recruiter: DELETE → 403 (not an erasing role), nothing changed" "403 yes" "$(code -X DELETE -b "$J/rec" "$BASE/v1/candidates/$CB") $([ "$(sql "select erased_at is null from candidates where id = '$CB'")" = t ] && echo yes || echo no)"
check "signed out: DELETE → 401" 401 "$(code -X DELETE "$BASE/v1/candidates/$CB")"
check "HR exec: DELETE → 200" 200 "$(code -X DELETE -b "$J/hr" "$BASE/v1/candidates/$CB")"
check "  body: erased true, an erasure_id, per-table row counts" "true yes yes" "$(python3 -c "import json; b=json.load(open('$J/body')); print(str(b['erased']).lower(), 'yes' if len(b['erasure_id'])==36 else 'no', 'yes' if b['rows'].get('candidates')==1 else 'no')")"
check "  the same DELETE again → 404; the candidate page → 404" "404 404" "$(code -X DELETE -b "$J/hr" "$BASE/v1/candidates/$CB") $(code -b "$J/hr" "$BASE/candidates/$CB")"
check "  after: 0 hits in any table we own (the person's values captured just before)" "0" "$(set -- $(find_db < "$J/v_cb"); echo "$2 $3" | sed 's/ -$//')"
check "  after: 0 of the values in the app, worker and sims logs" 0 "$(find_logs "$(vals "$J/v_cb")")"
check "  the tombstone: same id, personal columns cleared, erased_at set" "t" "$(sql "select full_name = '' and email is null and phone is null and cv_text = '' and erased_at is not null from candidates where id = '$CB'")"
check "  events written before the erasure are unchanged (hash of ids <= $MAXEV)" "$H0" "$(events_hash "$MAXEV")"
check "  one candidate_erased event, ui_trigger erase_api, counts only (no value, no name)" "1 erase_api" "$(sql "select count(*) || ' ' || max(ui_trigger) from events where event_name = 'candidate_erased' and properties->>'candidate_id' = '$CB'")"
check "  the app role may not update or delete events" "f f" "$(sql "select has_table_privilege('pragmati_app', 'events', 'update') || ' ' || has_table_privilege('pragmati_app', 'events', 'delete')" | sed 's/false/f/g; s/true/t/g')"

echo "== 2. A candidate with a hire → 409 hire_exists (AC-14-04)"
HIRED=$(sql "select candidate_id from hires where tenant_id = 'carbon_bank' and status <> 'cancelled' order by created_at limit 1")
capture "$HIRED" > "$J/v_hired"; NAME_BEFORE=$(sql "select md5(full_name || coalesce(email,'')) from candidates where id = '$HIRED'")
check "HR exec: DELETE a candidate with a hire → 409" 409 "$(code -X DELETE -b "$J/hr" "$BASE/v1/candidates/$HIRED")"
check "  error hire_exists, with a message" "hire_exists yes" "$(python3 -c "import json; b=json.load(open('$J/body')); print(b['error'], 'yes' if b.get('message') else 'no')")"
check "  nothing changed: the person still has the same values, not erased" "$NAME_BEFORE f" "$(sql "select md5(full_name || coalesce(email,'')) || ' ' || (erased_at is not null)::text from candidates where id = '$HIRED'" | sed 's/true/t/; s/false/f/')"
check "  one candidate_erase_refused event, reason hire_exists" "1" "$(sql "select count(*) from events where event_name = 'candidate_erase_refused' and properties->>'candidate_id' = '$HIRED' and properties->>'reason' = 'hire_exists'")"

echo "== 3. Erase as the Silico Delivery lead (no pod): a board import (AC-14-05, 13, 14)"
JOB=$(curl -s -b "$J/pa" -H "Idempotency-Key: proof14-silico-demo" -F board=topdev -F file=@fixtures/silico_topdev_demo.csv "$BASE/v1/candidates/import" | job_id)
wait_job "$JOB"
ALPHA=$(sql "select id from candidates where tenant_id = 'silico' and full_name = 'Demo Erasable Alpha'")
BETA=$(sql "select id from candidates where tenant_id = 'silico' and full_name = 'Demo Erasable Beta'")
check "Pod A imported silico_topdev_demo.csv: two fake candidates" "36 36" "${#ALPHA} ${#BETA}"
capture "$ALPHA" > "$J/v_alpha"
check "Silico recruiter (Pod B): DELETE → 403" 403 "$(code -X DELETE -b "$J/pb" "$BASE/v1/candidates/$ALPHA")"
check "Carbon Bank HR exec: DELETE a Silico id → 404 (another tenant)" 404 "$(code -X DELETE -b "$J/hr" "$BASE/v1/candidates/$ALPHA")"
check "Delivery lead: DELETE → 200" 200 "$(code -X DELETE -b "$J/lead" "$BASE/v1/candidates/$ALPHA")"
check "  after: 0 hits in any table, 0 in the logs" "0 0" "$(set -- $(find_db < "$J/v_alpha"); echo "$2") $(find_logs "$(vals "$J/v_alpha")")"
check "  the event's context: role delivery_lead, no pod_id, ui_trigger erase_api" "delivery_lead  erase_api" "$(sql "select tenant_context->>'role' || ' ' || coalesce(tenant_context->>'pod_id', '') || ' ' || ui_trigger from events where event_name = 'candidate_erased' and properties->>'candidate_id' = '$ALPHA'")"
check "  the other demo candidate (Beta) is untouched" f "$(sql "select erased_at is not null from candidates where id = '$BETA'" | sed 's/true/t/; s/false/f/')"

echo "== 3b. Two candidates with the same full name: the name is still scanned for, only the other person's rows are skipped (AC-14-02)"
TW=$(docker compose exec -T app python - <<'PY'
import psycopg
from app import settings
from app.seed import insert_candidate
with psycopg.connect(settings.admin_dsn(), autocommit=True) as conn:
    for tag, phone in (("a", "0977140001"), ("b", "0977140002")):
        person = {"name": "Proof Fourteen Twin", "email": f"test.proof14.twin{tag}@example.vn", "phone": phone, "skills": ["ProofTwin14"],
                  "cv": f"Proof Fourteen Twin kept a very long private line of CV text here ({tag})\n"}
        print(insert_candidate(conn, "silico", person, seniority="senior", availability="available"))
PY
)
set -- $TW; TA=$1; TB=$2
check "two Silico candidates with the same full name were planted" "36 36 2" "${#TA} ${#TB} $(sql "select count(*) from candidates where full_name = 'Proof Fourteen Twin'")"
sql "insert into pod_notes (tenant_id, pod_id, candidate_id, body) values ('silico', 'pod-a', '$TA', 'Proof Fourteen Twin called back'), ('silico', 'pod-a', '$TB', 'Proof Fourteen Twin called back')" >/dev/null
capture "$TA" > "$J/v_ta"
check "the shared name is NOT dropped: it is scanned, and its exclusion is the other twin's id" "yes yes" "$(python3 -c "
import json; d = json.load(open('$J/v_ta'))
print('yes' if 'Proof Fourteen Twin' in d['values'] else 'no', 'yes' if d['exclude'].get('Proof Fourteen Twin') == ['$TB'] else 'no')")"
check "before: the scan finds the twin's values (hits > 0)" yes "$(set -- $(find_db < "$J/v_ta"); [ "$2" -gt 0 ] && echo yes || echo "no: $*")"
check "Delivery lead: DELETE the first twin → 200" 200 "$(code -X DELETE -b "$J/lead" "$BASE/v1/candidates/$TA")"
check "after a real erasure: 0 hits (the other twin's name and note are excluded by candidate id)" "0 -" "$(set -- $(find_db < "$J/v_ta"); echo "$2 $3")"
check "  the exclusion is by row, not by value: with it off the scan sees the other twin's rows" yes "$(set -- $(NOEXCL=1 find_db < "$J/v_ta"); [ "$2" -gt 0 ] && echo yes || echo "no: $*")"
sql "insert into pod_notes (tenant_id, pod_id, candidate_id, body) values ('silico', 'pod-a', '$TA', 'Proof Fourteen Twin was here')" >/dev/null
check "erasure that missed a table: a note left on the erased twin is found (pod_notes.body)" "1 pod_notes.body" "$(set -- $(find_db < "$J/v_ta"); echo "$2 $3")"
sql "delete from pod_notes where candidate_id = '$TA'" >/dev/null
check "  that planted row removed: 0 again" "0 -" "$(set -- $(find_db < "$J/v_ta"); echo "$2 $3")"

echo "== 4. A Bench ERP engineer → 409 bench_managed (AC-14-04, 14)"
BENCH=$(sql "select s.candidate_id from candidate_sources s where s.tenant_id = 'silico' and s.board = 'bench_erp' and not exists (select 1 from hires h where h.candidate_id = s.candidate_id) order by s.external_ref limit 1")
check "Delivery lead: DELETE a Bench ERP engineer → 409" 409 "$(code -X DELETE -b "$J/lead" "$BASE/v1/candidates/$BENCH")"
check "  error bench_managed, the message names the client system" "bench_managed yes" "$(python3 -c "import json; b=json.load(open('$J/body')); print(b['error'], 'yes' if 'Bench ERP' in b.get('message','') else 'no')")"
check "  nothing changed: not erased" f "$(sql "select erased_at is not null from candidates where id = '$BENCH'" | sed 's/true/t/; s/false/f/')"

echo "== 5. Retention (AC-14-08): --dry-run, --now, then a real run"
mapfile_ids=$(plant 4 R); set -- $mapfile_ids; R1=$1; R2=$2; R3=$3; R4=$4
capture "$R1" > "$J/v_r1"; capture "$R2" > "$J/v_r2"
sql "update candidates set created_at = now() - interval '400 days', updated_at = now() - interval '400 days', consent_at = null, consent_source = 'board_export_unverified' where id in ('$R1', '$R2', '$R3')" >/dev/null
sql "insert into hires (tenant_id, candidate_id, pod_id, start_date, status, created_at, updated_at) values ('silico', '$R3', 'pod-a', '2027-01-04', 'sent', now() - interval '400 days', now() - interval '400 days')" >/dev/null
check "planted: 3 old candidates without consent (one with an old hire) and 1 recent" "3 1" "$(sql "select count(*) filter (where created_at < now() - interval '365 days') || ' ' || count(*) filter (where created_at > now() - interval '1 day') from candidates where skills @> array['Proof14']")"
EV0=$(sql "select count(*) from events"); ER0=$(sql "select count(*) from candidates where erased_at is not null")
DRY=$(docker compose exec -T app python -m app.retention --dry-run)
echo "$DRY" | sed 's/^/    /'
check "dry run: Silico 3 due, Carbon Bank 0, counts only (no name or email in the output)" "1 1 0" "$(echo "$DRY" | grep -c 'silico: due (dry run, nothing erased) 3') $(echo "$DRY" | grep -c 'carbon_bank: due (dry run, nothing erased) 0') $(echo "$DRY" | grep -ci 'proof fourteen\|@example')"
check "  the dry run changed nothing: same events, same erased count" "$EV0 $ER0" "$(sql "select count(*) from events") $(sql "select count(*) from candidates where erased_at is not null")"
FUTURE=$(date -v+800d +%Y-%m-%d 2>/dev/null || date -d '+800 days' +%Y-%m-%d)
FUT=$(docker compose exec -T app python -m app.retention --now "$FUTURE" --dry-run); echo "$FUT" | sed 's/^/    /'
check "  --now $FUTURE --dry-run: far more are due (moves the comparison date only)" yes "$(echo "$FUT" | sed -n 's/^silico: due (dry run, nothing erased) \([0-9]*\),.*/\1/p' | awk '{ print ($1 > 3) ? "yes" : "no" }')"
check "  still nothing changed after the --now dry run" "$EV0 $ER0" "$(sql "select count(*) from events") $(sql "select count(*) from candidates where erased_at is not null")"
check "the worker refuses --now (exit code 2, nothing started)" 2 "$(docker compose exec -T worker python -m app.worker --now 2030-01-01 --once >/dev/null 2>&1; echo $?)"
REAL=$(docker compose exec -T app python -m app.retention); echo "$REAL" | sed 's/^/    /'
check "real run: Silico erased 2, skipped hire 1; Carbon Bank erased 0" "1 1" "$(echo "$REAL" | grep -c '^silico: erased 2, skipped hire 1, bench 0, screening 0') $(echo "$REAL" | grep -c '^carbon_bank: erased 0, skipped hire 0')"
check "  the two without a hire are erased; the one with a hire and the recent one are kept" "t t f f" "$(sql "select string_agg((erased_at is not null)::text, ' ' order by id = '$R1' desc, id = '$R2' desc, id = '$R3' desc) from candidates where id in ('$R1', '$R2', '$R3', '$R4')" | sed 's/true/t/g; s/false/f/g')"
check "  two candidate_erased events with ui_trigger retention" "2" "$(sql "select count(*) from events where event_name = 'candidate_erased' and ui_trigger = 'retention'")"
check "  one retention_sweep event per tenant, counts and latency only" "2 carbon_bank,silico" "$(sql "select count(*) || ' ' || string_agg(tenant_id, ',' order by tenant_id) from events where event_name = 'retention_sweep'")"
check "  the Silico sweep event: erased 2, skipped_hire 1" "2 1" "$(sql "select (properties->>'erased') || ' ' || (properties->>'skipped_hire') from events where event_name = 'retention_sweep' and tenant_id = 'silico'")"
check "  after: 0 hits for the two erased people, 0 in the logs" "0 0 0" "$(set -- $(find_db < "$J/v_r1"); echo "$2") $(set -- $(find_db < "$J/v_r2"); echo "$2") $(find_logs "$(vals "$J/v_r1")")"
check "a second real run erases nothing more" "0" "$(docker compose exec -T app python -m app.retention | grep -c 'silico: erased [1-9]')"

echo "== 6. Roles and the test files that need a second connection or a different database (AC-14-01, 06, 07, 12)"
for t in "test_eraser_role.py eraser-role-grants" "test_events_append_only.py events-append-only" "test_erasure.py erasure-core" \
         "test_retention.py retention" "test_delivery_lead.py delivery-lead" "test_ceiling_shortcuts.py ceiling-shortcuts" \
         "test_migration_ceiling.py ceiling-not-leaked" "test_lock_order.py lock-order" "test_zz_no_pii_in_events.py pii-in-events"; do
  set -- $t
  [ -f "tests/$1" ] || { echo "  (no tests/$1: skipped)"; continue; }
  line=$(docker compose exec -T app pytest "tests/$1" -q --no-header -p no:randomly -o addopts="" 2>&1 | tail -1)
  echo "  $1: $line"
  check "$1 ($2): passed, 0 failed" "1 0" "$(grep -c ' passed' <<<"$line") $(grep -cE 'failed|error' <<<"$line")"
done

echo "== 7. Logs: no personal data of anyone in the database now"
docker compose logs --no-color app sims worker db | docker compose exec -T app python tests/scan_logs.py | sed 's/^/  logs: /'
check "scan_logs.py: exit 0 (clean)" 0 "${PIPESTATUS[1]}"

echo "== 8. Reset the demo database"
reset
echo; echo "PROOF-14: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-14 live checks: ALL PASS" || echo "PROOF-14 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
