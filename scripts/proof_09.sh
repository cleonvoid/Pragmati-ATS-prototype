#!/usr/bin/env bash
# PROOF-09: real calls against the running ats-fullapp stack for row 09 (shortlists and guest review links), for the PLAN-09
# PROOF log. Run on the host after scripts/fullapp_up.sh, with migration 012 on the demo DB:   scripts/proof_09.sh
#
# It RESETS the demo database before and after (app.seed --reset). Do not run it while someone is using the demo data.
# Everything goes through HTTP (curl). The SQL is read-only and runs as postgres, except two things the proof sets up on
# links it made itself: the revoke races hold such a link row (select ... for update, then commit), and the expiry step
# ages one such link (set role pragmati_owner, with that link's tenant and pod, exactly 1 row or the proof stops). Never a
# seeded row. Step 2 also tries one insert that the database must refuse (a 7-day link, the lifetime check). It prints status codes, counts and PASS/FAIL only, never a token, a name or a contact.
#
# Bash 3.2 (macOS) compatible: no mapfile, no sed I flag.
# Covers AC-09-01 to 26 (SPEC-09 "Done when: proof_09"). AC-07, 14, 16, 20-25 are about roles and code paths, so step 13
# also runs their pytest files in the app container (test DB, not the demo DB).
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
wait_sql() { local got=""; for _ in $(seq 1 $(($2 * 4))); do got=$(sql "$3"); [ "$got" == "$1" ] && break; sleep 0.25; done; echo "$got"; }
HEADERS=("cache-control: no-store" "referrer-policy: no-referrer" "x-robots-tag: noindex, nofollow" "x-content-type-options: nosniff" "x-frame-options: DENY")
missing_headers() { local n=0; for h in "${HEADERS[@]}"; do tr -d '\r' < "$1" | grep -qix "$h" || n=$((n+1)); done; echo $n; }
: > "$J/guest_responses"; : > "$J/error_bodies"; : > "$J/tokens"
# g <jar> <path> [curl args]: one guest request, run in this shell (never inside $(...), so nothing it records is lost).
# Sets GC (status); body in $J/page, headers in $J/hdr; appends "status missing-headers" to $J/guest_responses and every
# 4xx/5xx body to $J/error_bodies (for the token scan).
g() {
  local jar=$1 path=$2; shift 2
  GC=$(curl -s -o "$J/page" -D "$J/hdr" -w '%{http_code}' -b "$J/$jar" -c "$J/$jar" "$@" "$BASE$path")
  echo "$GC $(missing_headers "$J/hdr")" >> "$J/guest_responses"
  [ "$GC" -ge 400 ] && cat "$J/page" >> "$J/error_bodies"
  return 0
}
shortlist() { SL=$(curl -s -o /dev/null -D - -b "$J/$1" -d "title=$2" "$BASE/shortlists" | tr -d '\r' | grep -i '^location: /shortlists/' | sed 's#^[^:]*: /shortlists/##'); }
add() { code -b "$J/$1" -d "candidate_id=$3" "$BASE/shortlists/$2/items"; }  # add <jar> <shortlist> <candidate>
refused() { curl -s -o "$J/p" -w '%{http_code}' -b "$J/$1" -d "candidate_id=$3" "$BASE/shortlists/$2/items"; echo " $(grep -o 'data-refused="[a-z_]*"' "$J/p" | cut -d'"' -f2)"; }
# mklink <jar> <shortlist> <lifetime or ""> : POST a link; sets LC (status), TOK, LID; headers in $J/linkhdr; keeps the token
mklink() {
  local args=(-d "reviewer_label=Proof reviewer"); [ -n "$3" ] && args+=(-d "lifetime=$3")
  LC=$(curl -s -o "$J/linkpage" -D "$J/linkhdr" -w '%{http_code}' -b "$J/$1" "${args[@]}" "$BASE/shortlists/$2/links")
  TOK=$(sed -n 's#.*data-guest-url="[^"]*/g/\([^"]*\)".*#\1#p' "$J/linkpage" | head -1); LID=""
  [ -n "$TOK" ] && { echo "$TOK" >> "$J/tokens"; LID=$(claims "$TOK" lid); }
  return 0
}
claims() { python3 -c 'import base64, json, sys; p = sys.argv[1].split(".")[1]; c = json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4))); print(",".join(sorted(c)) if sys.argv[2] == "keys" else c[sys.argv[2]])' "$1" "$2"; }
refs()   { grep -o 'href="/guest/items/[^"]*"' "$J/page" | sed 's#href="/guest/items/##; s#"$##'; }
action() { sed -n 's#.*action="\(/v1/shortlists/[^"]*\)".*#\1#p' "$J/page" | head -1; }
location() { tr -d '\r' < "$J/hdr" | grep -i '^location: ' | sed 's/^[^:]*: //'; }
events() { sql "select count(*) from events where event_name = '$1'"; }
hours()  { sql "select extract(epoch from expires_at - created_at)::int / 3600 from guest_links where id = '$1'"; }
scan_page() { docker compose exec -T app python tests/scan_logs.py < "$1" > /dev/null; echo $?; }  # 0: no personal value
waiting() { sql "select count(*) from pg_stat_activity where datname = 'pragmati' and usename = '$1' and wait_event_type = 'Lock' and cardinality(pg_blocking_pids(pid)) > 0"; }
FORBIDDEN='event-console|/events/recent|hx-get|hx-post|hx-trigger|htmx-4\.0\.2|name="persona"|href="/(pool|candidates|hires|imports|impact|shortlists)|action="/login'
NAMES='carbon_bank|carbon bank|silico|pod-a|pod-b|pod-c|pod a|pod b|pod c|cb-ta|peoplecore|bench erp|vn-paysync'

echo "== 0. Migration 012 on the demo DB; reset; sign in"
# 012 applied; no ceiling, or a later row's ceiling (>= 012) while it is unproven
check "schema_migrations: 012 is applied" 1 "$(sql "select count(*) from schema_migrations where name = '012_guest_links.sql'")"
check "app log: no ceiling or one >= 012, applied up to >= 012" yes "$(migrated_to 012 app)"
reset
login cb cb_recruiter; login hr cb_hr_exec; login pa silico_pod_a; login pb silico_pod_b; login pc silico_pod_c

echo "== 1. Sharers: shortlists, adds and refusals (AC-09-01, 09)"
check "no cookie: GET /shortlists and POST /shortlists -> 401" "401 401" "$(code "$BASE/shortlists") $(code -d title=x "$BASE/shortlists")"
CBC=($(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'standard' order by full_name limit 3"))
L9=$(sql "select id from candidates where confidentiality_tier = 'exec_band_L9' limit 1")
shortlist hr "Proof CB"; CB_SL=$SL
check "HR exec creates a shortlist: 303 to it" 36 "${#CB_SL}"
for c in "${CBC[@]}"; do check "add a standard Carbon Bank candidate: 303" 303 "$(add hr "$CB_SL" "$c")"; done
check "add the exec_band_L9 candidate (the HR exec sees it): 409 restricted" "409 restricted" "$(refused hr "$CB_SL" "$L9")"
check "add the same candidate twice: 409 duplicate" "409 duplicate" "$(refused hr "$CB_SL" "${CBC[0]}")"
check "the recruiter can't see the L9 candidate at all: 404" 404 "$(add cb "$CB_SL" "$L9")"
python3 scripts/cv_pii_board.py --tenant silico --out "$J/cv_pii_si.csv"
check "the CV-PII cases, Pod A: 202" 202 "$(code -b "$J/pa" -H "Idempotency-Key: proof09-si-$$" -F board=topdev -F "file=@$J/cv_pii_si.csv" "$BASE/v1/candidates/import")"
check "the worker completed the import" 1 "$(wait_sql 1 60 "select count(*) from events where event_name = 'import_completed'")"
W16_EMAIL=$(python3 -c 'import json; print(next(c["email"].strip().lower() for c in json.load(open("fixtures/cv_pii/cases.json"))["cases"] if c["case_id"] == "CV-PII-16"))')
W16=$(sql "select id from candidates where email_norm = '$W16_EMAIL'")
shortlist pa "Proof Pod A"; PA_SL=$SL
check "add CV-PII-16 (its CV can't be masked safely): 409 withheld" "409 withheld" "$(refused pa "$PA_SL" "$W16")"
PLACED=$(sql "select candidate_id from candidate_sources where external_ref = 'ERP-ENG-136'")
check "Pod A records a placement (as proof_06): 303" 303 "$(code -b "$J/pa" -d start_date=2027-01-04 "$BASE/candidates/$PLACED/hires")"
shortlist pb "Proof Pod B"; PB_SL=$SL
check "Pod B adds the placed engineer: 409 placed" "409 placed" "$(refused pb "$PB_SL" "$PLACED")"
SIC=($(sql "select id from candidates where tenant_id = 'silico' and confidentiality_tier = 'standard' and availability is distinct from 'placed' and coalesce(email_norm, '') not like 'test.cvpii.%' and not exists (select 1 from submittals s where s.candidate_id = candidates.id and s.status = 'active' and s.pod_id <> 'pod-a') order by full_name limit 21"))
OK=0; for c in "${SIC[@]:0:20}"; do [ "$(add pa "$PA_SL" "$c")" == 303 ] && OK=$((OK+1)); done
check "Pod A adds 20 candidates: 303 each" 20 "$OK"
check "the 21st: 409 full" "409 full" "$(refused pa "$PA_SL" "${SIC[20]}")"
check "one shortlist_item_refused event per refusal, by reason" "duplicate:1 full:1 placed:1 restricted:1 withheld:1" \
  "$(sql "select string_agg(r || ':' || n, ' ' order by r) from (select properties->>'reason' r, count(*) n from events where event_name = 'shortlist_item_refused' group by 1) x")"
check "Pod A's shortlist: Pod B 404, Carbon Bank 404, Pod A 200" "404 404 200" "$(code -b "$J/pb" "$BASE/shortlists/$PA_SL") $(code -b "$J/hr" "$BASE/shortlists/$PA_SL") $(code -b "$J/pa" "$BASE/shortlists/$PA_SL")"
check "Pod B can't add to or link Pod A's shortlist: 404 404" "404 404" "$(add pb "$PA_SL" "${SIC[0]}") $(code -b "$J/pb" -d reviewer_label=x "$BASE/shortlists/$PA_SL/links")"

echo "== 2. Links: lifetimes, the URL once, only the hash stored (AC-09-02, 12)"
mklink hr "$CB_SL" 24h; check "24h link: 200, 24 hours by the DB" "200 24" "$LC $(hours "$LID")"
check "the link-created page: all five headers missing none" 0 "$(missing_headers "$J/linkhdr")"
check "the token's claims are exactly these" "exp,iat,lid,n,tid,typ" "$(claims "$TOK" keys)"
check "the DB holds the token's SHA-256 and no part of the token" "1 0" "$(sql "select count(*) from guest_links where id = '$LID' and token_sha256 = sha256(convert_to('$TOK', 'UTF8'))") $(sql "select count(*) from guest_links g where strpos(to_jsonb(g)::text, '$(cut -d. -f3 <<<"$TOK")') > 0")"
check "the URL is not on the shortlist page afterwards" 0 "$(curl -s -b "$J/hr" "$BASE/shortlists/$CB_SL" | grep -c "$TOK")"
CB_TOK=$TOK; CB_LID=$LID
mklink hr "$CB_SL" 72h; check "72h link: 200, 72 hours" "200 72" "$LC $(hours "$LID")"; CB2_TOK=$TOK; CB2_LID=$LID
mklink hr "$CB_SL" ""; check "no lifetime: 200, 72 hours (the default)" "200 72" "$LC $(hours "$LID")"; CB3_TOK=$TOK; CB3_LID=$LID
for bad in 7d 48h 168h; do mklink hr "$CB_SL" "$bad"; check "lifetime $bad: 422, no link" "422 none" "$LC ${TOK:-none}"; done
check "the DB itself refuses a 7-day link (check constraint)" 1 "$(sql "insert into guest_links (tenant_id, pod_id, shortlist_id, token_sha256, reviewer_label, expires_at) values ('carbon_bank', 'cb-ta', '$CB_SL', sha256('x'), 'x', now() + interval '7 days')" 2>&1 | grep -c 'violates check constraint')"
echo "  shortlist_created -> first guest_link_created: $(sql "select round(extract(epoch from (select min(ts) from events where event_name = 'guest_link_created') - (select min(ts) from events where event_name = 'shortlist_created'))::numeric, 2)") s"
mklink pa "$PA_SL" 72h; PA_TOK=$TOK; check "Pod A's link: 200" 200 "$LC"

echo "== 3. A guest opens the link (AC-09-04, 05, 06, 13, 19)"
g ga "/g/$CB_TOK"; check "GET /g/{token}: 303 to /guest" "303 /guest" "$GC $(location)"
check "the cookie: HttpOnly, SameSite=Lax, Path=/, Max-Age about 24 h" "1 1 1 1" "$(tr -d '\r' < "$J/hdr" | grep -i '^set-cookie: pragmati_guest=' | awk '{l = tolower($0); print (l ~ /httponly/), (l ~ /samesite=lax/), (l ~ /path=\//), (l ~ /max-age=86[34][0-9][0-9]/)}')"
g ga /guest; cp "$J/page" "$J/guest_list"
CB_REFS=($(refs))
check "/guest: 200, Candidate 1..3" "200 3 1" "$GC ${#CB_REFS[@]} $(grep -c 'Candidate 3' "$J/page")"
PAGES=("$J/guest_list")
for i in 0 1 2; do
  g ga "/guest/items/${CB_REFS[$i]}"; cp "$J/page" "$J/item_$i"; PAGES+=("$J/item_$i")
  check "item $((i+1)): 200, masked" "200 1" "$GC $(grep -c 'data-mask="masked"' "$J/page")"
done
for p in "${PAGES[@]}"; do
  check "$(basename "$p"): no personal value of the demo DB (tests/scan_logs.py)" 0 "$(scan_page "$p")"
  check "$(basename "$p"): no internal id, pod, tenant or client name" 0 "$(grep -ciE "$NAMES|$CB_SL|$CB_LID|${CBC[0]}|${CBC[1]}|${CBC[2]}" "$p")"
  check "$(basename "$p"): no event console, htmx, picker or internal link" 0 "$(grep -cE "$FORBIDDEN" "$p")"
done
g gpa "/g/$PA_TOK"; g gpa /guest; PA_REF=$(refs | head -1)
CB_ITEM=$(sql "select id from shortlist_items where shortlist_id = '$CB_SL' order by position limit 1")
PA_ITEM=$(sql "select id from shortlist_items where shortlist_id = '$PA_SL' order by position limit 1")
for kase in "Pod A's item ref:$PA_REF" "its own internal item id:$CB_ITEM" "another tenant's internal item id:$PA_ITEM" "not an id:nope"; do
  g ga "/guest/items/${kase#*:}"; check "Carbon Bank's guest asks for ${kase%%:*}: 404" 404 "$GC"
done
check "the two guests' pages share no item ref" 0 "$(grep -cF -- "$PA_REF" "$J/guest_list")"
check "the sharer removes item 3: 303" 303 "$(code -b "$J/hr" -X POST "$BASE/shortlists/$CB_SL/items/$(sql "select id from shortlist_items where shortlist_id = '$CB_SL' order by position offset 2 limit 1")/remove")"
g ga "/guest/items/${CB_REFS[2]}"; check "the removed item's ref: 404" 404 "$GC"
g ga /guest; check "/guest now lists 2" 2 "$(refs | wc -l | tr -d ' ')"
for path in /pool /events/recent /hires "/candidates/${CBC[0]}" /shortlists; do  # internal routes: code(), not g() (no guest headers there)
  check "guest cookie on $path: 401" 401 "$(code -b "$J/ga" "$BASE$path")"
done
g nocookie /guest; check "no cookie at all on /guest: 401, the fixed page" "401 1" "$GC $(grep -c 'data-guest-error' "$J/page")"
check "persona cookie on /guest and an item: 401 401" "401 401" "$(code -b "$J/hr" "$BASE/guest") $(code -b "$J/hr" "$BASE/guest/items/${CB_REFS[0]}")"
check "a guest Bearer token on /events/recent: 401" 401 "$(code -H "Authorization: Bearer $CB_TOK" "$BASE/events/recent")"

echo "== 4. Bad tokens (AC-09-03)"
SECRET=$(docker compose exec -T app printenv GUEST_JWT_SECRET)
EV0=$(sql "select count(*) from events")
HS512=$(python3 - "$CB_TOK" "$SECRET" <<'PY'
import base64, hashlib, hmac, json, sys
tok, secret = sys.argv[1], sys.argv[2]
b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
head = b64(json.dumps({"alg": "HS512", "typ": "JWT"}).encode())
body = tok.split(".")[1]
print(f"{head}.{body}." + b64(hmac.new(secret.encode(), f"{head}.{body}".encode(), hashlib.sha512).digest()))
PY
)
NONE=$(python3 -c 'import base64, sys; h = base64.urlsafe_b64encode(b"{\"alg\":\"none\",\"typ\":\"JWT\"}").rstrip(b"=").decode(); print(h + "." + sys.argv[1].split(".")[1] + ".")' "$CB_TOK")
PERSONA=$(awk '$6 == "pragmati_session" {print $7}' "$J/hr")
SIG=$(cut -d. -f3 <<<"$CB_TOK"); FLIP="$(cut -d. -f1,2 <<<"$CB_TOK").$([ "${SIG:0:1}" == A ] && echo B || echo A)${SIG:1}"
check "the persona JWT was found in the jar" yes "$([ -n "$PERSONA" ] && echo yes || echo no)"
for t in "HS512 swap:$HS512" "alg none:$NONE" "a persona JWT:$PERSONA" "a flipped signature:$FLIP" "garbled:garbled" "the token plus x:${CB_TOK}x"; do
  g bad "/g/${t#*:}"; check "${t%%:*}: 404, the fixed page" "404 1" "$GC $(grep -c "This link isn.*t valid" "$J/page")"  # the apostrophe is HTML-escaped
done
check "no event for any of them (refused before the DB)" "$EV0" "$(sql "select count(*) from events")"
MISMATCH=$(docker compose exec -T app python -c "from app.web.guest_auth import mint; print(mint('carbon_bank', '$CB_LID', 24)[0])")
echo "$MISMATCH" >> "$J/tokens"
g bad "/g/$MISMATCH"; check "a valid signature on the right link id, but not the stored hash: 404" 404 "$GC"
check "... with one guest_link_refused token_mismatch event" 1 "$(sql "select count(*) from events where event_name = 'guest_link_refused' and properties->>'reason' = 'token_mismatch' and properties->>'link_id' = '$CB_LID'")"

echo "== 5. Decisions: form, JSON, history, comments (AC-09-08, 09, 18)"
g ga "/guest/items/${CB_REFS[0]}"; ACT=$(action)
g ga "$ACT" -d "item_id=${CB_REFS[0]}" -d decision=approve -d reason=good_match
check "approve (form): 303 back to the item" "303 /guest/items/${CB_REFS[0]}" "$GC $(location)"
PAYLOAD='<script>alert("x")</script><b>bold</b>'
g ga "$ACT" --data-urlencode "item_id=${CB_REFS[0]}" -d decision=reject -d reason=other --data-urlencode "comment=$PAYLOAD"
check "then reject with a <script> comment: 303" 303 "$GC"
g ga /guest; check "the guest list shows the latest (reject), never the comment" "1 0" "$(grep -c "data-item-ref=\"${CB_REFS[0]}\" data-latest-decision=\"reject\"" "$J/page") $(grep -c 'alert' "$J/page")"
g ga "/guest/items/${CB_REFS[0]}"; check "the item page never shows the comment" 0 "$(grep -c 'alert' "$J/page")"
g api "$ACT" -H "Authorization: Bearer $CB_TOK" -H 'Content-Type: application/json' -d "{\"item_id\": \"${CB_REFS[1]}\", \"decision\": \"approve\", \"reason\": \"strong_match\"}"
check "JSON with a Bearer token, no cookie: 201 {decision_id}" "201 1" "$GC $(grep -c '"decision_id"' "$J/page")"
g ga "/v1/shortlists/$CB_SL/approve" -d "item_id=${CB_REFS[0]}" -d decision=approve -d reason=good_match
check "the internal shortlist id in the path: 404" 404 "$GC"
g ga "$ACT" -d "item_id=$CB_ITEM" -d decision=approve -d reason=good_match; check "the internal item id in the body: 404" 404 "$GC"
g ga "$ACT" -d "item_id=${CB_REFS[0]}" -d decision=approve -d reason=budget; check "a reason that doesn't go with the decision: 422" 422 "$GC"
g ga "$ACT" -d "item_id=${CB_REFS[0]}" -d decision=reject -d reason=other -d "comment=$(printf 'y%.0s' $(seq 1 501))"
check "a 501-character comment: 422, not echoed" "422 0" "$GC $(grep -c 'yyyyyyyyyy' "$J/page")"
check "decisions on item 1: two rows, in order (append-only)" "approve,reject" "$(sql "select string_agg(decision, ',' order by decided_at, id) from shortlist_decisions where link_id = '$CB_LID' and item_id = '$CB_ITEM'")"
curl -s -b "$J/hr" "$BASE/shortlists/$CB_SL" > "$J/sharer"
check "the sharer's page: 3 decisions, the comment escaped, nothing raw" "3 1 0 0" "$(grep -c 'data-decision-id=' "$J/sharer") $(grep -c '&lt;script&gt;alert' "$J/sharer") $(grep -c '<script>alert' "$J/sharer") $(grep -c '<b>bold' "$J/sharer")"
check "the sharer's page: last opened for the opened link only" 1 "$(grep -c 'data-last-opened=' "$J/sharer")"
check "Pod A's sharer can't see it: 404" 404 "$(code -b "$J/pa" "$BASE/shortlists/$CB_SL")"

echo "== 6. Revoke: 410 on the very next request (AC-09-04)"
check "revoke the 72h link: 303, then again (a no-op): 303" "303 303" "$(code -b "$J/hr" -X POST "$BASE/shortlists/$CB_SL/links/$CB2_LID/revoke") $(code -b "$J/hr" -X POST "$BASE/shortlists/$CB_SL/links/$CB2_LID/revoke")"
check "one guest_link_revoked event" 1 "$(sql "select count(*) from events where event_name = 'guest_link_revoked' and properties->>'link_id' = '$CB2_LID'")"
g gr "/g/$CB2_TOK"; cp "$J/page" "$J/revoked_page"
check "opening the revoked link: 410, the fixed text" "410 1" "$GC $(grep -c 'This link has expired or was withdrawn' "$J/page")"

echo "== 7. Expiry by the DB clock: the proof's own link, aged 73 h (AC-09-04)"
g gx "/g/$CB3_TOK"; check "control: the default-lifetime link opens: 303" 303 "$GC"
AGED=$(docker compose exec -T db psql -U postgres -d pragmati -v ON_ERROR_STOP=1 <<SQL 2>&1 | grep -E '^UPDATE|ERROR'
begin;
set local role pragmati_owner;  -- owner of the tables (NOLOGIN, not a superuser): FORCE RLS applies, so tenant and pod are set
select set_config('app.tenant_id', 'carbon_bank', true), set_config('app.pod_id', 'cb-ta', true);
update guest_links set created_at = created_at - interval '73 hours', expires_at = expires_at - interval '73 hours'
 where id = '$CB3_LID' and shortlist_id = '$CB_SL';
commit;
SQL
)
check "ageing the proof's own link (by its id, as the owner): exactly 1 row" "UPDATE 1" "$AGED"
if [ "$AGED" != "UPDATE 1" ]; then
  echo "  STOP: ageing did not report exactly 1 row; the proof ends here"; reset
  echo; echo "PROOF-09: $PASSES PASS / $FAILS FAIL"; echo "PROOF-09 live checks: $FAILS FAILED"; exit 1
fi
g gx /guest; check "the expired link's next request: 410, the same page as a revoked link" "410 same" "$GC $(cmp -s "$J/page" "$J/revoked_page" && echo same || echo differs)"
check "the 410 clears the guest cookie" 1 "$(tr -d '\r' < "$J/hdr" | grep -ciE '^set-cookie: pragmati_guest=("")?;')"

echo "== 8. Revoke vs decision, both orders, the wait shown (AC-09-08)"
shortlist hr "Proof races"; RACE_SL=$SL; add hr "$RACE_SL" "${CBC[0]}" > /dev/null
race() { # race <decision_first|revoke_first>: a postgres session holds the link row 4 s while both requests queue on it
  mklink hr "$RACE_SL" 24h; RACE_LID=$LID; local tok=$TOK jar="race_$1"
  g "$jar" "/g/$tok"; g "$jar" /guest; local ref; ref=$(refs | head -1); g "$jar" "/guest/items/$ref"; local act; act=$(action)
  docker compose exec -T db psql -U postgres -d pragmati -c "begin; select 1 from guest_links where id = '$RACE_LID' for update; select pg_sleep(4); commit;" > /dev/null &
  local holder=$!
  wait_sql 1 10 "select count(*) from pg_stat_activity where datname = 'pragmati' and wait_event = 'PgSleep' and query like '%$RACE_LID%'" > /dev/null
  local d r w1 w2
  if [ "$1" == decision_first ]; then
    curl -s -o /dev/null -w '%{http_code}' -b "$J/$jar" -d "item_id=$ref" -d decision=approve -d reason=good_match "$BASE$act" > "$J/dec" & d=$!
    w1=$(wait_sql 1 3 "select count(*) from pg_stat_activity where datname = 'pragmati' and usename = 'pragmati_guest' and wait_event_type = 'Lock'")
    curl -s -o /dev/null -w '%{http_code}' -b "$J/hr" -X POST "$BASE/shortlists/$RACE_SL/links/$RACE_LID/revoke" > "$J/rev" & r=$!
    w2=$(wait_sql 1 3 "select count(*) from pg_stat_activity where datname = 'pragmati' and usename = 'pragmati_app' and wait_event_type = 'Lock'")
  else
    curl -s -o /dev/null -w '%{http_code}' -b "$J/hr" -X POST "$BASE/shortlists/$RACE_SL/links/$RACE_LID/revoke" > "$J/rev" & r=$!
    w1=$(wait_sql 1 3 "select count(*) from pg_stat_activity where datname = 'pragmati' and usename = 'pragmati_app' and wait_event_type = 'Lock'")
    curl -s -o /dev/null -w '%{http_code}' -b "$J/$jar" -d "item_id=$ref" -d decision=approve -d reason=good_match "$BASE$act" > "$J/dec" & d=$!
    w2=$(wait_sql 1 3 "select count(*) from pg_stat_activity where datname = 'pragmati' and usename = 'pragmati_guest' and wait_event_type = 'Lock'")
  fi
  [ "$w1 $w2" == "1 1" ] || sql "select usename, state, wait_event_type, wait_event from pg_stat_activity where datname = 'pragmati' and backend_type = 'client backend'" | sed 's/^/    activity: /'
  wait $d $r $holder; DEC=$(cat "$J/dec"); REV=$(cat "$J/rev"); WAITS="$w1 $w2"
}
race decision_first
check "decision first: each request was seen waiting on the held row (decision, then revoke)" "1 1" "$WAITS"
check "decision first: decision 303, revoke 303" "303 303" "$DEC $REV"
check "decision first: the decision landed before the revoke" 1 "$(sql "select count(*) from shortlist_decisions d join guest_links l on l.id = d.link_id where l.id = '$RACE_LID' and d.decided_at < l.revoked_at")"
race revoke_first
check "revoke first: each request was seen waiting on the held row (revoke, then decision)" "1 1" "$WAITS"
check "revoke first: revoke 303, decision 410" "303 410" "$REV $DEC"
check "revoke first: no decision after the revoke" 0 "$(sql "select count(*) from shortlist_decisions where link_id = '$RACE_LID'")"

echo "== 9. Rate limit: the 121st request in 10 minutes (AC-09-10)"
mklink hr "$RACE_SL" 24h; RL_LID=$LID
g rl "/g/$TOK"; OPENED=$([ "$GC" == 303 ] && echo 1 || echo 0)
N200=$(for _ in $(seq 1 119); do curl -s -o /dev/null -w '%{http_code}\n' -b "$J/rl" "$BASE/guest"; done | grep -c '^200$')
check "requests 1-120 (the open and 119 views): all allowed" 120 "$((OPENED + N200))"
g rl /guest; check "the 121st: 429" 429 "$GC"
g rl /guest; check "the 122nd: 429" 429 "$GC"
check "one guest_link_throttled event for the window" 1 "$(sql "select count(*) from events where event_name = 'guest_link_throttled' and properties->>'link_id' = '$RL_LID'")"

echo "== 10. The guest role sees nothing outside its own link (AC-09-05, 16)"
docker compose exec -T app python - carbon_bank "$CB_LID" "$CB_TOK" > "$J/scope" <<'PY'
import sys

import psycopg

from app import settings
from app.core import shortlists
from app.db.session import guest_tx
from app.web.guest_auth import sha256

tenant, lid, token = sys.argv[1:4]
ACTIVE = "select i.{col} from shortlist_items i join guest_links l on l.shortlist_id = i.shortlist_id where l.id = %(l)s and i.removed_at is null"
SCOPE = {  # the rows this link may reach, read as the admin
    "shortlists": "select shortlist_id from guest_links where id = %(l)s",
    "shortlist_items": ACTIVE.format(col="id"),
    "candidates": ACTIVE.format(col="candidate_id"),
    "guest_links": "select id from guest_links where id = %(l)s",
    "shortlist_decisions": "select id from shortlist_decisions where link_id = %(l)s",
    "events": "select id from events where tenant_context->>'guest_link_id' = %(l)s",
    "interviews": "select iv.id from interviews iv where iv.shortlist_item_id in (" + ACTIVE.format(col="id") + ")",
    "interview_slots": "select s.id from interview_slots s join interviews iv on iv.id = s.interview_id where iv.shortlist_item_id in (" + ACTIVE.format(col="id") + ")",
    "interview_client_feedback": "select id from interview_client_feedback where link_id = %(l)s",
}
with psycopg.connect(settings.admin_dsn(), autocommit=True) as admin:
    tables = [r[0] for r in admin.execute(
        "select table_name from information_schema.column_privileges where grantee = 'pragmati_guest' and privilege_type = 'SELECT' "
        "union select table_name from information_schema.role_table_grants where grantee = 'pragmati_guest' and privilege_type = 'SELECT' "
        "order by 1")]
    scope = {t: {str(r[0]) for r in admin.execute(SCOPE[t], {"l": lid})} for t in tables if t in SCOPE}
for t in tables:
    if t not in SCOPE:
        print(t, "no_rule", "-")
        continue
    with guest_tx(tenant, lid) as conn:
        if shortlists.check_link(conn, sha256(token)) != "ok":  # as every guest request: sets the pod from the link row
            print(t, "link_refused", "-")
            continue
        seen = {str(r[0]) for r in conn.execute(f"select id from {t}")}
    print(t, f"outside={len(seen - scope[t])}", f"inside={len(seen & scope[t])}")
PY
while read -r t out _; do check "as pragmati_guest in this link's context: $t rows outside the link" outside=0 "$out"; done < "$J/scope"
check "tables the guest can select (each with a scope rule)" "9 0" "$(wc -l < "$J/scope" | tr -d ' ') $(grep -c no_rule "$J/scope")"
check "control: it does see its own shortlist, 2 active items and 3 decisions" "inside=1 inside=2 inside=3" "$(awk '$1 == "shortlists" {a=$3} $1 == "shortlist_items" {b=$3} $1 == "shortlist_decisions" {c=$3} END {print a, b, c}' "$J/scope")"

echo "== 11. Headers, events, tokens, personal data (AC-09-11, 12, 17)"
check "guest responses: every status class driven" "200 303 401 404 410 422 429" "$(awk '{print $1}' "$J/guest_responses" | sort -u | grep -xE '200|303|401|404|410|422|429' | tr '\n' ' ' | sed 's/ $//')"
check "guest responses ($(wc -l < "$J/guest_responses" | tr -d ' ')) missing any of the five headers" 0 "$(awk '$2 != 0' "$J/guest_responses" | wc -l | tr -d ' ')"
BADKEYS=$(docker compose exec -T app python - <<'PY'
import psycopg

from app import settings
from app.core.events import check_event

bad = 0
with psycopg.connect(settings.admin_dsn(), autocommit=True) as admin:
    for name, trigger, props in admin.execute("select event_name, ui_trigger, properties from events"):
        try:
            check_event(name, trigger, props)
        except ValueError:
            bad += 1
print(bad)
PY
)
check "every event in the demo DB passes its allowlist (check_event)" 0 "$BADKEYS"
check "row 09's events were written" "1 1 1 1 1 1 1 1 1" "$(for e in shortlist_created shortlist_item_added shortlist_item_removed shortlist_item_refused guest_link_created guest_link_opened guest_cv_viewed guest_decision_recorded guest_link_revoked; do [ "$(events $e)" -ge 1 ] && echo -n "1 " || echo -n "0 "; done | sed 's/ $//')"
sql "select row_to_json(e)::text from events e" > "$J/events"
sql "select row_to_json(o)::text from outbox o" > "$J/outbox"
docker compose logs --no-color app sims worker > "$J/logs" 2>&1
python3 - "$J/tokens" > "$J/secrets" <<'PY'
import base64, hashlib, json, sys
for tok in open(sys.argv[1]).read().split():
    head, body, sig = tok.split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    for v in (tok, sig, body, hashlib.sha256(tok.encode()).hexdigest(), claims["n"]):
        print(v)
PY
echo "  $(wc -l < "$J/tokens" | tr -d ' ') tokens made by this proof, $(wc -l < "$J/secrets" | tr -d ' ') values searched for"
for f in logs events outbox error_bodies; do
  check "$f: hits of any token, signature, payload, SHA-256 hex or nonce" 0 "$(grep -cFf "$J/secrets" "$J/$f")"
done
check "access log: /g/{token} as its template, never a raw /g/ path" "yes 0" "$(grep -q 'route=/g/{token}' "$J/logs" && echo yes || echo no) $(grep -cE '/g/[A-Za-z0-9_-]{10,}' "$J/logs")"
for f in events outbox logs; do
  out=$(docker compose exec -T app python tests/scan_logs.py < "$J/$f"); st=$?
  echo "  $f: $out"; check "$f: every name, email, phone and national ID in the demo DB (tests/scan_logs.py)" 0 "$st"
done
check "no reviewer comment in events or logs" 0 "$(cat "$J/events" "$J/logs" | grep -c 'alert(')"

echo "== 12. Latency: the guest CV view of the long CV over HTTP, masker connection included (AC-09-26)"
python3 scripts/cv_pii_board.py --tenant carbon_bank --long --out "$J/cv_long.csv"
check "the long CV, Carbon Bank recruiter: 202" 202 "$(code -b "$J/cb" -H "Idempotency-Key: proof09-long-$$" -F board=topdev -F "file=@$J/cv_long.csv" "$BASE/v1/candidates/import")"
check "the worker completed the import" 2 "$(wait_sql 2 60 "select count(*) from events where event_name = 'import_completed'")"
read -r LONG_ID LONG_LEN <<<"$(sql "select id, length(cv_text) from candidates where email_norm = 'test.cvpii.long@example.vn'" | tr '|' ' ')"
shortlist cb "Proof latency"; LAT_SL=$SL
check "the recruiter adds the long CV: 303" 303 "$(add cb "$LAT_SL" "$LONG_ID")"
mklink cb "$LAT_SL" 24h; check "a link: 200" 200 "$LC"
g lat "/g/$TOK"; g lat /guest; LREF=$(refs | head -1)
T0=$(sql "select clock_timestamp()"); : > "$J/times"; OK=0
for _ in $(seq 1 25); do
  read -r st t <<<"$(curl -s -o "$J/page" -w '%{http_code} %{time_total}' -b "$J/lat" "$BASE/guest/items/$LREF")"
  [ "$st" == 200 ] && grep -q 'data-mask="masked"' "$J/page" && OK=$((OK+1)); echo "$t" >> "$J/times"
done
check "25 views: 200 and masked, none discarded" 25 "$OK"
read -r N P95 MED MAX <<<"$(python3 -c 'import math, sys; t = sorted(float(x) * 1000 for x in open(sys.argv[1]).read().split()); n = len(t); print(n, round(t[math.ceil(0.95 * n) - 1], 1), round(t[math.ceil(0.5 * n) - 1], 1), round(t[-1], 1))' "$J/times")"
MP95=$(sql "select percentile_disc(0.95) within group (order by (properties->>'latency_ms')::numeric) from events where event_name = 'cv_masked' and properties->>'purpose' = 'guest' and properties->>'candidate_id' = '$LONG_ID' and ts >= '$T0'")
echo "  latency: n=$N p95=$P95 ms (nearest rank, HTTP time_total; median $MED, max $MAX) on the long CV ($LONG_LEN characters); cv_masked.latency_ms p95 $MP95 ms"
check "n >= 25" yes "$([ "$N" -ge 25 ] && echo yes || echo no)"
check "p95 <= 150 ms" yes "$(python3 -c "print('yes' if $P95 <= 150 else 'no')")"
check "the long CV's planted values on the guest page (tests/scan_logs.py)" 0 "$(scan_page "$J/page")"

echo "== 13. Code-level ACs: their pytest files in the app container (the test DB, not the demo DB)"
for t in "test_guest_role.py AC-09-07,16,20-25" "test_guest_links.py AC-09-03..06,08,10-13,17-19" "test_shortlists.py AC-09-01,02,09" \
         "test_cv_text_paths.py AC-09-14" "test_no_core_branching.py AC-09-15" "test_lock_order.py AC-09-08"; do
  set -- $t
  line=$(docker compose exec -T app pytest "tests/$1" -q --no-header -p no:randomly -o addopts="" 2>&1 | tail -1)
  echo "  $1: $line"
  check "$1 ($2): 0 failed" 0 "$(grep -cE 'failed|error' <<<"$line")"
done

echo "== 14. Reset the demo database"
reset
echo; echo "PROOF-09: $PASSES PASS / $FAILS FAIL"
[ $FAILS -eq 0 ] && echo "PROOF-09 live checks: ALL PASS" || echo "PROOF-09 live checks: $FAILS FAILED"
[ $FAILS -eq 0 ]
