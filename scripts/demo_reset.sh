#!/usr/bin/env bash
# Hosted demo only (docs/deploy/RUNBOOK.md): run before each demo or rehearsal, from the checkout on the server.
#   scripts/demo_reset.sh                  # wipe + seed + health check
#   scripts/demo_reset.sh --with-activity  # the same, then scripts/demo_activity.sh inside the network (fills /impact)
# Everything typed during the last demo (imports, hires, notes, events) is gone afterwards. The demo cases pack is loaded
# again and one screening run per tenant is started (the worker finishes them), so both run pages are ready.
set -euo pipefail
cd "$(dirname "$0")/.."
case "${1:-}" in
  "") activity=no ;;
  --with-activity) activity=yes ;;
  *) echo "usage: scripts/demo_reset.sh [--with-activity]" >&2; exit 2 ;;
esac
DC=(docker compose -p "${DEMO_PROJECT:-ats-fullapp}" -f docker-compose.yml -f docker-compose.prod.yml --env-file "${ENV_FILE:-.env.prod}")  # DEMO_PROJECT, ENV_FILE: proof_deploy.sh only

"${DC[@]}" exec -T app python -m app.seed --reset
"${DC[@]}" exec -T app python -m app.seed --demo-pack --start-runs
"${DC[@]}" exec -T app python -c "import httpx; r = httpx.get('http://localhost:8000/healthz'); print('healthz', r.status_code, r.text)"
if [ "$activity" = yes ]; then
  "${DC[@]}" run --rm --no-deps -T -e BASE_URL=http://app:8000 -e SIMS_URL=http://sims:8001 app bash scripts/demo_activity.sh
fi
"${DC[@]}" ps --format 'table {{.Service}}\t{{.Status}}'
