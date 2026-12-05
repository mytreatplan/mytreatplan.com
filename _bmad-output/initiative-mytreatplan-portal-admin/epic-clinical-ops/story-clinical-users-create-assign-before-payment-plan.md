---
title: '11.17 Clinical Users create; assign before payment'
type: 'feature'
ticket: '17'
created: '2026-12-05'
status: 'ready-for-dev'
baseline_revision: 'after 11.16 merges (core, admin, portal master)'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
repos: ['mytp-core', 'mytp-admin', 'mytreatplan.com']
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/epic-clinical-ops.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-manual-patient-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-manual-work-order-plan.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-clinical-ops/story-find-doctors-by-name-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:**
- Only the Sysadmin and the Clinical Manager can create patients (11.7) and manual work orders (11.8).
- A case can be assigned only in Pending assignment, which a case reaches only once paid. While a doctor delays a payment, nobody can start on the case.

**Approach (design B):** a mytp-core release (**0.63.0**, reserved in coordination.md §1), a portal part and an admin part.

1. **A real stage, plus a "payment pending" mark.** An unpaid case that staff assign leaves Pending payment and moves through the normal stages (Assigned, records, prescription, appointment, development, review). It carries a new `payment_pending` mark, so every stage-keyed feature keeps working unchanged.
2. **What waits for payment:**
   - The approve moves (`approve`, `staff_approve`, `request_retainers`) are refused while the mark is set.
   - The doctor's call booking also waits, because the call allowance is recorded at payment.
3. **On payment**, the portal's `paid` hook handles a marked row:
   - it adopts the order line and records the allowance;
   - it clears the mark, without moving the stage;
   - it sends a sync event, so the admin posts the specialist an inbox notice.

   The hook no longer skips a row that has left Pending payment. An unassigned row moves on as today.
4. **Places that find unpaid cases by stage** switch to the mark, or to "unpaid", where they mean "unpaid": manual rows, the cart check, `blocking_work_order` (an unpaid case must not block its own payment), transfer holds, cancel, expire and reopen, the deletion blocker, and `fill_call_allowance`.
5. **Clinical Users create.**
   - Core gives them a create scope on `doctor_patient` and `patient_work_order`, for any active doctor of a region (no assignee exists yet at creation).
   - A work order a Clinical User creates is assigned to them at once.
   - The admin's 11.16 doctor search widens, for the New patient doctor step only, to any active doctor of the region for a Clinical User.
   - The admin `REMOTE_EXCEPTIONS` entries for these two pairs are removed.
6. **Staff assign before payment.** `assign` (from Pending payment, to Assigned with the mark) and `reassign` are allowed for any case in Pending payment, manual or doctor-started (a bank-transfer hold).

## Boundaries & Constraints

**Always:**
- The one-live-case-per-patient rule counts an assigned unpaid case.
- Every refusal names the reason ("waiting for the doctor's payment").
- Every write is versioned and idempotent, as today.

**Never:**
- Approval of an unpaid case.
- A doctor booking a call on an unpaid case.
- A Clinical User seeing a patient other than through their cases.
- Patient names on the admin site (AD-23).

**Decisions (user, 2026-12-05):**
- 1a: Clinical Users create patients and work orders for any active doctor of the chosen region.
- 2a: a work order a Clinical User creates is assigned to them at once.
- 3a: on payment, a case with a specialist goes straight on, with no automatic proposal, and the specialist gets an admin inbox notice (skipped if it is already further along: no notice beyond the payment one).
- 4a: any case in Pending payment, manual or doctor-started, can be assigned early.
- 5b: the specialist works on an unpaid case normally; only the approval waits for the payment.
- 6a: a Clinical User sees patients only through their cases. After creating a patient they are offered "New work order for this patient".
- Design B (user, 2026-12-05):
  - 1a: the one-live-case rule counts an unpaid assigned case.
  - 2a: the doctor sees the real stage with a "Payment pending" badge. The case stays in their Pending payment block (and the cart) until paid, and the usual case emails go out.
  - 3a: the doctor cannot book calls until paid. Staff can record a call, which counts against the allowance once paid.
  - 4a: an unpaid case stays open until staff cancel it. The admin shows "Awaiting payment" and the days waiting.
  - 5a: unpaid assigned cases count toward workload, capacity and reports, with an "Awaiting payment" label on the admin work-order list and file.
- Full delegation (user, 2026-12-05): push, PRs, merge after the coordination.md §3 checks, and running the staging checks.

</frozen-after-approval>

## Code Map (from the investigation, 2026-12-05; re-check line numbers after 11.9 and 11.16 merge)

- **Core:**
  - `stages.py:24-79`: stages; `LIVE_STAGES` excludes pending_payment; `_allowed` (pending_payment goes only to pending_assignment or cancelled).
  - `moves.py:41-67`: moves; `ASSIGNEE_MOVES`; `staff_moves_from`.
  - `access.py:174-179`: `WorkOrderData` fields; `DOCTOR_PATIENT` and `PATIENT_WORK_ORDER` rules :272-285 and :363-383.
  - `validate` :517 forbids a Clinical User the ALL scope; `decide` :576 refuses ASSIGNED with no assignee. A new create scope is needed.
  - `contracts/work_orders.py:99-132`: event payload (add `payment_pending`).
- **Portal:**
  - `patients/models.py:134-199`: WorkOrder fields; `patients_one_live_work_order`.
  - `patients/service.py`:
    - `create_manual_work_order` :863-894 (assign when the actor is a Clinical User);
    - `manual_work_orders` :897-917;
    - `blocking_work_order` :505-516;
    - `_record_allowance` :955-966;
    - `create_work_orders_for_order` :1060-1093 (the `continue` at :1073);
    - cancel :1095-1106;
    - reopen :1138-1163;
    - refund :1166-1187;
    - deletion blockers :276-282;
    - hold for transfer :1029-1048.
  - Other places:
    - `cart/service.py:206-213, 349-371`;
    - `accounts/views.py:425-455`;
    - `approvals/service.py:41, 80`;
    - `appointments/service.py:69, 123, 155-158, 174, 198` (doctor booking gate);
    - `patients/management/commands/fill_call_allowance.py:34`;
    - `notifications/receivers.py` (case emails as usual);
    - `integration/work_orders.py` ~:190 (refuses assign for clinical_user; keep that for the move, but allow the creation path);
    - `integration/patient_work_orders.py:138`;
    - `patients/stages.py` (doctor labels and the badge).
- **Admin:**
  - `work_orders/views.py:104-112, 216-240, 292`: list, buttons, patient link.
  - `work_orders/events.py:31-76`: no event on a same-stage change; payment sends a sync.
  - `work_orders/proposals.py:158-163, 270-277`: proposals already skip assigned rows.
  - `calendars/availability.py:73`; `clinical_reports/reports.py:70, 90`; `clients/scope.py:37`; `patients/views.py:115-138`; `work_orders/new_views.py` (`may_create`, `_require_creator`, the patient search for a Clinical User); `permissions/matrix.py:150-152, 240-241`; `inbox.post`.

## Verification

- All three suites, and a migration (portal `WorkOrder.payment_pending`).
- Tests:
  - assign and reassign from Pending payment;
  - each approve move refused while marked;
  - doctor booking refused while marked;
  - the paid hook on marked rows (allowance, line, mark cleared, no stage move, sync event, inbox notice);
  - cancel, expire and reopen on marked rows;
  - the cart and home block offering a marked case without blocking itself;
  - `fill_call_allowance` skipping marked rows;
  - Clinical User creation (patient; work order assigned to them) and refusals for other roles;
  - workload, capacity and reports counting marked cases;
  - the "Awaiting payment" label and the days.
- Staging (admindev + dev):
  1. A Clinical User creates a patient and a manual work order for a dev doctor. It is assigned to them, marked "Awaiting payment".
  2. They request the records. The doctor sees the real stage with "Payment pending" and the case still in Pending payment and the cart.
  3. Approval is refused. The doctor's call booking is refused.
  4. The doctor pays by test card. The mark clears with no proposal, the specialist has an inbox notice, and the call allowance is recorded.
  5. A Clinical Manager assigns a second unpaid case before payment, then cancels it.
</content>
