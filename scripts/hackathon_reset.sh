#!/usr/bin/env bash
# Hosted demo only (docs/deploy/RUNBOOK.md 4.1): set the stage for the hackathon agent, which works as Silico Pod C.
#   scripts/hackathon_reset.sh
# 1. demo_reset.sh: wipe and seed. Everything from the last run is gone, its guest links too, so every run starts the same.
# 2. ERP-ENG-111 rolls off in the Bench ERP simulator (its real button); wait until the engineer is available.
# 3. Pod B makes a backup shortlist with that engineer and a 24 h guest link.
# 4. Check what Pod C sees for skill=Go, seniority=senior (the second choice, demo-pack:si-07, included). Anything else than
#    expected: exit 1, and no link is printed.
# 5. Print the link, once, as the last line. It is stored nowhere: copy it now, or run this again for a new one.
# Run it in a terminal, never with its output sent to a file: the link is a login.
set -euo pipefail
cd "$(dirname "$0")/.."
DC=(docker compose -p "${DEMO_PROJECT:-ats-fullapp}" -f docker-compose.yml -f docker-compose.prod.yml --env-file "${ENV_FILE:-.env.prod}")  # DEMO_PROJECT, ENV_FILE: proof_deploy.sh only

scripts/demo_reset.sh

echo "== Hackathon stage"
# exec, not run: what exec prints never reaches a container's log. Real routes only; the SQL just looks up two ids.
"${DC[@]}" exec -T app python - <<'PY'
import re
import sys
import time

import httpx
import psycopg

from app import settings

APP, SIMS = "http://localhost:8000", settings.sims_url()
ENGINEER, TAKEN = "ERP-ENG-111", "demo-pack:si-06"  # Dang Thanh Giang, La Quang Vinh
SECOND, SECOND_FROM = "demo-pack:si-07", "2027-01-04"  # Trinh Quoc Khai, the second choice


def stop(why):
    sys.exit(f"hackathon_reset: FAILED: {why}. No link printed.")


def expect(what, response, status):
    if response.status_code != status:
        stop(f"{what} answered {response.status_code}, not {status}")
    return response


def persona(key):
    """That persona's cookie as a header: an httpx jar would hold back a Secure cookie from http://localhost."""
    r = expect(f"login as {key}", httpx.post(f"{APP}/login", data={"persona": key}), 303)
    return {"Cookie": r.headers["set-cookie"].split(";")[0]}


def row(headers, candidate_id):
    """This candidate's row in the search the agent will make ("" if missing). initial=1: no search event is written."""
    r = expect("the pool search", httpx.get(f"{APP}/pool/results", headers=headers,
                                            params={"skill": "Go", "seniority": "senior", "initial": "1"}), 200)
    return next((part for part in r.text.split("<tr ")[1:] if f'data-candidate-id="{candidate_id}"' in part), "")


with psycopg.connect(settings.admin_dsn()) as conn:
    ids = dict(conn.execute("select external_ref, candidate_id::text from candidate_sources where external_ref = any(%s)",
                            ([ENGINEER, TAKEN, SECOND],)).fetchall())
if set(ids) != {ENGINEER, TAKEN, SECOND}:
    stop("the seed or the demo pack is incomplete")
pod_b, pod_c = persona("silico_pod_b"), persona("silico_pod_c")

expect("the roll-off", httpx.post(f"{SIMS}/sim/bench-erp/engineers/{ENGINEER}/roll-off", headers=pod_c), 303)
deadline = time.monotonic() + 30
while 'data-availability="available"' not in row(pod_c, ids[ENGINEER]):
    if time.monotonic() > deadline:
        stop(f"{ENGINEER} is not available 30 s after the roll-off (is the worker up?)")
    time.sleep(0.5)
print(f"  {ENGINEER} rolled off and available")

made = expect("the shortlist", httpx.post(f"{APP}/shortlists", headers=pod_b, data={"title": "Backup shortlist"}), 303)
shortlist = f"{APP}{made.headers['location']}"
expect("adding the engineer", httpx.post(f"{shortlist}/items", headers=pod_b, data={"candidate_id": ids[ENGINEER]}), 303)
print("  Pod B has a backup shortlist with the engineer")

taken, free, second = (row(pod_c, ids[ref]) for ref in (TAKEN, ENGINEER, SECOND))
if 'data-pipeline-status="submitted_elsewhere"' not in taken or "Submitted in another pod" not in taken:
    stop("Pod C doesn't see La Quang Vinh as Submitted in another pod")
if 'data-availability="available"' not in free or 'data-pipeline-status="in_pool"' not in free:
    stop("Pod C doesn't see Dang Thanh Giang as available and not shortlisted")
if ('data-availability="available"' not in second or f'data-available-from="{SECOND_FROM}"' not in second
        or 'data-pipeline-status="in_pool"' not in second):
    stop(f"Pod C doesn't see Trinh Quoc Khai as available from {SECOND_FROM} and not shortlisted")
print("  Pod C sees: La Quang Vinh submitted in another pod; Dang Thanh Giang available, not shortlisted;")
print(f"  Trinh Quoc Khai available from {SECOND_FROM}, not shortlisted")

# Host and scheme as Caddy passes them, so the app builds the link on the public name.
page = expect("the guest link", httpx.post(f"{shortlist}/links", data={"lifetime": "24h", "reviewer_label": "Backup reviewer"},
                                           headers={**pod_b, "Host": settings.app_host(), "X-Forwarded-Proto": "https"}), 200)
link = re.search(r'data-guest-url="(https://[^"]+)"', page.text)
if link is None:
    stop("the page shows no https link")
print("  Guest link, 24 hours, shown only now:")
print(link.group(1))
PY
