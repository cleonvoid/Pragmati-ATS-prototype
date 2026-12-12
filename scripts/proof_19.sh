#!/usr/bin/env bash
# PROOF-19: real calls against the running ats-fullapp stack for row 19 (Design system + Silico white-label).
# Run on the host after scripts/fullapp_up.sh && scripts/fullapp_mode.sh proof, with migration 037 applied:
#   scripts/proof_19.sh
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
has()   { grep -q "$1" "$2" && echo 1 || echo 0; }
ihas()  { grep -iq "$1" "$2" && echo 1 || echo 0; }
shortlist() {
  SL=$(curl -s -o /dev/null -D - -b "$J/$1" -d "title=$2" "$BASE/shortlists" | tr -d '\r' | grep -i '^location: /shortlists/' | sed 's#^[^:]*: /shortlists/##')
}

echo "== 0. Migration 037 applied, no ceiling; fresh seed; sign in"
check "schema_migrations: 037_screening_advances.sql applied" 1 "$(sql "select count(*) from schema_migrations where name = '037_screening_advances.sql'")"
check "docker-compose.yml holds no MIGRATIONS_MAX" 0 "$(grep -c MIGRATIONS_MAX docker-compose.yml)"
reset
for p in "cb cb_recruiter" "hr cb_hr_exec" "pa silico_pod_a" "pb silico_pod_b" "pc silico_pod_c"; do login $p; done

echo "== 1. Static tokens, vendored fonts, zero CDN (AC-19-01)"
check "tokens.css served 200 with --prg-brand" "200 1" "$(code "$BASE/static/tokens.css") $(curl -s "$BASE/static/tokens.css" | grep -c -- '--prg-brand:')"
check "silico-theme.css served 200 with #2563EB" "200 1" "$(code "$BASE/static/silico-theme.css") $(curl -s "$BASE/static/silico-theme.css" | grep -ic '#2563eb')"
check "vendored inter woff2 served 200" 200 "$(code "$BASE/static/fonts/inter-latin-400.woff2")"
check "zero Google Fonts CDN URLs in app/web" 0 "$(grep -rn 'fonts\.googleapis\.com\|fonts\.gstatic\.com' app/web/ | wc -l | tr -d ' ')"

echo "== 2. Workbench shell & non-dismissible banners (AC-19-03, 04, 05)"
curl -s -b "$J/cb" "$BASE/pool" > "$J/cb_pool"
check "Carbon Bank shell has rail toggle, RLS active chip, system-banners slot" "1 1 1" "$(has 'data-rail-toggle' "$J/cb_pool") $(has 'data-security-chip' "$J/cb_pool") $(has 'data-system-banners' "$J/cb_pool")"

check "HR exec pauses AI screening: 303" 303 "$(code -b "$J/hr" -d 'enabled=0' "$BASE/settings/ai-screening")"
curl -s -b "$J/cb" "$BASE/pool" > "$J/cb_paused"
curl -s -b "$J/pa" "$BASE/pool" > "$J/si_not_paused"
check "AI-paused banner on CB only, not Silico" "1 0" "$(has 'data-banner="ai-paused"' "$J/cb_paused") $(has 'data-banner="ai-paused"' "$J/si_not_paused")"
check "HR exec resumes AI screening: 303" 303 "$(code -b "$J/hr" -d 'enabled=1' "$BASE/settings/ai-screening")"

HID=$(sql "select id from hires where tenant_id = 'carbon_bank' limit 1")
sql "update hires set status = 'held', reason = 'payroll_lock' where id = '$HID'" > /dev/null
curl -s -b "$J/cb" "$BASE/pool" > "$J/cb_held"
curl -s -b "$J/pa" "$BASE/pool" > "$J/si_held"
check "DB-only payroll-lock banner on CB when hire held, not Silico" "1 0" "$(grep -c 'data-banner="payroll-lock"' "$J/cb_held") $(grep -c 'data-banner="payroll-lock"' "$J/si_held")"
sql "update hires set status = 'accepted', reason = null where id = '$HID'" > /dev/null

echo "== 3. Silico white-label theme & terminology (AC-19-11)"
curl -s -b "$J/pa" "$BASE/pool" > "$J/si_pool"
check "Silico HTML sets data-tenant=silico, loads silico-theme.css, uses Silico terms" "1 1 1 1" "$(has 'data-tenant="silico"' "$J/si_pool") $(has 'silico-theme.css' "$J/si_pool") $(has 'Pod Demands' "$J/si_pool") $(has 'Internal Bench (Rolling Off)' "$J/si_pool")"
check "Carbon Bank omits data-tenant=silico and Pod Demands" "0 0" "$(has 'data-tenant="silico"' "$J/cb_pool") $(has 'Pod Demands' "$J/cb_pool")"

echo "== 4. AI-EvidenceCard, ICT timestamps, Band C/D HITL (Pool bypass) & FinOps (AC-19-02, 06, 07, 08, 08b, 14)"
CB_REQ=$(sql "insert into requisitions (tenant_id, pod_id, title, headcount, source, status) values ('carbon_bank', 'cb-ta', 'Proof 19 Req', 1, 'app', 'open') returning id")
check "CB criteria saved: 303" 303 "$(code -b "$J/cb" -d 'lines=React production experience' -d 'lines=Leads code reviews' -d 'lines=Vietnamese and English' "$BASE/requisitions/$CB_REQ/criteria")"
CID_A=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, confidentiality_tier, skills, cv_text) values ('carbon_bank', 'Proof Band A', 'p19a@example.test', 'p19a@example.test', 'standard', array['p19-marker'], E'React production experience\nLeads code reviews\nVietnamese and English') returning id")
CID_D=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, confidentiality_tier, skills, cv_text) values ('carbon_bank', 'Proof Band D', 'p19d@example.test', 'p19d@example.test', 'standard', array['p19-marker'], 'Leads code') returning id")
RUN_URL=$(curl -s -o /dev/null -D - -b "$J/cb" -d 'skill=p19-marker' -d 'confirm=1' "$BASE/requisitions/$CB_REQ/screenings" | tr -d '\r' | grep -i '^location: ' | sed 's/^[^:]*: //')
RUN_ID=${RUN_URL##*/}
for _ in 1 2 3 4 5 6 7 8 9 10; do
  [ "$(sql "select finished_at is not null from screening_runs where id = '$RUN_ID'")" == "t" ] && break
  sleep 0.5
done
sql "update screening_results set cost_usd = 0.0025 where run_id = '$RUN_ID'" > /dev/null
curl -s -b "$J/cb" "$BASE$RUN_URL" > "$J/cb_run"
check "CB run page has AI-EvidenceCard, locked labels, CV-INGEST-BADGE, missing signals, ICT time, data-cost" "1 1 1 1 1 1" "$(has 'ai-evidence-card' "$J/cb_run") $(has 'Strong Criteria Match' "$J/cb_run") $(has 'data-cv-ingest-badge' "$J/cb_run") $(has 'data-missing-signals' "$J/cb_run") $(has 'ICT</time>' "$J/cb_run") $(has 'data-cost' "$J/cb_run")"

shortlist cb "Proof 19 CB"; SL_CB=$SL
check "Band A advances without reason: 303, 0 advance rows" "303 0" "$(code -b "$J/cb" -d "candidate_id=$CID_A" "$BASE/shortlists/$SL_CB/items") $(sql "select count(*) from screening_advances where candidate_id = '$CID_A'")"
POOL409=$(curl -s -b "$J/cb" -o "$J/pool409" -w '%{http_code}' -d "candidate_id=$CID_D" "$BASE/shortlists/$SL_CB/items")
check "Band D Pool bypass (no run_id, no reason): 409 band_justification_required, 0 rows" "409 1 0" "$POOL409 $(grep -c 'data-code="band_justification_required"' "$J/pool409") $(sql "select count(*) from screening_advances where candidate_id = '$CID_D'")"
REASON="Hiring manager specifically requested reviewing this candidate portfolio."
check "Band D with >= 20-char reason: 303, 1 advance row, 1 PII-free event" "303 1 1 0" "$(code -b "$J/cb" -d "candidate_id=$CID_D" --data-urlencode "band_reason=$REASON" "$BASE/shortlists/$SL_CB/items") $(sql "select count(*) from screening_advances where candidate_id = '$CID_D'") $(sql "select count(*) from events where event_name = 'screening_candidate_advanced' and properties->>'candidate_id' = '$CID_D'") $(sql "select count(*) from events where properties::text like '%candidate portfolio%'")"

# Silico FinOps rule: 0 data-cost pills even with non-zero cost_usd
SI_REQ=$(sql "insert into requisitions (tenant_id, pod_id, title, headcount, source, external_ref, status) values ('silico', 'pod-a', 'Proof 19 Silico Req', 1, 'erp', 'ERP-SEAT-19001', 'open') returning id")
check "Silico criteria saved: 303" 303 "$(code -b "$J/pa" -d 'lines=React production experience' "$BASE/requisitions/$SI_REQ/criteria")"
CID_SI=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, confidentiality_tier, skills, cv_text) values ('silico', 'Proof Silico A', 'p19si@example.test', 'p19si@example.test', 'standard', array['p19-si-marker'], 'React production experience') returning id")
SI_RUN_URL=$(curl -s -o /dev/null -D - -b "$J/pa" -d 'skill=p19-si-marker' -d 'confirm=1' "$BASE/requisitions/$SI_REQ/screenings" | tr -d '\r' | grep -i '^location: ' | sed 's/^[^:]*: //')
SI_RUN_ID=${SI_RUN_URL##*/}
for _ in 1 2 3 4 5 6 7 8 9 10; do
  [ "$(sql "select finished_at is not null from screening_runs where id = '$SI_RUN_ID'")" == "t" ] && break
  sleep 0.5
done
sql "update screening_results set cost_usd = 0.0025 where run_id = '$SI_RUN_ID'" > /dev/null
curl -s -b "$J/pa" "$BASE$SI_RUN_URL" > "$J/si_run"
check "Silico recruiter screening page has 0 data-cost pills" 0 "$(grep -c 'data-cost' "$J/si_run")"

echo "== 5. Guest zero-nav shell, compliance strip, sticky bar & Silico white-label (AC-19-10, 12)"
shortlist pa "Proof 19 Silico Guest"; SL_SI=$SL
check "Add Silico candidate to shortlist: 303" 303 "$(code -b "$J/pa" -d "candidate_id=$CID_SI" "$BASE/shortlists/$SL_SI/items")"
curl -s -b "$J/pa" -d 'reviewer_label=Client reviewer' -d 'lifetime=72h' "$BASE/shortlists/$SL_SI/links" > "$J/si_link"
SI_TOK=$(sed -n 's#.*data-guest-url="[^"]*/g/\([^"]*\)".*#\1#p' "$J/si_link" | head -1)
curl -s -L -c "$J/g_si" -b "$J/g_si" "$BASE/g/$SI_TOK" > "$J/g_si_list"
SI_REF=$(grep -o 'data-item-ref="[^"]*"' "$J/g_si_list" | head -1 | cut -d'"' -f2)
curl -s -b "$J/g_si" "$BASE/guest/items/$SI_REF" > "$J/g_si_item"
check "Silico guest list has data-tenant=silico, Silico brand, compliance strip, zero Pragmati/CB/pod-a" "1 1 1 0 0 0" "$(has 'data-tenant="silico"' "$J/g_si_list") $(has 'Silico' "$J/g_si_list") $(has 'data-guest-compliance' "$J/g_si_list") $(ihas 'pragmati' "$J/g_si_list") $(ihas 'carbon bank' "$J/g_si_list") $(ihas 'pod-a' "$J/g_si_list")"
check "Silico guest item has sticky action bar and zero Pragmati" "1 0" "$(has 'data-guest-action-bar' "$J/g_si_item") $(ihas 'pragmati' "$J/g_si_item")"

echo "== 6. PII scan + log scan + clean reset"
check "pii_scan clean on demo DB" 0 "$(docker compose exec -T app python -c "import os, psycopg, sys; sys.path.insert(0, 'tests'); import pii_scan; c = psycopg.connect(f'host=db dbname=pragmati user=postgres password={os.environ[\"POSTGRES_PASSWORD\"]}'); print(len(pii_scan.find_pii(c)))")"
reset

echo "PROOF-19: $PASSES PASS / $FAILS FAIL"
if [ "$FAILS" -eq 0 ]; then
  echo "PROOF-19 live checks: ALL PASS"
  exit 0
else
  echo "PROOF-19 live checks: $FAILS FAILED"
  exit 1
fi
