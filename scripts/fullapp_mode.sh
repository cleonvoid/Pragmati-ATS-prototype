#!/usr/bin/env bash
# Switch the local stack between its two modes without editing .env:
#   scripts/fullapp_mode.sh proof   # AI_SCORING=standin DEMO_INSPECTOR=0: what proofs 01-15 and run_proofs.sh need
#   scripts/fullapp_mode.sh demo    # AI_SCORING=sim     DEMO_INSPECTOR=1: the inspector drawer and the fake model's faults,
#                                   # then the demo cases pack (once; proofs refuse while it is loaded: seed --reset removes it)
# It recreates only app and worker, with the two variables set for that one command (an environment override beats .env),
# then reads them back from the running containers and prints the mode. The database is not touched.
# Note: a later plain scripts/fullapp_up.sh recreates app and worker from .env again, so run this after it.
set -uo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs

case "${1:-}" in
  proof) scoring=standin; inspector=0 ;;
  demo)  scoring=sim;     inspector=1 ;;
  *) echo "usage: scripts/fullapp_mode.sh proof|demo" >&2; exit 2 ;;
esac

AI_SCORING=$scoring DEMO_INSPECTOR=$inspector docker compose up -d --no-deps app worker > /dev/null 2>&1 \
  || { echo "REFUSED: docker compose could not recreate app and worker. Is the stack up? Start it with scripts/fullapp_up.sh." >&2; exit 1; }

for _ in $(seq 1 60); do  # the app answers once it has started
  [ "$(curl -s -o /dev/null -w '%{http_code}' http://localhost:8000/healthz)" = 200 ] && break
  sleep 0.5
done

app_scoring=$(docker compose exec -T app printenv AI_SCORING | tr -d '\r\n')
app_inspector=$(docker compose exec -T app printenv DEMO_INSPECTOR | tr -d '\r\n')
worker_scoring=$(docker compose exec -T worker printenv AI_SCORING | tr -d '\r\n')
if [ "$app_scoring" != "$scoring" ] || [ "$app_inspector" != "$inspector" ] || [ "$worker_scoring" != "$scoring" ]; then
  echo "FAILED: asked for $1 but the stack has AI_SCORING=$app_scoring DEMO_INSPECTOR=$app_inspector (app), worker AI_SCORING=$worker_scoring." >&2
  exit 1
fi
echo "mode: $1 (AI_SCORING=$app_scoring DEMO_INSPECTOR=$app_inspector, app and worker)"
if [ "$1" = demo ]; then
  docker compose exec -T app python -m app.seed --demo-pack || exit 1
fi
