# Triage of the Gemini codebase review (Dec 13)

Source: [2026-12-13_CODEBASE_REVIEW.md](2026-12-13_CODEBASE_REVIEW.md). Rule: a leak or an isolation failure is fixed now; the rest is a backlog stub or *Parked*.
**Status of the evidence:** most findings are claims, not reproduced. "Checked" below means one of us read the code line; only H-1 has a failing test.

| Finding | What | Checked Dec 13 | Where it goes |
| --- | --- | --- | --- |
| H-1 | Notes on an exec candidate show to the recruiter | **Reproduced, 2 failing tests** | **FIX-11** (waits for OK). The other tables in H-1 → B-79 |
| C-1 | `scoring_cache` insert not gated on `stored` (erased CV quotes) | Code line read: `if cacheable:` only | FIX-12 (leak): failing test first |
| H-2 | `DELETE` still granted on `import_jobs` (cascade to `import_rows`); offer send trigger bypass | Grant read: yes; trigger not read | FIX-13 (isolation): test first |
| H-4, H-5 | Note or run lands on an erased candidate; retention misses activity tables | No | FIX (leak/erasure): test first, one each |
| C-2, H-12 | Masking gaps (inline labels, spaced emails, new TLDs, `Sinh năm`, …) | No | FIX per gap that a test shows leaking; over-masking or fail-safe gaps → backlog |
| H-6 | National ID in the `<input value>`; raw interview/slot ids on the guest page | Template lines read: yes | FIX (personal data): test first |
| C-3 | `normalize_email` accepts "N/A"; erasure `btrim` vs tabs | Code read: yes | FIX (erasure part); the merge part is a bug (FIX) |
| C-4, C-6, H-3 | Spend ceiling crash; offer/hire state crashes; two deadlocks | No | Bugs: FIX each, test first (deadlocks need a race test, rule in tests.md) |
| L-3 | `careers.html` links `/static/style.css` (404) | **Checked: true** | Small change, no test |
| C-5, H-7, H-8, M-1, M-3…M-7, L-1, L-2 | Auth, CSRF, headers, secrets, indexes, hardening, RLS defence in depth | Caddyfile and `boards.py` partly read | **B-68 to B-80** (B-79 may turn into a FIX if a claim reproduces) |
| H-9, H-10 (rest), cycles, core tenant leaks | Pooling, HTTP in locks, god modules, hardcoded tenant facts | No | *Parked* in ROADMAP-03 |
| L-4 | `fresh_db` never resets after a test (root cause of B-67?); stale BACKLOG statuses; `LOCKED_TABLES` omits two tables | No | B-67 gets the root-cause note; B-80 area |

Not taken from the review as true: its severity labels (the sims and container items are demo-grade), and every "verified `LEFTOVERS: []`" line until a test of ours fails.
