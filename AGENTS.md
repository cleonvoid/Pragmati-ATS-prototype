# AGENTS.md

For coding agents that don't read `CLAUDE.md` by themselves (Codex). This file only points; the rules live there and win.

**Read first, in this order**
1. `CLAUDE.md`: what this is, the stack, the architecture, the hard rules.
2. The rules file for what you touch (they don't load by themselves for you): `.claude/rules/web.md` (routes, templates, guests),
   `core.md` (`app/core`, adapters, worker), `database.md` (SQL, roles), `tests.md` (tests, scripts).
3. On hackathon day: `docs/hackathon/MONDAY.md`. Its briefs are the approved plan: no INTENT, SPEC or PLAN needed. For any other work,
   follow `.claude/skills/workflow/SKILL.md`.

**Commands** (from the repository root)
- Start, rebuild: `scripts/fullapp_up.sh` (app on :8000, sims on :8001)
- Some tests: `docker compose -p ats-fullapp exec app pytest tests/test_shortlists.py`
- Full suite (about 10 minutes): `docker compose -p ats-fullapp exec app pytest`
- The hosted setup, tested on this machine (about 2 minutes): `scripts/proof_deploy.sh`

**Never** (the reasons and details are in `CLAUDE.md`)
- Show, log or commit a guest link, a token, a password or personal data. Never read `.env`, `.env.prod` or `.env.live`.
- Show another pod's name, or get round row-level security. No tenant names in `app/core/`.
- Edit an existing migration, or add one on hackathon day.
- Add a dependency, service or JS build step that Hoang hasn't approved by name.
- Run `docker compose down -v`, move or delete a tag, or force-push.
- Push, deploy or touch the server: Hoang does that. Stop and report first.
