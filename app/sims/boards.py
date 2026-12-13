"""Job board simulators: ITviec, TopDev, LinkedIn, and Careers (row 13, SPEC-13 FR-13-04).

Connects only as `sim_role` (sim_board_postings, sim_board_faults). The ATS and worker reach it only over HTTP.
Both POST (publish) and DELETE (remove) are idempotent on (channel, account_id, requisition_ref) and Idempotency-Key.
"""

import csv
import io
import json
from datetime import timedelta, timezone
from pathlib import Path
from typing import Annotated

import psycopg
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app import settings

router = APIRouter(prefix="/sim/boards", tags=["Job board simulators"])
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

CHANNELS = ("itviec", "topdev", "linkedin", "careers")
EXPORT_CHANNELS = ("itviec", "topdev", "linkedin")
ALLOWED_FAULT_CODES = (400, 429, 500, 503)
ICT = timezone(timedelta(hours=7))


class PublishRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=64)
    requisition_ref: str = Field(min_length=1, max_length=80)
    source_tag: str = Field(min_length=3, max_length=48)
    title: str = Field(min_length=1, max_length=120)
    headcount: int = Field(ge=1, le=50)
    branch_code: str | None = Field(default=None, max_length=32)


def _check_channel(channel: str) -> None:
    if channel not in CHANNELS:
        raise HTTPException(status_code=422, detail="unknown_channel")


def _consume_fault(conn: psycopg.Connection, channel: str) -> int | None:
    """Atomically decrement fail_next for `channel` if > 0 and return its status_code, else None."""
    row = conn.execute(
        "update sim_board_faults set fail_next = fail_next - 1 "
        "where channel = %s and fail_next > 0 returning status_code",
        (channel,),
    ).fetchone()
    return int(row[0]) if row else None


@router.get("", response_class=HTMLResponse, summary="Job board simulators inspector")
def boards_page(request: Request):
    with psycopg.connect(settings.sim_dsn()) as conn:
        rows = conn.execute(
            "select id::text, channel, account_id, requisition_ref, source_tag, title, headcount, branch_code, "
            "status, posted_at, removed_at from sim_board_postings order by posted_at desc, id"
        ).fetchall()
        faults = dict(conn.execute("select channel, (fail_next, status_code) from sim_board_faults").fetchall())
    postings = [
        {
            "id": r[0], "channel": r[1], "account_id": r[2], "requisition_ref": r[3],
            "source_tag": r[4], "title": r[5], "headcount": r[6], "branch_code": r[7],
            "status": r[8],
            "posted_at": r[9].astimezone(ICT).strftime("%d %b %Y %H:%M") if r[9] else "",
            "removed_at": r[10].astimezone(ICT).strftime("%d %b %Y %H:%M") if r[10] else "",
            "can_export": r[1] in EXPORT_CHANNELS and r[8] == "live",
        }
        for r in rows
    ]
    fault_rows = [
        {"channel": ch, "fail_next": faults.get(ch, (0, 503))[0], "status_code": faults.get(ch, (0, 503))[1]}
        for ch in CHANNELS
    ]
    return templates.TemplateResponse(
        request, "boards.html", {"postings": postings, "faults": fault_rows, "channels": CHANNELS}
    )


@router.post("/{channel}/jobs", summary="Idempotently publish a job posting to a simulated board")
def publish_job(
    channel: str,
    body: PublishRequest,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _check_channel(channel)
    if not idempotency_key:
        raise HTTPException(status_code=400, detail="missing_idempotency_key")
    with psycopg.connect(settings.sim_dsn()) as conn, conn.transaction():
        fault_code = _consume_fault(conn, channel)
        if fault_code is not None:
            return JSONResponse({"error": f"injected_http_{fault_code}"}, status_code=fault_code)

        by_key = conn.execute(
            "select id::text, source_tag, status from sim_board_postings where idempotency_key = %s",
            (idempotency_key,),
        ).fetchone()
        if by_key is not None:
            return JSONResponse(
                {"external_id": by_key[0], "channel": channel, "source_tag": by_key[1], "status": by_key[2]},
                status_code=200,
            )

        inserted = conn.execute(
            """
            insert into sim_board_postings
                (channel, account_id, requisition_ref, source_tag, title, headcount, branch_code, idempotency_key, status)
            values (%s, %s, %s, %s, %s, %s, %s, %s, 'live')
            on conflict (channel, account_id, requisition_ref) do nothing
            returning id::text, source_tag, status
            """,
            (channel, body.tenant_id, body.requisition_ref, body.source_tag, body.title,
             body.headcount, body.branch_code, idempotency_key),
        ).fetchone()
        if inserted is not None:
            return JSONResponse(
                {"external_id": inserted[0], "channel": channel, "source_tag": inserted[1], "status": inserted[2]},
                status_code=201,
            )

        existing = conn.execute(
            "update sim_board_postings set status = 'live', removed_at = null "
            "where channel = %s and account_id = %s and requisition_ref = %s "
            "returning id::text, source_tag, status",
            (channel, body.tenant_id, body.requisition_ref),
        ).fetchone()
        return JSONResponse(
            {"external_id": existing[0], "channel": channel, "source_tag": existing[1], "status": existing[2]},
            status_code=200,
        )


@router.delete("/{channel}/jobs/{external_id}", summary="Idempotently remove a job posting from a simulated board")
def remove_job(
    channel: str,
    external_id: str,
    requisition_ref: str | None = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    _check_channel(channel)
    with psycopg.connect(settings.sim_dsn()) as conn, conn.transaction():
        fault_code = _consume_fault(conn, channel)
        if fault_code is not None:
            return JSONResponse({"error": f"injected_http_{fault_code}"}, status_code=fault_code)

        conn.execute(
            "update sim_board_postings set status = 'removed', removed_at = coalesce(removed_at, now()) "
            "where channel = %s and (id::text = %s or requisition_ref = %s)",
            (channel, external_id, requisition_ref or external_id),
        )
    return {"external_id": external_id, "status": "removed"}


@router.get("/careers/{tenant_id}", summary="Live careers page postings for a tenant (JSON)")
def careers_jobs(tenant_id: str):
    with psycopg.connect(settings.sim_dsn()) as conn:
        rows = conn.execute(
            "select id::text, source_tag, title, headcount, branch_code, posted_at "
            "from sim_board_postings "
            "where channel = 'careers' and account_id = %s and status = 'live' "
            "order by posted_at desc, id",
            (tenant_id,),
        ).fetchall()
    return {
        "tenant_id": tenant_id,
        "jobs": [
            {
                "external_id": r[0],
                "source_tag": r[1],
                "title": r[2],
                "headcount": r[3],
                "branch_code": r[4],
                "posted_at": r[5].astimezone(ICT).strftime("%d %b %Y %H:%M") if r[5] else "",
            }
            for r in rows
        ],
    }


@router.post("/{channel}/fail-next", summary="Inject transient or permanent faults on a simulated board channel")
async def fail_next(channel: str, request: Request):
    _check_channel(channel)
    ctype = request.headers.get("content-type", "")
    is_json = "application/json" in ctype
    if is_json:
        data = await request.json()
        count = int(data.get("count", 0))
        status_code = int(data.get("status_code", 503))
    else:
        form = await request.form()
        count = int(form.get("count", "0") or "0")
        status_code = int(form.get("status_code", "503") or "503")
    if count < 0 or count > 10 or status_code not in ALLOWED_FAULT_CODES:
        raise HTTPException(status_code=422, detail="invalid_fault_plan")

    with psycopg.connect(settings.sim_dsn()) as conn, conn.transaction():
        conn.execute(
            "insert into sim_board_faults (channel, fail_next, status_code) values (%s, %s, %s) "
            "on conflict (channel) do update set fail_next = excluded.fail_next, status_code = excluded.status_code",
            (channel, count, status_code),
        )
    if is_json:
        return {"channel": channel, "fail_next": count, "status_code": status_code}
    return RedirectResponse("/sim/boards", status_code=303)


@router.get("/{channel}/jobs/{external_id}/sample-export", summary="Download a 1-row sample applicant export tagged with source_tag")
def sample_export(channel: str, external_id: str):
    if channel not in EXPORT_CHANNELS:
        raise HTTPException(status_code=404, detail="no_export_for_channel")
    with psycopg.connect(settings.sim_dsn()) as conn:
        row = conn.execute(
            "select source_tag, title from sim_board_postings where channel = %s and id::text = %s",
            (channel, external_id),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="posting_not_found")
    source_tag, title = row
    short = external_id.replace("-", "")[:6]
    email = f"applicant.{short}@example.vn"
    phone = f"0901{int(short[:4], 16) % 9000 + 1000:04d}99"

    if channel == "itviec":
        payload = {
            "candidates": [{
                "itviec_id": f"ITV-SIM-{short}",
                "ho_ten": f"Nguyen Demo {short}",
                "email": email,
                "so_dien_thoai": phone,
                "ky_nang": ["Python", "SQL"],
                "kinh_nghiem_nam": 5,
                "cv_text": f"Sample applicant for {title} ({source_tag}).",
                "source_tag": source_tag,
            }]
        }
        return PlainTextResponse(
            json.dumps(payload, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{source_tag}.json"'},
        )

    buf = io.StringIO()
    if channel == "topdev":
        writer = csv.writer(buf)
        writer.writerow(["topdev_id", "full_name", "email", "phone", "skills", "years_experience", "cv_text", "source_tag"])
        writer.writerow([f"TD-SIM-{short}", f"Tran Demo {short}", email, phone, "Python;SQL", 5,
                         f"Sample applicant for {title} ({source_tag}).", source_tag])
    else:
        writer = csv.writer(buf)
        writer.writerow(["Profile URL", "First Name", "Last Name", "Email Address", "Phone Number", "Headline",
                         "Skills", "Summary", "source_tag"])
        writer.writerow([f"https://linkedin.example.vn/in/{short}", "Le", f"Demo {short}", email, phone, title,
                         "Python,SQL", f"Sample applicant for {title} ({source_tag}).", source_tag])
    return PlainTextResponse(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{source_tag}.csv"'},
    )
