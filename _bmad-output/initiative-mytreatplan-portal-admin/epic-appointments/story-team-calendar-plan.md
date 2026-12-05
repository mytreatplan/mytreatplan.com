---
title: 'Team calendar'
type: 'feature'
ticket: '9'
created: '2026-12-05'
status: 'ready-for-dev'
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

## Staging
