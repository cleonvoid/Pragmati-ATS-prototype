"""Telemetry (Artifact 12): one `events` row per user action or worker step.

PII never leaves the database, so `properties` is an ALLOWLIST: each event name lists the
keys it may carry, and each key has a type. Anything else raises ValueError: an unknown
event, an unknown key, a free-text value, a number out of range. That blocks personal data
whatever its format (a phone hidden under an innocent key, as a string or as an int).

A roadmap row that adds an event adds it here, in its own SPEC.
"""

import re
import uuid

import psycopg
from psycopg.types.json import Jsonb

from app.config.tenants import TENANTS, adapter

# Fixed code lists. A "code" value must be one of these, never free text.
REASON_CODES = {
    "national_id_missing",
    "branch_code_missing",
    "hire_ref_conflict",
    "national_id_malformed",
    "national_id_duplicate_hcm",
    "national_id_duplicate_pending",
    "branch_code_unknown",
    "system_locked",  # the client's system refuses writes for now (a hold, not a failure)
    "bad_signature",  # a request or webhook whose signature did not verify (replaces the unused signature_invalid)
    "engineer_unknown",  # a roll-off for an ERP id the ATS has no engineer for
    "placed_by_another_pod",  # a submit or placement refused: the candidate is placed
    "hire_in_progress_elsewhere",  # a placement refused: another pod's hire for the candidate is in progress
    "clock_skew",
    "http_error",
    "timeout",
    "retries_exhausted",
    "file_unreadable",
    "wrong_board_format",
    "multiple_files",
}
BOARDS = {"itviec", "topdev", "linkedin"}
# What became of a fixed review row (row 05, SPEC-05 FR-05-09). fix_failed: the worker gave up after 3 attempts.
FIX_OUTCOMES = {"created", "merged", "still_needs_review", "matches_two_candidates", "held_for_hr", "fix_failed"}
POD_IDS = {pod for cfg in TENANTS.values() for pod in cfg["pods"]}
# Row 08 (SPEC-08 FR-08-11): why a CV is masked, which rule set did it, and why one was withheld.
MASK_PURPOSES = {"preview", "guest", "model"}  # preview: the guest view stub (row 08); guest and model: rows 09 and 15
MASK_RULES_VERSIONS = {"m1", "m2", "m3", "m4"}  # older versions stay valid for events written before FIX-04, FIX-06 and FIX-18
LEFTOVER_CODES = {  # app/core/leftover_check.py ORDER; a test keeps the two equal
    "leftover_name_part", "leftover_email", "leftover_digits", "leftover_url", "leftover_money", "leftover_label",
}
WITHHELD_REASONS = LEFTOVER_CODES | {"mask_error"}  # mask_error: the masker or the check raised, so nothing is shown
# Row 09 (SPEC-09 FR-09-10): shortlists and guest links. Codes only; never a token, its hash, a label, a title or a comment.
SHORTLIST_REFUSALS = {"restricted", "placed", "duplicate", "full", "withheld"}  # why a candidate can't go on a shortlist
GUEST_LINK_REFUSALS = {"expired", "revoked", "token_mismatch"}
DECISION_REASONS = {  # the shortlist_decisions check in migration 012 repeats these
    "approve": {"strong_match", "good_match", "no_reason"},
    "reject": {"skills_gap", "experience_level", "availability", "budget", "location", "other"},
}
LINK_LIFETIMES_HOURS = (24, 72)
# Row 10 (SPEC-10 FR-10-14): requisitions. Ids and codes only, never the title.
REQUISITION_SOURCES = {"app", "erp"}
APPROVAL_STEPS = {step for tenant_id in TENANTS for step in adapter(tenant_id, "approval").steps()}
REQUISITION_DECISIONS = {"approve", "reject"}
REQUISITION_REJECT_REASONS = {  # the requisition_decisions_reason check in migration 013 repeats these
    "budget_not_available", "headcount_freeze", "duplicate_request", "role_not_justified", "other",
}
REQUISITION_REFUSALS = {
    "not_an_approver", "already_decided", "not_pending", "reason_required",
    "requester_cannot_decide", "same_actor_twice", "step_not_allowed",  # raised by the database (migration 013)
}
SEAT_REF_PATTERN = re.compile(r"ERP-SEAT-\d{4,6}")
# Row 15 (SPEC-15 FR-15-02, 05, 17, 21).
ERASE_REFUSALS = {"hire_exists", "bench_managed", "screening_in_progress", "import_in_progress"}  # app/core/erasure.py REFUSAL_MESSAGES
ERASED_TABLES = {"candidates", "candidate_sources", "pod_notes", "submittal_acknowledgements", "import_rows",
                 "shortlist_decisions", "shortlist_items",
                 "screening_advances", "screening_disagreements", "screening_results", "scoring_cache", "screening_runs", "hires", "offers", "offer_versions",
                 "interviews", "interview_panelists", "interview_slots", "panelist_bookings",
                 "interview_scorecards", "interview_client_feedback"}
# Row 17 (SPEC-17 FR-17-08): fixed reason codes for disagreeing with a screening score; never free text.
DISAGREE_REASONS = {"missed_experience", "wrong_quote", "overrated", "underrated", "other"}
# Row 11 (SPEC-11): interview scheduling, blind scorecards, and guest-link client feedback.
INTERVIEW_ACTORS = {"recruiter", "guest"}
INTERVIEW_SLOT_REASONS = {
    "candidate_no_show", "panelist_no_show", "panelist_cancelled",
    "client_rescheduled", "candidate_rescheduled", "recruiter_rescheduled", "other",
}
INTERVIEW_TERMINAL_STATUSES = {"completed", "no_show", "cancelled"}
INTERVIEW_RECOMMENDATIONS = {"strong_yes", "yes", "no", "strong_no"}
INTERVIEW_CONFLICT_REASONS = {"panelist_double_booked"}
# Row 12 (SPEC-12): offers, counter-offer versions, dual sign-off, and acceptance.
OFFER_CHANGE_REASONS = {"initial", "candidate_counter", "band_adjustment", "start_date_change", "branch_change", "other"}
OFFER_DECISIONS = {"approve", "reject"}
OFFER_REJECT_REASONS = {"above_pay_band", "budget_not_available", "terms_non_compliant", "role_mismatch", "other"}
OFFER_REFUSALS = {
    "not_an_approver", "already_decided", "not_pending", "reason_required",
    "requester_cannot_decide", "same_actor_twice", "step_not_allowed",
    "not_approved", "already_accepted", "offer_closed", "active_offer_exists",
}
OFFER_CLOSE_STATUSES = {"declined", "withdrawn"}
# Row 16: ai_paused (the tenant's AI switch is off) refuses a Start, a Retry or a claim; nothing_to_retry and
# provider_stopped (the run was halted by provider_auth or provider_credit) refuse a Retry.
SCREENING_REFUSALS = {"no_criteria", "requisition_not_open", "no_candidates", "too_many_candidates", "ai_paused",
                      "nothing_to_retry", "provider_stopped"}
SCREENING_OUTCOMES = {"scored", "insufficient_evidence"}
HALT_REASONS = {"provider_auth", "provider_credit", "ai_paused"}
FAULT_KINDS = {"none", "timeout", "http_500", "malformed", "low_confidence", "slow"}  # migration 021 repeats these
# Row 13 (SPEC-13 FR-13-09): job postings. Channels come from tenant config; source_tag is a PII-free slug.
POSTING_CHANNELS = {ch for cfg in TENANTS.values() for ch in cfg.get("posting_channels", ())}
POSTING_ACTIONS = {"publish", "remove"}
SOURCE_TAG_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{2,47}")
LONG_DIGITS = re.compile(r"\d{8,}")


def _source_tag(value) -> bool:
    return isinstance(value, str) and SOURCE_TAG_PATTERN.fullmatch(value) is not None and not LONG_DIGITS.search(value)


def _posting_reason(value) -> bool:
    return isinstance(value, str) and (
        value in {"timeout", "unreachable", "retries_exhausted", "worker_error"}
        or HTTP_ERROR_CODE.fullmatch(value) is not None
    )
NOT_SCREENED_REASONS = {"confidential"} | WITHHELD_REASONS | HALT_REASONS
SCREENING_FAILURES = {"timeout", "connect_error", "connection_lost", "http_429", "provider_refused",
                      "malformed_output", "worker_error"}
HTTP_ERROR_CODE = re.compile(r"http_[45]\d\d")  # a provider's exact error status (http_404, http_503): a code, never its text
PLACEHOLDER_KINDS = (
    "name", "email", "phone", "national_id", "url", "address", "employer", "salary", "birth_date", "age", "gender",
    "ethnicity", "religion", "marital_status", "referee",
)


def _id(value) -> bool:
    """A UUID string (ids are UUIDs, so a phone number can't pass as an id)."""
    if not isinstance(value, str):
        return False
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def _int_between(low: int, high: int):
    # bool is an int in Python; refuse it explicitly. The upper bounds are far below any phone number.
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


# An id from a client's own system, e.g. "ERP-ENG-111": upper-case letters first, then dash-separated parts. A phone,
# an email, a name or a 12-digit national ID can't match it.
EXTERNAL_REF_PATTERN = re.compile(r"[A-Z][A-Z0-9]{1,15}(-[A-Z0-9]{1,16}){1,3}")


def _external_ref(value) -> bool:
    return isinstance(value, str) and EXTERNAL_REF_PATTERN.fullmatch(value) is not None


def _number_between(low: float, high: float):
    return lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high


def _code(allowed: set[str]):
    return lambda v: isinstance(v, str) and v in allowed


ID = _id
COUNT = _int_between(0, 1_000_000)
LATENCY_MS = _number_between(0, 3_600_000)
DURATION_SEC = _number_between(0, 86_400)
USD = _number_between(0, 10)  # row 15: an amount in USD (the ledger's absolute ceiling is 9.99)
# A scorer's model code ("standin-v1", or a provider's "vendor/model" id): a fixed shape, not a list, because the core
# never names a vendor (tests/test_no_core_branching.py); an id can't hold a space, an @ or 9 digits in a row.
MODEL_CODE_PATTERN = re.compile(r"[a-z0-9][a-z0-9.-]{0,40}(/[a-z0-9][a-z0-9.-]{0,60})?")
MODEL_CODE = lambda v: isinstance(v, str) and MODEL_CODE_PATTERN.fullmatch(v) is not None and not re.search(r"\d{9}", v)  # noqa: E731
REASON = _code(REASON_CODES)
BOOL = lambda v: isinstance(v, bool)  # noqa: E731
LIFETIME_HOURS = lambda v: isinstance(v, int) and not isinstance(v, bool) and v in LINK_LIFETIMES_HOURS  # noqa: E731
BOARD = _code(BOARDS)
POD = _code(POD_IDS)
EXTERNAL_REF = _external_ref
SEAT_REF = lambda v: isinstance(v, str) and SEAT_REF_PATTERN.fullmatch(v) is not None  # noqa: E731

# event_name -> {key: type check}. Keys may be omitted; nothing else may be added.
ALLOWED = {
    # Row 14 (SPEC-14 FR-14-09): ids, a code and row counts per table; never a value that was erased.
    "candidate_erased": {"candidate_id": ID, "erasure_id": ID,
                         "rows": lambda v: isinstance(v, dict) and set(v) <= ERASED_TABLES and all(map(COUNT, v.values()))},
    "candidate_erase_refused": {"candidate_id": ID, "reason": _code(ERASE_REFUSALS)},
    "retention_sweep": {"erased": COUNT, "skipped_hire": COUNT, "skipped_bench": COUNT, "skipped_screening": COUNT,
                        "skipped_import": COUNT,
                        "failed": COUNT, "latency_ms": LATENCY_MS},
    "import_started": {"job_id": ID, "board": BOARD, "rows": COUNT},
    "import_completed": {
        "job_id": ID, "rows": COUNT, "created": COUNT, "merged": COUNT, "needs_review": COUNT, "held_for_hr": COUNT,
        "duration_sec": DURATION_SEC,
    },
    "import_failed": {"job_id": ID, "reason": REASON},
    "import_row_discarded": {"job_id": ID, "row_id": ID},
    "import_row_fixed": {"job_id": ID, "row_id": ID, "outcome": _code(FIX_OUTCOMES), "restricted": BOOL},
    "pod_note_added": {"candidate_id": ID},
    "contact_logged": {"candidate_id": ID, "pod_id": POD},
    "pool_search": {"latency_ms": LATENCY_MS, "pods_covered": COUNT, "results": COUNT},
    "hire_validated": {"hire_id": ID},
    "hire_rejected": {"hire_id": ID, "reason": REASON},
    "handoff_sent": {"hire_id": ID, "outbox_id": ID, "attempts": COUNT, "latency_ms": LATENCY_MS},
    "handoff_held": {"hire_id": ID, "outbox_id": ID, "reason": REASON},
    "handoff_released": {"hire_id": ID, "outbox_id": ID},
    "handoff_failed": {"hire_id": ID, "outbox_id": ID, "attempts": COUNT, "reason": REASON},
    "hire_retried": {"hire_id": ID, "outbox_id": ID},
    "hire_cancelled": {"hire_id": ID},
    "demo_reset": {"hires": COUNT, "outbox_rows": COUNT, "workers": COUNT},  # `seed --reset-hires`: counts only
    "demo_pack_loaded": {"candidates": COUNT, "requisitions": COUNT, "submittals": COUNT},  # `seed --demo-pack`: counts only
    "bench_rolloff_received": {"candidate_id": ID, "outbox_id": ID, "reason": REASON, "latency_ms": LATENCY_MS},
    "rolloff_failed": {"erp_id": EXTERNAL_REF, "outbox_id": ID, "reason": REASON},  # the roll-off's outbox row is dead
    "rolloff_requeued": {"erp_id": EXTERNAL_REF, "outbox_id": ID},  # a Resend brought that dead row back to pending
    "webhook_delivered": {"hire_id": ID, "outbox_id": ID, "latency_ms": LATENCY_MS, "attempts": COUNT},
    "webhook_alert": {"hire_id": ID, "outbox_id": ID, "attempts": COUNT, "reason": REASON},
    "submittal_withdrawn": {"submittal_id": ID, "candidate_id": ID, "pod_id": POD},
    "submittal_collision_blocked": {"candidate_id": ID, "pod_id": POD},
    # Row 18 (SPEC-18 FR-18-09): cross-pod soft-lock acknowledgement (never the reason, never another pod's id).
    "submittal_collision_acknowledged": {
        "candidate_id": ID, "pod_id": POD, "action": _code({"log_contact", "shortlist_add"}), "other_pods": COUNT,
    },
    # Row 08: one per masking call. Ids, codes and counts only; the masked text is never stored.
    "cv_masked": {
        "candidate_id": ID, "purpose": _code(MASK_PURPOSES), "rules_version": _code(MASK_RULES_VERSIONS),
        "latency_ms": LATENCY_MS, **{f"n_{kind}": COUNT for kind in PLACEHOLDER_KINDS},
    },
    "cv_mask_withheld": {
        "candidate_id": ID, "purpose": _code(MASK_PURPOSES), "rules_version": _code(MASK_RULES_VERSIONS),
        "reason": _code(WITHHELD_REASONS), "hits": COUNT, "latency_ms": LATENCY_MS,
    },
    # Row 09 (SPEC-09 FR-09-10).
    "shortlist_created": {"shortlist_id": ID},
    "shortlist_item_added": {"shortlist_id": ID, "candidate_id": ID},
    "shortlist_item_removed": {"shortlist_id": ID, "candidate_id": ID},
    "shortlist_item_refused": {"shortlist_id": ID, "reason": _code(SHORTLIST_REFUSALS)},
    "guest_link_created": {"shortlist_id": ID, "link_id": ID, "expires_in_hours": LIFETIME_HOURS},
    "guest_link_revoked": {"shortlist_id": ID, "link_id": ID},
    "guest_link_opened": {"shortlist_id": ID, "link_id": ID},
    "guest_cv_viewed": {"shortlist_id": ID, "link_id": ID, "candidate_id": ID, "result": _code({"masked", "withheld"})},
    "guest_decision_recorded": {
        "shortlist_id": ID, "link_id": ID, "candidate_id": ID, "decision": _code(set(DECISION_REASONS)),
        "reason": _code(set().union(*DECISION_REASONS.values())), "has_comment": BOOL,
    },
    "guest_link_refused": {"link_id": ID, "reason": _code(GUEST_LINK_REFUSALS)},
    "guest_link_throttled": {"link_id": ID},
    # Row 10 (SPEC-10 FR-10-14). duration_sec here may span weeks of waiting for approval.
    "requisition_created": {"requisition_id": ID, "source": _code(REQUISITION_SOURCES), "steps": _int_between(0, 10)},
    "requisition_decision_recorded": {
        "requisition_id": ID, "step": _code(APPROVAL_STEPS), "decision": _code(REQUISITION_DECISIONS),
        "reason": _code(REQUISITION_REJECT_REASONS),
    },
    "requisition_decision_refused": {"requisition_id": ID, "code": _code(REQUISITION_REFUSALS)},
    "requisition_opened": {
        "requisition_id": ID, "source": _code(REQUISITION_SOURCES), "duration_sec": _number_between(0, 31_536_000),
    },
    "requisition_rejected": {"requisition_id": ID, "step": _code(APPROVAL_STEPS)},
    "requisition_seat_duplicate": {"seat_id": SEAT_REF, "outbox_id": ID},
    # Not in FR-10-14's list (C-10-005): the seat's twins of rolloff_requeued and rolloff_failed.
    "requisition_seat_requeued": {"seat_id": SEAT_REF, "outbox_id": ID},
    "requisition_seat_failed": {"seat_id": SEAT_REF, "outbox_id": ID, "reason": REASON},
    # Row 15 (SPEC-15 FR-15-21): ids, codes, counts and USD only; never a band, score, criterion or quote.
    "scoring_reservation_swept": {"reservation_id": ID, "worst_usd": USD, "age_sec": COUNT},
    "screening_started": {"requisition_id": ID, "run_id": ID, "candidates": COUNT, "live": BOOL, "est_max_usd": USD},
    "screening_refused": {"requisition_id": ID, "code": _code(SCREENING_REFUSALS)},
    "screening_evaluated": {
        "run_id": ID, "candidate_id": ID, "model": MODEL_CODE, "cache_hit": BOOL, "token_cost_usd": USD,
        "latency_ms": LATENCY_MS, "chunks": COUNT, "citations_dropped": COUNT, "citations_bad_length": COUNT,
        "citations_flagged": COUNT, "flagged_lines": COUNT, "outcome": _code(SCREENING_OUTCOMES),
    },
    "screening_not_screened": {"run_id": ID, "candidate_id": ID, "reason": _code(NOT_SCREENED_REASONS)},
    "screening_failed": {"run_id": ID, "candidate_id": ID, "code": lambda v: _code(SCREENING_FAILURES)(v) or (isinstance(v, str) and HTTP_ERROR_CODE.fullmatch(v) is not None),
                         "attempts": COUNT},
    "scoring_cap_reached": {"run_id": ID, "candidate_id": ID, "cap": _code({"daily", "total"}), "cap_usd": USD,
                            "spent_usd": USD, "reserved_usd": USD},
    # Row 22 (SPEC-22 FR-22-06): 3 different CVs failed at the provider in a row; the rest of the run is on the simulator.
    "scoring_fallback_engaged": {"run_id": ID, "failures": _int_between(1, 150),
                                 "code": lambda v: v in {"timeout", "connect_error", "connection_lost"} or (isinstance(v, str) and re.fullmatch(r"http_5\d\d", v) is not None)},
    "llm_cost_overrun": {"run_id": ID, "candidate_id": ID, "reserved_usd": USD, "actual_usd": USD},
    "scoring_run_halted": {"run_id": ID, "reason": _code(HALT_REASONS)},
    # Row 16 (SPEC-16 FR-16-16): the AI switch, Retry failed CVs, the Inspector's fault plan.
    "ai_screening_switched": {"enabled": BOOL},
    "screening_retry_requested": {"run_id": ID},
    "screening_retried": {"run_id": ID, "candidates": COUNT},
    "sim_fault_set": {"kind": _code(FAULT_KINDS), "count": _int_between(0, 30)},
    # Row 17 (SPEC-17 FR-17-12): recruiter disagrees with a screening score using a fixed reason code only.
    "screening_disagreed": {"run_id": ID, "candidate_id": ID, "reason": _code(DISAGREE_REASONS)},
    # Row 19 (SPEC-19 FR-19-06): advancing a Band C/D/insufficient_evidence candidate with HITL reason (never in events).
    "screening_candidate_advanced": {
        "candidate_id": ID, "pod_id": POD, "run_id": ID, "shortlist_id": ID,
        "band": _code({"C", "D", "insufficient_evidence"}),
    },
    # Row 13 (SPEC-13 FR-13-09): job posting syndication and requisition close. Zero titles or PII.
    "posting_queued": {"requisition_id": ID, "posting_id": ID, "channel": _code(POSTING_CHANNELS), "source_tag": _source_tag},
    "posting_published": {"requisition_id": ID, "posting_id": ID, "channel": _code(POSTING_CHANNELS), "source_tag": _source_tag, "latency_ms": LATENCY_MS},
    "posting_remove_queued": {"requisition_id": ID, "posting_id": ID, "channel": _code(POSTING_CHANNELS)},
    "posting_removed": {"requisition_id": ID, "posting_id": ID, "channel": _code(POSTING_CHANNELS), "latency_ms": LATENCY_MS},
    "posting_failed": {"requisition_id": ID, "posting_id": ID, "channel": _code(POSTING_CHANNELS),
                       "action": _code(POSTING_ACTIONS), "reason": _posting_reason},
    "posting_retried": {"requisition_id": ID, "posting_id": ID, "channel": _code(POSTING_CHANNELS), "round": _int_between(2, 100)},
    "requisition_closed": {"requisition_id": ID, "postings_removed": _int_between(0, 20)},
    "screening_run_finished": {
        "run_id": ID, "scored": COUNT, "insufficient": COUNT, "not_screened": COUNT, "failed": COUNT,
        "cap_reached": COUNT, "cache_hits": COUNT, "total_cost_usd": USD,
    },
    # Row 11 (SPEC-11): interview scheduling, blind scorecards, and guest-link client feedback (ids and codes only).
    "interview_created": {
        "interview_id": ID, "candidate_id": ID, "panelist_count": _int_between(0, 10), "has_shortlist_item": BOOL,
    },
    "interview_slot_offered": {"interview_id": ID, "slot_id": ID, "duration_minutes": _int_between(1, 480)},
    "interview_slot_picked": {"interview_id": ID, "slot_id": ID, "actor": _code(INTERVIEW_ACTORS)},
    "interview_slot_conflict": {
        "interview_id": ID, "slot_id": ID, "reason_code": _code(INTERVIEW_CONFLICT_REASONS),
    },
    "interview_rescheduled": {
        "interview_id": ID, "slot_id": ID, "reason_code": _code(INTERVIEW_SLOT_REASONS),
        "actor": _code(INTERVIEW_ACTORS),
    },
    "interview_status_changed": {
        "interview_id": ID, "slot_id": ID, "status": _code(INTERVIEW_TERMINAL_STATUSES),
        "reason_code": _code(INTERVIEW_SLOT_REASONS),
    },
    "interview_scorecard_submitted": {
        "interview_id": ID, "scorecard_id": ID,
        "has_comment": BOOL,
    },
    "interview_client_feedback_submitted": {
        "interview_id": ID, "feedback_id": ID,
        "has_comment": BOOL,
    },
    # Row 12 (SPEC-12): offers and counter-offers (ids, version numbers, booleans and fixed codes only — never salary or PII).
    "offer_created": {
        "offer_id": ID, "candidate_id": ID, "version_no": _int_between(1, 50), "in_band": BOOL, "steps": _int_between(0, 10),
    },
    "offer_version_created": {
        "offer_id": ID, "version_no": _int_between(1, 50), "in_band": BOOL,
        "change_reason": _code(OFFER_CHANGE_REASONS), "steps": _int_between(0, 10),
    },
    "offer_decision_recorded": {
        "offer_id": ID, "version_no": _int_between(1, 50), "step": _code(APPROVAL_STEPS),
        "decision": _code(OFFER_DECISIONS), "reason": _code(OFFER_REJECT_REASONS),
    },
    "offer_decision_refused": {"offer_id": ID, "code": _code(OFFER_REFUSALS)},
    "offer_approved": {"offer_id": ID, "version_no": _int_between(1, 50), "in_band": BOOL},
    "offer_rejected": {"offer_id": ID, "version_no": _int_between(1, 50), "step": _code(APPROVAL_STEPS)},
    "offer_sent": {"offer_id": ID, "version_no": _int_between(1, 50), "in_band": BOOL},
    "offer_accepted": {"offer_id": ID, "version_no": _int_between(1, 50), "hire_id": ID},
    "offer_closed": {"offer_id": ID, "version_no": _int_between(1, 50), "status": _code(OFFER_CLOSE_STATUSES)},
}

UI_TRIGGER = re.compile(r"[a-z][a-z0-9_]{0,47}")


def check_event(event_name: str, ui_trigger: str, properties: dict) -> None:
    """Raise ValueError unless every part of the event is on the allowlist."""
    allowed = ALLOWED.get(event_name)
    if allowed is None:
        raise ValueError(f"unknown event {event_name!r}: add it to ALLOWED first")
    if not isinstance(ui_trigger, str) or not UI_TRIGGER.fullmatch(ui_trigger):
        raise ValueError("ui_trigger must be a snake_case identifier")
    for key, value in properties.items():
        check = allowed.get(key)
        if check is None:
            raise ValueError(f"{event_name}: property {key!r} is not allowed")
        if not check(value):
            raise ValueError(f"{event_name}: property {key!r} has a value of the wrong type or range")


OTHER_POD = "another-pod"
HIDDEN = "hidden"


def redact_for_viewer(
    context: dict,
    properties: dict,
    viewer_pod: str,
    visible_candidate_ids: set[str],
    visible_hire_ids: set[str] | None = None,
    visible_row_ids: set[str] | None = None,
    sees_restricted: bool = True,
) -> tuple[dict, dict]:
    """What the event console may show a recruiter, worked out when the page is read (the stored event is untouched).

    - any `pod_id` that is not the viewer's pod becomes "another-pod": a pod name is a client account;
    - any `candidate_id` the viewer can't see becomes "hidden". A candidate that doesn't exist is hidden too,
      so the console can't be used to confirm that a hidden candidate (exec_band_L9) exists.
    - the same for a `hire_id` (a hire of a candidate the viewer can't see), when `visible_hire_ids` is given;
    - the same for an import `row_id` (row 05, FR-05-15), when `visible_row_ids` is given: only the pod that uploaded the
      row's job sees it, so another pod can't link a fixed row's events to that row.
    - an event marked `restricted` (an HR exec's fix merged into a candidate the uploader can't see, B-30) is shown to a
      viewer who can't see restricted candidates exactly as a held row's event: outcome "held_for_hr", row_id "hidden",
      no `restricted`.
    `visible_candidate_ids`, `visible_hire_ids` and `visible_row_ids` are lower-case ids the viewer may read.
    """

    def clean(fields: dict) -> dict:
        if not isinstance(fields, dict):  # emit() always writes objects; anything else is shown as stored
            return fields
        shown = dict(fields)
        pod = shown.get("pod_id")
        if pod and pod != viewer_pod:
            shown["pod_id"] = OTHER_POD
        if "candidate_id" in shown and str(shown["candidate_id"]).lower() not in visible_candidate_ids:
            shown["candidate_id"] = HIDDEN
        if visible_hire_ids is not None and "hire_id" in shown and str(shown["hire_id"]).lower() not in visible_hire_ids:
            shown["hire_id"] = HIDDEN
        if visible_row_ids is not None and "row_id" in shown and str(shown["row_id"]).lower() not in visible_row_ids:
            shown["row_id"] = HIDDEN
        if not sees_restricted and shown.get("restricted") is True:
            del shown["restricted"]
            shown["outcome"] = "held_for_hr"
            if "row_id" in shown:  # a held row is hidden from this viewer by RLS, so its row_id shows as hidden too
                shown["row_id"] = HIDDEN
        return shown

    return clean(context), clean(properties)


def emit(conn: psycopg.Connection, event_name: str, ui_trigger: str, properties: dict | None = None) -> int:
    """Write one event in the caller's transaction. The tenant context comes from the
    session settings (app.tenant_id / app.pod_id / app.role), so callers can't fake it.
    An empty setting counts as no tenant (nullif), so with no tenant tenant_id is NULL and the insert is refused:
    no context, no event. The foreign key to `tenants` is the last line of defence."""
    props = properties or {}
    check_event(event_name, ui_trigger, props)
    row = conn.execute(
        """
        insert into events (tenant_id, event_name, ui_trigger, tenant_context, properties)
        values (
            nullif(current_setting('app.tenant_id', true), ''),
            %s, %s,
            jsonb_build_object(
                'tenant_id', nullif(current_setting('app.tenant_id', true), ''),
                'pod_id',    current_setting('app.pod_id', true),
                'role',      current_setting('app.role', true)
            ) || case  -- a guest transaction (row 09) adds its link, so the guest role can read back its own events only
                     when nullif(current_setting('app.guest_link_id', true), '') is null then '{}'::jsonb
                     else jsonb_build_object('guest_link_id', current_setting('app.guest_link_id', true))
                 end,
            %s
        )
        returning id
        """,
        (event_name, ui_trigger, Jsonb(props)),
    ).fetchone()
    return row[0]
