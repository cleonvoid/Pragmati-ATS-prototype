"""The shared candidate pool: import one parsed row, de-duplicated. C-01-007a, SPEC-01 FR-01-04.

import_row runs inside the import job's transaction, on the worker's connection: its role is `system`, so it sees
every candidate and source in the tenant (including exec_band_L9), and never another tenant. Nothing here knows
which client the tenant is; the worker (007b) calls it row by row and counts the results.

The rules, in this order (CLAUDE.md Rules: Dedupe):
  1. no name and no usable email or phone          -> needs_review  missing_name_and_contact
  2. find every candidate whose normalized email OR phone matches the row's, on the candidate itself or on ANY
     source it ever had (so an old email still finds the person after the email changed). Never match on a name.
  3. a match the uploader couldn't see (exec_band_L9)  -> needs_review  restricted_match. Nothing else is written.
     This comes before step 4, so the reason never hints that two records exist. Also for an uploader who can see
     it, when the row matches it and someone else: the review row is listed to the whole pod (B-35).
  4. two or more candidates                        -> needs_review  matches_two_candidates (never auto-merged)
  5. no match: no name -> needs_review missing_name; otherwise create the candidate
  6. one match: merge into it
A row that is imported or merged also adds a candidate_sources row (contacts exactly as the board gave them, plus the
normalized copies). Every row, whatever happens to it, adds an import_rows row with the raw fields.

Fixing a needs-review row (row 05, SPEC-05 FR-05-05) is the same function, called by the worker with `fix_of=<row id>`:
the same rules in the same order, as role `system`, with the restricted check using the role of the person who fixed
the row. The only difference is where the result is written: the row being fixed is updated (imported or merged →
`imported_after_edit` with its candidate and `fix_outcome`; a review result → `needs_review` with the new reason), and
no new import_rows row is added.

Merging (SPEC FR-01-04): name, skills and CV text are overwritten by the row when it has them. The email and phone
shown on the candidate are replaced only by a contact that is NEW to this person: one already seen on any of their sources never
moves the display copy back (AC-01-19: LinkedIn's old email A must not undo TopDev's new email B). Consent is never
touched, and imported candidates have none: consent_at stays NULL ("Consent not verified").

PII: nothing here logs, raises with, or returns a name, email or phone. The result holds a status, a reason code and an id.
"""

from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

from app.core import hires, placements
from app.core.locks import lock_for_update
from app.core.identity import normalize_email, normalize_phone

IMPORTED = "imported"
MERGED = "merged"
NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True)
class ImportJob:
    """What import_row needs to know about the job. `uploaded_by_role` decides what counts as a restricted match."""

    id: str
    board: str
    uploaded_by_role: str
    uploaded_by_pod: str | None = None
    source_tag: str | None = None


@dataclass(frozen=True)
class RowResult:
    status: str  # imported (a new candidate) | merged | needs_review
    reason: str | None  # a code, only for needs_review
    candidate_id: str | None


def sees_restricted(role: str) -> bool:
    """Whether this role may see a candidate who isn't standard tier (exec_band_L9). This mirrors the candidates policy;
    import_row, a fix's event and the event console all ask here."""
    return role == "hr_exec"


def import_row(conn: psycopg.Connection, job: ImportJob, row: dict, fix_of: str | None = None) -> RowResult:
    """Import one parsed row (SPEC FR-01-03 shape). The caller owns the transaction.
    `fix_of`: the id of the needs-review row this is a fix of (row 05). The caller has locked that row."""
    name = (row["name"] or "").strip()
    email_norm = normalize_email(row["email"])
    phone_norm = normalize_phone(row["phone"])

    if not name and email_norm is None and phone_norm is None:
        return _review(conn, job, row, "missing_name_and_contact", fix_of)

    matches = _find_matches(conn, email_norm, phone_norm)

    # The uploader may only be told about people they could see. This mirrors the candidates policy. A row matching a
    # restricted candidate and someone else is restricted_match for anyone: its review row (contacts, reason) is listed
    # to the whole uploading pod, which may hold roles that can't see that candidate (B-35).
    restricted = any(tier != "standard" for _, tier in matches)
    if restricted and (not sees_restricted(job.uploaded_by_role) or len(matches) >= 2):
        return _review(conn, job, row, "restricted_match", fix_of)
    if len(matches) >= 2:
        return _review(conn, job, row, "matches_two_candidates", fix_of)

    if not matches:
        if not name:
            return _review(conn, job, row, "missing_name", fix_of)
        candidate_id = _create(conn, row, name, email_norm, phone_norm)
        status = IMPORTED
    else:
        candidate_id = matches[0][0]
        if not _merge(conn, candidate_id, row, name, email_norm, phone_norm):
            return import_row(conn, job, row, fix_of)  # erased while we waited (row 14): match again, now without it
        status = MERGED

    _add_source(conn, job, candidate_id, row, email_norm, phone_norm)
    if fix_of is None:
        _add_import_row(conn, job, row, status, None, candidate_id)
    else:
        conn.execute(
            "update import_rows set status = 'imported_after_edit', candidate_id = %s, fix_outcome = %s where id = %s",
            (candidate_id, "created" if status == IMPORTED else "merged", fix_of),
        )
    return RowResult(status, None, candidate_id)


def _find_matches(conn, email_norm, phone_norm) -> list[tuple[str, str]]:
    """(id, confidentiality_tier) of each distinct candidate the row's contacts point to. RLS keeps it to the tenant."""
    rows = conn.execute(
        """
        select c.id, c.confidentiality_tier from candidates c
         where c.email_norm = %(email)s or c.phone_norm = %(phone)s
        union
        select c.id, c.confidentiality_tier
          from candidate_sources s join candidates c on c.id = s.candidate_id
         where s.email_norm = %(email)s or s.phone_norm = %(phone)s
        """,
        {"email": email_norm, "phone": phone_norm},
    ).fetchall()
    return [(str(candidate_id), tier) for candidate_id, tier in rows]


def _create(conn, row, name, email_norm, phone_norm) -> str:
    """A new candidate. The tenant comes from the session settings, like outbox.enqueue. Seniority stays NULL: the
    case gives no mapping from years of experience (PLAN-01)."""
    created = conn.execute(
        """
        insert into candidates (tenant_id, full_name, email, phone, email_norm, phone_norm, skills, cv_text,
                                consent_at, consent_source)
        values (nullif(current_setting('app.tenant_id', true), ''), %s, %s, %s, %s, %s, %s, %s,
                null, 'board_export_unverified')
        returning id
        """,
        (name, row["email"] or None, row["phone"] or None, email_norm, phone_norm, row["skills"], row["cv_text"] or ""),
    ).fetchone()
    return str(created[0])


def _merge(conn, candidate_id, row, name, email_norm, phone_norm) -> bool:
    """Overwrite with what the row has. Contacts only when they are new to this person. Consent is not in the update.
    The candidate's row is locked first through locks.lock_for_update (CLAUDE.md: an UPDATE on candidates or hires only
    after it), so a merge and a placement or Log contact on the same person queue up instead of interleaving.
    False, with nothing written, if the candidate is gone once the lock is ours (erased meanwhile: RLS hides it)."""
    if lock_for_update(conn, candidate_id) is None:
        return False
    known_emails, known_phones = _known_contacts(conn, candidate_id)
    new_email = email_norm is not None and email_norm not in known_emails
    new_phone = phone_norm is not None and phone_norm not in known_phones
    conn.execute(
        """
        update candidates
           set full_name  = coalesce(%(name)s, full_name),
               skills     = case when %(has_skills)s then %(skills)s else skills end,
               cv_text    = coalesce(%(cv_text)s, cv_text),
               email      = case when %(new_email)s then %(email)s else email end,
               email_norm = case when %(new_email)s then %(email_norm)s else email_norm end,
               phone      = case when %(new_phone)s then %(phone)s else phone end,
               phone_norm = case when %(new_phone)s then %(phone_norm)s else phone_norm end,
               updated_at = now()
         where id = %(id)s
        """,
        {
            "id": candidate_id,
            "name": name or None,
            "has_skills": bool(row["skills"]),
            "skills": row["skills"],
            "cv_text": row["cv_text"] or None,
            "new_email": new_email, "email": row["email"], "email_norm": email_norm,
            "new_phone": new_phone, "phone": row["phone"], "phone_norm": phone_norm,
        },
    )
    return True


def _known_contacts(conn, candidate_id) -> tuple[set[str], set[str]]:
    """Every normalized email and phone this candidate has now or ever had on a source."""
    rows = conn.execute(
        """
        select email_norm, phone_norm from candidates where id = %(id)s
        union all
        select email_norm, phone_norm from candidate_sources where candidate_id = %(id)s
        """,
        {"id": candidate_id},
    ).fetchall()
    return {e for e, _ in rows if e}, {p for _, p in rows if p}


def _add_source(conn, job, candidate_id, row, email_norm, phone_norm) -> None:
    raw_tag = row.get("source_tag") or job.source_tag
    tag = None
    posting_id = None
    if raw_tag and job.uploaded_by_pod:
        # Scope lookup to the uploading pod; drop the tag completely if no posting in this pod matches
        # so another pod's requisition prefix never lands on this pod's candidate_sources row.
        found = conn.execute(
            "select id::text from job_postings where source_tag = %s and pod_id = %s",
            (raw_tag, job.uploaded_by_pod),
        ).fetchone()
        if found is not None:
            tag, posting_id = raw_tag, found[0]
    conn.execute(
        """
        insert into candidate_sources
            (tenant_id, candidate_id, board, external_ref, email, phone, email_norm, phone_norm, source_tag, posting_id)
        values (nullif(current_setting('app.tenant_id', true), ''), %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (candidate_id, job.board, row["external_ref"], row["email"] or None, row["phone"] or None,
         email_norm, phone_norm, tag, posting_id),
    )


def _add_import_row(conn, job, row, status, reason, candidate_id) -> None:
    conn.execute(
        """
        insert into import_rows (tenant_id, job_id, row_no, raw, status, reason, candidate_id)
        values (nullif(current_setting('app.tenant_id', true), ''), %s, %s, %s, %s, %s, %s)
        """,
        (job.id, row["row_no"], Jsonb(row["raw"]), status, reason, candidate_id),
    )


def _review(conn, job, row, reason, fix_of=None) -> RowResult:
    """File the row for a human. Nothing else is written: no candidate, no source. A fix goes back to review in place,
    with the new reason (a restricted_match reason hides it from the recruiter: RLS)."""
    if fix_of is None:
        _add_import_row(conn, job, row, NEEDS_REVIEW, reason, None)
    else:
        conn.execute("update import_rows set status = 'needs_review', reason = %s where id = %s", (reason, fix_of))
    return RowResult(NEEDS_REVIEW, reason, None)


# ---------------------------------------------------------------------------------------------
# Search (C-01-009, SPEC-01 FR-01-07)
# ---------------------------------------------------------------------------------------------

SEARCH_LIMIT = 100  # a prototype pool is under 100 per tenant; the cap only stops an empty search from growing forever
_HIRE_IN_PROGRESS = hires.HIRE_IN_PROGRESS


def _pipeline_status(has_sent_hire: bool, has_in_progress_hire: bool, availability: str | None,
                     has_shortlist: bool, active_in_my_pod: bool, *, placement_locks_candidate: bool,
                     podless: bool, active_in_other_pods: int = 0) -> str:
    """Single highest stage for this candidate in the caller's pod (SPEC-17 FR-17-02, SPEC-18 FR-18-08).

    When `placement_locks_candidate` is True, a past `sent` hire does not outlive a roll-off: live placement comes from
    `availability == 'placed'`, so a rolled-off candidate returns to `in_pool` (Q2)."""
    if podless:
        return "placed" if availability == "placed" else "in_pool"
    if not placement_locks_candidate and has_sent_hire:
        return "hired"
    if has_in_progress_hire:
        return "offer_in_progress"
    if availability == "placed":
        return "placed"
    if has_shortlist:
        return "shortlisted"
    if active_in_my_pod:
        return "submitted"
    if active_in_other_pods:
        return "submitted_elsewhere"
    return "in_pool"


@dataclass(frozen=True)
class PoolHit:
    """One search result. The pod counts are numbers only: a pod's name is a client account and never leaves here."""

    id: str
    full_name: str
    skills: list[str]
    seniority: str | None
    availability: str | None
    available_from: object  # a date or None
    active_in_my_pod: bool
    active_in_other_pods: int
    contacted_by_my_pod: bool  # a submittal of this pod with contacted_at in the last 7 days (any status)
    contacted_by_other_pod: bool  # the same for any other pod: one flag however many pods
    pipeline_status: str = "in_pool"
    primary_shortlist_id: str | None = None
    restricted: bool = False


def search(conn: psycopg.Connection, my_pod_id: str, skill: str = "", seniority: str = "",
           availability: str = "", q: str = "", *, placement_locks_candidate: bool = False) -> list[PoolHit]:
    """Candidates matching every filter that is not empty, across the WHOLE tenant: there is no pod filter on
    purpose. Row-level security supplies the tenant and hides exec_band_L9 from a recruiter. `skill` must equal one
    skill (so "Go" does not find "Django"), in any case; `q` is a part of the name, in any case.

    `my_pod_id` is used only to tell "yours" from "others": whether this pod has an active submittal, in how many OTHER
    pods there is one, and whether this pod or another one contacted the person in the last 7 days."""
    rows = conn.execute(
        """
        select c.id, c.full_name, c.skills, c.seniority, c.availability, c.available_from,
               coalesce(bool_or(s.status = 'active' and s.pod_id = %(pod)s), false) as active_in_my_pod,
               count(distinct s.pod_id) filter (where s.status = 'active' and s.pod_id <> %(pod)s) as active_in_other_pods,
               coalesce(bool_or(s.pod_id = %(pod)s and s.contacted_at > now() - interval '7 days'), false) as contacted_by_my_pod,
               coalesce(bool_or(s.pod_id <> %(pod)s and s.contacted_at > now() - interval '7 days'), false) as contacted_by_other_pod,
               c.confidentiality_tier <> 'standard' as restricted,
               exists (select 1 from hires h where h.candidate_id = c.id and h.status = 'sent') as has_sent_hire,
               exists (select 1 from hires h where h.candidate_id = c.id and h.status = any(%(in_prog)s)) as has_in_progress_hire,
               (select si.shortlist_id::text from shortlist_items si join shortlists sl on sl.id = si.shortlist_id
                 where si.candidate_id = c.id and si.removed_at is null
                 order by sl.updated_at desc, si.added_at desc limit 1) as primary_shortlist_id
          from candidates c
          left join submittals s on s.candidate_id = c.id
         where (%(skill)s = '' or exists (select 1 from unnest(c.skills) k where lower(k) = lower(%(skill)s)))
           and (%(seniority)s = '' or c.seniority = %(seniority)s)
           and (%(availability)s = '' or c.availability = %(availability)s)
           and (%(q)s = '' or position(lower(%(q)s) in lower(c.full_name)) > 0)
         group by c.id
         order by c.full_name
         limit %(limit)s
        """,
        {"pod": my_pod_id, "skill": skill.strip(), "seniority": seniority.strip(), "availability": availability.strip(),
         "q": q.strip(), "limit": SEARCH_LIMIT, "in_prog": list(_HIRE_IN_PROGRESS)},
    ).fetchall()
    podless = not my_pod_id
    out = []
    for r in rows:
        base, restricted, has_sent, has_in_prog, primary_sl = r[:10], r[10], r[11], r[12], r[13]
        stage = _pipeline_status(has_sent, has_in_prog, base[4], primary_sl is not None, base[6],
                                 placement_locks_candidate=placement_locks_candidate, podless=podless,
                                 active_in_other_pods=base[7])
        out.append(PoolHit(str(base[0]), *base[1:], pipeline_status=stage, primary_shortlist_id=primary_sl,
                           restricted=bool(restricted)))
    return out


# ---------------------------------------------------------------------------------------------
# Profile and pod notes (C-01-010, SPEC-01 FR-01-08)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Profile:
    """One candidate as the viewer may see it. Pods appear only as "yours" or a count of "other" ones."""

    id: str
    full_name: str
    email: str | None
    phone: str | None
    skills: list[str]
    seniority: str | None
    availability: str | None
    available_from: str | None  # ISO date
    cv_text: str
    consent_at: str | None  # ISO date, Vietnam time; None = never verified
    consent_source: str | None
    active_in_my_pod: bool
    active_in_other_pods: int
    contacted_by_my_pod: bool  # contacted_at in the last 7 days, any status
    contacted_by_other_pod: bool
    placed_by_my_pod: bool  # this pod holds the `placed` submittal (row 03); read with availability == "placed"
    my_submittal_withdrawn: bool  # this pod's submittal was withdrawn (by another pod's placement)
    sources: list[dict]  # board, seen_at, email, phone: as each board gave them, oldest first
    notes: list[dict]  # this pod's notes only (RLS), newest first: body, created_at
    pipeline_status: str = "in_pool"
    primary_shortlist_id: str | None = None
    restricted: bool = False
    collision_age_days: int | None = None
    needs_acknowledgement: bool = False


def get_profile(conn: psycopg.Connection, candidate_id: str, my_pod_id: str, *,
                placement_locks_candidate: bool = False) -> Profile | None:
    """The profile, or None when the viewer can't see this candidate (missing, another tenant's, or exec_band_L9 for a
    recruiter: RLS answers all three the same way). Notes come back through the pod policy, so another pod's are not here."""
    row = conn.execute(
        """
        select c.id, c.full_name, c.email, c.phone, c.skills, c.seniority, c.availability,
               to_char(c.available_from, 'YYYY-MM-DD'),
               c.cv_text,
               to_char(c.consent_at at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD'), c.consent_source,
               exists (select 1 from submittals s where s.candidate_id = c.id and s.status = 'active' and s.pod_id = %(pod)s),
               (select count(distinct s.pod_id) from submittals s
                 where s.candidate_id = c.id and s.status = 'active' and s.pod_id <> %(pod)s),
               exists (select 1 from submittals s where s.candidate_id = c.id and s.pod_id = %(pod)s
                          and s.contacted_at > now() - interval '7 days'),
               exists (select 1 from submittals s where s.candidate_id = c.id and s.pod_id <> %(pod)s
                          and s.contacted_at > now() - interval '7 days'),
               exists (select 1 from submittals s where s.candidate_id = c.id and s.status = 'placed' and s.pod_id = %(pod)s),
               exists (select 1 from submittals s where s.candidate_id = c.id and s.status = 'withdrawn' and s.pod_id = %(pod)s),
               c.confidentiality_tier <> 'standard',
               exists (select 1 from hires h where h.candidate_id = c.id and h.status = 'sent'),
               exists (select 1 from hires h where h.candidate_id = c.id and h.status = any(%(in_prog)s)),
               (select si.shortlist_id::text from shortlist_items si join shortlists sl on sl.id = si.shortlist_id
                 where si.candidate_id = c.id and si.removed_at is null
                 order by sl.updated_at desc, si.added_at desc limit 1)
          from candidates c
         where c.id = %(id)s
        """,
        {"id": candidate_id, "pod": my_pod_id, "in_prog": list(_HIRE_IN_PROGRESS)},
    ).fetchone()
    if row is None:
        return None
    base, restricted, has_sent, has_in_prog, primary_sl = row[:17], row[17], row[18], row[19], row[20]
    stage = _pipeline_status(has_sent, has_in_prog, base[6], primary_sl is not None, base[11],
                             placement_locks_candidate=placement_locks_candidate, podless=not my_pod_id,
                             active_in_other_pods=base[12])
    if my_pod_id and not placements.is_placed(base[6]):
        _other_pods, collision_age_days, needs_ack = placements.collision_info(conn, candidate_id)
    else:
        collision_age_days, needs_ack = None, False
    sources = [
        {"board": board, "seen_at": seen_at, "email": email, "phone": phone,
         "source_tag": source_tag, "posting_id": posting_id}
        for board, seen_at, email, phone, source_tag, posting_id in conn.execute(
            "select board, to_char(seen_at at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD'), email, phone,"
            "       source_tag, posting_id::text"
            "  from candidate_sources where candidate_id = %s order by candidate_sources.seen_at, id",
            (candidate_id,),
        )
    ]
    notes = [
        {"body": body, "created_at": created_at}
        for body, created_at in conn.execute(
            "select body, to_char(created_at at time zone 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI')"
            "  from pod_notes where candidate_id = %s order by pod_notes.created_at desc, id",
            (candidate_id,),
        )
    ]
    return Profile(str(base[0]), *base[1:], sources, notes, pipeline_status=stage, primary_shortlist_id=primary_sl,
                   restricted=bool(restricted), collision_age_days=collision_age_days,
                   needs_acknowledgement=needs_ack)


def add_note(conn: psycopg.Connection, candidate_id: str, body: str) -> bool:
    """Add a note for the viewer's pod. False when the viewer can't see the candidate: the insert reads the candidate
    through RLS, so a hidden one inserts nothing (the same answer as a missing one).

    FIX-14: the candidate is locked first, so an erasure in flight commits before the insert reads it; an erased one is
    then gone (None) and gets no note."""
    if lock_for_update(conn, candidate_id=candidate_id) is None:
        return False
    row = conn.execute(
        """
        insert into pod_notes (tenant_id, pod_id, candidate_id, body)
        select nullif(current_setting('app.tenant_id', true), ''), nullif(current_setting('app.pod_id', true), ''), c.id, %s
          from candidates c where c.id = %s
        returning id
        """,
        (body, candidate_id),
    ).fetchone()
    return row is not None


def can_see(conn: psycopg.Connection, candidate_id: str) -> bool:
    """Whether RLS lets the viewer read this candidate."""
    return conn.execute("select 1 from candidates where id = %s", (candidate_id,)).fetchone() is not None


CONTACT_LOGGED = "logged"
CONTACT_MISSING = "missing"
CONTACT_BLOCKED = "blocked"


def log_contact(conn: psycopg.Connection, candidate_id: str, *, acknowledge: str | None = None,
                reason: str | None = None) -> str:
    """Record that the viewer's pod contacted this person: set contacted_at = now() on the pod's active submittal, creating
    one if there isn't one (SPEC FR-01-08). Returns CONTACT_LOGGED, or CONTACT_MISSING when the viewer can't see the
    candidate (RLS: a hidden one is the same as a missing one).

    Row 03 (FR-03-07): the candidate's row is locked first (locks.lock_for_update, the one lock order), and a `placed` candidate
    is refused: CONTACT_BLOCKED, no submittal, a `submittal_collision_blocked` event. Because a placement holds the same
    lock, a submit and a placement at the same moment can't leave an active submittal beside a placed one. Data-driven:
    a tenant whose candidates are never `placed` is never blocked.

    Row 18 (FR-18-02): after the placed check and still under the candidate lock, `placements.soft_lock` checks for an
    active submittal in another pod and raises `NeedsAcknowledgement` unless skipped or validly acknowledged."""
    candidate = lock_for_update(conn, candidate_id)
    if candidate is None:
        return CONTACT_MISSING
    if placements.is_placed(candidate.availability):
        placements.block(conn, candidate_id, "log_contact_button")
        return CONTACT_BLOCKED
    placements.soft_lock(conn, candidate_id, "log_contact", acknowledge=acknowledge, reason=reason,
                         ui_trigger="log_contact_button")
    row = conn.execute(
        """
        insert into submittals (tenant_id, candidate_id, pod_id, status, contacted_at)
        select nullif(current_setting('app.tenant_id', true), ''), c.id, nullif(current_setting('app.pod_id', true), ''),
               'active', now()
          from candidates c where c.id = %s
        on conflict (candidate_id, pod_id) where status = 'active' do update set contacted_at = now()
        returning id
        """,
        (candidate_id,),
    ).fetchone()
    return CONTACT_LOGGED if row is not None else CONTACT_MISSING
