---
title: 'Retainers requested from the maker'
type: 'feature'
ticket: '13'
created: '2026-12-02'
status: 'done'
baseline_revision: '45352fcb5e6eb3de9da040aec593859e9cc745cf'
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

**Problem:** A paid retainers work order needs no planning. Staff only request the retainers from the maker. Today the case cannot reach Approved without passing through every stage, because core's stage table refuses `pending_assignment → approved`. epic-sales-finance's cancel rule ("cancel only lines whose case is not approved") needs a retainers case to be Approved once the retainers are requested.

**Approach:**
- mytp-core 0.45.0 adds a staff move `request_retainers` to `approved`, allowed for the `retainers` category only (`MOVE_CATEGORIES`, like 11.1's `staff_approve`), and opens the single pair `assigned → approved` in `stages.ALLOWED`.
- The portal applies it through the existing `apply_move` category check.
- The admin work-order file shows a "Request retainers from the maker" button only on a retainers case. The button comes for free from `staff_moves_from(stage, category)`.

## Decisions

- **Decision (user, 2026-12-02, 1):** the retainers are requested from **Assigned only**, so the case has a responsible specialist on record. The history row names who requested them. Pending assignment and every later stage are refused.
- **Decision (user, 2026-12-02, 2b):** pre-assignment does not skip retainers. A retainers case is proposed like any other when someone is listed for `retainers` on the eligibility page; otherwise it is assigned by hand. No admin change to 11.3.
- **Decision (user, 2026-12-02, 3a):** the doctor gets no message, like `staff_approve`.
- **Delegation (user, 2026-12-02, 4), as in 11.1:**
  - I push the three branches and open the PRs, and merge after "merge": core first, then I wait for the v0.45.0 auto-tag and re-vendor from it, then admin, then portal.
  - I run the dev and admindev checks over SSH and push the completion commit.

## Boundaries & Constraints

**Always:**
- Three repos, one branch `feat/11-13-retainers-requested` in each. Release core 0.45.0 from 0.44.0. Merge core → admin → portal, then vendor 0.45.0 from the auto-tag into both apps.
- The move is `_move('request_retainers', [ASSIGNED], APPROVED, STAFF)`, a staff move with no assignee (not in `ASSIGNEE_MOVES`). Whoever may make staff moves on the case may make it: the sysadmin, the Clinical Manager, and the assigned Clinical User. It records the usual history row and the `work_order.stage_changed` event with stage `approved`.
- Any other category is refused: core `category_allows` gives `MoveRefused` → 409 on the portal; the admin shows no button and a forged post is refused.
- Opening the pair in `ALLOWED` must not let any other move reach `approved` early. Only `request_retainers` uses it.
- Regenerate the remote schema (the move enum). Update the docstrings in `moves.py`/`stages.py`, `__init__`, the pyproject description and the README release paragraph.

**Never:**
- No change to the doctor's `approve`, to `staff_approve` or to `APPROVABLE_CATEGORIES`.
- No records, STL or prescription steps for retainers. No new stage.
- No patient name in events or logs (AD-23).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Request | The assigned Clinical User (or a Clinical Manager) on a paid retainers WO in Assigned clicks Request retainers | The WO is Approved on the portal; the history row names the move and the actor; the event updates the admin list | A stale version shows the message and the page reloads |
| Other category | The same move posted on a `tps_in_house` WO | 409; nothing changes | No button is shown |
| Not yet assigned | A retainers WO in `pending_assignment` | No button | A forged post → 409; nothing changes |
| Wrong stage | A retainers WO in `pending_payment`, `pending_registers_upload` or already `approved` | Refused | 409 |
| Stage table | `check_transition(assigned, approved)` | Allowed; `(pending_assignment, approved)` is still refused; the other moves are unchanged | — |

</frozen-after-approval>

## Code Map

- Baselines: portal = `baseline_revision`; mytp-core 937cf6e3aeac761133a13fd2383217def9569d54 (0.44.0); mytp-admin 30493b04aa3d00bed718ef0959d0a09a98bc7e17. Branch `feat/11-13-retainers-requested` is already checked out in all three; commit nothing. Vendor 0.45.0 into both apps from the local core branch with `MYTP_CORE_REPO=../mytp-core scripts/vendor-mytp-core.sh` (a local tag `v0.45.0` is allowed for vendoring). The admin has no .venv: use `/private/tmp/claude-501/admin-venv2/bin/python`; install the new wheel into it before running the admin suite.

- `../mytp-core/mytp_core/stages.py`:
  - `STAGES`, `FINAL_STAGES`, `REASSIGN_STAGES`, `_allowed()`: add the explicit pair `assigned → approved` and update the docstring.
  - `tests/test_stages.py:66` pins `('pending_assignment','approved')` as refused; keep it, and add `('assigned','approved')` as allowed.
- `../mytp-core/mytp_core/moves.py`:
  - `_move(...)` in `_MOVES` (:40-57, `staff_approve` at :56); `MOVE_CATEGORIES` :61; `ASSIGNEE_MOVES` :64. The import-time `check_transition` loop is at :70-73.
  - Reuse `check_move`, `category_allows` (:90) and `staff_moves_from` (:97).
  - `tests/test_moves.py`: :22-26 pins the move names; mirror :219 and :234.
- `../mytp-core/mytp_core/contracts/remote.py:89`: the move enum comes from `STAFF_MOVES`. Regenerate `schemas/remote_work_order_changes.json`, which `test_the_schema_files_match_the_models` checks.
- Version: `pyproject.toml:7`, `__init__.py:61,72-74`, `tests/test_hub.py` (version pin), and the README release paragraph after 0.44.0's (~:1462).
- Portal `patients/service.py`:
  - `:528` `apply_move` (category check :556, assignee rule :560) and `:489` `_move_locked` (`_clear_proposal` :495): no code change expected, docstring only.
  - `notifications/receivers.py:9-13` `KINDS` (no change: Decision 3a).
- Portal tests to mirror:
  - `patients/tests/test_moves.py:244,255,271`;
  - `integration/tests/test_remote_work_orders.py:343,352`;
  - `integration/tests/test_vendored_core.py` (version).
- Admin:
  - `work_orders/forms.py:14-19` `MOVE_LABELS`: add the label.
  - `work_orders/views.py:178` `_forms`: no change.
  - Tests: `work_orders/tests/test_screens.py:213,226,237`.
- Vendoring: each app's `scripts/vendor-mytp-core.sh`, `requirements.txt` (portal :63, admin :43).

## Tasks & Acceptance

**Execution:**
- [ ] `../mytp-core`: in `stages.py`, `moves.py`, schemas, tests and the 0.45.0 version files, add the move and its pairs. The shared contract comes first.
- [ ] Portal: vendor 0.45.0; add `patients/tests/test_moves.py` and `integration/tests/test_remote_work_orders.py` cases for every I/O row; update the `apply_move` docstring. The region applies the move.
- [ ] Admin: vendor 0.45.0; add the `forms.py` label; add `test_screens.py` cases (button only on retainers, forged post refused).
- [ ] `architecture-portal-admin.md` AD-21 note: the retainers shortcut.

**Acceptance Criteria:**
- Given 0.45.0 vendored in both apps, when each suite runs, then it passes.
- Given a paid retainers WO in Assigned on the admin file, when the assigned Clinical User requests the retainers, then the portal and the admin list show Approved, and epic-sales-finance's "not approved" check treats the case as approved.

## Implementation Notes

- The implementer was Sonnet.
- Core 0.45.0:
  - `ALLOWED[ASSIGNED]` gains `APPROVED`, gated to the `request_retainers` move in `check_transition` (review row 1).
  - New move `request_retainers` with `MOVE_CATEGORIES['request_retainers'] = ('retainers',)`.
  - The schema enum is regenerated, and the version files and README are updated.
- Portal: vendor 0.45.0; tests; `apply_move` docstring; the AD-21 note in `architecture-portal-admin.md`.
- Admin: vendor 0.45.0; the label "Request retainers from the maker"; tests. Two version pins were updated (`interface/tests/test_vendored_core.py`, `layout/tests/test_deploy.py`).
- The wheels in both apps were built from the local core branch with a local `v0.45.0` tag on a stash commit. Delete that tag before committing core, and re-vendor from the auto-tag after the core merge.
- Suites before review:
  - core: 2167 passed, 4 skipped;
  - admin: 1972 passed, 12 skipped, no missing migration;
  - portal: 5307 passed, 17 skipped, 11 known local WeasyPrint failures, no missing migration.
- Suites after the review patches: core 2167 passed; admin 1973 passed, no missing migration; portal 5308 passed, 17 skipped, 11 known WeasyPrint failures, no missing migration.

## Plan Change Log

## Review Triage Log

Pass 1 (quick lens, Opus, 2026-12-02): 2 findings — 0 high, 1 medium, 1 low, 0 false, 0 maybe-false.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | The new `assigned → approved` pair in `ALLOWED` is open to every caller. `check_transition` reads `move` only for same-stage transitions, so the portal's raw `move_work_order` (no move name) could approve any category from Assigned. The changed test at `test_work_orders.py:346` hid it. | medium | patch | Confirmed in `stages.py:86-98`. No production caller of `move_work_order` today, so the risk is latent, but it breaks the Always rule "only `request_retainers` uses it". The only `check_transition` callers are core's import loop and the portal's `_move_locked`, and both pass the move name; the admin never checks transitions. The pair is now gated to `request_retainers`, and the refusal test is restored. |
| 2 | No test has the assigned Clinical User make the move, though the AC and the matrix name them. | low | patch | Direct: one admin screen test signed in as the assigned Clinical User, and one portal remote-write test with that user's role. |

## Verification

**Commands:**
- `cd ../mytp-core && ../.venv/bin/python -m pytest -q`: all pass; the schema files match.
- Portal (repo root): `FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" DATABASE_URL="sqlite:///$TMPDIR/wt1113.sqlite3" ../.venv/bin/python -m pytest -q -p no:cacheprovider --tb=line`: 0 failures beyond the known local WeasyPrint ones; `manage.py makemigrations --check --dry-run`: none missing.
- Admin: `/private/tmp/claude-501/admin-venv2/bin/python -m pytest -q -p no:cacheprovider` with `SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver DATABASE_URL=sqlite:///$TMPDIR/adm1113.sqlite3` and the same two keys plus `ALLOW_FAKE_VERIFICATION=True`: all pass.

**Manual checks:**
- On dev and admindev, a paid retainers WO in Assigned is requested from the admin file and shows Approved on both. The same move on another category is refused. If dev has no paid retainers case, check it over the remote API in the admindev shell inside a rolled-back test, as in 11.1.

## Staging

Merged 2026-12-02:
- mytp-core #13 (merge f58691a, tagged `v0.45.0` by the auto-tag workflow after a green CI).
- mytp-admin #59 (merge 9c111ac), including a re-vendor from the tag (bc251fc).
- portal #180 (merge d69c85f), including a re-vendor from the tag (66b6a1f).

The master CI runs were green and deployed:
- admindev runs release 9c111ac with core 0.45.0;
- dev and dev-ae run release d69c85f with core 0.45.0;
- `/healthz` is ok on all three.

- Done in the dev shell, inside a transaction that was rolled back (dev has no retainers work order yet; it has 3 retainers products):
  - On an assigned `tps_in_house` case, `apply_move('request_retainers')` is refused (`MoveRefused`); stage and version are unchanged.
  - The raw `move_work_order` to approved is refused (`InvalidStageTransition`).
  - With the same case's product switched to a retainers product, the move gives stage `approved`, with a history row naming `request_retainers` and the admin actor.
- Open: the browser check of the admin button. It is shown only on a retainers case in Assigned, and it is clicked by the assigned Clinical User. It needs a paid dev retainers case, which needs a finished treatment first or 11.8's manual work order, and the Clinical Manager and Clinical User accounts on admindev. Run it with 11.1–11.3's open checks.
