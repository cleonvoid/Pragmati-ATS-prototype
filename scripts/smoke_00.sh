#!/usr/bin/env bash
# AC-00-01: from a clean checkout, `docker compose up --build` gives a working, seeded app.
# Run on the host after `scripts/fullapp_up.sh`.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/fullapp_env.sh  # the ats-fullapp project, explicitly; refuses if main's stack runs

fail() { echo "FAIL: $*"; exit 1; }

echo "1. app answers /healthz"
for i in $(seq 1 30); do
  if curl -fsS http://localhost:8000/healthz >/dev/null 2>&1; then break; fi
  sleep 1
done
curl -fsS http://localhost:8000/healthz | grep -q '"ok":true' || fail "/healthz"

echo "2. init finished, app and worker are running"
docker compose ps --all --format '{{.Service}} {{.State}} {{.ExitCode}}' | grep -q '^init exited 0' || fail "init did not exit 0"
docker compose ps --format '{{.Service}} {{.State}}' | grep -q '^app running' || fail "app not running"
docker compose ps --format '{{.Service}} {{.State}}' | grep -q '^worker running' || fail "worker not running"

echo "3. worker logs heartbeats"
sleep 6
# Read the logs into a variable first: `logs | grep -q` makes grep quit early, the logs command gets SIGPIPE,
# and `pipefail` then reports a failure once the log is long.
worker_logs=$(docker compose logs worker)
grep -q 'heartbeat' <<<"$worker_logs" || fail "no worker heartbeat"

echo "4. seed is loaded"
n=$(docker compose exec -T db psql -U postgres -d pragmati -tAc "select count(*) from candidates")
[ "$n" -gt 0 ] || fail "no candidates seeded"
echo "   candidates: $n"

echo "PASS: AC-00-01"
