# Sourced by every script that runs docker compose for full-app work: the proofs, smoke_00, demo_activity, fullapp_up,
# run_proofs. It names the Compose project explicitly, so no command can fall back to main's default project (the folder
# name), and it refuses to go on while another project is running beside it: main's stack and this one both use :8000 and
# :8001 (CLAUDE.md Rules, Dec 7). Stop the other one first with `docker compose -p <project> down` (never -v).
# DEMO_PROJECT: only scripts/proof_deploy.sh sets it, to run demo_activity.sh against its throwaway project (FIX-07).
case "${DEMO_PROJECT:-ats-fullapp}" in
  ats-fullapp|ats-deployproof) export COMPOSE_PROJECT_NAME=${DEMO_PROJECT:-ats-fullapp} ;;
  *) echo "REFUSED: DEMO_PROJECT may only be ats-deployproof (scripts/proof_deploy.sh)" >&2; exit 3 ;;
esac

# The hosted demo's checkout holds .env.prod (RUNBOOK §2): a proof here would --reset the live demo (FIX-05).
if [ -f "$(dirname "${BASH_SOURCE[0]}")/../.env.prod" ]; then
  echo "REFUSED: hosted-demo checkout (.env.prod is here). Use scripts/demo_reset.sh on the server; run proofs on a dev machine." >&2
  exit 3
fi
MAIN_PROJECT=artifact10  # main's docker-compose.yml has no name:, so its project is this folder's name

fullapp_clash=$(docker ps --format '{{.Label "com.docker.compose.project"}}|{{.Names}}|{{.Ports}}' 2>/dev/null |
  awk -F'|' -v me="$COMPOSE_PROJECT_NAME" -v main="$MAIN_PROJECT" \
    '$1 != me && ($1 == main || $3 ~ /:(8000|8001)->/) { print "  project " ($1 == "" ? "(none)" : $1) ": " $2 }')
if [ -n "$fullapp_clash" ]; then
  echo "REFUSED: another stack is running beside $COMPOSE_PROJECT_NAME (main's, or something on :8000/:8001):" >&2
  echo "$fullapp_clash" >&2
  echo "Stop it first (docker compose -p <project> down, never -v), then run this again." >&2
  exit 3
fi
unset fullapp_clash

# migrated_to <NNN> <service>...: "yes" if each service's last startup line shows no ceiling or one >= NNN, and migrations
# applied up to >= NNN; else "no". Numbers, not strings: a later row may carry its own ceiling or add migrations.
migrated_to() {
  local min=$1 s line; shift
  for s in "$@"; do
    line=$(docker compose logs --no-color "$s" | grep -o 'migrations: ceiling [a-z0-9]*, applied up to [0-9]*' | tail -1)
    echo "$line" | awk -v min="$min" '{ c = $3; sub(/,$/, "", c); if (!((c == "none" || c + 0 >= min + 0) && $7 + 0 >= min + 0)) exit 1 }' &&
      [ -n "$line" ] || { echo no; return; }
  done
  echo yes
}
