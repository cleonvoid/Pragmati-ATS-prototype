"""FIX-17: contact normalisation (review C-3).

1. normalize_email kept any text: "N/A", "-" or "none" became an email_norm, so two strangers with a placeholder in the
   email column were merged into one candidate.
2. Erasure matched unlinked review rows with SQL btrim, which trims only spaces, while identity trims every kind of
   whitespace: a review row whose email or phone had a tab or a line break around it kept the person's contact after the
   erasure.

Name keyword for `pytest -k`: fix17.
"""

import json

import pytest

from conftest import make_people, run_worker, topdev_csv, upload_ok, login
from test_erasure import erase_api, import_csv


@pytest.mark.parametrize("placeholder", ["N/A", "-", "none", "n/a@", "@", "no email"])
def test_fix17_a_placeholder_is_no_email(placeholder):
    from app.core.identity import normalize_email

    assert normalize_email(placeholder) is None


@pytest.mark.parametrize("raw, norm", [(" Thu.Nguyen@Example.VN ", "thu.nguyen@example.vn"),
                                        ("\tdev+go@acme.io\r\n", "dev+go@acme.io"), ("a@b.co", "a@b.co")])
def test_fix17_a_real_email_is_still_read(raw, norm):
    from app.core.identity import normalize_email

    assert normalize_email(raw) == norm


def test_fix17_two_strangers_with_a_placeholder_email_are_not_merged(fresh_db, client, admin_conn):
    a, b = make_people(2)
    for p in (a, b):
        p["email"] = "N/A"
    job, ids = import_csv(client, "silico_pod_a", topdev_csv([a, b]))
    assert len(set(ids)) == 2, f"merged into one candidate: {ids}"


def test_fix17_erasure_clears_a_review_row_whose_contacts_have_tabs_and_line_breaks(fresh_db, client, admin_conn):
    person = make_people(1)[0]
    job, (cid,) = import_csv(client, "cb_recruiter", topdev_csv([person]))
    for n, (email, phone) in enumerate([("\t" + person["email"].upper() + "\r\n", ""), ("", "\t" + person["phone"] + "\n")]):
        raw = {"topdev_id": f"TD-T17{n}", "full_name": "", "email": email, "phone": phone, "skills": "Go",
               "years_experience": "2", "cv_text": ""}
        admin_conn.execute("insert into import_rows (tenant_id, job_id, row_no, raw, status, reason) "
                           "values ('carbon_bank', %s, %s, %s, 'needs_review', 'missing_name')", (job, 90 + n, json.dumps(raw)))
    assert erase_api(client, "cb_hr_exec", cid).status_code == 200
    rows = admin_conn.execute("select raw->>'email', raw->>'phone' from import_rows where job_id = %s and row_no >= 90 "
                              "order by row_no", (job,)).fetchall()
    assert rows == [(None, None), (None, None)], f"contacts left in review rows: {rows}"
