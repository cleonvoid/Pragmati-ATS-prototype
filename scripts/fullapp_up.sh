#!/usr/bin/env bash
# Starts the full-app stack as its own Compose project, ats-fullapp (app :8000, sims :8001, worker, db).
# Refuses while main's stack, or anything else on :8000/:8001, is running (scripts/fullapp_env.sh).
#   scripts/fullapp_up.sh            # = docker compose -p ats-fullapp up --build -d
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh
docker compose up --build -d "$@"
docker compose ls --filter name=ats-fullapp
