---
title: 'Clinical reports'
type: 'feature'
ticket: '10'
created: '2026-12-02'
status: 'done'
baseline_revision: '5ed4c2f81519f89cdcc673398b70a65b0c854bf0'
route: 'full'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/architecture-portal-admin/architecture-portal-admin.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** The Clinical Manager has no figures on the clinical workload: how many live cases each stage and each specialist holds, how many cases each specialist took per month, how long cases stay in each stage, and which proposals are not yet firm (Decision 6a, 2026-12-01).

**Approach:** The work is admin-only, in mytp-admin. A new `clinical_reports` area has four reports, each a screen with filters and a CSV export holding no patient data. Live figures come from `WorkloadEntry` and `AssignmentProposal`. The admin site keeps no stage history today, so a new append-only `work_orders.WorkStageChange` is written by the work-order events, and the two history reports read it (Decision 1a).

## Decisions

- **Decision (user, 2026-12-02, 1a):** the history for reports 2 and 3 is recorded on the admin site from the deploy onward (`WorkStageChange`). There is no backfill and no portal or core change.
- **Decision (user, 2026-12-02, 2a):** "assigned per month" counts the month a case first got a specialist; a reassignment does not count again.
- **Delegation (user, 2026-12-02, 3), the same as 11.2:**
  - I push the branch, open the PR, and merge after "merge".
  - I run the admindev checks over SSH and push the completion commit.

## Boundaries & Constraints

**Always:**
- **Area:** `clinical_reports` (already in `permissions/areas.py:82`; add it to `IMPLEMENTED_AREAS`). The Clinical Manager views and exports it (existing grant), and so does the Sysadmin. Every other role, the Clinical User included, gets a 403.
- **The four reports:**
  1. **Live cases:** a stage × specialist grid with totals. The rows are `WorkloadEntry.objects.live()` with the stage in `LIVE_STAGES`; unassigned cases go in a "Not assigned" column. Filters: region, product category.
  2. **Assigned per month:** specialist × month, counting the first assignment of each case (Decision 2a). Filters: date range, region.
  3. **Average days per stage:** for each stage, the mean and the count of completed stays (from entering a stage to leaving it) that ended in the date range. Filters: date range, region, product category.
  4. **Proposals not yet firm:** the `AssignmentProposal` rows with `state='pending'`, showing the specialist, the product category, the region, when it was proposed, `firm_after`, automatic or manual, and the proposer. The screen links each row to the work-order file; overdue rows (`firm_after` in the past) are marked.
- **CSV:** use the `AdminListView` export (BOM, `no-store`, the row cap, `central_data = True`, POST). A CSV never holds a patient code or name; report 4 identifies the case by the work order's UUID only.
- **Months and dates** are bucketed in the viewer's time zone, as the list date filters do. Deleted work orders (`deleted_at`) are left out of every report.
- **`WorkStageChange`:** one row per stage or assignee change seen in a `work_order.created`/`stage_changed` event: uid, region, from_stage, to_stage, assignee_uuid, product_category, at (the event's time), version.
  - A re-sent event with the same stage and assignee (the `sync_work_orders` re-send) adds no row.
  - An event older than the stored version adds no row.
  - The table holds no patient data.
- Specialist names come from one UUID→`display_name` map per report; an unknown UUID shows as "Former staff".

**Never:**
- No patient code or name on any report screen or CSV, and none in logs (AD-23).
- No change to the portal or mytp-core. No change to the reports of epic-sales-finance (`sales_reports`, `financial_reports`).
- No charts in this story; the reports are tables with totals.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Live grid | A: 2 in assigned, 1 in in_development; 1 unassigned in pending_assignment; 1 deleted | A's row 2/1; Not assigned 1; the deleted one is not counted | — |
| Per month | A first assigned in Nov and reassigned to B in Dec | Nov: A 1; Dec: nothing for B (the first assignment only) | — |
| Days per stage | A stay in `assigned` from 1 Dec 10:00 to 3 Dec 10:00 | assigned: 2.0 days, count 1; a stay not yet left is not counted | — |
| Re-sent event | sync re-sends the same stage and assignee | no new `WorkStageChange` row | — |
| Proposals | One pending and overdue, one firm | Only the pending one, marked overdue | — |
| CSV | Export of any report | No patient code or name; the filename and cap follow the list convention | Over the cap: the refusal message |
| Access | A Clinical User or a sales role opens `/clinical-reports/` | 403 | — |

</frozen-after-approval>

## Code Map

- `mytp-admin/permissions/areas.py:82` (`clinical_reports`), `permissions/urls.py:12` `IMPLEMENTED_AREAS`, `permissions/matrix.py:145` (the Clinical Manager's `_VCE` grant; Sysadmin at :96; the Clinical User has none at :148). `permissions/decorators.py` `area_required`.
- `mytp-admin/lists/views.py`:
  - `:96` `AdminListView` (`export()` at :292, `SafeCSVExport` at :67, `csv_safe` at :49);
  - `as_view(action='export')` refuses unless `central_data = True` (:153-155).
  - A grouped report can use a `values().annotate()` queryset, or a small custom table over a list of dicts.
- `mytp-admin/lists/filters.py:45` `AdminFilterSet` (`date_field`, `region_field`, the time-zone handling), `:21` `DateRangeCheck`. `lists/sample.py:161` is a second CSV example.
- `mytp-admin/work_orders/models.py`: `:19` `WorkloadEntry` (`.live()`, `at`, `stage`, `assignee_uuid`, `product_category`, `region`, `deleted_at`) and `:74` `AssignmentProposal` (state, `firm_after`, `automatic`, `proposed_by`).
- `mytp-admin/work_orders/events.py:33` `_apply`: it overwrites in place. Capture the previous stage and assignee before saving, and write `WorkStageChange` when either changes and the version is newer.
- `mytp-admin/work_orders/tables.py:36` `render_assignee` (the name lookup pattern). `staff/models.py:132` `display_name`.
- Exports are not audited (`audit/registry.py` covers CHANGE views only); nothing to add.

## Tasks & Acceptance

**Execution:**
- [ ] `work_orders/models.py` + migration, `events.py`: add `WorkStageChange` and write it in `_apply`.
- [ ] New app `clinical_reports/`: `reports.py` (the four queries, pure functions over the filters), views (one `AdminListView` per report, with export), tables, filters, URLs, templates and an index page. Then `settings.py`, `mytp_admin/urls.py`, `permissions/urls.py`, `pytest.ini`.
- [ ] `clinical_reports/tests/`: every I/O row; each CSV has no patient code (assert that no seeded code appears); 403 for the other roles.
- [ ] `README.md`: the reports and the history table that starts at deploy.

**Acceptance Criteria:**
- Given seeded work orders and stage changes, when a Clinical Manager opens each report and exports it, then the figures match the seed and the CSV rows match the screen.
- Given the deploy, when the first events arrive, then `WorkStageChange` grows with them and the history reports include them.

## Verification

**Commands:**
- In the mytp-admin worktree `/Users/jadeandres/Library/CloudStorage/GoogleDrive-mytpdso@gmail.com/Mi unidad/Desarrollo Portal MyTreatplan/code/mytp-admin-11.10` (branch `feat/11-10-clinical-reports`; the baseline is a mytp-admin revision; work only there, never in ../mytp-admin, where 11.6 is being built at the same time): `/private/tmp/claude-501/admin-venv2/bin/python -m pytest -q -p no:cacheprovider` with `SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver DATABASE_URL=sqlite:///$TMPDIR/adm1110.sqlite3 FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" ALLOW_FAKE_VERIFICATION=True`: all pass. `manage.py makemigrations --check --dry-run`: no missing migration.

**Manual checks:**
- On admindev, a Sysadmin opens the four reports. The live grid matches the dev work orders, and each CSV downloads with no patient code.

## Review Triage Log

Quick lens (Opus), 2026-12-02. Suite after the patches: 2030 passed, 12 skipped (admin-venv3, vendored core 0.45.0); `makemigrations --check`: none.

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `ProposalTable` exported proposed / firm-after in the viewer's zone while the filename says UTC | medium | patch | `lists/tables.py` `CreatedColumn.value` exports UTC with seconds; fixed with `utc_time()`, test with an Asia/Dubai viewer. |
| 2 | `first_assignments()` counted B as a first assignment when the first recorded row was an unassignment (A → none) | low | patch | The `earlier` subquery only checked `assignee_uuid`; it now also matches an earlier `from_assignee_uuid`; test added. |
| 3 | The grid's row count and export cap counted the Total row | low | patch | `_Counted(len(table.data))` included the appended Total; `grid_table` now gives `report_rows`; test at the cap boundary. |
| 4 | Reports 2 and 3 read every matching `WorkStageChange` row in Python on each view | low | reject | Real but small while the history starts at the deploy; bounding it means a date pre-filter with a look-back for stays, which adds complexity. Revisit if the reports slow down. |

**Implementation notes:** `WorkStageChange` gained `from_assignee_uuid` (not in the plan) so a reassignment of a case assigned before the deploy is not taken for a first assignment. Report 3 applies the date range to the day each stay ended, so its filter does not narrow the rows.

## Staging

- mytp-admin PR #61 merged as `3f8133eec7564f7493b60b154acc6e10fa2c9587` (head 12e56fa); master run 46923746259: test and deploy-staging green, admindev on that release. Suite 2030 passed locally.
- admindev checks (2026-12-02, rolled-back shell): `work_orders.0005` applied; as a Sysadmin the four reports and their CSVs answer 200 with `-UTC.csv` file names and no patient code (6 known codes searched); the live grid total (3) matches the live work orders in live stages on admindev (3); a Clinical User gets 403 on the index and the live report.
- Open: `WorkStageChange` was empty at the check (no event since the deploy); it fills as dev work orders move. The by-eye look at the four screens is the user's.
