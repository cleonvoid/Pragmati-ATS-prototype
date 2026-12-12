"""GET /impact: the impact panel (row 07, SPEC-07). Read-only: one page of figures from stored `events`.

The tiles, their fixed lines and labels come from the tenant's config (`app/config/tenants.py`), and the figures from
`app.core.impact`, under the viewer's RLS (`tenant_tx`). The route takes no parameters: tenant and pod are the
session's. It writes nothing, so it emits no event either.

Each figure goes to the template as (raw, shown): `raw` is the exact value in the page's `data-raw` (what the tests and
proof_07.sh compare with SQL), `shown` is what a person reads. A figure with nothing to show is None ("no events yet").
"""

from datetime import timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from app.config.tenants import (PERSONAS, handoff_events, impact_empty_notes, impact_labels, impact_static, impact_tiles,
                                system_name)
from app.core import impact
from app.db.session import tenant_tx
from app.web.auth import Persona
from app.web.routes import current_persona, templates

router = APIRouter(tags=["impact"])
ICT = timezone(timedelta(hours=7))  # Vietnam has no daylight saving time
ROLLOFF_EVENT = "bench_rolloff_received"  # the worker's roll-off → searchable measure (SPEC-07 FR-07-04)
MIN_N_FOR_P95 = 20  # below this, a p95 is just the top value or two: show the values instead (Hoang, Dec 6)


@router.get(
    "/impact",
    response_class=HTMLResponse,
    summary="The impact panel: this tenant's figures, computed from stored events when the page is read (row 07)",
    responses={200: {"description": "Page"}, 401: {"description": "No valid persona cookie"}},
)
def impact_page(request: Request, persona: Annotated[Persona, Depends(current_persona)]):
    tenant = persona.tenant_id
    tiles = impact_tiles(tenant)
    sent_event = handoff_events(tenant)["sent"]
    with tenant_tx(persona) as conn:
        header = header_view(impact.header(conn))
        figures = {}
        if "import" in tiles:
            figures["import"] = import_view(impact.import_figures(conn))
        if "handoff" in tiles:
            figures["handoff"] = handoff_view(impact.handoff_figures(conn, sent_event))
        if "rolloff" in tiles:
            figures["rolloff"] = rolloff_view(impact.latency_stats(conn, ROLLOFF_EVENT), impact.latency_stats(conn, sent_event))
        if "pitch" in tiles:
            figures["pitch"] = pitch_view(impact.pitch_figures(conn))
        if "pii" in tiles:
            figures["pii"] = pii_view(impact.pii_in_events(conn))
    return templates.TemplateResponse(
        request, "impact.html",
        {"persona": persona, "personas": PERSONAS, "tiles": tiles, "header": header, "figures": figures,
         "static": impact_static(tenant), "labels": impact_labels(tenant), "empty_notes": impact_empty_notes(tenant),
         "system": system_name(tenant)},
    )


# Raw values and what is shown ------------------------------------------------------------------------------------


def count(n: int) -> tuple[str, str]:
    return str(n), str(n)


def header_view(h: dict) -> dict:
    oldest = h["oldest"]
    return {
        "events_n": count(h["events_n"]),
        "oldest": None if oldest is None else (
            oldest.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            oldest.astimezone(ICT).strftime("%Y-%m-%d %H:%M ICT"),
        ),
    }


def import_view(f: dict | None) -> dict | None:
    if f is None:
        return None
    pct = None if f["rows"] == 0 else f"{100 * f['merged'] / f['rows']:.1f}"
    return {"jobs": count(f["jobs"]), "rows": count(f["rows"]), "merged": count(f["merged"]),
            "needs_review": count(f["needs_review"]), "merge_pct": None if pct is None else (pct, f"{pct} %")}


def handoff_view(f: dict | None) -> dict | None:
    if f is None:
        return None
    tries = f["tries"]
    return {
        "held": count(f["held"]), "released": count(f["released"]), "still_held": count(f["still_held"]),
        "duplicate_sends": count(f["duplicate_sends"]),
        "tries": None if not tries else (
            ",".join(f"{a}x{n}" for a, n in tries),
            ", ".join(f"{a} {'try' if a == 1 else 'tries'} × {n} {'hire' if n == 1 else 'hires'}" for a, n in tries),
        ),
    }


def ms(value: int) -> tuple[str, str]:
    return str(value), f"{value} ms"


def latency_view(stats: dict | None) -> dict | None:
    """One latency figure, by n (SPEC-07 FR-07-04):
      n >= 20      "p95 X ms, n = N"                                   (mode "p95")
      n = 1        "n = 1: X ms (too few for a p95)"                    (mode "one")
      2 <= n < 20  "n = N: median X ms, max Y ms (too few for a p95)"   (mode "few")"""
    if stats is None:
        return None
    n = stats["n"]
    if n >= MIN_N_FOR_P95:
        return {"mode": "p95", "n": count(n), "p95": ms(stats["p95_ms"])}
    if n == 1:
        return {"mode": "one", "n": count(n), "ms": ms(stats["max_ms"])}
    return {"mode": "few", "n": count(n), "median": ms(stats["median_ms"]), "max": ms(stats["max_ms"])}


def rolloff_view(searchable: dict | None, webhook: dict | None) -> dict | None:
    if searchable is None and webhook is None:
        return None
    return {"searchable": latency_view(searchable), "webhook": latency_view(webhook)}


def pii_view(result: tuple[int, int] | None) -> dict | None:
    if result is None:
        return None
    scanned, found = result
    return {"scanned": count(scanned), "found": count(found)}


def pitch_view(f: dict | None) -> dict | None:
    if f is None:
        return None
    return {"acknowledged": count(f["acknowledged"]), "blocked": count(f["blocked"])}
