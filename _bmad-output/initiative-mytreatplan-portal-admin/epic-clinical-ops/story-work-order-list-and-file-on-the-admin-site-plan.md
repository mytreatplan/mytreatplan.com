---
title: 'Work-order list and file on the admin site'
type: 'feature'
ticket: '1'
created: '2026-12-01'
status: 'done'
baseline_revision: '4763361d27a1da98b2a5abc3732020cb80223ecd'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/architecture-portal-admin/architecture-portal-admin.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Clinical staff cannot see or work a case on the admin site. The admin's `WorkloadEntry` knows only the stage and category, no screen lists or opens a work order, and a third-party TPS case (`tps_branded`) in Pending approval can never reach Approved.

**Approach:** mytp-core 0.43.0 adds the assignee, patient code and doctor's client uid to the work-order events, widens the `work_order` remote read with the file's fields, adds comment writes and a staff `staff_approve` move for `tps_branded` only. The portal sends and serves them. The admin site stores the new event fields, lists work orders locally (Clinical Manager all, Clinical User assigned only) and shows the file read remotely, with move, assign/reassign and comment forms.

## Boundaries & Constraints

**Always:**
- Three repos, one feature branch `feat/11-1-work-order-list-and-file` in each; release core 0.43.0; merge core → admin → portal. The admin already vendors 0.42.0 (colleague's 5.18), so "move to 0.42.0" is done; it moves to 0.43.0.
- Event payloads (`work_order.created`, `work_order.stage_changed`) gain `assignee` (UUID or null), `patient_code` (AD-5 form) and `client_uid`. Writers require them; readers default them to null (an older portal). Never a patient name. `work_order.deleted` is unchanged. Update the "no patient code" docstrings, tests and AD-23's note (Decision 1a, 2026-12-01).
- `WorkOrderData` gains: `created_at`, `updated_at`, `patient_code`, `client_uid`, `maker`, `maker_other_name`, `assignment_method`, `assigned_at`, `doctor_comment` (the patient's `comments`, read only), `comment`, `planning_notes`, each note's `*_by` (staff UUID) and `*_at`. All roles that read `work_order` read them; no financial field.
- `WorkOrder` gains `assignment_method` (`direct` = assign, `confirmed` = confirm_assignee, `automatic` = the 24 h job, `reassigned`; null on older rows) and `assigned_at`, set by the move service in the same transaction.
- `WorkOrderChanges` gains `comment` and `planning_notes` (text ≤ 4000, field-encrypted in the region like `Patient.comments`); still exactly one change per write; writable by sysadmin, Clinical Manager and the assigned Clinical User. A note write raises `version`, adds no stage change, history row or event.
- Core `moves.py` adds `staff_approve` (staff, pending_approval → approved) with a category restriction table (`staff_approve`: `tps_branded` only); the portal's `apply_move` refuses a move whose category is not allowed (`MoveRefused` → 409). The doctor's `approve` is unchanged.
- Portal command `sync_work_orders --all | <uuid>…`: per live work order, bump `version` and record `work_order.stage_changed` with the current stage and new fields (no history row), as `sync_clients` does. Run on dev and dev-ae after the deploy.
- Admin `WorkloadEntry` gains `assignee_uuid`, `patient_code`, `client_uid` (migration), set by `_apply`. Update the model and app docstrings.
- Admin list (area `work_orders`, `AdminListView`, `assignee_field='assignee_uuid'`): code (patient code), region, stage, category, assignee name, updated; search by patient code; filter by stage, region, assignee; deleted rows hidden.
- Admin file: one remote read; shows every `WorkOrderData` field, the doctor's contact from the local `ClientRecord` (by `client_uid`), assignee names from `staff.User`. Forms (each with hidden version and idempotency key, audited, `no-store`): one button per staff move allowed from the current stage (from core `moves`, `staff_approve` only for `tps_branded`), assign/reassign with a Clinical User select (Clinical Manager and sysadmin only), and the two notes. A stale version shows the existing message and reloads.
- EN/ES strings; full width, selects for 3+ options, search and paging on the list.

**Never:**
- No pre-assignment, calendars, records, STL, maker-login reveal, patient screens or manual work orders (entries 2–8).
- No patient name anywhere on the admin site, in events, logs or task arguments (AD-23).
- No admin mirror of the notes or the file; no local `WorkOrder` copy beyond `WorkloadEntry`.
- No change to the doctor's approve path or `APPROVABLE_CATEGORIES`.

## Decisions

- Decision (user, 2026-12-01, 1a): the work-order comment and the planning notes are one editable text each, with who last edited it and when (as `Patient.comments`); no history.
- Decision (user, 2026-12-01, 2a): the file shows the doctor's patient comment, read only; the admin's patient comment comes in entry 6.
- Decision (user, 2026-12-01, 3a): `staff_approve` sends the doctor no message.
- Decision (user, 2026-12-01, 4a): the plan is kept whole (about 2,400 tokens) as one tracer.
- Delegation (user, 2026-12-01, 5): push the branches and open the PRs (core, admin, portal); merge after the user says "merge" (core first, then wait for the v0.43.0 auto-tag and re-vendor from it); run `sync_work_orders` and the dev and admindev checks over SSH; push the completion commit.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Event fields | portal assigns WO to U | admin row gets assignee U, patient code, client uid | — |
| Old payload | event without the new fields | row updated, new fields left as they were (null stays null) | — |
| CM list | Clinical Manager | every live work order, all regions | — |
| CU list | Clinical User U | only rows with assignee U | — |
| CU other file | U opens another WO's URL | refused before any remote read | 403 page |
| Move | CM clicks Request records on an assigned WO | portal stage moves, admin row follows on the event, file shows the new stage | stale → message, reload |
| Assign | CM picks U on a pending_assignment WO | assigned, method `direct` | CU sees no assign form; a forged post → 403 |
| Staff approve | CM on a `tps_branded` WO in pending_approval | approved | other category: no button; a forged post → 409 |
| Notes | CU writes the planning notes on an assigned WO | saved encrypted, `_by` U, version +1, no event | > 4000 chars → form error |
| Sync | `sync_work_orders --all` on dev | every live WO re-sent with a higher version; admin rows filled | an unknown uid → printed, skipped |

</frozen-after-approval>

## Code Map

- `../mytp-core/mytp_core/contracts/work_orders.py:3,56-90,110` -- writer/reader models and docstrings; `tests/test_work_orders.py:51-55` (patient-code refusal) changes. `contracts/checks.py:16-19` already allows an AD-5 `patient_code`. Regenerate `schemas/payload_work_order_*.json` and `remote_work_order*.json` (`export_contract_schemas`; `tests/test_contracts.py:328`).
- `../mytp-core/mytp_core/contracts/remote.py:166-182` `WorkOrderData`, `:417-444` `WorkOrderChanges` (exactly-one validator). `access.py:130-139,233-243` -- `WORK_ORDER` fields, writables per role.
- `../mytp-core/mytp_core/moves.py:39-70` -- `_MOVES`, `MOVES` keyed by name, `check_move`; `tests/test_moves.py:22-28` pins the names. Version: `pyproject.toml:7`, `__init__.py:72`, `tests/test_hub.py:31`, README release paragraph near `:1439`.
- Portal `patients/service.py:460-465` `_record_event` (single payload builder), `:475-553` `_move_locked`/`apply_move` (category check, `assignment_method`/`assigned_at`), 10.10 `propose_assignee`/`confirm_assignee`/`confirm_due`. `patients/models.py:127-165` `WorkOrder`, `:57` `Patient.comments` (encrypted field pattern). Maker: `payments/models.py:168-172` via `order_line_id` (null on an unpaid manual WO). Doctor uid: `patient.doctor.uid`.
- Portal `integration/work_orders.py:31-110` -- `load`/`assignee`/`build`/`update`; add the fields and the two note writes. View `integration/views.py:193-213` unchanged.
- Portal `accounts/client_sync.py:150-170`, `accounts/management/commands/sync_clients.py` -- pattern for `patients/management/commands/sync_work_orders.py`.
- Portal tests to update: `patients/tests/test_work_orders.py:102-112`, `test_manual_work_orders.py:84,286`, `test_moves.py:37`, `integration/tests/test_assignment_proposal.py:77`, `integration/tests/test_vendored_core.py:26,43`.
- Admin `work_orders/models.py:16-53`, `events.py:29-41`, `tests/test_events.py:117` (patient-code test changes), `apps.py`.
- Admin `lists/views.py:96-180` `AdminListView`, `lists/scopes.py:9-34`; examples `vouchers/views.py:93`, `providers/views.py:126`. Area `permissions/areas.py:79`, `permissions/urls.py:12-33` `IMPLEMENTED_AREAS`, `area_required`.
- Admin `interface/remote.py:147` `read`, `:224` `write`, `MESSAGES:49`; screen pattern `interface/remote_sample.py:137-145,180,214`; `audit/registry.py:15` `AUDITED_VIEWS`; `clients/models.py:9` `ClientRecord`; `staff/models.py:80-121` roles and `User`.
- Vendoring: each app's `scripts/vendor-mytp-core.sh`; admin `requirements.txt:43`.

## Tasks & Acceptance

**Execution:**
- [ ] `../mytp-core` -- event fields, read fields, note writes, `staff_approve` + category table, schemas, tests, 0.43.0 -- the shared contract first.
- [ ] portal `patients/models.py` + migration, `patients/service.py` -- new fields, payload, category check, method/assigned_at, note service -- the region owns the data.
- [ ] portal `integration/work_orders.py` -- read fields and note writes -- AD-15 thin adapter.
- [ ] portal `patients/management/commands/sync_work_orders.py` + tests -- re-sync existing rows.
- [ ] admin `work_orders/models.py` + migration, `events.py` -- store the new fields.
- [ ] admin `work_orders/views.py`, `urls.py`, `tables.py`, `filters.py`, `forms.py`, templates; `permissions/urls.py`; `audit/registry.py`; locale -- list and file.
- [ ] tests in all three repos for every I/O row; vendor 0.43.0 into both apps; `architecture-portal-admin.md` AD-21/AD-23 note.

**Acceptance Criteria:**
- Given core 0.43.0 vendored in both apps, when each suite runs, then it passes with the vendored-core tests updated.
- Given the deploy and `sync_work_orders --all` on dev, when a Clinical Manager opens the admin list, then dev's live work orders show with patient code and assignee.
- Given a Clinical User, when they open the list and a file, then only assigned work orders appear and no page shows a patient name or financial field.

## Implementation Notes

- Baselines: portal = `baseline_revision`; mytp-core 28e200f3709409969c1de26b37a26d575ab1e003; mytp-admin 3ef15ebe6a44e5c7e0cb0ce449581278effcbd1e. Branch `feat/11-1-work-order-list-and-file` in all three.
- Admin pages are English like the rest of the admin site (no translation catalogue); the portal gained no user-facing strings.
- Encrypted notes are nullable (an encrypted column takes no database default; the release before this one still inserts rows); the read returns '' for an unwritten note.
- `staff_approve`'s category rule is enforced by the portal's `apply_move` (core publishes `MOVE_CATEGORIES`, `category_allows`, `staff_moves_from`).
- The 0.43.0 wheel vendored in both apps was built from the local core branch; re-vendor from the `v0.43.0` auto-tag after the core merge.
- Suites after the review patches: core 2105 passed; admin 1828 passed, no missing migration; portal 5231 passed, 17 skipped, 11 known local WeasyPrint failures, no missing migration.

## Plan Change Log

## Review Triage Log

Pass 1 (quick lens, Opus, 2026-12-01): 0 high, 2 medium, 5 low, 2 false. Security focus (scope before any read, forged posts, names, note encryption): no violation found.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | Admin strings are English only, plan says EN/ES | false | reject | The admin site uses no gettext anywhere and has an empty `locale/`; the plan's EN/ES line fits the portal, which gained no user-facing strings. The fix would be editing this plan. |
| 2 | Writer schema lists `patient_code` as required but a null code is omitted | low | patch | Core 9dee9fa + 0bfc8c0: `patient_code` optional in the writers; schemas regenerated; `assignee`, `client_uid` still required. |
| 3 | `sync_work_orders` sends `at` = `updated_at`, moved by note writes and proposals | medium | patch | Portal: the sync sends the last `StageChange` time (fallback `updated_at`); test added. |
| 4 | Stale "no patient data" text (core pyproject description, admin `interface/events.py` docstring) | low | patch | Both now say no patient name; code and client uid travel since 0.43.0. |
| 5 | `doctor_comment` may carry a patient name typed by the doctor | low | patch | Decision 2a allows it; one sentence added to the admin README and the AD-23 note (shown on the file only, never stored or logged on the admin site). |
| 6 | The file shows the raw maker code (`undecided`, `other`, a code) | medium | patch | Portal `_maker` sends the display name (`accounts.makers.MAKER_NAMES`, Undecided, Other). |
| 7 | One `User` query per distinct assignee on a list page | low | reject | At most 25 rows per page, cached per table; not met in everyday use and the fix adds code. |
| 8 | Unused `can_change` context key, f-string without placeholder | low | patch | Deleted. |
| 9 | Unrelated `assignee=SUB` added in core `test_managers_write_the_proposal_fields` | false | reject | Harmless to a test with scope `all`; nothing breaks or weakens. |

## Verification

**Commands:**
- `cd ../mytp-core && ../.venv/bin/python -m pytest -q` -- all pass.
- portal, from the repo root: `export FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU="; export DATABASE_URL="sqlite:///$TMPDIR/wt111.sqlite3"; ../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line` -- 0 failures beyond the known WeasyPrint ones.
- `cd ../mytp-admin && .venv/bin/python -m pytest -q && .venv/bin/python manage.py makemigrations --check --dry-run` -- pass, no missing migration.

**Manual checks (staging, from the ticket's verify):**
- CM opens a paid dev WO from the list, assigns it to a CU, moves it one step; the CU's list shows only it; another WO's URL is refused; a `tps_branded` case in Pending approval is approved from the admin site.

## Staging

Merged 2026-12-01: mytp-core #11 (tag `v0.43.0` by the auto-tag workflow), mytp-admin #55, portal #177 (with a re-vendor of the wheel built from the tag, 248f6a3). Deployed by CI to dev, dev-ae (portal 1d062e0) and admindev (admin 380ed08); `/healthz` ok on all three; admindev at work_orders 0003, dev and dev-ae at patients 0009.

- Done: `sync_work_orders --all` exit 0 on dev (3 live sent) and dev-ae (0: no work orders). `--all` takes live stages only, so dev's 11 approved, pending-payment and cancelled work orders were sent by id. admindev: 14 of 14 entries with patient code and client uid, 11 with an assignee; the 3 without are unassigned on dev (2 pending payment, 1 cancelled before assignment).
- Done (admindev shell, the admin's `interface.remote` as a sysadmin, no browser session): the file read of a live dev work order returns every new field; `staff_approve` on an Assigned case is refused (409), nothing changes; a planning note write is applied (version 6 → 7, writer and time returned, text back), stored encrypted on dev, no history row, no outbox event. That staging case keeps the note "Staging check 11.1 (Claude, 2026-12-01)".
- Open (need staging data that does not exist yet): the Clinical Manager and Clinical User browser checks (assign, move a step, the Clinical User's list showing only theirs, another work order's URL 403, a note shown with the writer's name), because admindev has no account of either role (the user creates them and types the credentials); and approving a `tps_branded` case in Pending approval from the file, because dev has none. Run them when epic 11's next hitl story is checked on staging.
