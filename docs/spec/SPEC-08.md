# SPEC-08: Blind CV and Carbon Bank masking

**Status:** Approved (Dec 7, Hoang; changes of Dec 7 in the change log at the end)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Intent:** [INTENT-08](../intent/INTENT-08.md) (approved Dec 7) · **Full workflow, Opus** · **Branch:** `feat/08-blind-cv` off `full-app`
**Migrations:** none (masking runs on every read; nothing is stored), so `MIGRATIONS_MAX` is not used.

## Decided by Hoang (Dec 7)
- **Q1** `fixtures/cv_pii/` is new (18 cases); the 121 existing fixture CVs are not modified (a test pins their hashes). One exception, Dec 20 (CHORE-hackathon card 5): the CV of `ERP-ENG-111`, whose 2 years and Finance degree contradicted "senior"; it still masks clean.
- **Q3, as changed by A2 (Dec 7):** a lone given or middle name is masked as a whole word, with and without diacritics,
  **only when it is Title-case or ALL CAPS** (this overrides the earlier "case-insensitive"). A full name sequence matches
  in any case. A lone family name is never masked. Over-masking accepted.
- **Q4** No change to internal visibility. Proofs 01–07 must stay green **unchanged**.
- **Q9** Carbon Bank reviewers are guests only (row 09). No internal reviewer persona.
- **Masked by default applies only to guests and model calls.** Reveal and H-R8 are cut.
- **Typed result (Dec 7):** `mask()` returns `Masked(text, counts, rule_version)` or `Withheld(reason_code)`. No caller
  gets a bare string. The guest view renders `Withheld` as `200` with a message. Row 15 must treat `Withheld` as "don't
  call". A test checks that `Withheld` has no `text` attribute.
- **Read check (Dec 7, option (a)):** `GET /candidates/{id}/blind` uses **exactly** the CV tab's read check. For every
  persona, blind-route visibility equals CV-tab visibility; another tenant gets `404`. Another Silico pod sees the blind
  CV, as it sees the CV tab (shared pool, Q4).
- **Page boilerplate (Dec 7):** `mask()` strips page header and footer lines before the masker and the check run.
- **Two more check detectors (Dec 7):** URLs and money amounts. **Money narrowed (Dec 7):** an amount counts only near a
  salary cue, so a bank CV's business figures are shown, not held back.
- D1–D9 below: accepted.

## Decided by default (accepted by Hoang, Dec 7)
| # | Question | Default | Why |
| --- | --- | --- | --- |
| D1 (Q2) | Employers and salary: which tenant? | **Employers masked for Silico only, salary for Carbon Bank only**, by a `masking` profile in `app/config/tenants.py` | SI-F5 names employers; CB-F5 names salary. Config, so no core branching |
| D2 (Q5) | Graduation year | **Kept** | Years of experience already says as much; reviewers use it |
| D3 (Q6) | City of residence | **Masked with the rest of the address** | Safer; a client can ask the recruiter |
| D4 (Q7) | Salary for the Risk Committee | **Masked for guests** (Carbon Bank profile) | CB-F5 lists raw salary as the leak; row 09 can add a per-link exception if the committee needs it |
| D5 (Q10) | Branded template | **Not in row 08.** The guest view stub renders the masked text in a plain, print-friendly page; Silico's branded layout belongs to row 09 | Row 08 is the masking, not the packaging |
| D6 (Q11) | Manual extra masks | **None** | Would need storing edits (a stored copy); third-party names stay a known limit |
| D7 | Where masking happens | **On every read** (INTENT-08 section 3) | Can't go stale; no new store of personal data |
| D8 | A surface for row 08 | **`GET /candidates/{candidate_id}/blind`, the guest view stub**: what a guest will get, open to the internal roles that can already read the candidate. Not a masked mode for internal work, so no reveal | Something to prove and to click; row 09 serves the same template behind a guest link |
| D9 | A withheld result over HTTP | **`200`** with `data-mask="withheld"` and the message. `Withheld` has **no text attribute** | Withheld is a normal outcome, not a request error; the type makes a half-masked render impossible |

## Matching rules for names (A1–A3, decided Dec 7)
- **A1 (approved, with additions).** Before any comparison, text and names are **NFC-normalised** and **tone-mark
  placement is normalised** (old and new style compare equal: `Hoà`/`Hòa`, `Thuý`/`Thúy`; only the five tone marks
  move, never the vowel marks). Then a word **with** diacritics is compared with the name part as written; a word
  **without** diacritics is compared with the folded name part (`năm` ≠ `Nam`; `nam` = `Nam` when its case allows,
  see A2). The masker and the check each do this **in their own code**.
- **A2 (replaced).** A **lone** name part (given or middle) matches only when the text word is **Title-case or ALL CAPS**,
  in both the masker and the check. In the check, a lone family name is not flagged either (Dec 7); it is flagged only inside a name sequence. A **full name sequence** matches in any case.
- **A3 (approved).** The check also flags 9+ digits joined by single spaces, dots or dashes.
- **Page boilerplate (Dec 7).** Before either runs, `mask()` removes whole lines that are only a page marker
  (`--- Trang N / Page N ---`, `Page N`, `Page N of M`, `Trang N`, `Trang N/M`, with optional dashes). This lives in
  `mask()`, in neither rule module, so the independence test still holds. The masked text has no page markers.
- **URL and money detectors (Dec 7).** The check also flags `http(s)://`, `www.`, `linkedin.com`, `github.com`,
  `facebook.com` (`leftover_url`), and a money amount (a number next to `VND`, `đ`, `triệu`, `tỷ`, `USD` or `$`)
  **only when it sits on the same line as, or within about 6 words of, a salary cue** (`leftover_money`). The cues:
  `lương`, `mức lương`, `thu nhập`, `đang nhận`, `mong muốn`, `salary`, `income`, `expected`, `current`, `gross`,
  `net`, `CTC`, `/tháng`, `/month`, `/năm`, `/year` (word cues as whole words). The cue list lives in
  `leftover_check.py` and is shared with nothing. A thousand-grouped number directly next to a currency
  (`2.000.000.000 VND`, `$2,500`) is an amount, so A3's 9+ digit rule skips it; without a currency (`001.299.000.108`)
  it is still flagged as digits. `tỷ` was added to the currency list with this change. **The money detector runs only when the tenant's profile masks salary:** `mask()` passes the profile's
  `salary` flag as a plain boolean (`check_money=…`), so Silico, which keeps salary (D1), isn't withheld for it. The check
  still shares no rule or code with the masker.

**Stand-in re-run (Dec 7, third run): A1 + A2 + A3 + boilerplate stripping + the URL detector + the cue-gated money detector**, the masker and check stand-ins written to these rules (scratch code, not
committed; C-08-001/002 write the real ones):

| Measure | Result |
| --- | --- |
| Existing fixture CVs withheld | **0 of 121** (earlier rule: 49 of 119) |
| Over-masked tokens (masked words that aren't the candidate's name) | **16 tokens in 8 of 121 CVs**: `An` 12 ("An ninh Mạng" for 6 named An), `Quan` 4 (2 named Quân). Before stripping boilerplate it was 64 in 15 (`Trang` 48 from the page headers; 767 boilerplate lines are stripped across the 121). Labelled and pattern rules over-masked nothing; the URL and money detectors hit nothing in the 121 |
| `fixtures/cv_pii/` (18 cases) as expected | **18 of 18**: CV-PII-01–14 and **17** masked with no planted value left (17's business amounts kept); **CV-PII-15, 16 and 18 withheld** (`leftover_name_part`, `leftover_digits`, `leftover_money`), with the value really left by the masker |
| The check alone on each raw planted item (name line and boilerplate removed) | **14 of 18**: names (01–03, 11 via "Anh Đức", 15), email (04), digits (05–08, 16), URLs (09), money (13, 18). Not caught: **address (10)**, **ethnicity / religion / marital status / referee (12)** and **employers (14)**, which rely on the masker only; **17** plants nothing for the check and is correctly not flagged. The 121 fixtures: still 0 withheld, 16 over-masked tokens in 8 CVs (unchanged) |

**Why 119 and 121:** there are 121 CV texts (ITviec 23, TopDev 21, LinkedIn 21, Carbon Bank seed 16, Silico seed 40).
Two are the malformed board rows with no name (one TopDev, one LinkedIn; their CV says "Họ tên / Name: (không rõ /
unknown)"). The earlier figure counted only the 119 with a name, since the name rule can't apply to the other two.
Today's figure covers all 121: the two nameless CVs still go through the email and digit checks.

## Requirements
| FR | Requirement | ← OUT |
| --- | --- | --- |
| FR-08-01 | **One entry point:** `app/core/masking.py` `mask(conn, candidate_id, *, purpose) -> Masked \| Withheld`. Its first step strips page boilerplate lines (see "Page boilerplate" above) before the masker and the check see the text. Results are both frozen dataclasses: `Masked(text, counts, rule_version)` (with a `sha256` property computed from `text`) and `Withheld(reason_code)`, which has **no `text` attribute**. It reads the candidate under the caller's RLS and raises `CandidateNotVisible` if it can't, builds the known values, masks, runs the leftover check, emits one event, and returns. No caller ever gets a bare string. **Row 15 treats `Withheld` as "don't call"** (no model request is made for it). `purpose` is a code: `preview` (row 08), and `guest` and `model` reserved for rows 09 and 15. The rule functions are private (`_mask_text`, `_known_values`); nothing outside `masking.py` calls them (static test) | OUT-08-01, OUT-08-03 |
| FR-08-02 | **Known values**, read under the caller's RLS: `candidates.full_name`, `email`, `phone`, `email_norm`, `phone_norm`; every `email`, `phone` and normalised copy in `candidate_sources` for that candidate; `hires.national_id` for that candidate where visible. Each phone in every form `tests/pii_scan.py` `phone_forms` lists, built by the masker's own code | OUT-08-01 |
| FR-08-03 | **Name rules.** Text and names are NFC-normalised first (NFKC since FIX-06, Dec 12: full-width `＠` and digits become plain). Masked as `[NAME]`, whole words, any run of whitespace between parts: the full name in three orders (as stored, family first; given first then the rest; middle and given, then family), each with and without diacritics (`đ`/`Đ` → `d`/`D` by hand), **in any case**, and middle + given in either order ("Thành Long", "Long Thành"); a **lone given name** only when the word is Title-case or ALL CAPS (A2). **A lone middle name is never masked** (Hoang, Dec 7): a middle name is masked only inside one of those sequences, compared per A1 (NFC, tone-mark placement normalised); the email local part as a whole word, and the name parts joined with nothing, `.`, `_` or `-` in each order (`lyminhbinh`, `binh.ly`); an honorific directly before a masked name (`Anh`, `Chị`, `Ông`, `Bà`, `Em`, `Mr`, `Mrs`, `Ms`, `Miss`) is folded into that `[NAME]`. **A lone family name is never masked** (Q3). Longest form first | OUT-08-01 |
| FR-08-04 | **Pattern rules:** every email → `[EMAIL]`; VN phones (`0`, `+84`, `84`, with or without single spaces, dots or dashes) and `+`-country-code numbers of 8–15 digits → `[PHONE]`; standalone 12-digit (CCCD) and 9-digit (CMND) runs → `[NATIONAL_ID]`; URLs (`http(s)://…`, `www.…`) and bare profile forms (`github.com/…`, `gitlab.com/…`, `linkedin.com/in/…`, `facebook.com/…`, `fb.com/…`) → `[URL]`. Digit rules need a word boundary on both sides (so `SĐT0900000123` is a masker miss on purpose, CV-PII-16) | OUT-08-01 |
| FR-08-05 | **Labelled-line rules:** the value after a label (VN or EN, case-insensitive, up to the end of the line) is replaced: address (`Địa chỉ`, `Nơi ở`, `Quê quán`, `Address`, `Hometown`) → `[ADDRESS]`; passport (`Số hộ chiếu`, `Hộ chiếu`, `Passport number`, `Passport no`, `Passport`) → `[NATIONAL_ID]` (FIX-06, Dec 12); birth (`Ngày sinh`, `Năm sinh`, `Date of birth`, `DOB`, `Born`) → `[BIRTH_DATE]`; age (`Tuổi`, `Age`) and free-text `N tuổi` / `N years old` → `[AGE]`; gender (`Giới tính`, `Gender`, `Sex`) → `[GENDER]`; `Dân tộc`, `Ethnicity` → `[ETHNICITY]`; `Tôn giáo`, `Religion` → `[RELIGION]`; `Tình trạng hôn nhân`, `Hôn nhân`, `Marital status` → `[MARITAL_STATUS]`; `Người tham chiếu`, `Tham chiếu`, `Referee`, `Reference` → `[REFEREE]` | OUT-08-01 |
| FR-08-06 | **Per-tenant profile** (D1), a new `masking` key in `app/config/tenants.py`: Carbon Bank `{"salary": True, "employers": False}`, Silico `{"salary": False, "employers": True}`. Salary: labelled lines (`Lương`, `Mức lương`, `Lương mong muốn`, `Lương hiện tại`, `Salary`, `Expected salary`, `Current salary`) → `[SALARY]`. Employers: on a work-experience entry line (`<employer> (<years>)`, both halves of a `VN / EN` pair) the employer becomes `[EMPLOYER]` and the years stay. The web layer passes the profile to the core; `app/core/` names no tenant | OUT-08-01, OUT-08-02 |
| FR-08-07 | **Deterministic:** same CV text, known values, profile and `MASK_RULES_VERSION` (`"m1"`; `"m2"` since FIX-04, Dec 9; `"m3"` since FIX-06, Dec 12: NFKC and passport labels) give byte-identical output. `Masked` carries `text`, `counts` (per placeholder kind) and `rule_version`; its `sha256` property (of the masked text) is for row 15's cache and row 09's audit | OUT-08-01, OUT-08-03 |
| FR-08-08 | **Leftover check, independent:** `app/core/leftover_check.py` `find_leftovers(text, name_parts, *, check_money, source_text=None) -> list[code]` (`source_text`: the pre-mask CV, read only to recover an accented name, below). Standard library only; imports nothing from `app/`; `masking.py` imports only this function from it; no rule list or constant is shared (AST test). Rules: NFC and tone-mark placement normalised in its own code; name parts of 3+ letters (counted after folding, family name included), whole words that are Title-case or ALL CAPS (**A2**), compared per **A1**; any email (`\S+@\S+\.\S+`); any run of 9+ digits, also joined by single spaces, dots or dashes (**A3**). any URL (`http(s)://`, `www.`, `linkedin.com`, `github.com`, `facebook.com`); a money amount (a number next to `VND`, `đ`, `triệu`, `tỷ`, `USD`, `$`) within the same line or ~6 words of a salary cue, when called with `check_money=True` (see "URL and money detectors"); the digit rule skips a grouped number next to a currency. A label line: at the start of a line (after optional whitespace, `-`, `•`, `*` or `|`), a known attribute or address label (`Ngày sinh`, `Năm sinh`, `DOB`, `Date of birth`, `Giới tính`, `Gender`, `Dân tộc`, `Ethnicity`, `Tôn giáo`, `Religion`, `Tình trạng hôn nhân`, `Marital status`, `Địa chỉ`, `Address`, `Nơi ở`, and since FIX-06 `Số hộ chiếu`, `Hộ chiếu`, `Passport number`, `Passport no`, `Passport`; case-insensitive after NFKC; its own list), an optional `/ English gloss`, then a separator (`:`, `：`, `-`, `–`, `|`, a tab or 2+ spaces), and a value other than a placeholder (`leftover_label`). Every detector has at least three realistic prose cases that must not fire in `test_ignores`. Codes: `leftover_name_part`, `leftover_email`, `leftover_digits`, `leftover_url`, `leftover_money`, `leftover_label`. It returns codes only, never the matched text | OUT-08-01 |
| FR-08-09 | **Fail closed:** any leftover → `Withheld(reason_code)` with no text (the first code in a fixed order: name part, email, digits, URL, money, label; the hit count goes only to the event). The stub page shows exactly "This CV couldn't be masked safely, so it isn't shown. Nothing was shared." with `data-mask="withheld"` and nothing else from the CV. One `cv_mask_withheld` event | OUT-08-01 |
| FR-08-10 | **Guest view stub** (D8): `GET /candidates/{candidate_id}/blind` first runs **the same read check as the CV tab** (`pool.get_profile(conn, cid, persona.pod_id)`; `None` → the same `404` "candidate missing" page), then renders `blind_cv.html` from `mask(..., purpose="preview")` only. The template receives the `Masked` or `Withheld` object and the candidate id, nothing else from the record. The CV tab on the profile gets one link "Blind CV (what a guest will see)" (`data-action="blind-cv"`). The masked text sits in `data-mask="masked"`, with `data-mask-version` and a `data-placeholders` count per kind | OUT-08-03 |
| FR-08-11 | **Events** (`app/core/events.py` `ALLOWED`): `cv_masked` {`candidate_id`: ID, `purpose`: code, `rules_version`: code, `latency_ms`, `n_name`, `n_email`, `n_phone`, `n_national_id`, `n_url`, `n_address`, `n_employer`, `n_salary`, `n_birth_date`, `n_age`, `n_gender`, `n_ethnicity`, `n_religion`, `n_marital_status`, `n_referee`: COUNT}; `cv_mask_withheld` {`candidate_id`, `purpose`, `rules_version`, `reason` (one of the six leftover codes), `hits`: COUNT, `latency_ms`}. `latency_ms` times masking plus the check only (no HTTP, no DB). New code lists: `MASK_PURPOSES = {preview, guest, model}`, `MASK_RULES_VERSIONS = {m1, m2, m3}` (m2: FIX-04; m3: FIX-06), `LEFTOVER_CODES` | OUT-08-01 |
| FR-08-12 | **CV-text paths:** `tests/test_cv_text_paths.py` (a) holds a class for **every** route of the app and the sims (`RAW_INTERNAL`, `MASKED` or `NONE`) and fails on a route it doesn't know; (b) calls every route as each persona with a planted candidate, job and review row, and fails if a response carries CV text other than its class allows; (c) checks a `MASKED` response holds exactly `mask()`'s text; (d) fails if `cv_text`, `raw->'cv_text'`, `Summary` or the profile's CV field is read outside an allowlist of files | OUT-08-03 |
| FR-08-13 | **Fixtures:** `fixtures/cv_pii/cases.json` with 18 cases (table under Data); the 121 existing CVs untouched, with their files' SHA-256 pinned in a test | OUT-08-01 |
| FR-08-14 | **Latency budget:** `cv_masked.latency_ms` p95 ≤ 50 ms over 40 views of the largest fixture CV, and over 40 views of a long CV (`scripts/cv_pii_board.py --long`, about 28,000 characters), measured in proof_08 (H-P1). No cache that outlives a call: words are folded once per call, in dicts local to that call (Hoang, Dec 7) | OUT-08-01 |
| FR-08-15 | **Nothing else changes for internal users:** the CV tab, review rows, search and every proof 01–07 check behave as today | OUT-08-03 |

## Data
- **No tables, no migration.** `app/config/tenants.py` gets the `masking` profile (FR-08-06). `app/core/events.py` gets
  the two events and three code lists (FR-08-11).
- **`fixtures/cv_pii/cases.json`**: each case has `case_id`, `tenant`, `name`, `email`, `phone`, `cv_text`, `expect`
  (`masked` or `withheld` + `reason`), `absent` (the planted values that must not appear in the output) and `placeholders`
  (minimum count per kind). All values are obviously fake (`@example.vn`, `0900 …`), as the seed rule says.

| Case | Tenant | What it plants | Expect |
| --- | --- | --- | --- |
| CV-PII-01 | CB | Name with diacritics in the header, lone given name in the body | masked |
| CV-PII-02 | CB | Name written without diacritics, upper and lower case | masked |
| CV-PII-03 | CB | Name given-first and middle+given-first | masked |
| CV-PII-04 | CB | Email in the text; the email local part reused as a handle ("Skype: lyminhbinh") | masked |
| CV-PII-05 | CB | Phone, local form `0900000105` | masked |
| CV-PII-06 | CB | Phone, E.164 `+84900000106` | masked |
| CV-PII-07 | CB | Phone, board forms `0900 000 107` and `84-900-000-107` | masked |
| CV-PII-08 | CB | National ID (12 digits) on a labelled line and in running text | masked |
| CV-PII-09 | Silico | GitHub, LinkedIn and personal-site URLs, with and without `https://` | masked |
| CV-PII-10 | CB | Address and hometown lines (street, ward, city) | masked |
| CV-PII-11 | Silico | Labelled birth year, age ("29 tuổi"), gender, honorific before the name | masked |
| CV-PII-12 | CB | Labelled ethnicity, religion, marital status, referee | masked |
| CV-PII-13 | CB **and** Silico | Salary lines: masked for Carbon Bank, kept for Silico (profile check) | masked |
| CV-PII-14 | Silico **and** CB | Work-experience employer lines: masked for Silico, kept for Carbon Bank | masked |
| CV-PII-15 | CB | A lone family name ("…giới thiệu bởi gia đình Dương"): never masked (Q3) and, since Dec 7, never flagged | masked, family name kept |
| **CV-PII-16** | Silico | **Masker miss on purpose:** a phone glued to a label (`SĐT0977000116`, no word boundary, FR-08-04) | **withheld**, `leftover_digits` |
| CV-PII-17 | CB | **Bank-style business amounts, no salary cue:** "quản lý 50 tỷ dư nợ", "doanh số 2.000.000.000 VND" | **masked**, amounts kept |
| **CV-PII-18** | CB | **Masker miss on purpose:** salary in prose with no label, "Hiện nhận 35 triệu/tháng" | **withheld**, `leftover_money` |
| CV-PII-19 | CB | Name stored without diacritics ("Ly Minh Binh"), written with them in the CV (C-08-003b) | masked |
| CV-PII-20 | Silico | Handles: given + family (`huy.lam`), `@lamgiahuy`, `lamgiahuy.dev`, `lamgiahuy98` | masked |
| CV-PII-21 | CB | Phones in brackets (`(0977) 000 121`, landline `(024) 3826 1234`), with non-breaking and zero-width spaces | masked |
| CV-PII-22 | CB | Birth date right after the label, `Sinh ngày`, `Birthday:`, an address on the line after `Địa chỉ:` | masked |
| CV-PII-23 | CB | Must not mask: "Address-space …", "Reference-counted …", "84.000.000.000 VND" | masked, lines kept |
| CV-PII-24 | CB | Email `test@example.vn` and "Wrote a test plan": only the full email is masked | masked, prose kept |
| CV-PII-25 | Silico | Email `data@example.vn` and "data" in prose: only the full email is masked | masked, prose kept |
| CV-PII-26 | Silico | Employers only under a work-experience heading; a bullet and a school with years are kept | masked, lines kept |
| CV-PII-27 | Silico | Employers under "II. QUÁ TRÌNH CÔNG TÁC:" (numbered, upper case, colon) | masked |
| CV-PII-28 | Silico | Employers under "Employment History" | masked |
| CV-PII-29 | CB | Stored "Nguyen Thanh Long", CV header "Nguyễn Thành Long": recovered; every "Long" masked; "Năm 2020" and "Thành tích" kept (a lone middle name is never masked) | masked |
| CV-PII-31 | CB | "Đại học Tôn Đức Thắng" for Tôn Thị Mai | masked, school kept |
| CV-PII-32 | CB | "THPT Trần Phú" and "chi nhánh Trần Hưng Đạo" for Trần Văn Khoa; his own address line on Đường Trần Hưng Đạo | masked, places kept, address line `[ADDRESS]` |
| CV-PII-33 | CB | "đường Nguyễn Huệ" for Nguyễn Minh Huệ: "Huệ" masked as a lone given name → "đường Nguyễn [NAME]" (accepted over-masking) | masked |
| CV-PII-30 | CB | Stored "Nguyen Van Nam", the full name never written: "Nam" masked, "Năm" kept by the masker, so the check holds the CV back | **withheld**, `leftover_name_part` |

## Flows
1. **Masked.** A signed-in recruiter opens a candidate's CV tab and clicks "Blind CV". `GET /candidates/{id}/blind` →
   middleware sets tenant, pod and role → `mask(conn, id, purpose="preview")` reads the candidate under RLS, builds known
   values, masks with the tenant's profile, runs `find_leftovers` → none → emits `cv_masked` → returns `Masked` → the
   page shows the masked text. `200`.
2. **Withheld.** As 1, but `find_leftovers` returns codes → emits `cv_mask_withheld` → returns `Withheld` → the page
   shows the fixed message only. `200`, `data-mask="withheld"`.
3. **Not visible.** Unknown id, another tenant's candidate, or `exec_band_L9` for a recruiter → the CV tab's read check
   finds nothing → `404` with the existing "candidate missing" page; `mask()` isn't called, so no event. (`mask()` itself
   raises `CandidateNotVisible` in the same cases, for callers in rows 09 and 15.)
4. **No session.** No or bad JWT → `401` (existing middleware).
5. **Empty CV.** `cv_text` empty → `Masked` with empty text, all counts 0, one `cv_masked` event; the page says "No CV text."

## API contract
`GET /candidates/{candidate_id}/blind` (HTML; no JSON route, no POST):
- `200` masked: `<section data-mask="masked" data-mask-version="m1" data-placeholders="name:N email:N …">` holding the masked text.
- `200` withheld: `<section data-mask="withheld" data-withheld-reason="leftover_…">` and the fixed message. No CV text.
- `404`: unknown, other tenant, or not visible to the role. `401`: no valid session.
- Access log: `GET /candidates/{candidate_id}/blind <status> <latency_ms>` (route template, no query string).

## Edge cases
| Case | now / later / n/a | Behaviour |
| --- | --- | --- |
| Bad input: `candidate_id` not a UUID | now | `404`, as the profile route |
| Empty CV text | now | Flow 5 |
| Candidate with no name (LinkedIn's malformed rows) | now | Name rules and the name part of the check are skipped; patterns and the other checks still run |
| Name parts under 3 letters (`Lý`, `An`) | now | Masked by the masker (full name; a lone given name when Title-case or ALL CAPS); ignored by the check (FR-08-08). Over-masking accepted: "An ninh" masks for a candidate named An |
| Page header and footer lines ("Trang 1 / Page 1", "Page 2 of 5") | now | Stripped by `mask()` before the masker and the check; the masked text has no page markers |
| A Title-case common word that equals a lone given or middle name ("An ninh" for An, "Quan" for Quân) | now | Masked (over-masking, measured: 16 tokens in 8 fixture CVs). Accepted; a known limit |
| Salary in running text without a label (Carbon Bank) | now | The masker misses it (labels only); the money detector catches it when a cue is near → withheld (CV-PII-18) |
| Business amounts in a bank CV (loan book, sales target) | now | No salary cue near them: shown, not withheld (CV-PII-17) |
| A name written all in lowercase, alone ("binh") | later | **Known limit:** not masked and not flagged (A2). A lowercase full name sequence is still masked |
| A name with the wrong tone mark ("Bính" for "Bình") | later | **Known limit:** neither masked nor flagged; tone-mark *placement* is normalised (A1), a different tone is a different word |
| Old and new tone-mark styles (`Hoà`/`Hòa`) | now | Equal in both the masker and the check (A1); CV-PII-02, 03 |
| A lone family name in the text | now | Left by the masker (Q3), caught by the check → withheld (CV-PII-15). Accepted: fail closed |
| Unicode: NFD text or NFD name | now | Both NFC-normalised before any rule (FR-08-03) |
| The candidate is edited between two views (import merge overwrites `cv_text`, a new email arrives) | now | On-read masking uses the current record and every contact ever seen (D7) |
| Duplicates: same candidate viewed twice | now | Same output and `sha256` (FR-08-07); one event per view |
| Two people at once | n/a | Read-only; no locks |
| Failure: a DB error mid-read | now | The request fails as any other (`500`, no CV text in the body); no event |
| Permissions | now | RLS decides visibility (flow 3). The stub is internal-only in row 08; guests get it in row 09 |
| Money / time | n/a | No cost; no time rule |
| Very long CV | now | The budget (FR-08-14) is measured on the largest fixture and on a 28,078-character long CV (Dec 7); a longer real CV is a known limit until a pilot |
| Third-party names, free-text gender, employers in running text | later | Known limits (INTENT-08 section 8); not caught by the masker or the check |

## Security
- Who sees what: INTENT-08 section 1. Internal visibility unchanged; the stub needs a session and RLS visibility.
- PII: the masked text is never stored, logged, cached or put in an event. Events carry ids, counts and codes only, and
  `tests/pii_scan.py` and row 14's scan must still pass. `find_leftovers` returns codes, never the matched value; no error
  message echoes CV content.
- A `Withheld` result has no text attribute, so no code path can render a half-masked CV; row 15 makes no call for it.
- The stub is a GET with no query parameters; the access log records the route template only.
- No new secret, dependency or service.

## Done when: the exact tests
`tests/test_masking.py`
- `test_fixture_cvs_mask_clean`: every one of the 121 fixture CVs (seeded, or imported in the test through the import core
  where the seed doesn't load a board export), through `mask()` as the HR exec (who sees all of Carbon Bank) and as Pod A: `Masked`, never `Withheld`, and none of that candidate's values from `pii_scan.current_pii`
  in the text. **Any hit fails the run.**
- `test_cv_pii_case[CV-PII-01 … CV-PII-14]`: `Masked`; every `absent` value missing in every form (as entered, folded,
  upper-case); every `placeholders` minimum met.
- `test_cv_pii_masker_miss[CV-PII-15, CV-PII-16]`: `_mask_text` output **still contains** the planted value (the masker
  really misses it) **and** `mask()` returns `Withheld` with the case's reason, the result has no `text`, and one
  `cv_mask_withheld` event is written.
- `test_tenant_profile_salary_and_employers`: CV-PII-13 and 14 under each tenant (D1).
- `test_mask_is_deterministic`: two calls, byte-identical text and equal `sha256`.
- `test_mask_returns_typed_result`: `mask()` returns a `Masked` or a `Withheld`, never a `str`; `Withheld` has no `text`
  attribute (`hasattr(w, "text") is False`, and the dataclass has the single field `reason_code`); `CandidateNotVisible`
  for an unknown id and for `exec_band_L9` as a recruiter.
- `test_tone_mark_styles_and_case`: `Hoà`/`Hòa` and `Thuý`/`Thúy` masked and flagged alike; a lone Title-case or ALL
  CAPS given or middle name masked, a lowercase one left; a lowercase full name sequence masked.
- `test_mask_events_are_counts_and_codes`: properties pass `check_event`; no `absent` value in any `events` row;
  `pii_scan.find_pii` is empty.
- `test_existing_fixtures_unchanged`: SHA-256 of `fixtures/itviec_export.json`, `itviec_export.zip`,
  `topdev_export.csv`, `linkedin_export.csv`, `seed/carbon_bank.json`, `seed/silico.json` equal the pinned values.

`tests/test_leftover_check.py`
- `test_catches_each_kind`: planted name part (with diacritics; without; ALL CAPS; old and new tone style; a lone family
  name), email, plain 9-digit run, spaced, dotted and dashed 10-digit phone, a dotted 12-digit ID, each URL form, money
  with a cue (`VND`, `đ`, `triệu`, `USD`, `$`; a cue after the amount, `/tháng`, and before it) → the right code each.
  `test_ignores` adds: money with `check_money=False`, and business amounts with no cue ("doanh số 2.000.000.000 VND",
  "50 tỷ dư nợ"). `test_ignores`: `năm` against
  `Nam` (A1), a lowercase lone name part (A2), 2-letter parts, 8 digits, `2014 - 2018`.
- `test_fixture_rates`: over the 121 fixture CVs, 0 withheld and over-masked tokens ≤ 16 (the figure measured with
  boilerplate stripping; a rule change that over-masks more fails, to be looked at).
- `test_strips_page_boilerplate`: page markers are gone from the masked text; the stripping is in `masking.mask`, not in
  `_mask_text` or `leftover_check`.
- `test_is_independent`: by AST, `leftover_check.py` imports only the standard library and nothing from `app`;
  `masking.py` imports only `find_leftovers` from it; the two modules share no module-level constant.
- `test_returns_codes_only`: no returned value contains any planted text.

`tests/test_cv_text_paths.py`
- `test_every_route_is_classified`: the set of (method, path) in `app.main.app` and `app.sims.main.app` (FastAPI's own
  docs routes included) equals the keys of `ROUTE_CLASS`. A new route without a class fails, naming it.
- `test_responses_carry_cv_text_only_as_classified`: a planted candidate (CV with a planted name, email, phone and a
  non-personal sentinel phrase), a planted job and a needs-review row with the same CV in `raw`. Every route is called as
  each of the five personas with sample parameters from a table in the test (a route with no sample fails). Sentinel
  absent → no CV text. Sentinel present → `RAW_INTERNAL` only if the route is classed so; `MASKED` only if no planted
  value is present; `NONE` routes must never contain it.
- `test_masked_routes_return_mask_output`: each `MASKED` response contains exactly `mask()`'s text for that candidate.
- `test_cv_text_read_only_in_allowlisted_files`: `cv_text` (and the board keys `cv_text` and `Summary`) appear in
  `app/` only in `app/core/masking.py`, `app/core/pool.py`, `app/adapters/inbound/boards.py`, `app/web/imports.py`,
  `app/seed.py`, `app/web/templates/candidate.html`.
- `test_only_masking_calls_private_rules`: `_mask_text` and `_known_values` are referenced only in `masking.py` and tests.

Expected classes today (the crawl confirms them in C-08-001; any difference is a STOP, not an edit to the table):
`RAW_INTERNAL`: `GET /candidates/{candidate_id}` (CV tab), `GET /imports/{job_id}` (review rows show raw fields cut to 200
characters), `POST /imports/{job_id}/rows/{row_id}/fix` and `…/discard` (re-render that row). `MASKED`:
`GET /candidates/{candidate_id}/blind`. `NONE`: every other route of the app and the sims (search results,
`/events/recent`, `/impact`, the REST API, the simulators, FastAPI's docs routes, and the rest). There is no export route and no search snippet today;
the guest view stub is the one `MASKED` route.

`tests/test_blind_cv_route.py`
- `test_same_read_check_as_cv_tab`: for every persona × (own candidate, another pod's submitted candidate, another tenant's
  candidate, `exec_band_L9`, unknown id), the blind route's status equals the CV tab's status.
- `test_other_tenant_gets_404`: another tenant's candidate → `404` on both the CV tab and the blind route.
- `401` without a session; `404` for an unknown id and `exec_band_L9` as the recruiter; `200` for `exec_band_L9` as the HR exec; a withheld case shows only the fixed message and `data-mask="withheld"`;
  the access log line is the route template.

Also: `tests/test_no_core_branching.py`, `tests/pii_scan.py` via `test_zz_no_pii_in_events.py`, and the full suite,
reported as `N failed, M passed`.

## Done when: `scripts/proof_08.sh`
Real calls against the running stack, same shape as `proof_07.sh` (`check`, `sql`, `login`; resets before and after;
prints codes, counts and PASS/FAIL only, never a planted value):
1. Reset; log in as Carbon Bank recruiter, HR exec, Pod A, Pod B.
2. Build a TopDev CSV from `fixtures/cv_pii/cases.json` in a temp dir and import it through `POST /v1/candidates/import`
   (`202`), once as the Carbon Bank recruiter and once as Pod A; wait for both jobs to finish.
3. For every case under its tenant: `GET /candidates/{id}/blind` → `200`; `data-mask` as expected; the number of `absent`
   values found in the HTML is 0 (computed by a Python helper reading `cases.json`); each expected placeholder count met.
4. Access: no cookie → `401`; Pod A's candidate as the Carbon Bank recruiter → `404`; `exec_band_L9` as the recruiter
   → `404`, as the HR exec → `200`.
5. Events: one `cv_masked` or `cv_mask_withheld` per view; their property keys are only the allowed ones (SQL over
   `jsonb_object_keys`); planted values in `events` = 0.
6. **Latency:** 40 views of the candidate with the longest `cv_text`; nearest-rank p95 of their `cv_masked.latency_ms`
   (SQL) ≤ 50. **6b.** The long CV (`cv_pii_board.py --tenant carbon_bank --long`) imported through
   `POST /v1/candidates/import` as the Carbon Bank recruiter (`202`); 40 blind views, each `200` and masked; its planted
   name, email and phone (two forms) absent; 40 `cv_masked` events, nearest-rank p95 ≤ 50.
7. Logs: `docker compose logs` through `tests/scan_logs.py` → 0 hits; the access log has `/candidates/{candidate_id}/blind`.
8. The six existing fixture files' SHA-256 equal the pinned values.
9. Reset.

It ends with exactly these lines, like proof_07:
```
PROOF-08: <N> PASS / <M> FAIL
PROOF-08 live checks: ALL PASS          (or: PROOF-08 live checks: <M> FAILED)
```
and exits non-zero if `M > 0`. `N` is fixed when C-08-001 writes the script and quoted in the PROOF log. Because row 08
changes templates (`candidate.html`, new `blind_cv.html`), PROOF also reruns `proof_01`, `02`, `03`, `05`, `06` and
`07` **unchanged**, each quoted with its own `PROOF-0N: N PASS / M FAIL` line, plus the full pytest `N failed, M passed` line.

## Acceptance checks
| AC | Check (verifiable from outside) | ← FR |
| --- | --- | --- |
| AC-08-01 | Every route and partial is classified; none returns CV text outside its class; the stub returns exactly `mask()`'s text (`test_cv_text_paths.py`) | FR-08-01, FR-08-10, FR-08-12 |
| AC-08-02 | All 121 existing fixture CVs mask clean, with 0 leftover values (`test_fixture_cvs_mask_clean`); their files are unchanged | FR-08-02 to 08-07, FR-08-13 |
| AC-08-03 | CV-PII-01 to 14: every planted value gone, every placeholder present, in tests and live (proof_08 step 3) | FR-08-03 to 08-06 |
| AC-08-04 | Salary masked for Carbon Bank only, employers for Silico only (CV-PII-13, 14) | FR-08-06 |
| AC-08-05 | CV-PII-15 and 16: the masker leaves the value, and the page is withheld with the fixed message and its reason code, in tests and live | FR-08-08, FR-08-09 |
| AC-08-06 | The leftover check is independent (AST test) and catches each kind on planted values | FR-08-08 |
| AC-08-07 | Same input → byte-identical output and `sha256` | FR-08-07 |
| AC-08-08 | `401` with no session; `404` for another tenant, an unknown id and `exec_band_L9` as a recruiter | FR-08-10 |
| AC-08-09 | `cv_masked` / `cv_mask_withheld` carry only allowed keys; planted values in `events` = 0; the PII scan passes; logs carry no planted value and only the route template | FR-08-11 |
| AC-08-10 | p95 `cv_masked.latency_ms` ≤ 50 ms over 40 views of the largest fixture CV (proof_08 step 6) and of the long CV (step 6b); no function in `masking.py` or `leftover_check.py` is cached and no module-level value holds a string from a call after `mask()` returns (`test_nothing_outlives_mask`) | FR-08-14 |
| AC-08-12 | `mask()` returns only `Masked` or `Withheld`; `Withheld` has no `text` attribute; `CandidateNotVisible` when the caller can't read the candidate | FR-08-01, FR-08-09 |
| AC-08-13 | The blind route's visibility equals the CV tab's for every persona and candidate kind; another tenant's candidate → `404` | FR-08-10 |
| AC-08-11 | `proof_01`, `02`, `03`, `05`, `06`, `07` pass unchanged; the full suite passes; `test_no_core_branching.py` passes | FR-08-15, FR-08-06 |

## Known limits added at SPEC (Dec 7)
- A name misspelled with the wrong tone mark (`Bính` for `Bình`) is neither masked nor flagged.
- A name written in lowercase on its own (`binh`) is neither masked nor flagged; only a full lowercase sequence is.
- Over-masking of lone name parts that are also common words: "An ninh" (security) for a candidate named An, "Quan" for
  one named Quân. Measured: 16 tokens in 8 of 121 fixture CVs.
- **Salary given with no cue word at all** (e.g. "35tr" on its own) relies on luck: the masker masks labelled lines only,
  and the check needs a cue nearby.
- **A business amount phrased like pay** ("doanh số … /tháng", "expected revenue 2 tỷ") can be held back by mistake.
- **H-D6 stays projected** until real bank CVs exist: the "withheld ≤ 5%" target can't be measured on fixtures.
- **A name stored without diacritics whose accented full name never appears in the CV** (Hoang, Dec 7): a capitalised
  accented word that folds to a name part ("Bình" alone, or "Năm" for Nam) is left by the masker and flagged by the
  check, so the CV is held back (CV-PII-30). Measured: with every stored name stripped of diacritics, 0 of the 121 are
  held back (their header writes the full name, which is recovered).
- **A candidate known by a middle name alone** (Hoang, Dec 7): a lone middle name is neither masked nor flagged, so
  "Thành will lead" for Nguyễn Thành Long stays visible. Middle names are masked only in a name sequence.
- **Employers under a heading the masker doesn't know stay visible** (Hoang, Dec 7). Known: Kinh nghiệm, Kinh nghiệm làm việc,
  Quá trình công tác, Quá trình làm việc, Lịch sử công tác, Experience, Work / Professional Experience, Employment / Work /
  Career History, compared without numbering, bullets, a trailing colon, diacritics or case. This fails open on purpose:
  employers are a client preference (SI-F5), not personal data, and the check can't see them.
- **The check can't see employer names, referee lines or unlabelled addresses**: those rely on the masker only. Labelled
  addresses, birth dates, gender, ethnicity, religion and marital status are caught by the label detector (C-08-002).
  Measured: the check alone catches 16 of the 18 planted items (not 14, employers; not 17, which plants nothing for it).
- **The label detector reads only label lines** (start of line, then a separator), so a label written in prose with
  no separator ("Địa chỉ 12 Lê Lợi") is left to the masker.

## Human checks (browser)
To go into PLAN-08's Human checks section with blank `Result:` lines:
- As the Carbon Bank recruiter, open a candidate's CV tab, click "Blind CV", and see placeholders and no name or contacts.
- As Pod A, open an imported CV-PII-16 candidate's blind CV and see only the "couldn't be masked safely" message.

## Change log
| Date | Change | By |
| --- | --- | --- |
| Dec 7 | Approved with A1 (plus tone-mark normalisation), A2 replaced (Title-case or ALL CAPS for lone name parts), A3; typed result; same read check as the CV tab | Hoang |
| Dec 7 | **Removed "another pod gets 404".** Option (a): the blind route uses exactly the CV tab's read check; the test is parity for every persona plus `404` for another tenant | Hoang |
| Dec 7 | `mask()` strips page boilerplate before the masker and the check; over-masking re-measured (64 → 16 tokens) and `test_fixture_rates`' threshold set to 16 | Hoang |
| Dec 7 | The check gains URL and money detectors (money only when the profile masks salary); the check alone now catches 13 of 16 planted items | Hoang |
| Dec 7 | Money detector narrowed to amounts near a salary cue (cue list in `leftover_check.py`); a grouped number next to a currency is skipped by the digit rule; `tỷ` added; CV-PII-17 (business amounts, shown) and CV-PII-18 (salary in prose, withheld) added; three known limits added. Re-measured: 121 fixtures unchanged (0 withheld, 16 over-masked); 18 of 18 cases as expected; the check alone catches 14 of 18 | Hoang (after a side-agent note) |
| Dec 7 | C-08-002: the check gains a label detector (`leftover_label`, its own label list) and `test_check_alone_on_planted_items` pins 16 of 18; `test_cv_text_paths.py` pins the routes the walk must find (CV tab, review rows, every htmx partial, the `include_in_schema=False` docs routes; 33 app and 14 sims routes at least). The label rule was tightened the same day to label lines only, with prose cases that must not fire for every detector. 121 fixtures: still 0 withheld (stand-in masker + the real check) | Hoang |
| Dec 7 | C-08-003: the real masker. Its labelled-line rules accept `label / gloss: value` in their own regex. Measured on the 121: 0 withheld, 16 over-masked tokens (`An` 12 in "An ninh Mạng", `Quan` 4 in "Quan hệ Khách hàng"); 18 of 18 cases as expected; two processes with different hash seeds give the same SHA-256 over all 139 outputs | Hoang |
| Dec 7 | C-08-003b (review of C-08-003): cases CV-PII-19…26, tests first. Masker and check: a name stored with no diacritics matches the folded word (whole name, not per part: a plain part such as "Thanh" would otherwise match "Thành tích" in 96 fixture CVs); handles from given + family; `mask()` normalises spaces and zero-width characters first; brackets in phones; `Sinh ngày`, `Birthday`, a birth label followed by a date, a label that ends its line (next line is the value); a dash separates only after a space; a phone followed by a currency is skipped; the part before `@` is a word only with `. _ -`, a digit or a name part; employers only in the work-experience section and never on a bullet; the check skips IPv4 and date ranges. Over-masking is counted per tenant and placeholder kind: only Carbon Bank `[NAME]` 16 (An 12, Quan 4), every other kind 0 (Silico's 40 employer lines all masked, no other `[EMPLOYER]`). 121: 0 withheld. Check alone: 21 of 26 | Hoang |
| Dec 7 | Accent rule replaced (Hoang, after a side-agent note: whole-name folding masked "Thành tích" and "Năm"): for a name stored without diacritics, the masker and the check each recover the CV's accented writing of the full name (the check from `source_text`, the pre-mask text, in its own code) and then match as for an accented name. Without it, the full sequence matches folded and a lone part matches only an unaccented word (masker); the check folds, so the CV is held back. CV-PII-29, 30. Over-masking with plain stored names: identical to the normal run (CB `[NAME]` 16, An 12, Quan 4), 0 withheld | Hoang |
| Dec 7 | C-08-004: `mask(conn, candidate_id, *, purpose, profile)` (the profile is passed in by the web layer: `app/core/` never reads `app.config`); `Withheld("mask_error")` when the masker or the check raises | Hoang |
| Dec 7 | FR-08-03 changed (Hoang, decision on CV-PII-29): a lone middle name is never masked, and the check doesn't flag it; middle + given (either order) and the full name are sequences. CV-PII-29 keeps "Thành tích". Confirmed by tests: `source_text` only recovers the name (every flag comes from the masked text); the web layer derives the profile from the candidate's tenant, not the request (`test_profile_comes_from_the_tenant_not_the_request`, passes with C-08-005). Over-masking unchanged in both runs | Hoang |
| Dec 7 | The check no longer flags a lone family name (Hoang, after a side-agent note: "Đại học Tôn Đức Thắng", "THPT Trần Phú", "đường Nguyễn Huệ" held back real CVs), matching FR-08-03. A family name is still flagged inside a name sequence: the full name in its three orders, and family + given either way, in any case. Alone, only the given name is flagged (Title-case or ALL CAPS). CV-PII-15 is now Masked; CV-PII-31…33 added. Masker misses the check still withholds: 16, 18 (and 30). 121: 0 withheld; check alone 24 of 33; over-masking unchanged in both runs | Hoang |
| Dec 7 | Latency on a long CV (Hoang): `cv_pii_board.py --long` (28,078 characters) measured p95 72.97 ms, almost all in name matching re-folding every word per name part. `lru_cache` rejected (its keys would be CV words, names included, kept in process memory across requests and tenants, and after a row-14 erasure). Instead `masking.py` and `leftover_check.py` each fold every distinct word and name part once per call into a dict local to that call (`_forms` / `_keys`), sharing no code; output byte-identical (SHA-256 over 620 mask + check outputs unchanged). `test_nothing_outlives_mask` added (fails with an `lru_cache`, a module-level dict or a mutable default planted). proof_08 step 6b: long CV n=40 p95 42.69 ms, the largest fixture (2,666 characters) p95 4.4 ms (PROOF run: 39.28 ms and 4.19 ms). Both ≤ 50 ms, so the budget stays 50 ms and now covers the long CV too (FR-08-14, AC-08-10) | Hoang |
