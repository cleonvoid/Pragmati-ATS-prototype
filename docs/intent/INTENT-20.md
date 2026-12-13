# INTENT-20: Demo cases pack + names on the run page

**Status:** Approved (Dec 12, Hoang, with SPEC STOP changes 1 and 4)  <!-- Draft → Approved → Building (C-NN-00X) → Proof → Done -->
**Roadmap row:** 20 ([ROADMAP-03](../roadmap/ROADMAP-03.md)) · **Serves:** demo readiness · Data Room v2.0 §5.4 ([pragmati_clean_data_room_update_v2_0.md](../clinic/pragmati_clean_data_room_update_v2_0.md)) · SPEC-15 FR-15-19 (run page)
**Size & mode:** Feature (personal data + seed), **fast lane** (INTENT + SPEC in one STOP; PLAN and PROOF keep their own STOPs). **Opus** for the loader, the run-page query and the PII checks; Sonnet for the CV texts and the HOW-TO. **Branch:** `feat/20-demo-pack` from `full-app`.

## Problem
- **PRB-20-01 (the seed doesn't look like real hiring):** every seeded CV is the same generated template ("Test Co. No. 42", "Internal project no. 16", about 1.5–2k characters). On camera, screening those CVs shows nothing the Data Room asks a squad to prove: no long CV read in full with quotes from past its first 4,096 characters (page 3 or later), no criterion a candidate clearly misses (so "Missing signals" stays empty), no footer phone or GitHub URL for the masker to catch. The jury sees placeholder data, not a recruiter's day.
- **PRB-20-02 (the run page hides who was screened):** the screening run page labels every result "Candidate 1", "Candidate 2"…. A recruiter who may already read those names on Pool and Candidate has to click through each card to learn who it is. Nothing requires this: masking applies to what goes to the model, not to the recruiter's own page.

## Who it's for
- **The FDE / demo operator** recording the walkthrough or presenting live (local demo mode and the hosted demo).
- **Carbon Bank and Silico recruiters** (in the demo) reading a screening run.

## Outcome
- **OUT-20-01 (← PRB-20-01):** an opt-in pack of realistic cases per tenant, loaded on purpose for demos and never by proofs or the plain seed, that makes each Data Room §5.4 point show up through the real code paths: long multi-page CVs, criteria some CVs miss, a planted disguised email and a planted injection, and a Go/K8s engineer active in two Silico pods. Every score and quote comes from the scorer the stack is running, never from the pack.
- **OUT-20-02 (← PRB-20-02):** the run page names each result's candidate for viewers whose RLS already lets them read that candidate. The model still sees masked text only.

## What "better" looks like
- After `scripts/fullapp_mode.sh demo`, starting a run over the pack shows the Carbon Bank Credit Director CV (about 11,000 characters) read in full, its ingest badge showing the full character count and a cited quote starting after character 4,096 (page 3 or later), the same for the Silico Java Architect CV (about 14,000), Missing signals on at least one card, one "Not screened: personal data left…" and one "possible instructions in CV" badge, each card headed by a Vietnamese name.
- The plain seed, the proofs and their counts are unchanged: 57 / 58 visible, 42 / 21 / 2, every proof 0 FAIL.
- Seeded names appear on the run page and in **0** model requests, events or logs (tests).

## Out
- Data Room §5.4 items that need a capability this app doesn't have or that another row owns: the scanned-image teller PDF (OCR; real PDF parsing is parked), the salary edit after Risk sign-off (a requisition/offer change, not data), the `agency-intake@silico.vn` duplicate submission (no agency source exists; adding one is a data-model change), and a Codility badge as a structured field (it appears only as CV text that a criterion can miss).
- Anything already seeded: the payroll-lock toggle, the `exec_band_L9` candidate, the bench roll-offs, the reserved showcase cases.
- Any score, band or quote written by hand. (The hosted demo starts one run per tenant through the normal path; see SPEC-20 Decision 1.)
- A way to unload the pack: `python -m app.seed --reset` is the way back (no hand-deleting demo rows).
- Names anywhere a guest, the model, an event or a log can see them. Row 21's controls.
