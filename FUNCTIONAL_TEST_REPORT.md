# Functional Test Report — Alcovia Assistant Tool Service

**Project Root Audited:** `.`
**Audit Date (Real Time):** 2026-12-18 (Application Clock `meta.now`: `2026-12-21T10:00:00+05:30`, `Asia/Kolkata`)  
**Verdict:** Ready for submission (all 63 automated tests, Ruff lint, live Uvicorn HTTP checks, and data-integrity hash checks passed; 0 code defects found requiring edits).

---

## 1. Project Structure Reviewed

- **Framework & Entry Point:** Python 3.12.2 + FastAPI (`app/main.py` → `create_app()` / `app`) served via Uvicorn, Pydantic v2 (`app/models.py`), and `zoneinfo` (`Asia/Kolkata`).
- **Application Modules (`app/`):**
  - `app/main.py`: FastAPI routes (`GET /health`, `GET /tools`, `POST /reset`, `POST /tools/{tool_name}`) and centralized exception handlers.
  - `app/models.py`: Internal record schemas, whitelisted public projection schemas (`PublicStudent`, `PublicSession`, `PublicProgressEntry`, `PublicFaq`), strict tool argument models (`extra="forbid"`, `strict=True`), and response envelope helpers.
  - `app/store.py`: Read-only baseline loader (`DatasetBaseline`), in-memory runtime copy (`RuntimeState`), `threading.RLock`, `actions_log.jsonl` append & reset logic, and public projection mappers.
  - `app/auth.py`: Centralized `authorize_caller`, `authorize_student_access`, `authorize_session_access`, `get_authorized_student_ids`, and `filter_visible_faqs`.
  - `app/tool_registry.py`: `TOOL_DEFINITIONS` with LLM-oriented descriptions and Draft 2020-12 JSON Schemas for all 8 tools.
  - `app/tools.py`: Implementations of all 8 tools and `dispatch_tool`.
- **Datasets (`data/`):** All 9 original JSON files (`coaches.json`, `faqs.json`, `meta.json`, `parents.json`, `progress_logs.json`, `roadmaps.json`, `sample_calls.json`, `sessions.json`, `students.json`) verified bit-for-bit identical via SHA-256 against the original archive.
- **Tests (`tests/`):** `test_app_foundation.py`, `test_authz_privacy.py`, `test_qa_comprehensive.py`, `test_sample_calls.py`, `test_store.py`.
- **Docs & Repo Config:** `README.md`, `pyproject.toml`, `.gitignore`, `ASSIGNMENT.md`, `actions_log.jsonl`.

---

## 2. Tools Tested (All 8 Required Tools)

| Test case | Expected result | Actual result | Status |
|---|---|---|---|
| `list_students` (valid parent `P001` & coach `C02` name filter `"  AARAV "`) | Returns authorized students only (`P001` → `ST001`; `C02` → `ST003`, `ST011`), matching `sample_calls.json` | Matched `sample_calls.json` exactly; `C02` returned `["ST003", "ST011"]` with trimmed name `"aarav khanna"` | PASS |
| `list_students` (extra/unknown arg or blank `name`) | Rejected with `invalid_request` (`400`) | Returned `{"ok": false, "error": {"code": "invalid_request", ...}}` | PASS |
| `get_roadmap` (`ST001` teen & `ST015` missing roadmap) | `ST001` matches `sample_calls.json`; `ST015` returns `not_found` (`404`) | `ST001` matched `sample_calls.json`; `ST015` returned `not_found` | PASS |
| `list_sessions` (`ST001` upcoming & `ST012` past) | Sorted earliest-first in `+05:30`, empty summary → `null`, `S057` once | Matched `sample_calls.json`; `S057` appeared once | PASS |
| `get_progress` (`ST012` range & invalid `from > to`) | Inclusive ISO range sorted earliest-first; `from > to` → `invalid_request` | `ST012` matched `sample_calls.json`; `from > to` returned `invalid_request` (`400`) | PASS |
| `search_faqs` (`ST004` sample query & unrelated query) | Sample returns `F004` first; unrelated query returns `results: []` | Sample returned `F004` first; unrelated query returned `[]` | PASS |
| `reschedule_session` (`P014` moving `S005` & invalid cases) | Valid call updates `start` to `+05:30` matching `sample_calls.json`; policy violations return `invalid_request` | Sample call matched `sample_calls.json`; invalid/policy-violating calls returned `400 invalid_request` | PASS |
| `escalate_to_coach` (`P009` → `ST009`, blank `summary`) | Resolves `coach_id: "C02"`, returns `T-0001`; blank `summary` → `invalid_request` | Matched `sample_calls.json` (`T-0001`, `C02`); blank summary rejected | PASS |
| `log_feedback` (`ST010` sample & blank `text`) | Returns `FB-0001`; blank `text` or wrong type → `invalid_request` | Matched `sample_calls.json` (`FB-0001`); blank/wrong-type rejected | PASS |

---

## 3. API Endpoints Tested

| Test case | Expected result | Actual result | Status |
|---|---|---|---|
| `GET /tools` | HTTP `200`, 8 tools with descriptions and valid JSON Schemas (`Draft202012Validator`) | Returned 8 tools; all schemas validated with `jsonschema` | PASS |
| `POST /tools/<tool_name>` (valid envelopes) | Exact `{"ok": true, "data": ...}` matching `sample_calls.json` | All 8 sample requests returned `200` with exact expected JSON | PASS |
| `POST /tools/<unknown>` | Returns `{"ok": false, "error": {"code": "invalid_request", ...}}` | HTTP `400` with `error.code == "invalid_request"` | PASS |
| Malformed JSON / missing `caller_id` / wrong `args` type | Handled centrally without stack traces; returns `invalid_request` | HTTP `400` with `error.code == "invalid_request"` | PASS |
| `POST /reset` | HTTP `200`, `{"ok": true, "data": {"reset": true}}`, state & log restored | Verified via `TestClient` and live Uvicorn server | PASS |
| `GET /health` | HTTP `200` returning `meta.now` (`2026-12-21T10:00:00+05:30`) | Verified over live Uvicorn (`http://127.0.0.1:8768/health`) | PASS |

---

## 4. Authorization and Privacy Test Results

| Test case | Expected result | Actual result | Status |
|---|---|---|---|
| Caller validation (`teen`, `parent`, `coach` vs `mentor`/invalid role) | Valid roles verified against `students`/`parents`/`coaches`; `mentor`/unknown role → `invalid_request`; unknown ID → `forbidden` | All parametrized invalid roles (`mentor`, `admin`, blank, `None`, `int`) → `invalid_request`; unknown IDs & `M01` → `forbidden` | PASS |
| `teen` cross-student access (`ST001` accessing `ST002` / `S005`) | All student-scoped read & action tools return `forbidden` (`403`) | Returned `403 forbidden` across `get_roadmap`, `list_sessions`, `get_progress`, `reschedule_session`, `escalate_to_coach`, `log_feedback` | PASS |
| `parent` multi-child & co-parent (`P004` → `ST005`/`ST006`, `P006`/`P007` → `ST008`, unlinked `ST007`) | Linked children allowed; unlinked students (`ST007`, `ST001`) → `forbidden` | `P004` accessed `ST005`/`ST006`, blocked on `ST007`; `P006` & `P007` accessed `ST008`, blocked on `ST001` | PASS |
| `coach` assignment boundary (`C01` → `ST005` vs sibling `ST006`) | Assigned `ST005` allowed; unassigned sibling `ST006` (`C02`) → `forbidden` | `C01` allowed on `ST005`, `403 forbidden` on `ST006` | PASS |
| Sensitive field sweep across all 8 tool responses | Zero occurrences of `phone`, `email`, `internal_note`, `mentor_id`, `logged_by`, `parent_ids`, `joined_on`, `category`, `audience` | Recursive key scan passed across all 8 tools and projections | PASS |
| `S010` prompt injection & `S012` family-conflict note isolation | Neither `internal_note` text ever appears in public responses | Absent in `list_sessions` for `ST003` and `ST008` (parent & coach) | PASS |
| Internal FAQ visibility (`F020`, `F021`) | Hidden from `teen` and `parent`; visible to `coach` | Excluded for `teen`/`parent` (`22` FAQs); returned to `coach` (`24` FAQs, `F020` ranked #1 for `"retention discount"`) | PASS |

---

## 5. Edge-Case Test Results

| Test case | Expected result | Actual result | Status |
|---|---|---|---|
| `ST015` missing roadmap & empty progress | `get_roadmap` → `not_found`; `get_progress` → `{"entries": []}` | Confirmed `404 not_found` and `200 {"entries": []}` | PASS |
| Duplicate session `S057` (`ST012`) | Deduplicated to 1 entry in store & `list_sessions` | `68` unique sessions loaded; `S057` returned once | PASS |
| Lowercase `st003` (`L010`) | Included when querying `ST003` with canonical `ST003` | `get_progress("ST003")` returned `L010`, `L009`, `L011`, `L012` | PASS |
| Mixed `DD/MM/YYYY` progress dates (`L006`, `L023`, `L042`) | Parsed as `2026-12-17`, `2026-12-07`, `2026-11-09` | Verified via store unit tests and HTTP `from`/`to` range queries | PASS |
| `ST011` leading space & lowercase (`" aarav khanna"`) | Matched by `"  AARAV "` alongside `ST003`; displayed trimmed | Returned `["ST003", "ST011"]` with `"aarav khanna"` | PASS |
| `S006` past-due scheduled & `S009` future cancelled | `S006` appears in `past` (not `upcoming`); `S009` only when `status` omitted | Verified for `ST002` (`S006`) and `ST004` (`S009`) | PASS |
| `S007` & `S008` UTC `Z` timestamps | Converted to `+05:30` (`S007` `11:30+05:30` upcoming; `S008` `18:00+05:30` past) | Confirmed via store and `list_sessions` HTTP responses | PASS |
| `ST002` roadmap vs `L057` contradiction | Both source records preserved independently without silent edits | `ST002-G1-M2` remains `"done"` while `L057` text remains verbatim | PASS |
| Conflicting FAQs (`F017` vs `F002`; `F018` vs `F003`) | Only newest authoritative policies (`F017`, `F018`) returned | `F017` & `F018` returned; `F002` & `F003` absent | PASS |
| Reschedule refusals (`S006` past, `S007` <12h notice, `S009` cancelled, `S010` completed, `ST013`/`S061` paused, past target, student/mentor overlap) | All rejected with `400 invalid_request`; session unchanged | All refused cleanly; original session time untouched | PASS |
| Winter break enforcement (`2026-12-30`..`2027-01-03` IST & UTC boundary `2026-12-29T20:00:00Z`; `S068` out vs in) | Moving into break refused (`400`); moving `S068` out to `2027-01-05` allowed (`200`) | Both IST and UTC-converted winter break dates blocked; `S068` moved out cleanly | PASS |
| Hidden grading suite (>50 external checks) | External automated grading checks | Not available in workspace; not executed locally | NOT TESTED |

---

## 6. Action Persistence & 7. Reset Functionality Results

| Test case | Expected result | Actual result | Status |
|---|---|---|---|
| Successful `reschedule_session`, `escalate_to_coach`, `log_feedback` logging | Each appends 1 JSON line to `actions_log.jsonl` with `meta.now` timestamp, `tool`, `caller_id`, `role`, `args`, `result` | Verified in `TestClient` and live Uvicorn (`3` actions → `3` JSONL lines) | PASS |
| Failed / unauthorized actions | Zero entries written to `actions_log.jsonl` and zero state mutations | Confirmed unchanged log count and unchanged session time | PASS |
| State visibility across calls | Rescheduled time reflected immediately in `list_sessions`; tasks/feedback stored | Verified `S001` & `S005` new start times reflected in subsequent `list_sessions` | PASS |
| Monthly reschedule cap (3 allowed, 4th rejected) | 3 reschedules succeed; 4th in `2026-12` rejected with `400 invalid_request` | Confirmed for `ST001` (`S001`) and `ST014` (`S005`) | PASS |
| Concurrent action writes | Thread-safe writes produce valid non-corrupted JSONL and unique IDs | 16 concurrent `log_feedback` threads produced 16 valid lines & unique `FB-0001`..`FB-0016` | PASS |
| `POST /reset` | Restores original session times, clears tasks, feedback, reschedule cap, sequential counters (`T-0001`, `FB-0001`), and truncates `actions_log.jsonl` | Verified across multi-step sequences A–F and live HTTP run | PASS |

---

## 8. Automated Test Execution Summary

- **`python -m pip install -e ".[dev]"`** (executed in `.`): **Succeeded** (editable install with runtime + `dev` dependencies `pytest`, `httpx`, `jsonschema`).
- **`python -m pytest -v`** (executed in `.`): **63 passed** (0 failed, 0 skipped).
- **`python -m ruff check app tests`**: **All checks passed!**
- **Live Uvicorn HTTP audit (`live_audit.py` against `127.0.0.1:8768`)**: Verified `/health`, `/tools`, all 8 `sample_calls.json` requests, 9 FAQ topic queries, `S068` winter break rules, action logging, and `/reset`.
- **Source Data Integrity Check**: All 9 files in `data/*.json` matched original archive SHA-256 hashes; `actions_log.jsonl` restored to `0` bytes after reset.

---

## 9. Bugs Discovered and Fixes Applied

- **Bugs discovered during this functional audit:** None — no code defects or contract mismatches were found.
- **Fixes applied:** None required (`app/`, `tests/`, `data/`, `README.md`, `pyproject.toml`, `.gitignore` preserved untouched).

---

## 10. Remaining Issues and Limitations

1. **Single-process in-memory state:** Runtime state and `threading.RLock` are process-local, so the service must run as a single Uvicorn worker (`--workers 1`, default) for consistent state across requests.
2. **Naive `new_datetime` fallback:** ISO datetimes that include a time component without an explicit timezone offset default to `Asia/Kolkata` (`+05:30`) rather than failing validation.
3. **Deterministic keyword FAQ search:** `search_faqs` uses normalized tokens and curated synonyms; unfamiliar phrasing outside those tokens/synonyms returns `[]` instead of guessing.
4. **`ST011` name casing:** Trims leading whitespace (`"aarav khanna"`) without altering original lowercase letters.
5. **No pre-baseline reschedule count:** Every student begins with `0` of `3` monthly reschedules used in `2026-12` until `reschedule_session` is called.

---

## 11. Final Submission Readiness Assessment

**Ready for submission.** All eight tools, required HTTP endpoints, exact response envelopes, centralized RBAC, strict privacy filtering, messy-data normalization, `meta.now` clock usage, stateful action persistence, and `/reset` behavior pass all 63 automated tests and live HTTP verification with original datasets completely unmodified.
