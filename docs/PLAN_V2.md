# Phase 2: policy library, case handling, document viewer

Scope (confirmed): no users, roles or access control. Policy library; named cases with list and handling;
document list and viewer. Engine (ingest, review, extraction, rules, report, export) is unchanged.

## Decisions
- Policies are stored once, versioned and immutable once saved; a revised policy is a new version. Cases pick a saved policy.
- A policy is compiled on upload and shown as readable rules for checking before it is saved.
- Case handling: create, open, rename, add/remove files, re-run (same or another saved policy), retry a failed case, delete.
- Re-run REPLACES the previous run (no run history). Delete is PERMANENT (after a confirmation).
- Viewer: opening a cited finding jumps to the document and page (no on-page highlight). Defaults I will use unless told otherwise:
  plain-language findings with the policy code in small print; no decisions/notes/sign-off.
- Storage stays as files on disk (no database): `out/policies/<id>/`, `out/cases/<id>/`.

## Data layout
```
out/policies/<pl-id>/ meta.json (name, version, effective, created, status) | policy.pdf | spec.json
out/cases/<c-id>/     case.json (name, policy_id, created, updated, results_stale) | pack/*.pdf | status.json, results.json, report.html (latest run only)
```

## API
policies: GET/POST /api/policies, GET /api/policies/{id} (readable rules), POST /api/policies/{id}/publish, DELETE if unused.
cases: GET /api/cases?q=&status=, POST (name, policy_id, files), PATCH name, POST/DELETE files, POST rerun (optional policy_id),
DELETE. views: GET documents list, GET file (inline PDF, for viewer), existing status/results/report/export.

## Steps (tracked in PROGRESS.md)
| # | Step |
|---|------|
| 14 | Policy library backend: storage, compile + readable preview, publish, list, delete-if-unused |
| 15 | Case storage and handling backend: one folder per case, name, create/list/search/rename/files/rerun/retry/delete; orchestrator uses the saved policy (no per-case compile) |
| 16 | Documents list + file serving for the viewer (page anchors) |
| 17 | UI: Cases home (list, search, status filter, attention summary), new-case form (name, policy dropdown, drag-and-drop files), Policies page |
| 18 | UI: case detail (plain-language findings with source links that open the viewer at the page, documents panel, handling actions) |
| 19 | Tests, migration of existing demo cases, browser check at desktop and phone width, docs update |

Each step: tests first or alongside, commit, tick PROGRESS.md.
