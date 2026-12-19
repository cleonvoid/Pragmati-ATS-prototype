"""Pages and the dev-login picker (SPEC-00 API contract)."""

import json
import uuid
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from markupsafe import Markup

from app import settings
from app.config.tenants import (PERSONAS, TENANTS, approver_db_role, can_see_spend_pill, locks_candidate,
                                panelist_db_role, ui_theme)
from app.core import hires, pool, spend
from app.core.events import redact_for_viewer
from app.db.session import approver_tx, panelist_tx, tenant_tx
from app.web.auth import COOKIE_NAME, TOKEN_SECONDS, Persona, issue_token, read_token

router = APIRouter()
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
# base.html shows the hires link only for a tenant whose hand-off adapters exist (config: hire_handoff), named by the
# tenant's hire_ui ("Hires" for Carbon Bank, "Placements" for Silico); None hides it.
templates.env.globals["hire_nav"] = lambda persona: (
    TENANTS[persona.tenant_id]["hire_ui"]["nav"] if persona and TENANTS[persona.tenant_id]["hire_handoff"] else None)


# base.html: an approver persona sees only the Requisitions link (row 10, FR-10-13); a panelist sees only Interviews (row 11).
templates.env.globals["is_approver"] = lambda persona: bool(persona and approver_db_role(persona.role))
templates.env.globals["is_panelist"] = lambda persona: bool(persona and panelist_db_role(persona.role))

ICT_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def ict_time(dt: datetime | None) -> Markup | str:
    """Render a timestamp as 'DD MMM YYYY, HH:mm ICT' with ISO-8601 UTC on hover (SPEC-19 FR-19-02)."""
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    utc_dt = dt.astimezone(timezone.utc)
    ict_dt = dt.astimezone(ICT_TZ)
    iso_utc = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    label = ict_dt.strftime("%d %b %Y, %H:%M ICT")
    return Markup(f'<time class="prg-tabular" datetime="{iso_utc}" title="{iso_utc}">{label}</time>')


templates.env.filters["ict_time"] = ict_time


def spend_summary(conn) -> dict | None:
    """Spent, reserved and today's spend + holds (spend.budget) against both caps (row 21; SPEC-22 FR-22-09)."""
    if not conn.execute("select to_regclass('scoring_ledger')").fetchone()[0]:
        return None
    spent, reserved, day = spend.budget(conn)
    cap_usd, day_cap = spend.cap(), spend.daily_cap()

    def pct_of(used, limit):
        return min(100, int((used * 100 / limit).to_integral_value(rounding=ROUND_HALF_UP))) if limit > 0 else 100

    pct = pct_of(spent, cap_usd)
    tone_pct = max(pct, pct_of(day, day_cap))  # the tighter of the two caps sets the tone
    tone = "red" if tone_pct >= 95 else "amber" if tone_pct >= 70 else "green"
    return {
        "spent_usd": f"{spent:.2f}",
        "reserved_usd": f"{reserved:.2f}",
        "remaining_usd": f"{max(Decimal(0), cap_usd - spent - reserved):.2f}",
        "cap_usd": f"{cap_usd:.2f}",
        "day_usd": f"{day:.2f}",
        "day_cap_usd": f"{day_cap:.2f}",
        "day_remaining_usd": f"{max(Decimal(0), day_cap - day):.2f}",
        "pct": pct,
        "tone": tone,
    }


def workbench_bar(persona: Persona | None) -> dict:
    """Row 19 + Row 21: banners, top-bar Guardrails state, and (when permitted) live spend pill in one read-only tx."""
    if persona is None or approver_db_role(persona.role) or panelist_db_role(persona.role):
        return {"banners": [], "ai": None, "spend": None}
    banners: list[dict] = []
    ai_info: dict | None = None
    spend_info: dict | None = None
    cfg = TENANTS[persona.tenant_id]
    show_spend = can_see_spend_pill(persona.tenant_id, persona.role, settings.demo_inspector())
    with tenant_tx(persona) as conn:
        if conn.execute("select to_regclass('tenant_ai_settings')").fetchone()[0]:
            row = conn.execute(
                "select screening_enabled from tenant_ai_settings where tenant_id = %s",
                (persona.tenant_id,),
            ).fetchone()
            if row is not None:
                enabled = bool(row[0])
                ai_info = {
                    "enabled": enabled,
                    "can_switch": persona.role == cfg["ai_switch_role"],
                    "tenant_name": cfg["name"],
                }
                if not enabled:
                    banners.append({
                        "kind": "ai-paused",
                        "tone": "amber",
                        "text": f"AI Scoring Paused — deterministic review only. Ask {cfg['ai_switch_label']} to resume.",
                    })
        if cfg.get("payroll_lock_banner") and persona.pod_id and conn.execute("select to_regclass('hires')").fetchone()[0]:
            (has_held,) = conn.execute("select exists (select 1 from hires where status = 'held')").fetchone()
            if has_held:
                banners.append({
                    "kind": "payroll-lock",
                    "tone": "red",
                    "text": "Payroll lock active — hand-offs held until lock lifts.",
                })
        if settings.ai_scoring_live() and conn.execute("select to_regclass('scoring_ledger')").fetchone()[0] \
                and min(spend.remaining(conn)) < min_call_usd():
            banners.append({  # no amounts: every internal role sees it, Silico's FinOps rule included (SPEC-22 FR-22-05)
                "kind": "ai-cap",
                "tone": "amber",
                "text": "AI screening paused: the AI spend limit is reached. Nothing more is spent; CVs can be retried later.",
            })
        if show_spend:
            spend_info = spend_summary(conn)
    return {"banners": banners, "ai": ai_info, "spend": spend_info}


def min_call_usd() -> Decimal:
    """The worst case of the smallest live call (an empty CV, one criterion): with less left than this, nothing fits."""
    from app.adapters.scoring.openrouter import OpenRouterScorer

    scorer = OpenRouterScorer(url=settings.openrouter_url(), api_key=None)
    return spend.worst(len(scorer.build("", ["x"])), scorer.price_prompt, scorer.price_completion, scorer.max_tokens)


def system_banners(persona: Persona | None) -> list[dict]:
    """Row 19 (FR-19-04): non-dismissible runtime banners read in one short RLS transaction; zero HTTP calls."""
    return workbench_bar(persona)["banners"]


templates.env.globals["workbench_bar"] = workbench_bar
templates.env.globals["system_banners"] = system_banners
templates.env.globals["tenant_theme"] = lambda persona: ui_theme(persona.tenant_id if persona else None)


# Row 14 (FR-14-16): a persona with no pod (the Delivery lead) may not take any pod action. Every write route is a pod
# action except these, so a new write route is guarded unless it is added here on purpose (tests/test_delivery_lead.py).
POD_FREE_WRITES = {
    ("POST", "/login"), ("POST", "/logout"),
    ("POST", "/signin"),  # the hosted demo's password form: before any persona
    ("POST", "/v1/erp/events"),  # signed client-system events: no persona
    ("POST", "/v1/shortlists/{shortlist_id}/approve"),  # the guest cookie only
    ("POST", "/guest/items/{item_id}/slots/{slot_id}/pick"),  # row 11: guest cookie only
    ("POST", "/guest/items/{item_id}/reschedule"),            # row 11: guest cookie only
    ("POST", "/guest/items/{item_id}/feedback"),              # row 11: guest cookie only
    ("DELETE", "/v1/candidates/{candidate_id}"), ("POST", "/candidates/{candidate_id}/erase"),  # erasure is tenant-wide
    ("POST", "/settings/ai-screening"),  # the AI switch is tenant-wide (row 16)
    ("POST", "/inspector/faults"),  # the sims fault plan is global, not a pod action (row 16)
}
NEEDS_POD = "Pick a pod persona for this."


def needs_pod(request: Request) -> None:
    """App-wide dependency, run before the route's own (and before its body is validated): a pod-less persona on a pod
    action gets 403 before any query. No persona cookie: nothing to say here; the route's own auth answers."""
    if request.method in ("GET", "HEAD") or (request.method, request.scope["route"].path) in POD_FREE_WRITES:
        return
    persona = read_token(request.cookies.get(COOKIE_NAME))
    if persona is not None and not persona.pod_id:
        raise HTTPException(403, NEEDS_POD)


class NotLoggedIn(Exception):
    """No valid persona cookie. Turned into a 401 picker page by app.main."""


def current_persona(request: Request) -> Persona:
    """FastAPI dependency: the persona from the cookie, or 401. Runs before any DB access.

    Also the approver route gate (row 10, FR-10-13): every internal route reads its persona through here, so an approver
    persona gets 403 on every route but /requisitions*. (/events/recent reads the cookie itself and picks approver_tx.)"""
    persona = read_token(request.cookies.get(COOKIE_NAME))
    if persona is None:
        raise NotLoggedIn()
    if approver_db_role(persona.role) and not (
        request.scope["route"].path.startswith("/requisitions") or request.scope["route"].path.startswith("/offers")
    ):
        raise HTTPException(403, "Approvers see only requisitions and offers.")
    if panelist_db_role(persona.role) and not request.scope["route"].path.startswith("/interviews"):
        raise HTTPException(403, "Panelists see only interviews.")
    return persona


def render_picker(request: Request, status_code: int, error: str | None = None) -> HTMLResponse:
    return templates.TemplateResponse(
        request,
        "login.html",
        {"personas": PERSONAS, "persona": None, "error": error},
        status_code=status_code,
    )


@router.get("/healthz", summary="Liveness check, no auth")
def healthz() -> dict:
    return {"ok": True}


@router.get("/login", response_class=HTMLResponse, summary="Persona picker page, no auth")
def login_page(request: Request):
    return render_picker(request, 200)


@router.post(
    "/login",
    status_code=303,
    summary="Pick a persona: sets the dev JWT cookie and redirects to /",
    responses={303: {"description": "Cookie set, redirect to /"}, 400: {"description": "Unknown persona"}},
)
async def login(request: Request):
    # A plain urlencoded form; parsed by hand so we don't need python-multipart.
    form = parse_qs((await request.body()).decode("utf-8"))
    key = form.get("persona", [""])[0]
    if key not in PERSONAS:
        return render_picker(request, 400, error="Unknown persona.")
    role = PERSONAS[key]["role"]
    landing = "/requisitions" if approver_db_role(role) else "/interviews" if panelist_db_role(role) else "/"
    response = RedirectResponse(landing, status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        issue_token(key),
        max_age=TOKEN_SECONDS,
        httponly=True,
        samesite="lax",
        path="/",
        domain=settings.cookie_domain(),  # hosted demo: shared with the sims' subdomain
        secure=settings.is_prod(),        # the hosted demo is HTTPS only
    )
    return response


@router.post(
    "/logout",
    status_code=303,
    summary="Clear the cookie and redirect to /login",
    responses={303: {"description": "Redirect to /login"}},
)
def logout():
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, path="/", domain=settings.cookie_domain())
    return response


@router.get(
    "/",
    response_class=HTMLResponse,
    summary="Start here: persona next tasks and RLS-filtered access scope",
    responses={401: {"description": "No valid persona cookie; body is the picker"}},
)
def home(request: Request, persona: Persona = Depends(current_persona)):
    # No WHERE tenant_id / pod_id / role here on purpose: RLS does all the filtering.
    with tenant_tx(persona) as conn:
        notes = conn.execute("select pod_id, body from pod_notes order by created_at").fetchall()
        candidates = conn.execute(
            "select full_name, skills, seniority, availability from candidates"
            " where confidentiality_tier = 'standard' order by full_name"
        ).fetchall()
        restricted = conn.execute(
            "select full_name, confidentiality_tier from candidates"
            " where confidentiality_tier <> 'standard' order by full_name"
        ).fetchall()
        imports_n = conn.execute("select count(*) from import_jobs").fetchone()[0]
        shortlists_n = conn.execute("select count(*) from shortlists").fetchone()[0]
        open_reqs = conn.execute("select count(*) from requisitions where status = 'open'").fetchone()[0]
        pending_hires = conn.execute(
            "select count(*) from hires where status = any(%s)", (list(hires.HIRE_IN_PROGRESS),)
        ).fetchone()[0]
    visible_count = len(candidates) + len(restricted)
    terms = ui_theme(persona.tenant_id)["terms"]  # the tenant's words: Carbon Bank "pool", Silico "internal bench (rolling off)"
    bench, req, reqs = terms["bench"].lower(), terms["requisition"].lower(), terms["requisitions"].lower()
    if not persona.pod_id:
        tasks = [
            {"key": "pool", "href": "/pool", "title": f"Browse the shared {bench}",
             "detail": f"{visible_count} candidates visible across pods (read-only)."},
            {"key": "impact", "href": "/impact", "title": "Review recruiting impact",
             "detail": "Check live pipeline metrics and zero-PII event verification."},
        ]
    elif locks_candidate(persona.tenant_id):
        tasks = [
            {"key": "pool", "href": "/pool", "title": f"Search the shared {bench}",
             "detail": f"{visible_count} engineers visible; check availability and pod activity."},
            {"key": "shortlists", "href": "/shortlists", "title": "Share a blind shortlist",
             "detail": f"{shortlists_n} shortlist(s) in your pod; create a 1-click guest review link."},
            {"key": "requisitions", "href": "/requisitions", "title": "Screen candidates for open seats",
             "detail": f"{open_reqs} open seat(s) ready for AI screening."},
        ]
    else:
        tasks = [
            {"key": "imports", "href": "/imports", "title": "Import a board export",
             "detail": f"{imports_n} import job(s) so far; upload ITviec, TopDev, or LinkedIn files."},
            {"key": "pool", "href": "/pool", "title": f"Review the {bench} and shortlist candidates",
             "detail": f"{visible_count} candidates visible; check status and take the next step."},
        ]
        if persona.role == "hr_exec":
            tasks.append({
                "key": "requisitions", "href": "/requisitions", "title": f"Manage {reqs} and AI screening",
                "detail": f"{open_reqs} open {req}(s); flip the AI switch or erase unhired candidates.",
            })
        else:
            tasks.append({
                "key": "hires", "href": "/hires", "title": "Track accepted offers",
                "detail": f"{pending_hires} in-progress offer hand-off(s) to check or confirm.",
            })
    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "personas": PERSONAS,
            "persona": persona,
            "tasks": tasks,
            "notes": notes,
            "candidates": candidates,
            "restricted": restricted,
            "visible_count": visible_count,
        },
    )



def _uuids(values) -> list[str]:
    """The ids that are UUIDs, for an `id = any(%s::uuid[])` lookup (the primary key, FIX-05). A stored value that isn't
    one names no row, and the cast would fail the whole console."""
    found = []
    for value in values:
        try:
            found.append(str(uuid.UUID(value)))
        except ValueError:
            pass
    return found

@router.get(
    "/events/recent",
    response_class=HTMLResponse,
    summary="Event console fragment: the newest 20 events for your tenant (polled every 2 s), since the latest demo_reset unless all=1",
    responses={
        200: {"description": "HTML fragment with the events as JSON"},
        401: {"description": "One-line signed-out fragment (htmx 4 swaps 4xx into the panel)"},
    },
)
def recent_events(request: Request, all: str = ""):
    # Not Depends(current_persona): that would answer 401 with the whole picker page, and
    # htmx 4 swaps 4xx responses into the target, so the page would land inside the panel.
    persona = read_token(request.cookies.get(COOKIE_NAME))
    if persona is None:
        return HTMLResponse('<p class="muted">Signed out: pick a persona.</p>', status_code=401)
    show_all = all == "1"
    tx = approver_tx if approver_db_role(persona.role) else panelist_tx if panelist_db_role(persona.role) else tenant_tx
    with tx(persona) as conn:  # RLS: this tenant's events only
        # `seed --reset-hires` writes a demo_reset event. By default the console starts at the latest one (it is shown
        # as the first line); "show all" lifts that. Nothing is ever deleted.
        reset_id = conn.execute("select max(id) from events where event_name = 'demo_reset'").fetchone()[0]
        since = reset_id if (reset_id is not None and not show_all) else 0
        rows = conn.execute(
            # Shown in ICT (UTC+7), the clinic's time zone; stored as timestamptz.
            "select id, ts at time zone 'Asia/Ho_Chi_Minh', event_name, ui_trigger, tenant_context, properties"
            " from events where id >= %s order by id desc limit 20",
            (since,),
        ).fetchall()
        # Which of the candidate ids in these events can this viewer read? Asked under their own RLS,
        # so exec_band_L9 (for a recruiter) and unknown ids both come back as "not visible".
        is_app_approver = bool(approver_db_role(persona.role))
        wanted = set() if is_app_approver else {p["candidate_id"].lower() for *_, p in rows if isinstance(p, dict) and isinstance(p.get("candidate_id"), str)}
        # Each lookup runs only if an event asks for it: an approver's role can't read these tables at all (AC-10-21, AC-12-07).
        visible = {r[0] for r in conn.execute("select id::text from candidates where id = any(%s::uuid[])", (_uuids(wanted),))} if wanted else set()
        wanted_hires = set() if is_app_approver else {p["hire_id"].lower() for *_, p in rows if isinstance(p, dict) and isinstance(p.get("hire_id"), str)}
        visible_hires = {r[0] for r in conn.execute("select id::text from hires where id = any(%s::uuid[])", (_uuids(wanted_hires),))} if wanted_hires else set()
        # An import row id is shown only to the pod that uploaded the row's job (SPEC-05 FR-05-15).
        wanted_rows = set() if is_app_approver else {p["row_id"].lower() for *_, p in rows if isinstance(p, dict) and isinstance(p.get("row_id"), str)}
        visible_rows = {r[0] for r in conn.execute(
            "select r.id::text from import_rows r join import_jobs j on j.id = r.job_id"
            " where r.id = any(%s::uuid[]) and j.uploaded_by_pod = %s",
            (_uuids(wanted_rows), persona.pod_id),
        )} if wanted_rows else set()
    events = []
    for event_id, ts, name, trigger, context, props in rows:
        context, props = redact_for_viewer(context, props, persona.pod_id, visible, visible_hires, visible_rows,
                                           sees_restricted=pool.sees_restricted(persona.role))  # read time: stored events stay as they are
        events.append(
            {
                "id": event_id,
                "ts": ts.strftime("%H:%M:%S"),
                "event_name": name,
                "ui_trigger": trigger,
                # json.dumps here, then Jinja autoescapes it (|tojson would \u-escape instead).
                "json": json.dumps({"tenant_context": context, "properties": props}, indent=2, ensure_ascii=False),
            }
        )
    return templates.TemplateResponse(
        request, "_events.html", {"events": events, "has_reset": reset_id is not None, "show_all": show_all}
    )
