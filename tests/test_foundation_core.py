"""Acceptance tests for SPEC-00, client-neutral core: identity, events, ports, tenant config."""

import re
import typing

import pytest

from conftest import set_persona

# AC-00-13 (functions) ----------------------------------------------------------


def test_identity_phone_formats_normalize_to_e164():
    from app.core.identity import normalize_phone_vn

    expected = "+84901234567"
    for raw in ["0901 234 567", "+84901234567", "84-901-234-567", "+84 901 234 567", " 0901.234.567 "]:
        assert normalize_phone_vn(raw) == expected, raw


def test_identity_email_is_trimmed_and_lowercased():
    from app.core.identity import normalize_email

    assert normalize_email("  Thu.Nguyen@Example.VN ") == "thu.nguyen@example.vn"


def test_identity_empty_values_are_none():
    from app.core.identity import contact_hash, normalize_email, normalize_phone_vn

    assert normalize_email("") is None and normalize_email(None) is None
    assert normalize_phone_vn("") is None and normalize_phone_vn(None) is None
    assert contact_hash(None) is None


def test_identity_hash_is_sha256_hex():
    from app.core.identity import contact_hash, normalize_phone_vn

    h = contact_hash(normalize_phone_vn("0901 234 567"))
    assert re.fullmatch(r"[0-9a-f]{64}", h)
    assert h == contact_hash(normalize_phone_vn("+84 901 234 567"))


# AC-00-12 ----------------------------------------------------------------------


def test_emit_writes_tenant_context_from_session(app_conn):
    from app.core.events import emit

    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        event_id = emit(app_conn, "test_event", "pytest", {"count": 3, "job_id": "abc"})
        row = app_conn.execute(
            "select event_name, ui_trigger, tenant_id, tenant_context, properties from events where id = %s",
            (event_id,),
        ).fetchone()
    assert row[0] == "test_event" and row[1] == "pytest" and row[2] == "silico"
    assert row[3] == {"tenant_id": "silico", "pod_id": "pod-a", "role": "recruiter"}
    assert row[4] == {"count": 3, "job_id": "abc"}


@pytest.mark.parametrize(
    "props",
    [
        {"email": "x@example.vn"},
        {"phone": "0901234567"},
        {"full_name": "Test"},
        {"national_id": "999000000001"},
        {"note": "CONFIDENTIAL"},
        {"reason": "x" * 65},
        {"nested": {"a": 1}},
    ],
)
def test_emit_rejects_pii(app_conn, props):
    from app.core.events import emit

    with app_conn.transaction():
        set_persona(app_conn, "silico", "pod-a", "recruiter")
        with pytest.raises(ValueError):
            emit(app_conn, "test_event", "pytest", props)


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
            "approval": "AutoApprove",
        },
        "silico": {
            "hcm_directory": "NoHcmDirectory",
            "hiring_events": "BenchErpEvents",
            "approval": "AutoApprove",
        },
    }
    for tenant_id, adapters in expected.items():
        configured = TENANTS[tenant_id]["adapters"]
        for port, name in adapters.items():
            assert configured[port].endswith(name), f"{tenant_id}.{port}"
    assert TENANTS["carbon_bank"]["pods"] == ["cb-ta"]
    assert TENANTS["silico"]["pods"] == ["pod-a", "pod-b", "pod-c"]
    assert set(PERSONAS) == {"cb_recruiter", "cb_hr_exec", "silico_pod_a", "silico_pod_b", "silico_pod_c"}
