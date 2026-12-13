"""Board parsers for the unified import (an inbound adapter, not a port). C-01-006, FR-01-03.

parse_board(board, data) turns an uploaded export into a list of rows, all in the same shape:
    {row_no, raw, name, email, phone, skills, years, cv_text, external_ref}
`raw` is the board's own row exactly as it came (kept in import_rows); the other keys are our common names for it.
Nothing is cleaned here (no trimming of contacts, no phone format): dedupe in app/core/pool.py normalizes.

A file that can't be used raises BoardFileError with one of two codes, and nothing is imported:
    file_unreadable     not JSON / not a ZIP / not UTF-8 text / a ZIP that is too big once unpacked
    wrong_board_format  readable, but not the shape this board exports (e.g. a TopDev file sent as LinkedIn),
                        or a ZIP with no .json file in it
    multiple_files      a ZIP with more than one .json file: we never guess which one is the export
                        (macOS Finder metadata, __MACOSX/ and ._ files, is not counted)
The error carries the code only, never a piece of the file: a message could hold a name or a phone number.

row_from_raw(board, row_no, raw) is the one place a board's own row becomes the common shape. The parsers call it for
every row, and fixing a needs-review row (row 05) calls it on the edited copy of `raw`, so an import and a fix can't
map a field differently.

The three boards are our own mock shapes (the README documents them).
"""

import csv
import io
import json
import zipfile
from pathlib import PurePosixPath

from app.core.postings import source_tag_ok

FILE_UNREADABLE = "file_unreadable"
WRONG_BOARD_FORMAT = "wrong_board_format"
MULTIPLE_FILES = "multiple_files"

MAX_UNPACKED_BYTES = 20 * 1024 * 1024  # a ZIP is refused if its contents add up to more than this (zip bomb)

TOPDEV_COLUMNS = {"topdev_id", "full_name", "email", "phone", "skills", "years_experience", "cv_text"}
LINKEDIN_COLUMNS = {
    "Profile URL", "First Name", "Last Name", "Email Address", "Phone Number", "Headline", "Skills", "Summary",
}

# The fields a recruiter may edit on a needs-review row, by the board's own names (SPEC-05 Data). The other fields of
# the raw row (ids, CV text, years, headline) are never changed by a fix.
EDITABLE_FIELDS = {
    "topdev": ["full_name", "email", "phone", "skills"],
    "itviec": ["ho_ten", "email", "so_dien_thoai", "ky_nang"],  # ky_nang is a list; the form shows it as comma text
    "linkedin": ["First Name", "Last Name", "Email Address", "Phone Number", "Skills"],
}
# What the Edit and import form calls each field, and what an error message names it ("Name is too long …").
FIELD_LABELS = {
    "full_name": "Name", "ho_ten": "Name", "First Name": "First name", "Last Name": "Last name",
    "email": "Email", "Email Address": "Email",
    "phone": "Phone", "so_dien_thoai": "Phone", "Phone Number": "Phone",
    "skills": "Skills", "ky_nang": "Skills", "Skills": "Skills",
}
SKILLS_FIELDS = {"skills", "ky_nang", "Skills"}  # longer limit on the form (500 characters)
PHONE_FIELDS = {"phone", "so_dien_thoai", "Phone Number"}  # the form refuses a phone it can't read (FIX-03)
LIST_FIELDS = {"ky_nang"}  # ITviec keeps skills as a list; the form shows and takes it as comma-separated text


def form_values(board: str, row: dict) -> list[tuple[str, str, str]]:
    """(field, label, text) for each editable field of a board row, as the Edit and import form shows it."""
    shown = []
    for field in EDITABLE_FIELDS[board]:
        value = row.get(field)
        if isinstance(value, list):
            text = ", ".join(str(v) for v in value)
        else:
            text = "" if value is None else str(value)
        shown.append((field, FIELD_LABELS[field], text))
    return shown


def typed_from_form(board: str, form) -> dict:
    """The editable fields from a submitted form, in the board's own shape (ITviec's skills back to a list).
    Fields the board can't edit are ignored, so a crafted form can't change a board id or the CV."""
    typed = {}
    for field in EDITABLE_FIELDS[board]:
        text = form.get(field) or ""
        typed[field] = _split(text, ",") if field in LIST_FIELDS else text
    return typed


class BoardFileError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def parse_board(board: str, data: bytes) -> list[dict]:
    parsers = {"itviec": _parse_itviec, "topdev": _parse_topdev, "linkedin": _parse_linkedin}
    if board not in parsers:
        raise ValueError("unknown board")  # the API refuses it earlier (422); this is a programming error
    return parsers[board](data)


def row_from_raw(board: str, row_no: int, raw: dict) -> dict:
    """One board row (as the board exported it) in the common shape. Used by the parsers below and by a fix."""
    raw_tag = _text(raw.get("source_tag"))
    tag = raw_tag.strip().lower() if raw_tag else None
    source_tag = tag if source_tag_ok(tag) else None
    if board == "itviec":
        return _row(
            row_no, raw, _text(raw.get("ho_ten")), _text(raw.get("email")), _text_or_int(raw.get("so_dien_thoai")),
            [s for s in raw["ky_nang"] if isinstance(s, str)] if isinstance(raw.get("ky_nang"), list) else [],
            _years(raw.get("kinh_nghiem_nam")), _text(raw.get("cv_text")) or "", _text_or_int(raw.get("itviec_id")),
            source_tag=source_tag,
        )
    if board == "topdev":
        return _row(
            row_no, raw, raw["full_name"], raw["email"], raw["phone"], _split(raw["skills"], ";"),
            _years(raw["years_experience"]), raw["cv_text"] or "", raw["topdev_id"],
            source_tag=source_tag,
        )
    if board == "linkedin":
        return _row(
            row_no, raw, " ".join(p for p in (raw["First Name"], raw["Last Name"]) if p).strip(), raw["Email Address"],
            raw["Phone Number"],  # a short CSV row gives None for the missing cells, never the text "None" (FIX-07)
            _split(raw["Skills"], ","), None,  # LinkedIn gives no years of experience
            raw["Summary"] or "", raw["Profile URL"],
            source_tag=source_tag,
        )
    raise ValueError("unknown board")


# --- small helpers -----------------------------------------------------------------------------


def _row(row_no, raw, name, email, phone, skills, years, cv_text, external_ref, *, source_tag: str | None = None) -> dict:
    row = {
        "row_no": row_no, "raw": raw, "name": name, "email": email, "phone": phone,
        "skills": skills, "years": years, "cv_text": cv_text, "external_ref": external_ref,
    }
    if source_tag is not None:
        row["source_tag"] = source_tag
    return row


def _text(value) -> str | None:
    """A JSON value that isn't text is empty (FIX-05, B-14): never a crash that fails the whole batch."""
    return value if isinstance(value, str) else None


def _text_or_int(value) -> str | None:
    """A phone or an id exported as a JSON number is read as its digits (the phone's normalisation then accepts or refuses
    it); any other non-text value is empty (FIX-05, FIX-07)."""
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else _text(value)


def _years(value) -> int | None:
    """A whole number of years, or None. A bool is not a number of years."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except ValueError:
        return None


def _split(text, separator: str) -> list[str]:
    return [part.strip() for part in (text or "").split(separator) if part.strip()]


# --- ITviec: JSON, or a ZIP holding the JSON ---------------------------------------------------


def _is_mac_metadata(filename: str) -> bool:
    """What Finder adds when it zips a folder: everything under __MACOSX/, and the ._name resource-fork files."""
    path = PurePosixPath(filename)
    return "__MACOSX" in path.parts or path.name.startswith("._")


def _is_json_export_candidate(filename: str) -> bool:
    return filename.lower().endswith(".json") and not _is_mac_metadata(filename)


def _the_json_member(data: bytes) -> bytes:
    """Open the ZIP and return its one .json member. Other files (a README, Finder's __MACOSX/ metadata) are
    ignored, but two real .json files are refused: guessing which one is the export could import the wrong people."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = [m for m in archive.infolist() if not m.is_dir()]
            # The sizes in the ZIP directory can lie, so the cap is checked twice: on the declared sizes,
            # and again while reading (read(limit + 1) never unpacks more than the limit).
            if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES:
                raise BoardFileError(FILE_UNREADABLE)
            json_members = [m for m in members if _is_json_export_candidate(m.filename)]
            if len(json_members) > 1:
                raise BoardFileError(MULTIPLE_FILES)
            if not json_members:
                raise BoardFileError(WRONG_BOARD_FORMAT)
            with archive.open(json_members[0]) as member:
                content = member.read(MAX_UNPACKED_BYTES + 1)
            if len(content) > MAX_UNPACKED_BYTES:
                raise BoardFileError(FILE_UNREADABLE)
            return content
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, ValueError):
        # RuntimeError: encrypted member. NotImplementedError: unsupported compression. ValueError: a bad ZIP entry.
        raise BoardFileError(FILE_UNREADABLE) from None


def _parse_itviec(data: bytes) -> list[dict]:
    if data[:2] == b"PK":  # the ZIP signature
        data = _the_json_member(data)
    try:
        text = data.decode("utf-8-sig")
        if "\x00" in text or "\\u0000" in text:  # Postgres refuses NUL in text and jsonb: one would fail the batch (FIX-07)
            raise BoardFileError(FILE_UNREADABLE)
        export = json.loads(text)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise BoardFileError(FILE_UNREADABLE) from None
    candidates = export.get("candidates") if isinstance(export, dict) else None
    if not isinstance(candidates, list) or not all(isinstance(c, dict) for c in candidates):
        raise BoardFileError(WRONG_BOARD_FORMAT)
    return [row_from_raw("itviec", n, c) for n, c in enumerate(candidates, start=1)]


# --- CSV boards --------------------------------------------------------------------------------


def _read_csv(data: bytes, required_columns: set[str]) -> list[dict]:
    """The rows as dicts. utf-8-sig drops the BOM that Excel adds."""
    try:
        text = data.decode("utf-8-sig")
        if "\x00" in text:  # Postgres refuses NUL in text and jsonb: one would fail the batch (FIX-07)
            raise BoardFileError(FILE_UNREADABLE)
        reader = csv.DictReader(io.StringIO(text, newline=""))
        columns = set(reader.fieldnames or [])
        if not required_columns <= columns:
            raise BoardFileError(WRONG_BOARD_FORMAT)
        return list(reader)
    except (UnicodeDecodeError, csv.Error):
        raise BoardFileError(FILE_UNREADABLE) from None


def _parse_topdev(data: bytes) -> list[dict]:
    return [row_from_raw("topdev", n, r) for n, r in enumerate(_read_csv(data, TOPDEV_COLUMNS), start=1)]


def _parse_linkedin(data: bytes) -> list[dict]:
    return [row_from_raw("linkedin", n, r) for n, r in enumerate(_read_csv(data, LINKEDIN_COLUMNS), start=1)]
