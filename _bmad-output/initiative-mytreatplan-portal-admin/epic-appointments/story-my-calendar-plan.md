---
title: 'My calendar'
type: 'feature'
ticket: '8'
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
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-slot-holds-and-the-availability-lookup-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-the-specialist-confirms-or-declines-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Specialists can't see their own calls and holds anywhere except one work-order file at a time. They also can't edit their own working week or absences: the 11.2 screen is Clinical Manager only, and `my_calendar` is still a placeholder.

**Approach:** The admin's `my_calendar` area (`/my-calendar/`, every role) shows the signed-in user's own appointments, bare holds and absences in Day, Week and Month views, in their own time zone. It reads only admin-side data: the `AppointmentEntry` copy, `SlotHold` and `Absence`, and for labels `WorkloadEntry` plus `ClientRecord`. Specialists also get "My working week" and "Absences" cards that edit their own calendar through the 11.2 `calendars.service`, reusing `WeekForm` and `AbsenceForm` in a modal. The agenda builder is shared, so 12.9's team calendar reuses it. Admin only: no mytp-core release and no portal change. One migration adds a per-user preference.

## Boundaries & Constraints

**Always:**
- **Views (decision 1a + month).**
  - Day, Week (the default) and Month, with Previous / Today / Next.
  - The state is in GET params: `?view=day|week|month&date=YYYY-MM-DD`. This is not a list page, so the 3.7 POST convention does not apply.
  - Bad or missing params fall back to this week, never a 500.
  - Weeks start on Monday.
  - Ranges are built from local midnight in the viewer's zone with `datetime.combine(day, time.min, tzinfo=zone)`. Never add `timedelta(days=1)` to an aware datetime without re-localising (DST weeks).
- **Layout (decision 2a).**
  - Day and Week: an agenda, one block per day, items in time order. Responsive and full width (the user's UI preferences).
  - Month, desktop: a Monday-first grid. Each day shows at most 3 compact items, then "+N more" linking to that day's Day view.
  - Month, phones: it collapses to the agenda list of days.
- **What appears (decision 3b + 9a).**
  - Confirmed calls, plain.
  - `requested` calls, marked "Awaiting confirmation".
  - Bare holds, marked "Held". These are live holds (`holds.is_live` / `_live`: firm, or pending and unexpired) whose `appointment_uid` matches no `AppointmentEntry`. Every appointment has a firm hold, so this avoids showing it twice.
  - Absences.
  - On My calendar, the specialist's working hours as one line per day.
  - Declined and cancelled calls are shown struck through with their state, only when the user's switch "Show cancelled and declined" is on. It is off by default.
  - The switch is stored on the user, as a new `User.show_released_appointments` BooleanField (default False, a migration in `staff`). It is set by POST to `my_calendar_show_released`, guarded by `my_calendar` CHANGE (every role) and audited. 12.9's team calendar uses the same switch.
- **Item label (decision 4a, user's order).** Time range · region · doctor's title and name · patient code.
  - The doctor comes from `WorkloadEntry.client_uid` → `ClientRecord` (title, first, last), batch-loaded with no N+1 queries.
  - When a part is missing (no workload row, no client), show "—" for it, or the first 8 characters of the work-order uid instead of the patient code.
  - The label links to `work_orders_detail` only when the viewer may open that file: `work_orders` access, and for the `assigned` scope `assignee_uuid == user.pk`. Otherwise it is plain text.
- Own items mean `AppointmentEntry.specialist_uuid == user.pk`, `SlotHold.specialist == user` and `Absence.user == user`, overlapping the range.
- **Editing (decision 5a).**
  - Only when `availability.is_specialist(request.user)`.
  - The cards sit below the calendar. Edit opens the existing `WeekForm` or `AbsenceForm` in a modal that fits the screen. Absences use an explicit `ZoneInfo(user.time_zone)`.
  - Writes go only through `service.replace_week`, `service.add_absence` and `service.remove_absence`, with `actor = user = request.user`. After a save, the calendar refreshes.
  - The absences card lists current and future absences, with delete.
  - New views:
    - `my_calendar_week`: GET form, POST save.
    - `my_calendar_absence_create`.
    - `my_calendar_absence_delete`: only the user's own absence; any other gives 404.
  - Each is guarded by `area_required('my_calendar', CHANGE)` and refused with `PermissionDenied` for a non-specialist. Each is in `audit.registry.AUDITED_VIEWS` with a driver in `audit/tests/test_audit.py`.
- **Non-specialists** (Clinical Manager, Sysadmin and the other roles) get the same calendar of their own items (usually empty), with no edit cards. `/my-calendar/` returns 200 for all six roles. Its h1 is the area label, as required by `permissions/tests/test_matrix.py::test_every_area_url_per_role`.
- Add `my_calendar` to `permissions.urls.IMPLEMENTED_AREAS`, and update `test_placeholders_skip_implemented_areas`. The URL name equals the area code, so the sidebar highlights it.
- Update the README's calendars section (it says the screen "comes with epic-appointments' `my_calendar`").

**Never:**
- The maximum of live cases on My calendar, or any manager-only service call.
- Meeting links, patient names or any new field on `AppointmentEntry` (AD-23; `test_the_copy_keeps_ids_times_and_state_only` pins its fields). No live `remote.read` to the regions.
- Actions on calls from the calendar (confirm, decline, cancel stay on the work-order file).
- The team calendar (12.9).

**Decisions (user, 2026-12-05):**
1. a: Week by default, with Day and Previous / Today / Next in GET params. Also a **Month** view as an option.
2. a: an agenda per day.
3. b: cancelled and declined shown struck through, but **as a per-user choice** ("so each specialist can choose whether to see them or not").
4. a + user: the label shows region, **doctor's name** and patient code ("specialists think first of the doctor they're going to talk to, then of the case"). It links to the file when allowed.
5. a: edit cards below the calendar, with modals.
6. a (12.9): the viewer's zone.
7. a (12.9): a specialist select with absences.
8. a: separate PRs, 12.8 then 12.9. Full delegation as for 12.7: push, PR, merge when green after the coordination.md §3 checks, staging checks on admindev, completion commit.
9. a: the cancelled and declined switch is saved on the user's account (one migration).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Specialist, week | 1 confirmed, 1 requested, 1 pending hold | 3 items; "Awaiting confirmation", "Held"; times in their zone | — |
| Appointment + its firm hold | entry and hold with the same uid | one item | — |
| Expired pending / released hold | `expires_at` past, or `released` | not shown | — |
| Declined, switch off / on | declined entry | hidden / struck through "Declined" | — |
| Toggle switch | POST | saved on the user, audited, also on next sign-in | — |
| Label | workload + client present | `10:00–10:30 · EU · Dr. Ana López · EU-7K3QX9MD` | — |
| Label, no workload | entry only | `… · EU · — · 1a2b3c4d` | — |
| Link | Clinical User, case reassigned to someone else | label plain, no link | — |
| Month | a day with 5 items | 3 shown + "+2 more" → Day view | — |
| DST week | the week of 2027-03-28, Madrid | 7 days, correct local times | — |
| Bad params | `?view=year&date=x` | this week | — |
| Edit week | specialist saves `09:00-13:00` Mon | saved via service, audited; free slots change | — |
| Edit as non-specialist | Clinical Manager POSTs `my_calendar_week` | 403 | — |
| Delete another's absence | pk of someone else | 404 | — |
| Area for every role | GET `/my-calendar/` as each of 6 roles | 200, h1 "My calendar" | — |

</frozen-after-approval>

## Code Map (mytp-admin)

- `calendars/agenda.py` (new): a shared builder. `build(users, *, view, anchor, zone, show_released, viewer)` returns the days (date, items, absences, working line) and the navigation dates. Items are dataclasses (kind, start/end local, state, label parts, link, specialist name for 12.9). It does the batch queries of `AppointmentEntry` (`specialist_uuid__in`), `SlotHold` (via a public live-holds helper; expose `holds.live(qs, now)` from `_live` without changing its behaviour), `Absence`, `WorkingInterval`, `WorkloadEntry` and `ClientRecord`.
- `calendars/views.py` (or a new `calendars/my_views.py`): `my_calendar`, `my_calendar_week`, `my_calendar_absence_create`, `my_calendar_absence_delete`, `my_calendar_show_released`. Reuse `WeekForm`, `AbsenceForm`, `_render_form`, `_form.html` and `form.html` (parameterise their testids if needed without breaking the 11.2 tests).
- `calendars/urls.py`: `my-calendar/` (name `my_calendar`) and the sub-paths above.
- `calendars/templates/calendars/my_calendar.html` and partials `_agenda.html` and `_month.html` (shared with 12.9), with the switch and the cards.
- `staff/models.py`: `User.show_released_appointments`, plus the migration.
- `permissions/urls.py`: `IMPLEMENTED_AREAS` += `my_calendar`. `permissions/tests/test_matrix.py`.
- `audit/registry.py` and `audit/tests/test_audit.py`: the new change views.
- `calendars/tests/test_my_calendar.py` (new). README.

## Tasks & Acceptance

1. The agenda builder plus its tests (overlap, double-display rule, live rule, released switch, labels, link rule, DST, month "+N more").
2. The `my_calendar` page with the three views, navigation and the switch.
3. The specialist edit cards and the views, audited.
4. The area is implemented, the matrix tests pass, README.
5. The full admin suite passes; `makemigrations --check` is clean.

## Verification

- `pytest` (full admin suite, CI env from `.github/workflows/ci.yml`); `manage.py makemigrations --check --dry-run`.
- Staging (admindev):
  1. A Clinical User with dev appointments opens My calendar. Week, Day and Month show them in their zone with the doctor's name.
  2. They change their working week. The free slots offered for their dev case change.
  3. The switch shows and hides a cancelled call and survives a sign-out.
  4. A Clinical Manager sees My calendar without the edit cards.

## Review Triage Log

Quick lens (Opus), 2026-12-05, on b50876b..0644a1a. The suite: 2662 passed, 13 skipped (SQLite).

| # | Finding | Verdict | Action |
|---|---|---|---|
| 1 | Low: an anchor date at the ends of the calendar (`0001-01-01`, `9999-12-31`) overflows in `agenda._period` and gives a 500 | real | patched in 6c3f677: an anchor outside 1900–2999 falls back to today; tests cover all three views |
| 2 | Minor: the bare-hold exclusion ran its subquery over the whole `AppointmentEntry` table; `select_related('region')` unused | real (efficiency) | patched in 6c3f677: only the candidate holds' uids are looked up |

Checked and correct: shown once (appointment vs. its hold), the live rule, the switch, overlap queries, DST boundaries, own-only edits (404 on another user's absence), no open redirect from the switch, CSRF, audit, the link rule, no patient names or links, batched label queries, migration 0007.

## Staging

Merged as admin #80 (69fd879) on 2026-12-05. PR CI green (test 9m/11m). The master run 47508978823 passed test and deploy-staging, and admindev healthz is ok. Local suite: 2662 passed, 13 skipped (SQLite).

The user ran the check (`c128/run128.sh`, session 5ae9ed59 scratchpad) on admindev on 2026-12-05: **ALL PASS (13/13)**.
1. Specialist 395b3f1e (Europe/Madrid). Week, Day and Month show the call at its local time, labelled with region, the doctor's name and the patient code. Admindev had no requested or confirmed call for an active specialist, so step 1 used a declined call with the switch turned on, then restored.
2. Saving a week through My calendar (303) changed the free slots (0 → 10). The original week (none) was restored.
3. The switch is saved on the user and kept after a new sign-in. The declined call shows with the switch on and is hidden with it off.
4. A Clinical Manager gets 200 with no edit cards, and a week write is refused (403).

The first run failed step 1 because of a script error (it looked for a declined call with the switch off); the product behaved as specified.
