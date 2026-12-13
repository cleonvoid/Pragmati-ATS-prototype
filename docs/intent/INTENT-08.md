# INTENT-08: Blind CV and Carbon Bank masking

**Status:** Approved (Dec 7, Hoang, with the answers and changes below)  <!-- Draft → Approved → Building (C-08-00X) → Proof → Done -->
**Roadmap row:** 08 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** SI-F5 (CV anonymization), CB-F5 (shortlist review
with unredacted PDFs) · ROADMAP-02 Parked CL-14 · enables rows 09 (guest links) and 15 (model calls, [ADR-2026-002](../adr/ADR-2026-002.md))
**Mode:** full workflow, Opus (personal data). **Branch:** `feat/08-blind-cv` off `full-app`.

## Problem
- **PRB-08-01 (Silico, SI-F5):** for each shortlist, a recruiter strips personal data and employer names from 5–8
  finalist CVs by hand into Silico's blind client template: 20–40 min per CV, **5.5 h per batch**, against Mai Truong's
  < 4 h SLA. Leadership banned public ChatGPT, which recruiters used to do it. Nothing checks the result before it goes
  out ("zero automated PII-scan check"), and leftover phone numbers and GitHub URLs leak. The clinic (CL-14) adds that
  Silico decides this so clients can't contact candidates directly, and a leak means a client process and discipline.
  Volume: only CVs going to clients, about 10–20 a day.
- **PRB-08-02 (Carbon Bank, CB-F5):** the Risk Committee and branch reviewers can't open Pragmati's share link (HTTP 403),
  so the recruiter emails **unredacted PDFs with CCCD, phone and salary** to dozens of inboxes: Decree 13 exposure, no
  revocation and no version control.
- **PRB-08-03 (both, enabling):** no text can leave the system for a guest (row 09) or a model (row 15) until there is a
  masked version that is checked, so both rows are blocked on this one.

## Who it's for
- A Silico pod recruiter who has picked finalists and needs a blind CV for the client today.
- A Carbon Bank recruiter preparing a shortlist that people outside HR (branch managers, the Risk Committee) will review.
- Indirectly: the guest reviewer (row 09) and the model call (row 15), who must only ever get the masked version.

## Outcome
- **OUT-08-01 (← PRB-08-01):** one function, `mask()`, gives a masked CV in well under a second (budget: p95 ≤ 50 ms), with
  every replaced item shown as a typed placeholder. An automated leftover check, written separately from the masker,
  runs on every masked CV, and a CV that fails it is **never shown**.
- **OUT-08-02 (← PRB-08-02):** Carbon Bank gets a reviewer copy with contacts, national ID and salary masked, so nothing
  raw needs to leave the ATS (sharing it is row 09).
- **OUT-08-03 (← PRB-08-03):** one entry point, `mask()`, that rows 09 and 15 must use. A test enumerates every route and
  partial and fails if any of them can return CV text without going through it, except the internal views that show the
  raw CV today by design.

## What "better" looks like
- **0 leftover direct identifiers** across every fixture CV and an adversarial fixture set, checked on every test run;
  the run fails on any hit.
- Every masking and every withheld result is an event with ids, counts and codes only. The PII scan stays at 0.
- `mask()` plus the leftover check: **p95 ≤ 50 ms on the largest fixture CV**, measured in proof_08.
- The 5.5 h → 15 min claim needs a guest link to end the clock, so it is measured in row 09 (see 9).

---

## 1. Who sees what
**Masked by default applies only to guests and model calls** (Hoang, Dec 7: Q4, Q9). Internal roles keep exactly the
visibility they have today, and proofs 01–07 stay green unchanged. The masked view is produced in the service layer
(`app/core/masking.py`, `mask()`) from a query that runs under the caller's RLS. Templates only ever get `mask()`'s
result; no masking or hiding is decided in a template.

| Who | Candidate profile, CV tab; import review rows | Masked CV (`mask()`) | `exec_band_L9` candidate |
| --- | --- | --- | --- |
| **Recruiter** (Carbon Bank `cb-ta`; a Silico pod recruiter) | Unmasked, **unchanged** | Can open the guest view stub to see exactly what a guest will get | Not visible at all (RLS, unchanged) |
| **HR exec** (Carbon Bank) | Unmasked, **unchanged** | Same as recruiter | Visible, as today |
| **Other pod** (Silico, same tenant) | Unmasked, **unchanged** (shared pool, SI-F3; Q4: no change) | Same as recruiter (a masked CV is the same for every pod) | n/a |
| **Guest reviewer** (row 09; this includes Carbon Bank's branch managers and Risk Committee, Q9) | **Never** | **Masked only**, and only for the candidates on their shortlist | **Never** |
| **Model call** (row 15) | **Never** | **Masked only**, and only for a candidate the requesting user can see | **Never** sent for a viewer who can't see it |
| **Event console** (anyone) | ids only, redacted per viewer as today | ids, counts, codes | shows `hidden` (unchanged) |

There is no reveal in row 08: internal users already have the raw CV tab, and guests and models must never get one.

## 2. What gets masked
Two lists. "Brief" says what the case asks for; "Proposed" is what I suggest. Where the brief is silent, it says so.

**(a) Direct identifiers**

| Item | Brief | Proposed | Placeholder |
| --- | --- | --- | --- |
| Name | SI-F5: "strip PII"; CL-14: name. CB-F5 implied ("PII-masked guest view") | Mask the full name and a lone given name (Q3); never a lone family name (Q3). See 4 | `[NAME]` |
| Email | SI-F5 "contact details" (CL-14) | Mask every email (known values and the pattern) | `[EMAIL]` |
| Phone, all forms | SI-F5: "residual phone strings leak"; CB-F5: "phone raw" | Mask every known phone in every form `tests/pii_scan.py` knows, plus VN and `+`-country-code patterns | `[PHONE]` |
| National ID | SI-F5: CVs contain CCCD; CB-F5: "CCCD raw" | Mask known IDs (Carbon Bank hires) and any 12-digit CCCD or 9-digit CMND run | `[NATIONAL_ID]` |
| Profile URLs | SI-F5: GitHub URLs leak; CL-14: GitHub | Mask every URL and bare profile handle (`github.com/…`, `linkedin.com/in/…`, `gitlab`, `facebook`, personal sites) | `[URL]` |
| Address | **Silent** | Mask labeled address and hometown lines (`Địa chỉ`, `Address`, `Quê quán`, `Hometown`) and street patterns. including the city (decided by default) | `[ADDRESS]` |
| Employer names | **SI-F5 requires it** ("strip PII/employers into Silico's blind client template"). **Not in your list**; flagged | Silico only (tenant config): mask the employer on work-experience lines | `[EMPLOYER]` |
| Salary | **CB-F5 names it** ("CCCD, phone and salary raw"). **Not in your list**; flagged | Carbon Bank only (tenant config): mask current and expected salary figures on labeled lines. masked for guests (decided by default) | `[SALARY]` |

**(b) Attributes that reveal age, gender or ethnicity.** **The brief is silent on all of them.** It cites Decree 13 and
GDPR but lists no fields, and its only bias point is about blind scorecards (CB-F7). My proposal is to mask them
anyway: a blind CV that still says "Nữ, 1992" isn't blind.

| Item | Brief | Proposed | Placeholder |
| --- | --- | --- | --- |
| Birth date or year | Silent | Mask labeled lines (`Ngày sinh`, `Năm sinh`, `Date of birth`, `DOB`) | `[BIRTH_DATE]` |
| Age | Silent | Mask labeled age and "N tuổi" / "N years old" | `[AGE]` |
| Gender words | Silent | Mask labeled gender lines (`Giới tính`, `Gender`) and honorifics next to a name (`Anh/Chị/Ông/Bà`, `Mr/Ms/Mrs`). Free-text pronouns are a known limit (see 8) | `[GENDER]` |
| Ethnicity, religion | Silent | Mask labeled lines (`Dân tộc`, `Tôn giáo`, `Ethnicity`, `Religion`); common on VN CVs | `[ETHNICITY]`, `[RELIGION]` |
| Marital status | Silent | Mask labeled lines (`Tình trạng hôn nhân`, `Marital status`) | `[MARITAL_STATUS]` |
| Photo | Silent | n/a today: CVs are text only (real PDF parsing stays parked). When PDFs come, a photo is dropped, never masked in place | `[PHOTO]` |
| Graduation year | Silent; reveals age roughly | Kept (decided by default, SPEC-08): years of experience already says as much, and reviewers use it | — |

**What the fixtures hold today (checked Dec 7):** the 121 CV texts in `fixtures/` (the three board exports and both
seed files) carry exactly one direct identifier, the name on the `Họ tên / Name:` line, and employers as
`Test Co. No. N`. None of them has an email, phone, URL, national ID, address, birth date, gender, salary or referee.
**A leftover check over today's fixtures alone would pass without testing anything.** So (Q1, Hoang) the 121 stay
unchanged, because proofs 01–07 depend on them, and a new set `fixtures/cv_pii/` (about 15 CVs) carries every kind
above, including cases the masker misses on purpose.

## 3. Where masking happens: stored copy or on every read

| | **A. Stored masked copy** (a `masked_cvs` row per candidate and tenant profile) | **B. Mask on every read** |
| --- | --- | --- |
| Edits to the candidate | The copy goes stale whenever `cv_text`, the name or a contact changes (an import merge overwrites `cv_text`; a new email is added). It must be invalidated in the same transaction as every write that touches those fields. **A missed invalidation is a leak**, because the copy was masked with an older set of known values | Always current: every view uses the latest record and every contact ever seen |
| Row 15's cache (hash of the masked document) | Hash the stored text | Works the same way, because masking is deterministic: the same input gives the same text and the same SHA-256. A new rule version changes the hash, which is a correct cache miss |
| Fail-closed check | Runs once at write; the stored result can go stale with the copy | Runs on every view, against current known values |
| Row 14 erasure | One more table holding personal data (a masked CV is pseudonymized, not anonymous) for erasure to cover | Nothing extra to erase |
| Audit "what did the reviewer see" (CB-F5 version control) | The copy is a snapshot | Record the masked text's SHA-256 and rule version in the event (row 09 can store a snapshot if it needs one) |
| Cost | A table, a migration, invalidation on 3+ write paths | A regex pass over ≤ 9 pages per view; volume is 10–20 a day |

**Recommendation: B, mask on every read.** It can't go stale, it adds no new store of personal data, and it is plainer
code for Hoang to explain. Row 15's cache and row 09's audit both key on the masked text's hash plus the rule version.

## 4. Method: rule-based and deterministic
- **The candidate's own known values first:** the name from `candidates` and every `candidate_sources` row; every email and
  phone ever seen (all forms, as `tests/pii_scan.py` builds them); the national ID if a hire has one.
- **Name variants:** with and without diacritics (`Lý Minh Bình` / `Ly Minh Binh`, with `đ` → `d` handled by hand,
  since Unicode decomposition doesn't split it); both orders (family name first, and given name first:
  `Bình Lý`, `Minh Bình Lý`); upper, lower and title case; and the name tokens found in the email local part
  (`test.ly.minh.binh` → `lyminhbinh`, `binh.ly`), so a matching handle elsewhere is caught too.
- **A lone given name** is masked as a whole word, case-insensitive, with and without diacritics; over-masking is
  accepted (an "An" masks the English "an"). **A lone family name is never masked** (Q3). Lone middle names: SPEC-08 A2.
- **Then patterns:** emails, VN phones (`0…`, `+84…`, `84-…`, spaced), `+`-country-code numbers, 12- and 9-digit ID runs,
  URLs and profile handles, labeled lines (address, birth date, gender, ethnicity, religion, marital status, salary,
  referee), and tenant-specific rules (employers for Silico, salary for Carbon Bank) chosen by a **masking profile in
  `app/config/tenants.py`**, not by branching in `app/core/`.
- **Typed placeholders:** `[NAME]`, `[EMAIL]`, `[PHONE]`, `[NATIONAL_ID]`, `[URL]`, `[ADDRESS]`, `[EMPLOYER]`,
  `[SALARY]`, `[BIRTH_DATE]`, `[AGE]`, `[GENDER]`, `[ETHNICITY]`, `[RELIGION]`, `[MARITAL_STATUS]`, `[REFEREE]`.
- **One entry point:** `mask()` is the only function a route, a partial, an adapter or a later row may call to get CV
  text for anyone but an internal viewer. The rule functions behind it are private to `app/core/masking.py`.
- **Determinism:** same CV text + same known values + same profile + same rule version → byte-identical output. No
  randomness, no counters that depend on order of calls, no model. A `MASK_RULES_VERSION` constant is part of the
  output's identity.

## 5. Fail closed
- After masking, a **leftover check** runs on the masked text. **It is independent of the masker:** separate code
  (`app/core/leftover_check.py`, standard library only), no import from the masker and no shared rule list. It folds
  diacritics, lower-cases, then flags any name part of 3+ letters, any email, and any run of 9+ digits (SPEC-08 states
  the exact rule, and two amendments it needs). One hit is enough.
- **It must catch at least one case the masker misses.** `fixtures/cv_pii/` plants such cases on purpose, and a test shows
  that the masker leaves the value in **and** that `mask()` withholds the CV.
- On a hit the masked view is **withheld**. The user sees a clear message ("This CV couldn't be masked safely, so it
  isn't shown. Nothing was shared."), and a `cv_mask_withheld` event is written. The half-masked text is never rendered,
  returned, cached or sent, to anyone: the withheld result carries no text at all, so a caller can't show it by mistake.
- The same check is the test: it runs over every fixture CV (the 121 and `fixtures/cv_pii/`) and **fails the test run**
  on any unexpected hit.

## 6. Unmasking
**Cut from row 08** (Hoang, Dec 7). Internal roles keep the raw CV they see today, and guests and model calls never
unmask. Reveal returns if an internal masked view is added (see 8).

## 7. Events
New entries in the `ALLOWED` map of `app/core/events.py`, ids, counts and codes only:
- `cv_masked`: `candidate_id`, a count per placeholder kind (`COUNT`), `rules_version` (code), `latency_ms`.
- `cv_mask_withheld`: `candidate_id`, `reason` from a fixed list (`leftover_name`, `leftover_email`, `leftover_phone`,
  `leftover_national_id`, `leftover_url`), `hits` (count). Never the leftover value.
- The PII scan (`tests/pii_scan.py`) and row 14's events scan must still pass. The event console redacts `candidate_id`
  per viewer as today.

## 8. Known limits (stated honestly)
- **Third-party names** (referees, managers, colleagues, client contacts) aren't in the candidate record, so known
  values can't find them, and **the leftover check can't see them either**: fail-closed doesn't cover them. Only
  labeled lines (`Người tham chiếu`, `Referee`, `Reference`) are masked.
- **Free text only.** Real PDF parsing stays parked, so headers, footers, text inside images and photos in real PDFs
  (SI-F5: "missed headers") are untested. The CV is whatever text the board export carries.
- **No NER.** The deck mentions "regex/NER"; this is rules only (NER would need a model or a new dependency). A name
  written in a form we don't generate (a nickname, an English name like "Ben", a typo) is missed by known values.
- **Free-text gender** (pronouns, gendered nouns in Vietnamese) is not masked outside labeled lines and honorifics
  next to a name.
- **Employers in running text** (Silico) are masked only on work-experience lines; a mention in a project description
  is a leak the check can't see.
- **Pseudonymized, not anonymous.** Skills, years, unusual projects and awards can still point to a person. A masked CV
  stays personal data under Decree 13 and GDPR; it limits contact and bias, it doesn't make the data free to share.
- **Reveal returns if an internal masked view is added.** Row 08 has none, so it has no reveal and no reveal event.
- **Over-masking:** a 12-digit run that isn't an ID, or a common word that equals a name part, gets masked. That's the
  safe side and is accepted.

## 9. Hypotheses (Artifact 11 style)

| ID | Hypothesis | Owner | Measure | Pass | Fail → what we iterate next |
| --- | --- | --- | --- | --- | --- |
| H-D6 (**projected**: there are no real CVs, so only the test half is measured now) | No personal data leaves in a blind CV | CISO Hoang Le; Silico leadership | Automated leftover check on the 121 fixtures + `fixtures/cv_pii/` (every test run); on a pilot, `cv_mask_withheld` ÷ (`cv_masked` + `cv_mask_withheld`) on real CVs | 0 unexpected leftovers in tests; 0 masked views shown with a hit; **projected:** withheld ≤ 5% of real views | Withheld > 5%: the rules miss common real formats, so collect the reason codes and add rules. Any leak: kill switch on `mask()`'s callers; rows 09 and 15 stay blocked |
| H-P1 (budget) | Masking is fast enough to run on every read | Hoang | `cv_masked.latency_ms` (`mask()` + leftover check, no HTTP or DB time) over 40 views of the largest fixture CV, proof_08 | p95 ≤ 50 ms | Profile the rules; precompile once per process; only then consider a stored copy |

H-R7 (recruiter time, 5.5 h → 15 min for 8 CVs) moves to row 09: its clock ends when the guest link is sent, and that
event exists only there. H-R8 (reveal rate) is cut with reveal.

## 10. Questions: answered or defaulted
Answered by Hoang (Dec 7): **Q1** new `fixtures/cv_pii/`, the 121 untouched · **Q3** mask a lone given name, never a
lone family name · **Q4** no change to internal visibility · **Q9** Carbon Bank reviewers are guests only (row 09) ·
reveal and H-R8 cut. Q2, Q5, Q6, Q7, Q10 and Q11 take my recommendation and are listed in SPEC-08 under "Decided by
default (Hoang may override)"; Q8 fell away with reveal.

## Out
- Sharing the masked CV with anyone outside (row 09) and sending it to a model (row 15).
- Real PDF parsing, PDF output files, photos (parked; ADR-2026-002 keeps them out).
- NER or any model-based detection.
- Changing who can see the unmasked profile or the review rows (Q4: no change).
- Reveal, and any internal masked mode.
- Masking anything in `events`, logs or the outbox: they already hold no personal data (PII scan, row 14).
