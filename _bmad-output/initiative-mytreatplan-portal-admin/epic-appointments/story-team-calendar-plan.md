---
title: 'Team calendar'
type: 'feature'
ticket: '9'
created: '2026-12-05'
status: 'done'
baseline_revision: '4d09fed'
route: 'full'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
repos: ['mytp-admin']
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/epic-appointments.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-my-calendar-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A Clinical Manager can't see the team's calls in one place. `team_calendar` is a placeholder owned by epic-clinical-ops.

**Approach:** The `team_calendar` area (`/team-calendar/`, Clinical Manager and Sysadmin, as the matrix already says) reuses 12.8's agenda builder and templates for every specialist. It has Day, Week and Month views in the viewer's zone, a "Specialist" select and the same per-user switch for cancelled and declined calls. The area's owner moves to epic-appointments. Admin only, no core release, no migration.

## Boundaries & Constraints

**Always:**
- **Data and views.** The same views, navigation params, item kinds, double-display rule, live-hold rule, labels and link rule as 12.8 (its frozen block). Each item also names its specialist (`display_name`).
- **The specialist filter.**
  - A "Specialist" select ("All specialists", then each of `calendars.views.specialists()`, active specialists ordered by name). It travels as the GET param `specialist=<uuid>`.
  - An unknown or inactive uuid falls back to All.
- **All specialists.**
  - Shows every appointment and bare hold in the range, including those of a former specialist (deactivated, or no longer a Clinical User). Their name comes from `User` (or "Former specialist" when no user is found).
  - Absences are shown for the active specialists only.
- **Time zone (decision 6a).** The viewer's zone, as activated by `UserTimeZoneMiddleware`, stated on the page ("Times in Europe/Madrid"). No working-hours line, since each specialist has their own zone.
- **The switch.** "Show cancelled and declined" reads and writes the same `User.show_released_appointments` through 12.8's `my_calendar_show_released`.
- **Access.**
  - `area_required('team_calendar')`. A Clinical User and the other roles without the area get 403.
  - `permissions/areas.py`: `team_calendar`'s epic becomes `epic-appointments`. Add it to `IMPLEMENTED_AREAS` and update `test_placeholders_skip_implemented_areas`. The h1 is the area label.
- README and the epic-clinical-ops mention updated.

**Never:**
- Editing anyone's week, absences or maximum here (that stays on the 11.2 `calendars` screens).
- Actions on calls, meeting links, patient names, or new `AppointmentEntry` fields.

**Decisions (user, 2026-12-05):** 6a (the viewer's zone); 7a (a specialist select with absences; former specialists' entries are kept under All); 1a with Month, 3b with the per-user switch (9a), and 4a with the doctor's name, as 12.8. 8a: built after 12.8 merges, with full delegation as for 12.7.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Two specialists | each has a call this week, All | both, each naming its specialist | — |
| Filter | `specialist=<A>` | only A's items and absences | — |
| Unknown filter | `specialist=garbage` | All | — |
| Former specialist | entry of a deactivated user | shown under All, with their name; not in the select | — |
| Zone | manager in Asia/Dubai | times in Dubai, stated on the page | — |
| Clinical User | GET `/team-calendar/` | 403 | — |
| Sysadmin | GET | 200 | — |

</frozen-after-approval>

## Code Map (mytp-admin)

- `calendars/views.py`: `team_calendar`. `calendars/urls.py`: `team-calendar/` (name `team_calendar`).
- `calendars/templates/calendars/team_calendar.html`, reusing `_agenda.html` and `_month.html`.
- `calendars/agenda.py`: the specialist name on items, and "all users" mode.
- `permissions/areas.py` (owner), `permissions/urls.py` (`IMPLEMENTED_AREAS`), `permissions/tests/test_matrix.py`.
- `calendars/tests/test_team_calendar.py` (new). README.

## Verification

- The full admin suite.
- Staging (admindev):
  1. A Clinical Manager sees two specialists' dev calls on the team calendar and filters to one.
  2. A Clinical User gets 403.

## Review Triage Log

Quick lens (Opus), 2026-12-05, on e7b3b74. The suite: 2679 passed, 13 skipped (SQLite). No correctness or security defects.

| # | Finding | Verdict | Action |
|---|---|---|---|
| 1 | Low: the tests' specialist-name checks were satisfied by the select's option text, not by the items | real (test quality) | patched in 39d0674: asserts on `item-specialist` and the month item text |
| 2 | Low: a test comment claimed a garbage-date case it did not exercise | real (test quality) | patched in 39d0674: posts `date=x` and asserts today's date |
| 3 | Note: no query-count guard for the All mode | accepted | added in 39d0674 |
| 4 | Note: the switch posted without a date drops `specialist` | not a defect | the template always sends the date |

Checked and correct: All vs. one, former specialists under All, absences of active specialists only, viewer zone stated, the filter kept through navigation, the shown-once and live rules in All mode, no My calendar regression, 403 for other roles, the switch's `return` allow-listed plus `has_access` (no open redirect), batched queries. Deviation: the view is in `calendars/team_views.py` (avoids a circular import with `my_views.py`).

## Staging

Merged as admin #81 (69c800a) on 2026-12-05. PR CI green (test 9m/11m). The master run 47510942113 passed test and deploy-staging, and admindev healthz is ok. Local suite: 2680 passed, 13 skipped (SQLite).

The user ran the read-only check (`c128/run129.sh`) on admindev on 2026-12-05: **ALL PASS**.
1. The manager's team calendar returns 200 and states the zone (Europe/Madrid). Under All it shows 2 specialists' names. Filtering to 395b3f1e shows only them (switch on for that step, then restored).
2. A Clinical User is refused (403).
