# INTENT-00: Foundation (stack, tenancy, RLS, ports, seed)

**Status:** Building (C-00-011)  <!-- Draft → Approved → Building (C-00-00X) → Proof → Done -->
**Roadmap row:** 00 · **Serves:** every row of ROADMAP-01; the "notes don't leak" and salary-band demos (SI-F3, SI-F10, CB-F10)

## Problem
- PRB-00-01: None of the three flows can be built or shown without a running backend that has real tenancy. The brief
  fails a front end that only fakes RLS, queues or webhooks.
- PRB-00-02: Today confidential data leaks. Silico pods share notes and client budgets over Slack/DMs, and Carbon Bank's
  exec salary band (`exec_band_L9`) is visible to anyone with the spreadsheet. If the prototype filters in the UI
  instead of the database, the same leak is one bug away. The likeliest failure is that a superuser or the table
  owner silently bypasses RLS.
- PRB-00-03: The clinic needs realistic, obviously fake data for both clients, in a known state, from one command.
- PRB-00-04: The Week 2 ADR (graded) says the core must have no client branches. If that isn't set up on day one,
  `if tenant == …` creeps in with the first flow.

## Who it's for
- **Hoang**, building rows 01–04 on top of this tomorrow and explaining every line on Saturday.
- **Clinic recruiters** (Carbon Bank recruiter and HR exec; Silico Pod A, B and C recruiters), who switch persona
  in the header and must see only what that persona may see.
- **The course reviewer**, checking RLS, the ports-and-adapters rule and the seed brief.

## Outcome
- OUT-00-01 (← PRB-00-01, PRB-00-03): One `docker compose up` gives a running app, worker and database, already
  seeded with both clients' fixtures, and the seed can be reset with one command.
- OUT-00-02 (← PRB-00-02): Switching persona changes what **the database** returns. Pod notes, other tenants' data
  and `exec_band_L9` are filtered by RLS under a non-owner role, and a request with no valid persona gets nothing.
- OUT-00-03 (← PRB-00-04): The core is client-neutral from the start: ports as interfaces, a tenant config map, and
  a test that fails if a tenant name appears in `app/core/`.

## What "better" looks like
- Pod A → Pod B in the header: Pod A's confidential note disappears and Pod B's appears, with no UI filtering involved.
- CB recruiter → CB HR exec: the `exec_band_L9` candidate appears; switch back and it's gone.
- No cookie, a tampered cookie or an expired cookie → `401`, never a default tenant.
- Clean checkout → working seeded app in one command; a restart keeps the data; `python -m app.seed --reset` puts it back to the same state.

## Out
- Import parsing, dedupe, the outbox and the worker loop: row 01. In 00, the worker service only starts and idles.
- Search, profile and the pod-notes UI beyond the minimal list that proves RLS: row 01.
- Every adapter (`PeopleCoreDirectory`, `PeopleCoreHandoff`, `BenchErpEvents`, `NoHcmDirectory`, `AutoApprove`):
  built in the row that first uses it.
- Simulator pages and endpoints: rows 02 and 03. In 00, only their seeded tables.
- The event console: row 04. 00 provides the `events` table and the emit helper.
- Real auth: the picker is a dev stub by design.
