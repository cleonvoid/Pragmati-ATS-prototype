"""One access-log line per request: method, route template, status, latency_ms. C-01-014.

CLAUDE.md Rules: logs record route templates, never query strings or raw paths. A recruiter's "name contains" search
is a GET with the name in the query string, and a path can hold an id, so uvicorn's own access log (which prints both) is
switched off (`--no-access-log` in docker-compose.yml) and this line replaces it.

The route template is the pattern the request matched, e.g. `/pool/results` or `/candidates/{candidate_id}`. A request
no route matched is logged as `unmatched`, because its path is whatever the caller typed.
"""

import logging
import sys
import time

from fastapi import FastAPI, Request

log = logging.getLogger("app.access")
log.setLevel(logging.INFO)
if not log.handlers:  # uvicorn configures only its own loggers, so this one needs a handler to reach `docker compose logs`
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("access: %(message)s"))
    log.addHandler(handler)


def add_access_log(app: FastAPI) -> None:
    @app.middleware("http")
    async def access_log(request: Request, call_next):
        started = time.perf_counter()
        status = 500  # what the caller gets if the request raises
        try:
            response = await call_next(request)
            status = response.status_code
            return response
        finally:
            route = request.scope.get("route")  # set by the router once a route matched
            template = getattr(route, "path", None) or "unmatched"
            latency_ms = round((time.perf_counter() - started) * 1000)
            log.info("method=%s route=%s status=%s latency_ms=%s", request.method, template, status, latency_ms)
