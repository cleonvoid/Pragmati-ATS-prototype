#!/usr/bin/env bash
# Run the existing ATS services with their own DB, network names and loopback-only entry point.
set -euo pipefail
cd "$(dirname "$0")/.."
dc=(docker compose -p ats-fullapp)
scout=(run --no-deps --rm -e DB_NAME=pragmati_scout -e SCOUT_DEMO=1 -e AI_SCORING_LIVE=0 -e AI_SCORING=standin
       -e OPENROUTER_API_KEY= -e SIMS_URL=http://ats-scout-sims:8001 -e ATS_URL=http://ats-scout-app:8000)
url=http://127.0.0.1:8010
scout_info() {
    docker inspect --type container -f '{{.Id}} {{.State.Status}} {{index .Config.Labels "bench-scout"}} {{index .Config.Labels "com.docker.compose.project"}}' "$1" 2>/dev/null
}
stop_scout() {
    local name info id status label project
    for name in ats-scout-app ats-scout-worker ats-scout-sims; do
        if info=$(scout_info "$name"); then
            read -r id status label project <<< "$info"
            if [[ "$label" == local && "$project" == ats-fullapp && "$status" == running ]]; then
                docker stop -t 4 "$id" >/dev/null
            fi
        fi
    done
}
start_scout() {
    local name="ats-scout-$1" info id status label project
    shift
    if info=$(scout_info "$name"); then
        read -r id status label project <<< "$info"
        if [[ "$label" != local || "$project" != ats-fullapp ]]; then
            echo "Another container uses $name. Leaving it untouched." >&2
            return 1
        fi
        case "$status" in
            running) return 0 ;;
            exited|dead|created)
                # Stale one-off container only. An auto-removed container may already be gone.
                docker rm "$id" >/dev/null 2>&1 || ! docker inspect --type container "$id" >/dev/null 2>&1 || {
                    echo "Cannot retire stopped Scout container $name." >&2
                    return 1
                } ;;
            *) echo "Scout container $name is $status. Retry after it stops." >&2; return 1 ;;
        esac
    fi
    "${dc[@]}" "${scout[@]}" -d --label bench-scout=local --name "$name" "$@" >/dev/null
}
# The rehearsal container shares a Docker network with other services. Only the
# known TLS terminator may describe the original client connection.
proxy_flags=(--no-proxy-headers)
if [[ -n "${SCOUT_REVIEW_ORIGIN:-}" && ( ${1:-up} == up || ${1:-up} == restart ) ]]; then
    if [[ ! "${SCOUT_PROXY_IP:-}" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
        echo "Set SCOUT_PROXY_IP to the trusted gateway's IPv4 address as seen by the container." >&2
        exit 2
    fi
    proxy_flags=(--proxy-headers "--forwarded-allow-ips=$SCOUT_PROXY_IP")
fi
case ${1:-up} in
    stop) stop_scout; exit ;;
    restart) stop_scout ;;
    up|reset|empty|health) ;;
    *) echo "Usage: bash scripts/scout.sh [up|restart|reset|empty|health|stop]"; exit 2 ;;
esac
if [[ ${1:-up} == up || $1 == restart ]]; then
    if ! "${dc[@]}" ps --services --status running | grep -qx db; then
        "${dc[@]}" up -d db
    fi
    if ! docker image inspect pragmati-ats:fullapp >/dev/null 2>&1; then
        AI_SCORING_LIVE=0 "${dc[@]}" build init
    fi
    "${dc[@]}" "${scout[@]}" init python -m app.scout.setup
    start_scout sims sims uvicorn app.scout.simulator:app --host 0.0.0.0 --port 8001 --no-access-log
    start_scout worker worker
    start_scout app -p 127.0.0.1:8010:8000 -e SCOUT_REVIEW_ORIGIN="${SCOUT_REVIEW_ORIGIN:-}" -e SCOUT_START="${SCOUT_START:-2026-12-28}" app uvicorn app.scout.main:app --host 0.0.0.0 --port 8000 --no-access-log "${proxy_flags[@]}"
fi
curl -fs --retry 12 --retry-all-errors --retry-delay 1 "$url/healthz" || { echo "Scout failed to answer. Run bash scripts/scout.sh up."; exit 1; }
echo
if [[ ${1:-up} == reset || ${1:-up} == empty ]]; then
    docker exec ats-scout-app python -m app.scout.control "$1"
fi
for service in app worker sims; do
    if [ "$(docker inspect -f '{{.State.Running}}' "ats-scout-$service" 2>/dev/null || true)" != true ]; then
        echo "Scout $service is offline. Run bash scripts/scout.sh up to recover." >&2
        exit 1
    fi
done
echo "Audience  $url/scout"
echo "Operator  $url/scout/operator"
echo "Dot desk  $url/scout/desk"
