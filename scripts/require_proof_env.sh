# Sourced by proofs 01–15 right after scripts/fullapp_env.sh, and once by run_proofs.sh: the proofs expect the stack on the
# defaults (AI_SCORING=standin, DEMO_INSPECTOR=0). A stack with the sim scorer or the inspector (your .env, or a shell
# variable) makes them fail later on things that have nothing to do with the code: an inspector hidden input on /pool,
# "sim-v1" instead of "standin-v1". This reads what the running app and worker really have and refuses at once.
# The way out is scripts/fullapp_mode.sh proof. Not sourced by proof_16.sh and proof_deploy.sh: they switch the environment themselves and put it back.

proof_env_read() {  # proof_env_read <service> <variable>: its value in the running container; fails if it can't be read
  docker compose exec -T "$1" printenv "$2" 2>/dev/null | tr -d '\r\n'
  return "${PIPESTATUS[0]}"
}

proof_app_scoring=$(proof_env_read app AI_SCORING); proof_app_status=$?
proof_app_inspector=$(proof_env_read app DEMO_INSPECTOR); proof_inspector_status=$?
proof_worker_scoring=$(proof_env_read worker AI_SCORING); proof_worker_status=$?

if [ "$proof_app_status" -ne 0 ] || [ "$proof_inspector_status" -ne 0 ] || [ "$proof_worker_status" -ne 0 ]; then
  echo "REFUSED: can't read the running app's and worker's environment. Is the stack up? Start it with scripts/fullapp_up.sh." >&2
  exit 3
fi
if [ "$proof_app_scoring" != standin ] || [ "$proof_app_inspector" != 0 ] || [ "$proof_worker_scoring" != standin ]; then
  echo "REFUSED: Proofs need AI_SCORING=standin and DEMO_INSPECTOR=0 locally; you have AI_SCORING=$proof_app_scoring DEMO_INSPECTOR=$proof_app_inspector (app), worker AI_SCORING=$proof_worker_scoring." >&2
  echo "Run scripts/fullapp_mode.sh proof (it recreates app and worker; .env is not edited), then run this again. scripts/fullapp_mode.sh demo switches back." >&2
  exit 3
fi
# The demo cases pack (row 20) adds candidates the proofs' seed counts don't expect.
proof_pack_rows=$(docker compose exec -T db psql -U postgres -d pragmati -tAc \
  "select count(*) from candidate_sources where external_ref like 'demo-pack:%'" 2>/dev/null | tr -d '\r\n ')
if ! [ "$proof_pack_rows" -ge 0 ] 2>/dev/null; then
  echo "REFUSED: can't count the demo pack's rows in the database. Is the stack up? Start it with scripts/fullapp_up.sh." >&2
  exit 3
fi
if [ "$proof_pack_rows" -gt 0 ]; then
  echo "REFUSED: the demo pack is loaded ($proof_pack_rows rows); proofs need the plain seed." >&2
  echo "Run docker compose -p ats-fullapp exec app python -m app.seed --reset (it wipes the dev data), then run this again." >&2
  exit 3
fi
unset proof_pack_rows
unset proof_app_scoring proof_app_inspector proof_worker_scoring proof_app_status proof_inspector_status proof_worker_status
unset -f proof_env_read
