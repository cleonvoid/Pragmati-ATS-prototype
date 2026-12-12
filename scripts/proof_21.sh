#!/usr/bin/env bash
# PROOF-21: real calls against the running ats-fullapp stack for row 21 (Workbench controls).
# Run on the host after scripts/fullapp_up.sh && scripts/fullapp_mode.sh proof:
#   scripts/proof_21.sh
#
# RESETS the demo database before and after (app.seed --reset). Prints status codes, counts, and ids only — never a
# candidate name, contact, or CV excerpt. Bash 3.2 (macOS) compatible.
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

echo "== 0. Fresh seed; sign in as Carbon Bank and Silico personas"
reset
for p in "cb cb_recruiter" "hr cb_hr_exec" "ap cb_approver" "pn cb_panelist" "pa silico_pod_a" "pb silico_pod_b" "dl silico_delivery_lead"; do login $p; done

echo "== 1. Top-bar AI spend pill: FDE Inspector only, so proof mode shows none (AC-21-01, AC-21-02; drawer side: tests + proof_16)"
sql "update scoring_ledger set spent_usd = 1.250000, reserved_usd = 0.250000 where id = 1" > /dev/null
curl -s -b "$J/hr" "$BASE/pool" > "$J/hr_pool"
curl -s -b "$J/dl" "$BASE/pool" > "$J/dl_pool"
curl -s -b "$J/cb" "$BASE/pool" > "$J/cb_pool"
curl -s -b "$J/pa" "$BASE/pool" > "$J/pa_pool"
curl -s -b "$J/ap" "$BASE/requisitions" > "$J/ap_req"
curl -s -b "$J/pn" "$BASE/interviews" > "$J/pn_int"
check "DEMO_INSPECTOR=0: HR exec, delivery lead, recruiter, Pod A, approver, panelist see 0 spend pills" "0 0 0 0 0 0" \
  "$(grep -c 'data-spend-pill' "$J/hr_pool") $(grep -c 'data-spend-pill' "$J/dl_pool") $(grep -c 'data-spend-pill' "$J/cb_pool") $(grep -c 'data-spend-pill' "$J/pa_pool") $(grep -c 'data-spend-pill' "$J/ap_req") $(grep -c 'data-spend-pill' "$J/pn_int")"
check "DEMO_INSPECTOR=0: no platform spend figure anywhere on those pages" 0 \
  "$(cat "$J/hr_pool" "$J/dl_pool" "$J/cb_pool" "$J/pa_pool" | grep -c 'Platform AI spend')"
sql "update scoring_ledger set spent_usd = 0, reserved_usd = 0 where id = 1" > /dev/null

echo "== 2. Top-bar Guardrails switch, confirm step, read-only chip, safe next (AC-21-03, AC-21-04)"
check "HR exec & delivery lead see interactive guardrails switch + confirm" "1 1 1 1" \
  "$(has 'data-guardrails-switch' "$J/hr_pool") $(has 'data-ai-confirm' "$J/hr_pool") $(has 'data-guardrails-switch' "$J/dl_pool") $(has 'data-ai-confirm' "$J/dl_pool")"
check "Recruiters see read-only status chip and 0 interactive switches" "1 0 1 0" \
  "$(has 'data-guardrails-status' "$J/cb_pool") $(grep -c 'data-guardrails-switch' "$J/cb_pool") $(has 'data-guardrails-status' "$J/pa_pool") $(grep -c 'data-guardrails-switch' "$J/pa_pool")"
check "Recruiter POST /settings/ai-screening refused: 403" 403 \
  "$(code -b "$J/cb" -d 'enabled=0' -d 'next=/pool' "$BASE/settings/ai-screening")"

EV_BEFORE=$(sql "select count(*) from events where event_name = 'ai_screening_switched' and tenant_id = 'carbon_bank'")
PAUSE_HDR=$(curl -s -o /dev/null -D - -w '%{http_code}' -b "$J/hr" -d 'enabled=0' -d 'next=/pool' "$BASE/settings/ai-screening" | tr -d '\r')
PAUSE_CODE=$(echo "$PAUSE_HDR" | tail -1)
PAUSE_LOC=$(echo "$PAUSE_HDR" | grep -i '^location:' | sed 's/^[^:]*: //')
check "HR exec pauses AI with safe next=/pool: 303 to /pool" "303 /pool" "$PAUSE_CODE $PAUSE_LOC"
curl -s -b "$J/cb" "$BASE/pool" > "$J/cb_paused"
curl -s -b "$J/pa" "$BASE/pool" > "$J/pa_active"
check "AI-paused banner on Carbon Bank only (not Silico) + switched event emitted" "1 0 1" \
  "$(has 'data-banner="ai-paused"' "$J/cb_paused") $(has 'data-banner="ai-paused"' "$J/pa_active") $(($(sql "select count(*) from events where event_name = 'ai_screening_switched' and tenant_id = 'carbon_bank'") - EV_BEFORE))"

RESUME_HDR=$(curl -s -o /dev/null -D - -w '%{http_code}' -b "$J/hr" -d 'enabled=1' -d 'next=https://evil.example/phish' "$BASE/settings/ai-screening" | tr -d '\r')
RESUME_CODE=$(echo "$RESUME_HDR" | tail -1)
RESUME_LOC=$(echo "$RESUME_HDR" | grep -i '^location:' | sed 's/^[^:]*: //')
check "HR exec resumes AI with external next: 303 falls back to /requisitions" "303 /requisitions" "$RESUME_CODE $RESUME_LOC"
curl -s -b "$J/cb" "$BASE/pool" > "$J/cb_resumed"
check "AI-paused banner cleared after resume" 0 "$(grep -c 'data-banner="ai-paused"' "$J/cb_resumed")"

echo "== 3. Pool filter chips with htmx partial reload and URL sync (AC-21-05)"
check "Silico /pool renders pool filter chips" 1 "$(has 'data-filter-chips="pool"' "$J/pa_pool")"
curl -s -D "$J/pool_hx_hdr" -b "$J/pa" -H 'HX-Request: true' "$BASE/pool/results?availability=available" > "$J/pool_hx_body"
PUSH_URL=$(tr -d '\r' < "$J/pool_hx_hdr" | grep -i '^hx-push-url:' | sed 's/^[^:]*: //')
check "HX /pool/results returns fragment (no <html), HX-Push-Url, OOB chips" "0 /pool?availability=available 1" \
  "$(has '<html' "$J/pool_hx_body") $PUSH_URL $(has 'hx-swap-oob="outerHTML"' "$J/pool_hx_body")"
curl -s -b "$J/pa" "$BASE/pool?availability=available" > "$J/pool_reload"
check "Reloading /pool?availability=available keeps active chip" 1 \
  "$(grep -c 'data-filter-chip="availability:available"' "$J/pool_reload")"

NAME_TERM=$(sql "select split_part(full_name, ' ', 1) from candidates where tenant_id = 'silico' limit 1")
curl -s -D "$J/pool_q_hdr" -b "$J/pa" -H 'HX-Request: true' -G --data-urlencode "q=$NAME_TERM" --data-urlencode 'availability=available' "$BASE/pool/results" > "$J/pool_q_body"
check "Name search: HX-Push-Url drops q; no q= in any link of the fragment" "/pool?availability=available 0" \
  "$(tr -d '\r' < "$J/pool_q_hdr" | grep -i '^hx-push-url:' | sed 's/^[^:]*: //') $(grep -oE '(href|hx-get|hx-push-url)="[^"]*q=' "$J/pool_q_body" | wc -l | tr -d ' ')"

echo "== 4. Screening filter chips & stored band= filter (AC-21-06, AC-21-06b)"
CB_REQ=$(sql "insert into requisitions (tenant_id, pod_id, title, headcount, source, status) values ('carbon_bank', 'cb-ta', 'Proof 21 Req', 1, 'app', 'open') returning id")
check "CB criteria saved: 303" 303 "$(code -b "$J/hr" -d 'lines=React production experience' -d 'lines=Leads code reviews' -d 'lines=Vietnamese and English' "$BASE/requisitions/$CB_REQ/criteria")"
CID_A=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, confidentiality_tier, skills, cv_text) values ('carbon_bank', 'Proof21 A', 'p21a@example.test', 'p21a@example.test', 'standard', array['p21-marker'], E'React production experience\nLeads code reviews\nVietnamese and English') returning id")
CID_B=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, confidentiality_tier, skills, cv_text) values ('carbon_bank', 'Proof21 B', 'p21b@example.test', 'p21b@example.test', 'standard', array['p21-marker'], E'React production experience\nVietnamese and English') returning id")
CID_D=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, confidentiality_tier, skills, cv_text) values ('carbon_bank', 'Proof21 D', 'p21d@example.test', 'p21d@example.test', 'standard', array['p21-marker'], 'Leads code') returning id")
CID_H=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, confidentiality_tier, skills, cv_text) values ('carbon_bank', 'Proof21 Held', 'p21h@example.test', 'p21h@example.test', 'standard', array['p21-marker'], E'React production experience\nContact me at hidden at example.vn') returning id")
L9_CID=$(sql "select id from candidates where tenant_id = 'carbon_bank' and confidentiality_tier = 'exec_band_L9' limit 1")
sql "update candidates set skills = array['p21-marker'] where id = '$L9_CID'" > /dev/null

RUN_URL=$(curl -s -o /dev/null -D - -b "$J/hr" -d 'skill=p21-marker' -d 'confirm=1' "$BASE/requisitions/$CB_REQ/screenings" | tr -d '\r' | grep -i '^location: ' | sed 's/^[^:]*: //')
RUN_ID=${RUN_URL##*/}
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16; do
  [ "$(sql "select finished_at is not null from screening_runs where id = '$RUN_ID'")" == "t" ] && break
  sleep 0.5
done
sql "update screening_results set cost_usd = 0.0025 where run_id = '$RUN_ID'" > /dev/null
curl -s -b "$J/cb" "$BASE$RUN_URL" > "$J/cb_run"
check "Run page has screening chips, locked band labels, hx-push-url" "1 1 1 1 1 1" \
  "$(has 'data-filter-chips="screening"' "$J/cb_run") $(has 'Strong Criteria Match' "$J/cb_run") $(has 'Partial Match — Verify Gaps' "$J/cb_run") $(has 'Low Alignment — Hold' "$J/cb_run") $(has 'Manual Review Required' "$J/cb_run") $(has 'hx-push-url="true"' "$J/cb_run")"

curl -s -b "$J/cb" -H 'HX-Request: true' "$BASE$RUN_URL?band=A" > "$J/band_a"
curl -s -b "$J/cb" -H 'HX-Request: true' "$BASE$RUN_URL?band=B" > "$J/band_b"
curl -s -b "$J/cb" -H 'HX-Request: true' "$BASE$RUN_URL?band=D" > "$J/band_d"
curl -s -b "$J/cb" -H 'HX-Request: true' "$BASE$RUN_URL?band=held" > "$J/band_h"
check "HX band=A|B|D|held fragments filter stored rows (no <html, no needs_criterion)" "0 1 0 1 0 1 0 1 0" \
  "$(has '<html' "$J/band_a") $(grep -c 'data-result=' "$J/band_a") $(has '<html' "$J/band_b") $(grep -c 'data-result=' "$J/band_b") $(has '<html' "$J/band_d") $(grep -c 'data-result=' "$J/band_d") $(has '<html' "$J/band_h") $(grep -c 'data-result=' "$J/band_h") $(has 'data-needs-criterion' "$J/band_a")"

BAD_CODE=$(curl -s -b "$J/cb" -o "$J/band_bad" -w '%{http_code}' "$BASE$RUN_URL?band=INVALID")
check "Unknown band= ignored cleanly: 200 with all 4 visible results" "200 4" "$BAD_CODE $(grep -c 'data-result=' "$J/band_bad")"
curl -s -b "$J/cb" "$BASE$RUN_URL?band=A" > "$J/band_a_full"
check "Reloading ?band=A restores filtered view on full page" "1 1" "$(has '<html' "$J/band_a_full") $(grep -c 'data-result=' "$J/band_a_full")"

echo "== 5. Evidence side panel route, RLS/L9 404, FinOps silence, no-JS fallback (AC-21-07, AC-21-08)"
check "Run page rows have data-row-candidate, #ev- no-JS link, hx-get panel, slot kept across polls (hx-preserve)" "1 1 1 1" \
  "$(has "data-row-candidate=\"$CID_A\"" "$J/cb_run") $(has "href=\"#ev-$CID_A\"" "$J/cb_run") $(has "hx-get=\"$RUN_URL/results/$CID_A\"" "$J/cb_run") $(has 'id="evidence-panel-slot"[^>]*hx-preserve' "$J/cb_run")"

P_CB_CODE=$(curl -s -b "$J/cb" -o "$J/panel_cb" -w '%{http_code}' "$BASE$RUN_URL/results/$CID_A")
check "CB panel fragment: 200, no <html, data-evidence-panel, close, band label, cost" "200 0 1 1 1 1" \
  "$P_CB_CODE $(has '<html' "$J/panel_cb") $(has 'data-evidence-panel' "$J/panel_cb") $(has 'data-evidence-close' "$J/panel_cb") $(has 'Strong Criteria Match' "$J/panel_cb") $(has 'data-cost' "$J/panel_cb")"
check "L9 panel: 200 for cb_hr_exec, 404 for cb_recruiter, 404 cross-tenant" "200 404 404" \
  "$(code -b "$J/hr" "$BASE$RUN_URL/results/$L9_CID") $(code -b "$J/cb" "$BASE$RUN_URL/results/$L9_CID") $(code -b "$J/pa" "$BASE$RUN_URL/results/$CID_A")"

# Silico Pod A run: panel has 0 data-cost; Pod B gets 404
SI_REQ=$(sql "insert into requisitions (tenant_id, pod_id, title, headcount, source, external_ref, status) values ('silico', 'pod-a', 'Proof 21 Silico', 1, 'erp', 'ERP-SEAT-21001', 'open') returning id")
check "Silico criteria saved: 303" 303 "$(code -b "$J/pa" -d 'lines=React production experience' "$BASE/requisitions/$SI_REQ/criteria")"
CID_SI=$(sql "insert into candidates (tenant_id, full_name, email, email_norm, confidentiality_tier, skills, cv_text) values ('silico', 'Proof21 Silico A', 'p21si@example.test', 'p21si@example.test', 'standard', array['p21-si-marker'], 'React production experience') returning id")
SI_RUN_URL=$(curl -s -o /dev/null -D - -b "$J/pa" -d 'skill=p21-si-marker' -d 'confirm=1' "$BASE/requisitions/$SI_REQ/screenings" | tr -d '\r' | grep -i '^location: ' | sed 's/^[^:]*: //')
SI_RUN_ID=${SI_RUN_URL##*/}
for _ in 1 2 3 4 5 6 7 8 9 10; do
  [ "$(sql "select finished_at is not null from screening_runs where id = '$SI_RUN_ID'")" == "t" ] && break
  sleep 0.5
done
sql "update screening_results set cost_usd = 0.0025 where run_id = '$SI_RUN_ID'" > /dev/null
P_SI_CODE=$(curl -s -b "$J/pa" -o "$J/panel_si" -w '%{http_code}' "$BASE$SI_RUN_URL/results/$CID_SI")
check "Silico Pod A panel: 200, data-evidence-panel, 0 data-cost (FinOps silence); Pod B 404" "200 1 0 404" \
  "$P_SI_CODE $(has 'data-evidence-panel' "$J/panel_si") $(grep -c 'data-cost' "$J/panel_si") $(code -b "$J/pb" "$BASE$SI_RUN_URL/results/$CID_SI")"

echo "== 6. PII scan + clean reset"
check "pii_scan clean on demo DB" 0 "$(docker compose exec -T app python -c "import os, psycopg, sys; sys.path.insert(0, 'tests'); import pii_scan; c = psycopg.connect(f'host=db dbname=pragmati user=postgres password={os.environ[\"POSTGRES_PASSWORD\"]}'); print(len(pii_scan.find_pii(c)))")"
reset

echo "PROOF-21: $PASSES PASS / $FAILS FAIL"
if [ "$FAILS" -eq 0 ]; then
  echo "PROOF-21 live checks: ALL PASS"
  exit 0
else
  echo "PROOF-21 live checks: $FAILS FAILED"
  exit 1
fi
