---
title: 'Case approval by the doctor'
type: 'feature'
ticket: '8'
created: '2026-11-29'
status: 'done'
baseline_revision: '62c9ae07a628d00b94c19459245a16187d6f50ef'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/architecture-portal-admin/architecture-portal-admin.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A VirtuaOrtho or in-house case reaches Pending approval, but the doctor cannot approve it on the portal (L7, L3). So no case ever reaches Approved, and the wizard's retainer rule only works with test fixtures.

**Approach:** A new small app `approvals` adds an "Approve the case" entry to the patient file's case-actions slot. The button opens a confirmation, and the confirmation applies the existing doctor move `approve` through `patients.service.apply_move`. Approved is not a live stage, so the case ends, and `has_finished_treatment` now reads real approved cases.

## Boundaries & Constraints

**Always:**
- Only the patient's own doctor sees the button and approves. Another doctor's patient or an erased patient gives a 404.
- The button shows only when the live work order is in `pending_approval` and its product category is one of the approvable categories (Decision 1). The service checks both again on POST, because `apply_move` does not check the category.
- Approval needs a confirmation: a `<dialog>` (`static/js/dialog.js`) holding the POST form. Without JS, the button is a link to a small confirmation page with the same form, as in the house pattern (`patients/list.html` "Add a patient").
- The POST carries the work order `version`:
  - a stale version gives "changed meanwhile, reload";
  - `MoveRefused` gives a message;
  - success redirects to the patient file with a message.
- Every write goes through `apply_move`, which records a `StageChange` with `move='approve'` and the doctor actor, plus the `work_order.stage_changed` event.
- URLs carry the patient code only. No names in messages or logs (AD-23). New strings in EN and ES.

**Never:**
- Changes to mytp-core moves or stages.
- Changes to the cart's NOT_FINISHED consumers, or to the existing `live_order(stage='approved')` tests.
- New notification kinds (nothing is sent on approval).
- The STL download (10.9).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Approve | VirtuaOrtho One case in `pending_approval`, confirmed | stage `approved`, StageChange `approve`, file shows Approved, no live case | — |
| In-house TPS | `tps_in_house` in `pending_approval` | button shown, approval works | — |
| Third-party TPS | `tps_branded` in `pending_approval` | no button; POST refused, nothing moves | message |
| Wrong stage | case in `in_development` | no button; POST refused | message |
| Retainers | after approving a VirtuaOrtho case | the wizard offers retainers for that patient | — |
| In-house retainers | after approving an in-house TPS | no retainers offered (Decision 3) | — |
| Stale | version moved meanwhile | nothing moves | "reload" message |
| Other doctor / erased | POST | 404, nothing changed | — |
| No JS | GET the confirmation page | the page shows the same form; POST approves | — |

## Decisions

- Decision (user, 2026-11-29): the approvable categories are `tps_in_house`, `virtuaortho_one` and `virtuaortho_digitaltwin` only. Spark and every other category get no button, and a POST for them is refused.
- Decision (user, 2026-11-29): a third-party TPS (`tps_branded`) in Pending approval keeps no approval path for now. A deferred-work entry hands the question to epic-clinical-ops (a staff move to approved, or close). No mytp-core change.
- Decision (user, 2026-11-29): the retainer rule is unchanged: an approved in-house TPS does not unlock retainers (`FINISHED_CATEGORIES` stays as it is). One test pins this.
- Decision (user, 2026-11-29): the plan is kept whole.
- Delegation (user, 2026-11-29): as for the earlier stories of this epic — push the branch and open the PR, merge after the user says "merge", run the staging checks on dev over SSH, push the completion commit to master.

</frozen-after-approval>

## Code Map

- `../mytp-core/mytp_core/moves.py:49` -- `approve`: `pending_approval` → `approved`, actor doctor. `stages.py:41-43`: `APPROVED` is final, not live. Read only.
- `patients/service.py`:
  - `:362` `apply_move` (`StaleVersion`, `MoveRefused`, doctor ownership).
  - `:306` `_product_category(work_order)`, which is private: add a public `product_category`, or use `catalogue.resolver.product(id).category`.
  - `:289-303` `FINISHED_CATEGORIES`, `has_finished_treatment`. Its docstring says "only a fixture has one": reword it.
- `records/` (10.5) -- the pattern to copy:
  - `service.complete` and `_locked_waiting`: lock order doctor → patient → live work order.
  - `views.complete`: decorators, version parsing, message mapping.
  - `apps.ready` registers the slot.
  - `_case_records.html`: form, button style.
- `patients/slots.py` -- `register(CASE_ACTIONS, ...)`. Entries render in registration order (records first, then approvals).
- `static/js/dialog.js` -- `data-opens-dialog`, `data-dialog-close`, `dialog[data-dialog]`. Examples: `patients/templates/patients/list.html:11-16`, `patients/_patient_dialog.html`, `patients/new.html` (no-JS page).
- `catalogue/models.py:117-123` -- category constants.
- Tests: `records/tests/test_records.py` (helpers `browser`, `case`, `messages_of`, and the complete/stale tests); `patients/tests/test_moves.py`; `cart/tests/test_wizard.py::test_retainers_are_listed_only_after_a_finished_treatment`; `cart/tests/test_virtuaortho.py`.

## Tasks & Acceptance

**Execution:**
- [x] `approvals/` (new app: `apps.py`, `service.py`, `views.py`, `urls.py`, templates, `tests/`) -- the parts:
  - `approvable(patient)`: the live work order when it can be approved, else None.
  - `approve(doctor, code, expected_version)`, which raises `NotApprovable` or passes on `StaleVersion` / `MoveRefused`.
  - The slot context, and the GET confirmation page plus the POST at `patients/<code>/approve/`.
  - Register the app in `INSTALLED_APPS`, `pytest.ini` and `mytreatplan/urls.py`.
- [x] `patients/service.py` -- a public `product_category`, and the reworded `has_finished_treatment` docstring.
- [x] `locale/es/LC_MESSAGES/django.po` -- new strings, then `compilemessages`.
- [x] `approvals/tests/` -- one test per matrix row. The retainer row runs end to end: approve over POST, then the wizard lists `retainers`.

**Acceptance Criteria:**
- Given a dev VirtuaOrtho case moved to Pending approval, when the doctor confirms Approve, then the file shows Approved and the wizard offers retainers for that patient.
- Given a third-party TPS in Pending approval, when the doctor opens the file, then there is no Approve button.

## Verification

**Commands:**
- Run from the repo root with the sandbox off. Use these non-secret test values: `export FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/s108.sqlite3"`. Run `compilemessages` after editing the `.po`.
- This checkout is a git worktree (`../mytreatplan-10.8`, branch `feat/10-8-case-approval`); a second story builds in the main checkout at the same time, so stay in this folder. Also export `SECRET_KEY=test-only-worktree DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,testserver`. `static/css/site.css` and `node_modules` are already in place.
- Portal suite: `../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures besides the known WeasyPrint ones.
- `../.venv/bin/python manage.py makemigrations --check --dry-run` -- expected: no changes.
- Row locks: a test that combines `select_for_update` with `select_related` on a nullable FK fails only on PostgreSQL (CI). Use `of=('self',)`.

## Implementation Notes

- `approvals.service`: `APPROVABLE_CATEGORIES`, `approvable(patient)`, `own_patient` (GET 404 check), `approve` (locks doctor → patient → live work order, then `apply_move`). Exceptions `NotFound` (view: 404) and `NotApprovable`. The stage/category check runs before the version check, as in records: a case that left `pending_approval` meanwhile gets "not waiting for your approval".
- GET `patients/<code>/approve/` on a case that cannot be approved redirects to the file with that message.
- `patients.service._product_category` renamed `product_category` (its one other caller, `integration/work_orders.py`, updated).
- `patients/tests/test_file.py`: the empty-slot fixture now takes out every `case_actions` entry (records and approvals) and restores them in order.
- `assets/css/site.css`: `@source` for `records/templates` (missing since 10.5) and `approvals/templates`.
- The deferred-work entry for `tps_branded` (Decision 2) was already on master.

## Plan Change Log

## Review Triage Log

Quick lens (Opus, 2026-11-29): no unmet acceptance criteria, no broken rules, no bugs; every matrix row and both ACs have a test. Three small points:

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `patients/tests/test_file.py`: the fixture `without_the_records_entry` now clears every `case_actions` entry; the name is out of date | low | patch | Direct rename, applied by the implementer. |
| 2 | `approvals/views.py` POST: a double submit shows the success and the "not waiting for your approval" messages together | low | reject | Nothing moves twice (the check runs under the lock); `records.views.complete` behaves the same; a fix would add a branch for a rare case. |
| 3 | `approvals/views.py` GET/HEAD: a HEAD on a case that cannot be approved queues a flash message | low | reject | Browsers do not send HEAD for links; a fix would add a guard. |

Environment note: `integration/tests/test_vendored_core.py` fails in this worktree while the shared `../.venv` holds mytp-core 0.37.0 (installed by the parallel 10.6 build); `vendor/` here is 0.36.0. CI installs from `vendor/`.

## Staging

- **Merge:** PR #163 → 210a101. The PR's CI passed (run 46269389159). The first master run (46283486755) failed on an unrelated browser test, `patients/tests/browser/test_chooser.py::test_search_by_code_and_name_on_the_patient_list` ("zzz" still showed a row), and passed on a rerun. Its deploy did not switch dev, because master had already moved on to #164. The #164 master run 46285327431 (4908 passed) deployed both stories to dev and dev-ae at 33cb7ea.
- **Checks on dev (2026-11-29)** were run over SSH with a shell script, using doctor pk 30 and patient EU-YE7YS2WX:
  1. A VirtuaOrtho One case (SEED-VO1-LONG-EUR, moved with staff moves to `pending_approval`) shows "Approve the case" / "Aprobar el caso" on the patient file, and the confirmation page shows the form. The POST gave 302, and the case went to `approved`, with an `approve` stage change by the doctor. `has_finished_treatment` went from False to True, so retainers are unlocked. Passed.
  2. A third-party TPS case (SEED-TPSB-LONG-USD) in `pending_approval` showed no button, and a POST left it in `pending_approval`. It was then cancelled. Passed.
  3. **By eye (user), owed:** the dialog (open, Cancel, Approve) on desktop and phone, in EN and ES.
- **Left on dev:** the VirtuaOrtho One case is left `approved` on EU-YE7YS2WX, so that patient now gets retainers in the wizard. The TPS case is cancelled.
