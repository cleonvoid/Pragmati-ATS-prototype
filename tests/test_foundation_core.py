"""Acceptance tests for SPEC-00, client-neutral core: identity, events, ports, tenant config."""

import typing

import pytest

from conftest import set_persona

# AC-00-13 (functions) ----------------------------------------------------------


def test_identity_phone_formats_normalize_to_e164():
    from app.core.identity import normalize_phone

    expected = "+84901234567"
    for raw in ["0901 234 567", "+84901234567", "84-901-234-567", "+84 901 234 567", " 0901.234.567 "]:
        assert normalize_phone(raw) == expected, raw


def test_identity_phone_numbers_other_countries_and_landlines():
    """FIX-03 (Dec 5, Hoang): valid numbers of other countries (+ and a country code) and Vietnamese landlines (11 digits
    starting 02) are read; a number no rule reads is reported, never guessed."""
    from app.core.identity import normalize_phone, phone_unrecognised

    assert normalize_phone("0901 234 567") == "+84901234567", "VN mobile as before"
    assert normalize_phone("+1 415 555 0100") == "+14155550100"
    assert normalize_phone("+49 30 1234567") == "+49301234567"
    assert normalize_phone("024 3826 1234") == "+842438261234", "Hanoi landline"
    assert normalize_phone("0236 382 1234") == "+842363821234", "Da Nang landline"
    assert normalize_phone("+84 24 3826 1234") == "+842438261234"
    for raw in ["09012333210", "12345", "0123", "+84 12345", "1 415 555 0100", "+0 123 456 789", "+1 23",
                "+1234567890123456", "0912 345 6789"]:
        assert normalize_phone(raw) is None, raw
        assert phone_unrecognised(raw), raw
    for raw in ["", "   ", None, "0901 234 567", "+1 415 555 0100", "024 3826 1234"]:
        assert not phone_unrecognised(raw), raw


def test_identity_email_is_trimmed_and_lowercased():
    from app.core.identity import normalize_email

    assert normalize_email("  Thu.Nguyen@Example.VN ") == "thu.nguyen@example.vn"


def test_identity_empty_values_are_none():
    from app.core.identity import normalize_email, normalize_phone

    assert normalize_email("") is None and normalize_email(None) is None
    assert normalize_phone("") is None and normalize_phone(None) is None


def test_identity_has_no_hashing():
    import app.core.identity as identity

    assert not hasattr(identity, "contact_hash"), "contacts are stored readable + normalized, not hashed"


# AC-00-12 ----------------------------------------------------------------------

JOB_ID = "3f2b8c1e-7a4d-4e1b-9c3a-2d5e6f708192"


def test_emit_writes_tenant_context_from_session(app_conn):
    from app.core.events import emit

    props = {"latency_ms": 42, "pods_covered": 3, "results": 1}
    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        event_id = emit(app_conn, "pool_search", "search_button", props)
        row = app_conn.execute(
            "select event_name, ui_trigger, tenant_id, tenant_context, properties from events where id = %s",
            (event_id,),
        ).fetchone()
    assert row[0] == "pool_search" and row[1] == "search_button" and row[2] == "silico"
    assert row[3] == {"tenant_id": "silico", "pod_id": "pod-a", "role": "recruiter"}
    assert row[4] == props


@pytest.mark.parametrize(
    "event_name,ui_trigger,props",
    [
        ("made_up_event", "pytest", {}),                                   # unknown event
        ("pool_search", "pytest", {"phone": "0900 000 104"}),              # unknown key
        ("pool_search", "pytest", {"x": 1}),                               # unknown key
        ("import_completed", "pytest", {"job_id": "0900000104"}),          # id that isn't a UUID
        ("import_completed", "pytest", {"rows": 900000104}),               # a phone number as a count
        ("import_completed", "pytest", {"rows": True}),                    # bool is not a count
        ("pool_search", "pytest", {"latency_ms": -1}),                     # out of range
        ("hire_rejected", "pytest", {"reason": "CCCD 999000000001 is a duplicate"}),  # free text
        ("import_started", "pytest", {"board": "Bùi Minh Sơn"}),           # not a known board
        ("submittal_withdrawn", "pytest", {"pod_id": {"a": 1}}),           # nested object
        ("pool_search", "0900 000 104", {}),                               # ui_trigger isn't snake_case
    ],
)
def test_emit_rejects_anything_not_allowlisted(app_conn, event_name, ui_trigger, props):
    from app.core.events import emit

    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        with pytest.raises(ValueError):
            emit(app_conn, event_name, ui_trigger, props)


def test_emit_accepts_every_allowlisted_shape():
    from app.core.events import check_event

    check_event("import_completed", "import_button",
                {"job_id": JOB_ID, "rows": 60, "merged": 10, "needs_review": 2, "duration_sec": 4.2})
    check_event("hire_rejected", "accept_offer", {"hire_id": JOB_ID, "reason": "national_id_malformed"})
    check_event("submittal_withdrawn", "worker", {"submittal_id": JOB_ID, "candidate_id": JOB_ID, "pod_id": "pod-b"})


# AC-00-16 ----------------------------------------------------------------------


def test_ports_are_protocols():
    from app.ports import ApprovalPort, HcmDirectoryPort, HiringEventsPort

    for port in (HcmDirectoryPort, HiringEventsPort, ApprovalPort):
        assert typing.Protocol in port.__mro__, f"{port.__name__} must be a typing.Protocol"


def test_ports_tenants_name_an_adapter_per_built_port():
    from app.config.tenants import PERSONAS, TENANTS

    expected = {
        "carbon_bank": {
            "hcm_directory": "PeopleCoreDirectory",
            "hiring_events": "PeopleCoreHandoff",
            "approval": "MatrixApproval",
        },
        "silico": {
            "hcm_directory": "NoHcmDirectory",
            "hiring_events": "BenchErpEvents",
            "approval": "ClientErpApproval",
        },
    }
    for tenant_id, adapters in expected.items():
        configured = TENANTS[tenant_id]["adapters"]
        for port, name in adapters.items():
            assert configured[port].endswith(name), f"{tenant_id}.{port}"
    assert TENANTS["carbon_bank"]["pods"] == ["cb-ta"]
    assert TENANTS["silico"]["pods"] == ["pod-a", "pod-b", "pod-c"]
    assert set(PERSONAS) == {"cb_recruiter", "cb_hr_exec", "cb_branch_manager", "cb_risk_approver",
                             "cb_panelist_1", "cb_panelist_2",
                             "silico_pod_a", "silico_pod_b", "silico_pod_c", "silico_delivery_lead"}
