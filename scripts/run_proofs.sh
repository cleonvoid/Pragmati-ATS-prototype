#!/usr/bin/env bash
# Runs every proof script against the ats-fullapp stack and prints each one's totals line. Each proof resets the demo DB.
# Refuses while main's stack is running (scripts/fullapp_env.sh). Full output: one log per proof in the folder it names.
#   scripts/run_proofs.sh [01 02 ...]     # default: all of them
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh
LOGS=${PROOF_LOG_DIR:-$(mktemp -d)}; mkdir -p "$LOGS"; STATUS=0  # PROOF_LOG_DIR keeps the per-proof logs (docs/proof-logs/, gitignored)
# One check up front, so a stack on the wrong env fails here and not 10 minutes in. 16, 20, 22 and deploy switch the env themselves.
for n in ${@:-01 02 03 05 06 07 08 09 10 11 12 13 14 15 17 18 19 21 16 20 22 deploy}; do
  case $n in 16|20|22|deploy) ;; *) source scripts/require_proof_env.sh; break ;; esac
done
for n in ${@:-01 02 03 05 06 07 08 09 10 11 12 13 14 15 17 18 19 21 16 20 22 deploy}; do  # deploy: swaps in the prod override, then back (proof_deploy.sh)
  scripts/proof_$n.sh > "$LOGS/proof_$n.log" 2>&1 || STATUS=1
  # proofs 01-05 end with "PROOF-0N live checks: ..." only; 06 on also print "PROOF-0N: N PASS / M FAIL"
  grep -E "^PROOF-$n(:| live checks:) " "$LOGS/proof_$n.log" || { echo "PROOF-$n: no totals line"; STATUS=1; }
  echo "  (counted in its log: $(grep -c '^  PASS ' "$LOGS/proof_$n.log") PASS lines, $(grep -c '^  FAIL ' "$LOGS/proof_$n.log") FAIL lines)"
done
echo "logs: $LOGS"
docker compose ls --filter name=ats-fullapp
exit $STATUS
