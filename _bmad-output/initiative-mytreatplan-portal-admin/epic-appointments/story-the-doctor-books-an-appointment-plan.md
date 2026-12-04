---
title: 'The doctor books an appointment'
type: 'feature'
ticket: '6'
created: '2026-12-04'
status: 'done'
baseline_revision: 'ed87c39'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/epic-appointments.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-slot-holds-and-the-availability-lookup-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-calls-left-and-the-last-call-warning-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Doctors can only see calls that staff record. They cannot ask for a call themselves, so every call is arranged by WhatsApp or email.

**Approach:** From Assigned through Approved, while calls are left (12.4's `can_book`), the patient file offers "Book a call". It opens a booking page listing the assigned specialist's free slots of the case's minutes, from 12.5's hub lookup, in the doctor's zone. Choosing a slot places the hold (12.5), then records a `requested` / `booked` appointment and its `appointment.recorded` event, without changing the stage. When the admin site applies the event, the hold firms and the specialist gets an Inbox alert. Portal and admin only; no core release (core already carries `requested` and `booked`).

## Boundaries & Constraints

**Always:**
- One case per booking. The length is the case's `call_minutes` (decision 11a). Slots come only from `availability.free_slots`, with its 72 working hours lead and the holds as busy.
- Never call the hub while the patient file renders. Slots are fetched only on the booking page.
- Order: own patient → window → `can_book` → `call_minutes` set → `place_hold` (outside any transaction) → in one transaction, lock the work order, re-check window, assignee and `can_book`, create the appointment, record the outbox event. If the transaction fails or refuses, release the hold (best effort; a pending hold lapses by itself after 15 minutes).
- The appointment id is generated on the GET and posted back as a hidden field. A POST whose id already exists is treated as success, so a double click books once and places one hold.
- Hub failures: `HubUnavailable` → "Booking is not available right now. Try again later." `SlotTaken` → "That time is no longer available. Pick another." with fresh slots. Any other refusal → "Booking is not available for this case." Never a traceback or an error code.
- The doctor never sees the specialist's name, title or zone (decision 7b). Requested rows show on the file as "Waiting for confirmation", with no link.
- The Inbox alert holds no patient data and no meeting link (AD-23): "Appointment request", the date and time in the specialist's zone, the region, and a link to the work-order file. It is posted only when the copy is first created for a `requested` / `booked` event (event dedup prevents repeats).

**Never:**
- Confirm, decline or expiry (12.7). The doctor cannot cancel or move a request in this story.
- Changing the case stage, or the `request_appointment` move and its email (decision 2a).
- A hold on 11.3's proposal (decision 8a).

**Decisions (user, 2026-12-04):**
- Picking a slot (1a): a "Book a call" button opens `patients/<code>/book/`, showing the next 10 free slots grouped by day, with a "Later days" link. Plain forms, as on the approval page.
- Last call (2a): a notice "This is your last call for this case" and a required "I understand" tick box before Book.
- Zero calls (3, user's own answer): "You have used all the calls for this case. To arrange another, open a support ticket." linking to the doctor site's support page (`{% url 'support' %}`, `accounts/urls.py:19`; a "coming soon" page until epic-support builds tickets there).
- Message on booking (4a): none. The page confirmation and the "Waiting for confirmation" row are enough.
- Inbox alert failure (5a): the alert is posted inside the event applier's transaction and is not swallowed, so a failure fails the event and it is retried.
- No core release (core 0.57.0 from 12.4 is vendored).
- Delegation (user, 2026-12-04): full, for 12.4, 12.6 and 12.7. Push, PR, merge when green after the branch checks of `coordination.md` §3, staging checks on dev, completion commit. Built in order 12.4 → 12.6 → 12.7; the session is cleared after 12.6.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Happy path | assigned case, 2 calls left, admin up | slots listed; book → requested row, hold firm, Inbox alert | — |
| Last call | 1 left | notice + required tick box (decision 2a); booking leaves 0 | — |
| Zero left | 0 left | no button; message with the support-page link (decision 3); POST refused | — |
| Outside window | pending assignment / delivered | no button; GET/POST 404 or refused | — |
| Admin down | `HubUnavailable` | "Booking is not available right now" | — |
| Slot taken | `SlotTaken` | message and fresh slots | — |
| Double click | same appointment id posted twice | one row, one hold | — |
| Reassigned between hold and save | assignee changed | hold released, refused | — |
| No minutes | `call_minutes` null | treated as unavailable | — |
| Other doctor's patient | foreign code | 404 | — |
| Event resent | duplicate `appointment.recorded` | one copy, one alert | — |

</frozen-after-approval>

## Code Map

- **Portal**
  - `appointments/models.py`: add the `BOOKED` origin (12.4 adds `REQUESTED`). Use `recorded_by_role='doctor'` with `recorded_by_uuid` null.
  - `appointments/service.py`: add `book(doctor, patient, appointment_id, start)`, modelled on `record` (~:122-156). Zones come from `profile.doctor_zone(doctor)[0]` and `specialist_zone(assignee)` (~:97). It emits `APPOINTMENT_RECORDED` with `event_payload`. `doctor_view` (~:276) shows `REQUESTED` rows labelled "Waiting for confirmation"; `_entry` (~:256) hides the link unless the row is confirmed.
  - `appointments/availability.py`: reuse `free_slots`, `place_hold` and `release_hold` from 12.5. Catch `SlotTaken`, `HubRefused` and `HubUnavailable` (`integration/hub.py:74-110`).
  - New views and urls for `patients/<code>/book/`, copying `approvals/views.py` (`login_required`, `csrf_protect`, `never_cache`, `own_patient` → 404, `messages` and a redirect). Include it in `mytreatplan/urls.py:72`. The `patients/` prefix is already in `PORTAL_PREFIXES`.
  - Templates: the booking page, and the button or contact message in `_appointments.html`. The block must render in the window even with no rows (12.4 already does this when there is an allowance).
  - Add the Spanish strings, then run `compilemessages -l es`.
- **Admin**
  - `calendars/events.py` `_store` (:44-62): post the alert when the copy is newly created with state `requested` and origin `booked`. Use `inbox.post([specialist], subject, body, link=reverse('work_orders_detail', ...))` (`inbox/__init__.py:8`). Recipient: an active, not-deleted specialist; skip an unknown one.
  - Tests go in `calendars/tests/`. Check that `pytest.ini` covers them.
- **No core release.** Core 0.57.0 (from 12.4) is already vendored.

## Tasks & Acceptance

**Execution:**
- [ ] Portal: origin, `book`, the booking views/urls/templates, the `doctor_view` changes, the Spanish strings.
- [ ] Admin: the Inbox alert in the applier.
- [ ] Tests for every row in the matrix. Fake the hub with the 12.5 test helpers. Skip the two-thread race on SQLite, as 12.5 does.

**Acceptance Criteria:**
- On staging, a dev doctor books a slot on an assigned case. The appointment shows as "Waiting for confirmation", the specialist sees the alert in the admindev Inbox, and the slot is no longer offered to dev or dev-ae.
- With admindev stopped, the booking page says booking is unavailable.

## Design Notes

- The hold is placed before the row is created, so a row never exists without a hold. A hold whose row was never written lapses on its own after 15 minutes (12.5 `PENDING_TTL`).
- If outbox delivery lags more than 15 minutes, the pending hold lapses before the event firms it. 12.5 accepted this risk; on staging the lag was about 90 s.
- Never call `release_hold` once the event may already have been applied, because a firm hold refuses region releases.

## Implementation Notes

- Repos and branches: `feat/12-6-doctor-books` in this repo (baseline ed87c39, 12.1–12.5 merged, core 0.57.0 vendored) and `../mytp-admin` (baseline fffb38d). No core change: do not touch `../mytp-core` or the vendored wheel. Commit in each repo on that branch; do not push.
- As built by 12.4 (`appointments/service.py`): `COUNTED = (REQUESTED, CONFIRMED)`, `calls_status(work_order)` → `CallsStatus(calls, used, left, can_book, last_call)` or None (no allowance = no limit), `can_book(work_order)`, `in_window(work_order)`, `record` (staff; sets `over_allowance` under the work-order lock). `REQUESTED` and `DECLINED` constants already exist in `appointments/models.py`; add only the `BOOKED` origin. A booking's row is never over the allowance (it is refused at zero), but set the field the same way as `record` for consistency under the same lock.
- 12.4 review item deferred here: `doctor_view` lists only `(CONFIRMED, CANCELLED)`; add `REQUESTED` rows, labelled "Waiting for confirmation", with no link (`_entry`). The calls-left line (`data-appointments-calls-left`) already renders; the Book button / zero-calls message goes next to it.
- Hub client: `appointments/availability.py` `free_slots(work_order, after=None, limit=10)` (raises `ValueError` without `call_minutes`), `place_hold(appointment_id, work_order, start, minutes)` (raises `SlotTaken`), `release_hold(appointment_id)`; failures are `integration.hub.HubUnavailable` / `HubRefused` (`HubLookupFailed` base). Reuse the 12.5 test fakes for the hub.
- Doctor-side page pattern: `approvals/views.py` + `approvals/urls.py` + `approvals/_case_approval.html` (`own_patient` → 404, `messages` + redirect, `<dialog>` via `static/js/dialog.js`). Support link: `{% url 'support' %}`.
- Admin alert: `calendars/events.py` `_store` and `inbox.post` (`inbox/__init__.py`); the alert link is `reverse('work_orders_detail', args=[work_order_id])`. Post inside the applier's transaction, not swallowed (decision 5a). Body: date and time in the specialist's `User.time_zone` and the region; no patient code, no link to the meeting.
- Any new admin test path must be listed in the admin `pytest.ini` testpaths; new Spanish strings need `compilemessages -l es` (edit the `.po` by hand if `makemessages` churns the whole file). Portal suite runs serially (no xdist); the 11 local WeasyPrint PDF failures in `invoices/tests` are known. Admin suite env: the CI workflow env (see `.github/workflows/ci.yml`), run serially, venv `/private/tmp/claude-501/admin-venv`.
- Tests with times: pass a fixed `now` to every clock-dependent call, or build times from the real clock consistently; never mix the two (the 12.5 holds test broke on 2026-12-04 that way).
- Sandbox: heredocs fail (write files instead); use `uv run --no-cache`; the sibling repo needs the sandbox off.

## Verification

**Commands:**
- Admin suite and portal suite pass. `makemigrations --check` is clean.
- Admin: 2570 passed, 13 skipped. Portal: 5964 passed, 17 skipped, 11 failed (the known local WeasyPrint PDF tests). `makemigrations --check` clean in both apps. (2026-12-04, main session, after the patches.)

## Review Triage Log

### Pass 1 (quick lens with a security focus, opus, 2026-12-04): high 0, medium 3, low 5

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | Under the lock `book` checked only that an assignee exists, not that it is the one the hold was placed for; the reassign test set it to None | medium | patch | 5bf7bf9: the assignee seen before `place_hold` must match under the lock, else refused and released; tested with another UUID and with None. |
| 2 | A double click: the second POST hit the `bookable`/tick checks before `book`'s "already booked" path and showed an error after a booking that worked | medium | patch | 5bf7bf9: an id already on the current work order redirects with the success message before those checks; the second response is asserted. |
| 3 | "Later days" jumped to the next day (skipping the rest of a day with more than 10 slots) and used the doctor's zone for a date admin reads in the specialist's zone | medium | patch | 5bf7bf9: `?from=<UTC instant>`; the hub is asked from that instant's date in the specialist's zone with limit 20, slots up to `from` dropped, next day when a full page filters to nothing; tested (15-slot day, Auckland vs Madrid, bad `from`). |
| 4 | The in-transaction "existing row" branch did not compare the start or the work order | low | patch | 5bf7bf9: success only for the same case and start; otherwise refused without releasing the saved row's hold. |
| 5 | The failure path could release the hold of a row another request had committed | low | patch | 5bf7bf9: `_release_unless_saved`. |
| 6 | A past request still reads "Waiting for confirmation" | low | reject | 12.7's job declines an unconfirmed request 24 working hours before its start, so none reaches its start unconfirmed. |
| 7 | Test gaps: the release stub never asserted it was called; no test for another case's appointment id | low | patch | 5bf7bf9. |
| 8 | A `place_hold` timeout may leave a pending hold for 15 minutes | low | patch | 5bf7bf9: best-effort release on `HubUnavailable`, swallowed; tested. |

Suspicions found false: another doctor's patient (404 on GET and POST), an id of another doctor's appointment (refused before the hold), starts not offered (admin's `offerable` answers `slot_taken`), CSRF/caching, hub failures never shown raw, the patient file never calls the hub, no specialist name/title/zone to the doctor, the Inbox alert (once, in the applier's transaction, no patient code or link, inactive specialists skipped), Spanish strings, test clocks.

Deferred: a specialist day with more than 20 free slots of the case's length loses the slots after the 20th when paging (the hub's `after` is a date, `MAX_SLOTS` 20); see deferred-work.md.

Commits: portal 40eb6ae + 5bf7bf9, admin bed792e.

## Staging

- Merged 2026-12-04: admin #77 (d1e05dc), then portal #195 (7bb777b); no core release (0.57.0 vendored). Master merged into both branches after the colleague's 13.11 and 13.8 (core 0.59.0) landed; suites rerun green. The admin master CI failed once on the flaky orders test (deferred-work) and passed on rerun; deploys to dev, dev-ae and admindev green.
- Check (one script, run from the main session at the user's request): on dev case 059b37c0 (pending_registers_upload, 3 calls of 25 min) with a temporary Mon–Fri week for the specialist, the file showed Book a call, the booking page listed 10 slots, booking 2026-12-10 08:00 UTC gave a requested/booked row and "Waiting for confirmation"; on admindev the copy was requested/booked, the hold firm and the specialist had exactly one "Appointment request" alert with no patient code; the slot was no longer offered. Cleanup: request cancelled without messages, copy cancelled and hold released, alert and temporary week removed. ALL PASS.
- Owed by hand, with 12.5's: with admindev stopped, the booking page says booking is unavailable.
