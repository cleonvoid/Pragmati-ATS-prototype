#!/usr/bin/env bash
# H-15-009-2: [--model <id from MODELS>] every Silico CV + the 6 injection fixtures, twice (budget $1.50 per invocation).
# REAL MONEY. Opt-in only: never in run_proofs.sh or the tests. Live settings never go in .env: put AI_SCORING_LIVE=1 and
# OPENROUTER_API_KEY in .env.live (gitignored). They are passed to this one script process only (exec -e with names, so the
# key is not on the command line); the app and worker containers never get them, and this wrapper checks that afterwards.
# Runs on the test DB (pragmati_test), which it wipes and re-seeds; the demo DB is never touched. Budget checks, and the
# cumulative spend file .live_spend.json (refuses if its total + this run's budget > $4.00): scripts/live_15.py.
# --dry-run: prints what the calls would send and the budget math, sends nothing (needs no .env.live).
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh

live_env=""
if [[ " $* " != *" --dry-run "* ]]; then
  [ -f .env.live ] || { echo "REFUSED: no .env.live (AI_SCORING_LIVE=1 and OPENROUTER_API_KEY=...); live settings never go in .env" >&2; exit 2; }
  set -a; source .env.live; set +a  # into this shell only
  # names only for these two (docker takes the values from this shell); the URL is fixed here, so the container's
  # (possibly the fake endpoint's) is never used live. live_15.py also refuses any host but openrouter.ai.
  live_env="-e AI_SCORING_LIVE -e OPENROUTER_API_KEY -e OPENROUTER_URL=https://openrouter.ai/api/v1"
fi

status=0
docker compose exec -T $live_env -e PYTHONPATH=/code app python scripts/live_15.py calibrate "$@" || status=$?

# The long-running services must still have neither setting (a key in .env would make the demo worker spend).
for service in app worker; do
  docker compose exec -T "$service" sh -c '[ "${AI_SCORING_LIVE:-0}" = 0 ] && [ -z "${OPENROUTER_API_KEY:-}" ]' || {
    echo "LEAK: the $service container has AI_SCORING_LIVE=1 or an OpenRouter key: remove them from .env, then scripts/fullapp_up.sh" >&2
    status=3
  }
done
exit $status
