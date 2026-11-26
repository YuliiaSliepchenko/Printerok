# AGENTS.md — PrinterOk

The rules for any AI agent (Claude, Codex, etc.) working in this repo are in **`CLAUDE.md`**. Read it first.

Quick reference:

| Need | Where |
|---|---|
| What is done / what's next / acceptance-test status | `PROGRESS.md` |
| Run, URLs, admin access commands | `README.md` |
| Tests | `python -m pytest -q` |
| Admin CLI | `python -m app.manage --help` |
| Shared business services (web + future Telegram AI Admin) | `app/catalog.py`, `app/materials.py`, `app/drops.py`, `app/tools.py`, `app/requests_service.py` |

Development order (TASK 11): ~~materials and colour library~~ (done) → ~~PRINT DROP~~ (done) → Telegram AI Admin. Don't start a new large module while an existing acceptance test is failing.
