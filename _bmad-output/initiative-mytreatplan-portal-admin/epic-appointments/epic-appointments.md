---
type: epic
title: "Doctors and specialists meet on schedule"
parent: initiative-mytreatplan-portal-admin
covers: [P11]
after: []
assignee: ""
risk: medium
---

# Doctors and specialists meet on schedule

## Description

Appointments on both sides: the doctor requests one from the case page at least 72 h ahead within the stage rules, the specialist confirms; the specialist records appointments arranged by WhatsApp or email; the meeting link (entered manually for now) on the case page; call counts and length limits per product and subscription with a warning to the doctor; my calendar for admin users.

## Outcome

Calls happen on agreed slots within each product's allowance; the signal is a doctor on staging booking, the specialist confirming, and the link and remaining calls shown on the case page.

## Requirements

Completed at inception from the initiative's P11 and the source.

## Done when

1. A doctor sees only slots at least 72 h ahead from the assigned specialist and only in stages that allow it; the specialist confirms and the doctor is notified.
2. A specialist records an appointment arranged outside the site, and it appears on the case page.
3. The case page shows the meeting link and the calls left; the doctor is warned at the last call; Premium and Spark Advanced extras are counted.
4. Each admin user sees their own calendar, and the Clinical Manager sees the team calendar.

## Boundaries

Appointments only. Not the Zoom API or the account pool (Parked).

## References

- parent — _bmad-output/initiative-mytreatplan-portal-admin/initiative-mytreatplan-portal-admin.md, section Requirements (P11)
- reqs — ../MyTP_Reqs_Def_V1_21Oct2026_v3.docx (parent folder of the repo)
- architecture — the part-2 architecture document (bmad-architecture), once written

## Notes

- Handoff (2026-10-30, epic-subscriptions inception): Premium call extras are counted from the order line's snapshot at purchase, not the doctor's current tier.
- Waits on epic 10 because: it needs case page appointments block.
- Waits on epic 11 because: it needs specialist calendars, availability and assignment.
- Handoff (2026-11-26, from epic-case-lifecycle inception): the patient file's appointments block is a named template slot added by 10.4; this epic fills it and gates it by stage.
- Decision (user, 2026-12-01): epic 12 goes to the colleague who owns epic 11, because the two share specialists, availability, holds and the team calendar. The team calendar moves from epic-clinical-ops to this epic (raised while planning epic 11).
- Handoff (2026-12-01, survey by the session that first looked at this epic before handing it over; not yet sliced). The repos as they stand:
  - Case page slot: `patients/slots.py` `APPOINTMENTS`, registered with `slots.register(slots.APPOINTMENTS, name, template, context=fn(request, patient))`, rendered at `patients/templates/patients/patient.html` (`data-slot="appointments"`). It is not gated by stage: this epic gates it.
  - Stages: mytp-core `stages.py` (`STAGES`, `LIVE_STAGES`) and `moves.py`. `request_appointment` (assigned or prescription_done → pending_appointment) and `start_development` are staff moves. The doctor sees `pending_appointment` as "Appointment requested" (`patients/stages.py`). No "allows appointments" stage set exists. `patients.moves.register` is the hook for reacting to a move.
  - Assignee: `WorkOrder.assignee_uuid` (admin user UUID, no FK) plus the 10.10 proposal fields. The doctor never sees who the specialist is (no view, the `case_assigned` email names nobody): showing it is a decision for this epic. The admin directory in the config snapshot (`contracts/config.py` `AdminDirectoryEntry`: display_name, title, time_zone) can supply the name.
  - Admin side: no "specialist" role (six roles in mytp-admin `staff/models.py`); `User.time_zone` exists. Permission area `my_calendar` is already registered with owner epic-appointments (`permissions/areas.py`, `matrix.py`); `calendars` and `team_calendar` are stubs owned by epic-clinical-ops (move `team_calendar` here with the decision above).
  - Architecture: AD-21 puts calendars and slot holds on the admin site (hold references a work-order UUID only; the portal places the hold through a live hub lookup before recording the appointment, so a specialist serving several regions is never double-booked; admin down = booking unavailable). AD-1: appointments themselves are regional. The P11 row cites only AD-3, AD-21 and the times convention: no AD yet for the appointment entity, the hold schema, the meeting link or who counts calls.
  - Hub: the only appointment-shaped code is the staging `sample_availability` lookup (mytp-core `contracts/hub.py`, admin `interface/hub.py`, portal `integration/hub.py`), marked to be removed when this epic's real lookups exist.
  - Calls: `Product.calls` / `call_minutes` and `Subscription.call_extras` (`catalogue/models.py`), computed by `catalogue/resolver.py` `calls(product, subscription)` and core `calls_under`. `OrderLine` (`payments/models.py`) snapshots no tier, calls or minutes, so "Premium extras counted from the order line's snapshot at purchase" needs a snapshot story (on the order line or the work order, with a backfill and probably a core release). "Spark Advanced" is not modelled anywhere (product or category undecided). Premium's "two one-to-one sessions a year" and the longer call length for several cases were handed to this epic by epic-subscriptions (`epic-subscriptions/story-subscriptions-in-full-plan.md`).
  - Notifications: `case_pending_appointment` (email + SMS) already goes out on the `request_appointment` move. `Message` is unique per (`work_order_id`, `work_order_version`, `channel`), so appointment messages that do not bump the work-order version need their own key. No WhatsApp channel.
  - Times: portal stores UTC and shows the site zone (EU Europe/Madrid, AE Asia/Dubai); the doctor's `Profile.time_zone` is stored but not yet used by pages. Convention (architecture): specialists see their own zone, appointments store both zones.
  - Questions that were open when handed over: which stages allow booking; whether a doctor's request moves the case to pending_appointment or the appointment carries its own state; whether the doctor sees the specialist's name; where the call allowance is snapshotted; what happens when calls run out (block the doctor, let the specialist still record?); Spark Advanced as product or category; whether Premium's one-to-one sessions are in scope.
  - Draft split that was proposed (not agreed): 1 tracer: specialist records an outside-arranged appointment on the admin site, shown on the case page with its link, stage-gated; 2 edit link / reschedule / cancel with notification; 3 call allowance snapshot; 4 calls left and last-call warning on the case page; 5 holds and free-slot lookup on the admin site (after epic 11's availability); 6 doctor books ≥72 h ahead; 7 specialist confirms or declines; 8 my calendar (and now the team calendar); 9 refactor sweep.
- Handoff (2026-12-01, from epic-clinical-ops inception, 89948c4): specialists' working hours, absences and the free-slot function come from epic-clinical-ops entry 2 (11.2), shaped for this epic's slot holds; a hold references a work-order UUID only (AD-21). Admin area `team_calendar` (Clinical Manager only) moves here.
- Handoff (2026-12-01, from epic-clinical-ops 11.2, user decision 6b): specialists edit their own week and absences, not their maximum, from this epic's `my_calendar`. `calendars.service` (mytp-admin) already accepts the specialist for `replace_week`, `add_absence` and `remove_absence`; only the screen is missing. Free slots come from `calendars.availability.free_slots(user, *, after, duration=None, limit=1, busy=(), lead=72h)`, which returns `Slot(start, end)` in UTC. Pass the holds as `busy`.
- Decision (user, 2026-12-03, inception): the breakdown in `tickets.toml` (11 entries) is approved. The tracer is entry 1, a staff-recorded appointment shown on the case page. The least certain part, slot holds and the hub lookup (entry 5), comes right after it. Lanes: appointments 1 → 2; allowance 3 → 4; holds 5 → booking 6 → confirmation 7; calendars 8 → 9, beside 6–7. Entry 3 waits on 1 so that core releases and migrations do not collide.
- Decision (user, 2026-12-03, 1a): the doctor may book from Assigned through Approved: the first call, the review after planning, and refinement calls during clinical support.
- Decision (user, 2026-12-03, 2a): an appointment has its own state (requested, confirmed, declined, cancelled). A booking never changes the case stage. The staff move `request_appointment`, the `pending_appointment` stage and its email stay as they are, separate from the appointment's state.
- Decision (user, 2026-12-03, 3a + working days): the slot is held when the doctor requests it. An unconfirmed request is declined automatically 24 hours before its start, counted in working time: weekends and non-working days do not count. User's words: "take into account labour days for the expiry, weekends and non-labour days doesnt count for the time window".
- Decision (user, 2026-12-03, 10a): the 72 h lead before a bookable slot is also counted in working time. Booked on Friday, the earliest slot is Wednesday, which leaves the specialist time to confirm. Which days are non-working (the specialist's week and absences, regional public holidays, or both) is entry 7's `unknown`, settled in entry 5's plan.
- Decision (user, 2026-12-03, 4a): at zero calls left the doctor cannot book and sees a contact message. Staff can still record a call, which is marked as over the allowance.
- Decision (user, 2026-12-03, 5a): the call allowance (calls and minutes per call, from the product plus the subscription's call extras) is recorded on the work order at payment. This supersedes the 2026-10-30 handoff's "order line's snapshot" (same rule, stored on the work order).
- Decision (user, 2026-12-03, 6a): Spark Advanced is a product whose call count is one higher, with nothing extra to model. Premium's "two one-to-one sessions a year" are not tied to a case and are deferred (deferred-work.md).
- Decision (user, 2026-12-03, 7b): the doctor does not see the specialist's name or title.
- Decision (user, 2026-12-03, 8a): 11.3's assignment proposal does not hold the first-call slot. Slots are held when the doctor books or staff record a call.
- Decision (user, 2026-12-03, 11a): a doctor's booking is for one case and uses the case's recorded minutes per call. Staff record a longer call covering several cases with a length they choose, up to 60 minutes on Premium and 30 otherwise.
- Decision (user, 2026-12-03, 9): this epic is built in the main session, as epic 11 was.
- Decision (2026-12-03, from the inception check): the admin site keeps its own copy of each appointment (work-order UUID, specialist, times, state, no patient data), fed by `appointment` events from the region (entry 1). The confirmation list and the calendars (entries 7–9) read that copy. Meeting links must be https. The specialist is alerted in their admin Inbox.
- Decision (2026-12-03): the team calendar (Clinical Manager) is entry 9. Done when item 4 covers it together with each user's own calendar.
