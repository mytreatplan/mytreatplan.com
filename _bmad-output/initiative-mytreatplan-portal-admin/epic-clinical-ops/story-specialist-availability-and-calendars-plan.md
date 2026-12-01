---
title: 'Specialist availability and calendars'
type: 'feature'
ticket: '2'
created: '2026-12-01'
status: 'done'
baseline_revision: '380ed08aec1e4d277a00941d2f5aa03fccf71383'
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

**Problem:** The admin site does not know when a specialist can work. Automatic pre-assignment (11.3) and epic-appointments' slot holds both need each specialist's working hours, absences and case limit, plus one function that returns the earliest free slot.

**Approach:** This is admin-only work, in mytp-admin, with no core or portal change. A new `calendars` app stores, per specialist, a weekly pattern of working intervals in the specialist's own time zone, their absences and a maximum number of live cases. A calendar-wide setting holds the slot length and the default maximum. All of it is edited in the `calendars` area, which has a specialist list, one page per specialist and a settings page. `calendars.availability` provides the free-slot function. It reads live cases from `WorkloadEntry` and takes the busy intervals that epic-appointments will add for its holds.

## Decisions

- **1a:** A specialist is an active Clinical User who has not been deleted. No other role is listed or gets slots.
- **2:** The slot length is one setting for the whole calendar, 30 minutes by default. The Clinical Manager or the Sysadmin chooses it on the settings page, from 15, 30, 45, 60, 90 or 120 minutes. Intervals are stored on 15-minute boundaries. Slots start at the start of an interval and then every slot length after it, and a slot must end within its interval.
- **3a:** Several intervals per weekday are allowed, as long as they never overlap.
- **4b:** An absence is a range of dates and times in the specialist's time zone, so half days work. It blocks every slot it overlaps.
- **5b:**
  - The settings page has a default maximum of live cases, which the Clinical Manager or the Sysadmin sets. Blank means no limit.
  - Each specialist's own maximum, when set, overrides the default, and the specialist page can clear it back to the default.
- **6b:**
  - Specialists will also edit their own week and absences, but not their maximum. This story's service already accepts the specialist as the one making those writes, with the same rules and the same audit.
  - Their screen comes with epic-appointments' `my_calendar`, and that handoff is recorded in the epic. In this story only the Clinical Manager and the Sysadmin get the screens.
- **7:** The same delegation as 11.1:
  - I push the branch and open the PR.
  - I merge it when the user says "merge".
  - I run the admindev checks over SSH.
  - I write the completion commit.

## Boundaries & Constraints

**Always:**
- Store weekday intervals and absences as local wall-clock times in `User.time_zone`, and convert them with `zoneinfo` for each date, so a DST change moves nothing.
- Return slots in UTC.
- Every change goes through `calendars.service` and is audited (`AUDITED_VIEWS`), and every form asks for confirmation before saving (AD-11).
- The area belongs to the Clinical Manager and the Sysadmin, which the existing grants already cover.
- "Live cases" means the `WorkloadEntry` rows that are not deleted, whose `assignee_uuid` is the specialist, and whose `stage` is in `mytp_core.stages.LIVE_STAGES`.
- The specialist list has search and paging.

**Never:**
- No pre-assignment, proposals or product eligibility. Those are 11.3's.
- No holds, appointments, `my_calendar` screen or `team_calendar`. Those are epic-appointments'.
- No hub lookup, no portal or mytp-core change, and no patient data.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Earliest slot | Mon–Fri 09:00–14:00 Madrid, 30-min slots, now = Mon 10:10 | Thu 10:30 Madrid, returned in UTC | — |
| Half-day absence | Thu 09:00–12:00 is absent | Thu 12:00 | — |
| Busy hook | `busy` covers Thu 10:30–11:00 | Thu 11:00 | — |
| At the cap | Live cases ≥ the own maximum, or ≥ the default when there is none | `None` | — |
| No limit | No own maximum and a blank default | Slots as usual | — |
| 60-min slots | Interval 09:00–10:30 | Only 09:00 | — |
| No hours | Empty week | `None` | — |
| DST | The week crosses the end-of-March change | Local 09:00 stays 09:00 local | — |
| Bad interval | End ≤ start, overlaps a sibling, or is not on a 15-min boundary | Not saved | `ValidationError`, shown as a form error |
| Wrong actor | A Clinical User writes another user's week, or their own maximum | Not saved | `PermissionDenied` |
| Not a specialist | Another role, or an inactive or deleted user | Not listed; `None` | — |

</frozen-after-approval>

## Code Map

- `mytp-admin/staff/models.py:80-140` -- `Role` and `User` (`time_zone`, `is_active`, `deleted_at`, `display_name`). Read only.
- `mytp-admin/permissions/areas.py:80` -- the `calendars` area. Add it to `permissions/urls.py:12` `IMPLEMENTED_AREAS`. Keep the grants: Clinical Manager in `matrix.py:141`, Sysadmin covers every area at `:35`.
- `mytp-admin/permissions/decorators.py:8` `area_required`. `lists/views.py:96` `AdminListView` and `lists/scopes.py` -- follow the work-order list (`work_orders/views.py:86`, `tables.py`, `filters.py`) and an edit page such as `providers/views.py:126`.
- `mytp-admin/work_orders/models.py` -- `WorkloadEntry` (`assignee_uuid`, `stage`, `deleted_at`). Read only.
- `mytp-admin/audit/registry.py:15` -- `AUDITED_VIEWS`, and the test that every change view is audited.
- `mytp-admin/mytp_admin/urls.py` and `settings.py` `INSTALLED_APPS` -- wire up the new app.

## Tasks & Acceptance

**Execution:**
- [ ] `calendars/models.py` + migration -- the stored state:
  - `CalendarSettings`: one row, `slot_minutes` = 30 and `default_max_live_cases` null.
  - `SpecialistSettings`: one row per user, `max_live_cases` null.
  - `WorkingInterval`: user, weekday 0–6, `start`, `end`.
  - `Absence`: user, aware `start` and `end`, and an optional note.
- [ ] `calendars/service.py` -- the validated, audited writes, each with its actor:
  - replace a week; add or remove an absence; set or clear a maximum; update the settings;
  - the Clinical Manager or the Sysadmin may do all of these, and a specialist may write only their own week and absences;
  - anything else raises `ValidationError` or `PermissionDenied`.
- [ ] `calendars/availability.py` -- the function 11.3 and epic-appointments call:
  - `free_slots(user, *, after, duration=None, limit=1, busy=(), lead=72h)`;
  - `earliest_slot(user, **kw)`;
  - `live_cases(user)` and `max_live_cases(user)`.
- [ ] `calendars/` views, URLs, tables, filters, forms and templates -- three screens, each change behind a confirmation:
  - the specialist list: name, time zone, weekly hours, live cases against the maximum, next absence;
  - the specialist page: week editor, absences, maximum;
  - the settings page: slot length, default maximum.
- [ ] `permissions/urls.py`, `audit/registry.py`, `mytp_admin/urls.py`, `settings.py` -- turn the area on.
- [ ] `calendars/tests/` -- the I/O matrix, the service rules, a 403 for every other role on the views, the audit and the confirmation.
- [ ] `README.md` -- the calendars area and the function's contract.

**Acceptance Criteria:**
- Given a Clinical Manager, when they set a specialist's week and an absence, then the list shows the hours and the next absence, and the audit log has both changes.
- Given a Sysadmin, when they change the slot length and the default maximum, then the new values are used and the change is audited.
- Given a Clinical User or a sales role, when they open the calendars area, then they get a 403.

## Implementation Notes

- Baseline admin 380ed08. Implementer (Sonnet): new app `calendars/` (models + 0001, service, availability, forms, filters, tables, views, urls, templates, 49 tests); wiring in `permissions/urls.py`, `audit/registry.py` (5 audited views), `mytp_admin/urls.py`, `settings.py`, `pytest.ini`, README; two existing tests updated (`permissions/tests/test_matrix.py` implemented areas, `audit/tests/test_audit.py` exercises).
- Choices within the plan: `free_slots` returns `Slot(start, end)` (UTC); an interval cannot end at 00:00 (a day past midnight is two intervals); a maximum is at least 1; the search horizon is 400 days; `duration` may differ from the slot length but slots step by the slot length; the week editor is one text line per weekday (`09:00-13:00, 15:00-18:00`).
- Absences are stored as aware instants converted from the specialist's zone at entry (the Tasks wording); see triage row 3.

## Plan Change Log

## Review Triage Log

Pass 1 (quick lens, Opus): 4 findings — 0 high, 0 medium, 3 low, 0 false, 0 maybe-false (plus 1 split sub-claim rejected).

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| 1 | `AbsenceForm` makes the input aware in the signed-in user's zone before swapping in the specialist's, so a wall time ambiguous/non-existent in the manager's zone is refused | low | patch | Reviewer reproduced it in the shell (Madrid active, Dubai specialist, 2027-03-28 02:30). Parse naive, make aware in the specialist's zone only; test added. |
| 2 | Ambiguous or non-existent times in the specialist's own zone are accepted silently (fold=0) | low | reject | Two hours a year; the fix adds a guard. |
| 3 | Absences stored as UTC instants, not local wall-clock times as the Always rule says | low | reject | The plan's own Tasks line says aware start/end; results match the rule unless the specialist's time zone is changed afterwards, when the absence keeps its instant (a fixed period off). The fix reworks the model, service and tests. Told the user. |
| 4 | `CalendarSettings.get()` is `get_or_create`, so a GET inserts the settings row unaudited; per-row queries on the list | low | patch (row) / reject (queries) | `get()` made read-only (stored row or unsaved defaults); the row is created only in the audited `update_settings`; test added. Per-row queries are fine at 25 rows a page. |

## Design Notes

- `busy` is a list of `(start, end)` intervals in UTC, so epic-appointments can pass its holds without this story knowing what they are.
- `duration` defaults to the slot length from the settings.

## Verification

**Commands:**
- Work in ../mytp-admin on branch `feat/11-2-specialist-calendars` (already checked out); commit nothing. Python: `/private/tmp/claude-501/admin-venv2/bin/python`. Env for every command: `SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver DATABASE_URL=sqlite:///$TMPDIR/adm112.sqlite3 FIELD_ENCRYPTION_KEYS="test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE=" BLIND_INDEX_KEY="dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU=" ALLOW_FAKE_VERIFICATION=True`.
- `python -m pytest -q -p no:cacheprovider` -- all pass; `python manage.py makemigrations --check --dry-run` -- no missing migration.

**Manual checks:**
- On admindev, a Sysadmin sets a test week and an absence for a Clinical User account. `earliest_slot` in the shell gives the expected slot.

## Staging

Merged 2026-12-01: mytp-admin #56 (7422bd1, merge cdcacef). CI green, deployed to admindev, `/healthz` ok, calendars 0001 applied.

- Done, in the admindev shell inside a transaction that was rolled back (a temporary Clinical User in Europe/Madrid, since admindev has no Clinical User account):
  - The settings read creates no row; the defaults are 30 minutes and no limit.
  - The Sysadmin set the slot length to 30 and the default maximum to 5, a Mon–Fri 09:00–14:00 week, and a Thu 09:00–12:00 absence. `earliest_slot(after=Mon 2027-01-04 10:10 Madrid)` returned Thu 12:00 Madrid, as expected.
  - The changes made 7 audit entries.
  - A specialist setting their own maximum gets `PermissionDenied`.
  - After the rollback, admindev holds no settings, interval, absence or user rows from the check.
- Open: the browser checks (a Sysadmin's screens, and a 403 for other roles on `/calendars/`). The tests cover them; they need a person signed in. Run them with 11.1's open checks once the user creates the Clinical Manager and Clinical User accounts.
