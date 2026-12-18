# Alcovia Assistant Tool Service

Privacy-enforcing HTTP tool service for the Alcovia AI assistant. Exposes the eight tools specified in `ASSIGNMENT.md`, enforces role-based access control, normalizes messy operations data in memory, and logs stateful actions without mutating source JSON files.

## Tech Stack & Structure

- **Stack:** Python 3.11+, FastAPI, Pydantic v2, Uvicorn, `zoneinfo` (`tzdata`), Pytest, HTTPX.
- **Structure:** `app/` (`main.py`, `models.py`, `store.py`, `auth.py`, `tools.py`, `tool_registry.py`), `data/` (untouched JSON datasets), `tests/`, `pyproject.toml`, `.gitignore`, `FUNCTIONAL_TEST_REPORT.md`.

## Installation, Startup & Tests

```bash
pip install -e ".[dev]"
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Run the test suite:

```bash
pytest -v
```

## API Endpoints & Eight Tools

- `GET /tools` — Machine-readable catalog (`name`, `description`, `parameters` JSON Schema) for all 8 tools.
- `POST /tools/{tool_name}` — Request `{ "caller_id", "role", "args" }`; returns `{ "ok": true, "data": ... }` or `{ "ok": false, "error": { "code", "message" } }`.
- `POST /reset` — Restores in-memory dataset state from `data/` and clears `actions_log.jsonl`, tasks, feedback, and counters.
- `GET /health` — Returns service status and authoritative clock from `data/meta.json` (`2026-12-21T10:00:00+05:30`).

| Tool | Purpose |
|---|---|
| `list_students` | List authorized students (`name` filter optional) |
| `get_roadmap` | Fetch student goals and milestones (`not_found` if missing, e.g. `ST015`) |
| `list_sessions` | Fetch sorted sessions (`upcoming`, `past`, or all) in `+05:30` |
| `get_progress` | Fetch sorted progress logs with optional inclusive `from`/`to` dates |
| `search_faqs` | Search FAQs filtered by role with authoritative conflict resolution |
| `reschedule_session` | Move an upcoming session enforcing policy rules & logging to `actions_log.jsonl` |
| `escalate_to_coach` | Create a coach task (`T-XXXX`) & log to `actions_log.jsonl` |
| `log_feedback` | Record feedback (`FB-XXXX`) & log to `actions_log.jsonl` |

## Auth, Privacy & Data-Quality Handling

- **RBAC (`app/auth.py`):** Valid roles are `teen`, `parent`, and `coach` (checked against `students.json`, `parents.json`, `coaches.json`); `mentor` is rejected. Callers only access self (`teen`), linked children (`parent`), or assigned students (`coach`). Unauthorized access returns `forbidden`; nonexistent IDs return `not_found`.
- **Privacy (`app/models.py`, `app/store.py`):** Whitelisted public projections omit `phone`, `email`, `parent_ids`, `joined_on`, `logged_by`, `internal_note` (including `S010` prompt injection and `S012` family conflict note), `mentor_id`, `category`, and `audience`. `F020`/`F021` (`internal`) are visible only to `coach`.
- **In-Memory Normalization:** Deduplicates `S057` (`sessions.json`), converts UTC `Z` (`S007`, `S008`) to `Asia/Kolkata`, parses `DD/MM/YYYY` progress dates (`L006`, `L023`, `L042`), uppercases `st003` (`L010`), trims `" aarav khanna"` (`ST011`), and preserves `ST002`'s conflicting roadmap/progress records verbatim.

## Key Assumptions

- **Clock:** `data/meta.json` (`2026-12-21T10:00:00+05:30`) is used everywhere; system clock is never used.
- **Sessions:** `upcoming` = `start >= now` and `status == "scheduled"` (excludes stale `S006` and cancelled `S009`); `past` excludes `cancelled`.
- **FAQs:** Newer `updated_at` supersedes duplicate questions (`F017` > `F002`, `F018` > `F003`); unmatched queries return `[]`.
- **Rescheduling:** Enforces `F017` (≥12h notice on original & target times; max 3 reschedules/student in `meta.now`'s `Asia/Kolkata` calendar month `2026-12`), `F016` winter break (`2026-12-30`..`2027-01-03`), active student status (blocks `paused` `ST013`), and student/mentor overlap checks. Naive `new_datetime` strings with a time component default to `+05:30`.
