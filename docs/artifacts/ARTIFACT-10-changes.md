# Artifact 10: changes for the next PDF build

Artifact 10 (`Artifact-10-Prototype-HoangVo.pdf`) has no source file in the repo, so its changes are kept here as text,
to apply when the PDF is rebuilt. Every number comes from the source named next to it. Decided with Hoang, Dec 7.

## 1. Stakes (page 1, under the intro)
> At stake: Carbon Bank, a $285K annual renewal under a 90-day CFO review. Silico, a $135K standalone deal that gates a
> $1.8M pipeline.

Source: `docs/handout.html` (COMP_MATRIX "Commercial Stakes" row; Carbon Bank KPI cards); repeated in `docs/session6-deck.txt`.

## 2. Why these three flows (replaces "What this prototype deliberately does not include")
Each flow is where a client loses money or trust today, and each was confirmed at the clinic.

- **Flow 1, the shared core (both clients, first).** Carbon Bank recruiters retype board exports for 2–4 days and get an
  HTTP 504 above 25 CVs; Silico pods search under 10% of the people and wait 4–16 h on Slack. Search now reaches all pods
  (3 in the demo seed; 18 in production) · measured on the seed. Flows 2 and 3 reuse this queue and this one clean
  candidate record, so it comes first.
- **Flow 2, payroll-safe hand-off (Carbon Bank's priority).** The payroll pain was measured and costly (about 90 unbilled
  hours a month, 2× credits), while approvals needed a policy owner nobody had named yet. Writes during the payroll lock
  cost 2× SLA credits, and a missed cut-off is common and expensive (CL-6).
- **Flow 3, Bench ERP both ways (Silico's priority).** Silico's CTO gates the integration at 500 ms, and today engineers
  get double-booked across pods (CL-10, CL-11); this is what the $135K deal turns on. A roll-off now reaches all pods
  (3 in the demo seed; 18 in production) · measured on the seed, searchable in p95 315 ms (n = 23); the placement
  webhook is delivered in p95 20 ms (n = 23).

**Left out on purpose:**
- AI scoring needs cost controls first: $4.12 per run today against a ≤ $0.08 target and the ≥ 65% margin floor.
- Guest review links show the blind CV, so they come after it.
- The blind CV's fields, volume and timing are still an open question (CL-14).

All three are on the roadmap.

Sources: Flow 1 numbers as already in Artifact 10's Flow 1 (`docs/handout.html` CB-F3, SI-F3); "Flows 2 and 3 reuse
this queue and record" from `docs/roadmap/ROADMAP-01.md` (rows 02, 03 need 01); Flow 2 sentence verbatim from Hoang
(Dec 7); "~90 unbilled AM hrs/mo" from `docs/handout.html` (Carbon Bank KPI card) and `docs/session6-deck.txt`; "2.0x SLA credit
penalty if payroll lock window is disrupted" from `docs/handout.html` (CB-F9); CL-6, CL-10, CL-11, CL-14 from the clinic
change log as recorded in `docs/artifacts/ARTIFACT-11.md` §3 and `docs/roadmap/ROADMAP-02.md`;
500 ms gate from `docs/handout.html` (SI-F9, "CTO Jason Dang's <500ms ERP integration gate"); $135K from §1; 315 ms
and 20 ms (n = 23) from main's PROOF-03 run of Dec 4 (`docs/plan/PLAN-03.md`); $4.12, ≤ $0.08 and ≥ 65% from
`docs/handout.html` and `docs/session6-deck.txt`; guest-links reason from Hoang (Dec 7).

## 3. Figures elsewhere in the PDF (one form, as in Artifacts 11 and 12)
| Now in the PDF | Becomes |
| --- | --- |
| "about 22 ms", "~20 ms", "p95 ≈ 22 ms" (placement webhook) | p95 20 ms (n = 23) |
| "~0.3 s" (roll-off to searchable) | p95 315 ms (n = 23) |
| roll-off reply (the 202), wherever quoted | p95 19 ms (n = 23) |
| "searchable in all 18 pods" | searchable in all pods (3 in the demo seed; 18 in production) · measured on the seed |

Source: main's PROOF-03 run of Dec 4 (`docs/plan/PLAN-03.md`), the same run Artifacts 11 and 12 quote.
