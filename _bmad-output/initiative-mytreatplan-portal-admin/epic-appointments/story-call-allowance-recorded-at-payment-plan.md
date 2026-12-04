---
title: 'Call allowance recorded at payment'
type: 'feature'
ticket: '3'
created: '2026-12-03'
status: 'done'
baseline_revision: 'aafbe2fc5c605986df163ed1f07ded413b901279'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/epic-appointments.md'
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/epic-appointments/story-recorded-appointment-on-the-case-page-plan.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A case's calls and minutes per call depend on the product and on the doctor's subscription. Today they are computed from the current subscription, so a later downgrade would take a paid case's extra call away (decision 5a).

**Approach:** When a work order is paid, the region records on it the calls and the minutes per call, from the product plus the subscription's call extras at that moment. A command backfills the work orders that are already paid. 12.1's temporary length cap then reads what was recorded instead of the doctor's current tier. Portal only: no core release.

## Boundaries & Constraints

**Always:**
- The allowance is recorded once, in the payment transaction, on every work order that leaves `pending_payment` through the `paid` hook. That covers a new row, an adopted manual row (9.9/11.8) and a bank-transfer row moved on approval.
- It is computed with `catalogue.resolver.calls(product, subscription)`, with the subscription that `subscriptions.service.effective(doctor, day)` gives for the payment day (`order.paid_at`, in the site zone).
- A product without calls records none (both fields null). The case then has no calls.
- After it is recorded, nothing changes it: no subscription change, catalogue edit or re-run.
- The backfill is an idempotent management command. It only fills work orders that are paid and have no allowance yet, and it prints counts only (no codes, no names).

**Never:**
- Calls left, the warning or blocking a booking: those are 12.4 and 12.6.
- Showing the allowance to staff, or any core or admin change.
- Recording the allowance on a manual work order before it is paid.

**Decisions (2026-12-04):**
- Backfill (1a): the doctor's tier at the payment date, rebuilt from `SubscriptionChange`, falling back to `effective(doctor, paid day)` when there is no change log; catalogue extras are today's (best effort).
- 12.1's cap (2a): the work order also records `call_premium` (Premium at payment); the cap is 60 minutes when it is set, else 30.
- Delegation (3): full, as for 12.1 (push, PR, merge when green, staging check on dev with the backfill run there, completion commit). Built after 12.1, before 12.5.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected | Error |
|---|---|---|---|
| Paid, no subscription | VirtuaOrtho One product with 2 calls of 30 min | 2 calls, 30 min | — |
| Paid on Premium | Premium extras `{virtuaortho_one: {extra_calls: 1, minutes: 45}}` | 3 calls, 45 min | — |
| Later downgrade | the doctor drops Premium after payment | still 3 calls, 45 min | — |
| No calls | a product without calls | both null | — |
| Bank transfer | the row is held, then approved | recorded at approval, with the subscription of that day | — |
| Manual case adopted | an 11.8 row paid through an order | recorded at payment, not at creation | — |
| Backfill | paid rows without an allowance, run twice | filled once; the second run fills 0 | — |
| Cap (12.1) | recorded under Premium, recording a 60-minute call | allowed | — |

</frozen-after-approval>

## Code Map

- **Model:** `patients/models.py:134` `WorkOrder` gains `calls` and `call_minutes` (`PositiveIntegerField(null=True, blank=True)`) and `call_premium` (`BooleanField(default=False)`). Migration `patients/0011`.
- **Hook:** `patients/apps.py:25` registers `create_work_orders_for_order` (`patients/service.py:1027`) on `paid`, inside the payment transaction. Its loop over `_case_lines(order)` (:965) has three branches: move a held bank-transfer row (`_move_locked`), adopt a manual row (sets `order_line_id`/`order_id`), and create (`_create_work_order`, :936). Add a helper `_record_allowance(row, line, order)` called in all three, with an explicit save on the move and adopt branches. Doctor is `order.user`, product `resolver.product(line.product_id)`, day from `order.paid_at` in the site zone. The loop already skips rows that are not `pending_payment`, so a re-run never overwrites.
- **Calls:** `catalogue/resolver.py:365` `calls(product, subscription)` → `(count, minutes)` or None; it applies `Subscription.call_extras[product.category]` (`catalogue/models.py:299`) through core `calls_under` (`contracts/catalogue.py:931`). Reuse; don't reimplement.
- **Subscription at a date:** `subscriptions/service.py:550` `effective(user, day=None)`. History for the backfill: `subscriptions/models.py:129` `SubscriptionChange`.
- **Backfill:** a command `patients/management/commands/fill_call_allowance.py` (pattern: `accounts/management/commands/retry_vies.py`), not a data migration: it needs the catalogue snapshot and the subscription service.
- **12.1 seam:** the length cap in the new `appointments` service (12.1, marked temporary there, from `subscriptions/service.py effective(doctor).tier == PREMIUM`). Replace it with the work order's recorded value; a work order with no allowance falls back to 30.
- **Check before building:** that included cases (8.13) and 0-amount orders also reach the `paid` hook; add a test for each path found.

## Tasks & Acceptance

**Execution:**
- [ ] `patients/models.py` + migration -- the fields.
- [ ] `patients/service.py` -- `_record_allowance` in the three branches.
- [ ] `patients/management/commands/fill_call_allowance.py` -- the backfill.
- [ ] `appointments/service.py` (12.1) -- the cap reads the work order.
- [ ] Tests for every matrix row, including a downgrade after payment and the backfill run twice.

**Acceptance Criteria:**
- Given a dev case paid while the doctor is on Premium, when the subscription is ended from admindev, then the case still shows 3 calls in a dev shell.
- Given the backfill run on dev, then every paid dev work order whose product has calls has an allowance, and a second run fills none.

## Design Notes

- The allowance is stored on the work order, not the order line, because a work order can be adopted or moved by later payments, and every later story reads it from the case.

## Implementation Notes

- Branch `feat/12-3-call-allowance` in this repo only (baseline aafbe2fc; 12.1 and 12.2 are merged, core 0.55.0 vendored). Commit on that branch; do not push. No core release.
- The 12.1 seam, as merged: `appointments/service.py` `max_minutes(doctor)` (~:55-97, marked TEMPORARY), called by `record` (~:142) and by 12.2's `change` when the length changes (~:200). Replace it with a cap read from the work order: 60 when `call_premium` is set, else 30 (decision 2a), for both callers.
- New Spanish strings need `compilemessages -l es`. Portal suite runs serially (no xdist); the 11 local WeasyPrint PDF failures in `invoices/tests` are known. Venv `../.venv`.
- Sandbox: heredocs fail (write files instead); use `uv run --no-cache`.

## Verification

**Commands:**
- Portal suite: all pass; `makemigrations --check` is clean.

**Manual checks:**
- On dev: the acceptance criteria above. The command's output holds counts only.

## Review Triage Log

Quick lens (Opus), 2026-12-04.

| # | Finding | Verdict | Route | Evidence |
|---|---|---|---|---|
| 1 | The backfill can't tell "recorded as no calls" from "never recorded"; a later run can overwrite a hook-recorded no-calls row (and Premium no-calls rows are treated differently) | medium | patch | The filter is `calls__isnull=True, call_premium=False`; a product gaining calls later makes the next run fill a recorded row. Added `call_allowance_at`, set on every recording; the backfill selects on it. |
| 2 | No test for an included-case line (8.13), which the Code Map asks for | medium | patch | `included_consume` runs on `paid`; test added. |
| 3 | The zero-amount test can pass through the normal pay path | low | patch | `pay(...) if state != 'paid'`; now asserts the free path paid it. |
| 4 | `tier_at`'s choice of change by date is barely tested | medium | patch | Added: a later logged upgrade is ignored; a log starting after payment gives Basic. |
| 5 | A manual record whose catalogue row drifted gets Premium tier with Basic extras in the backfill | low | reject | Best effort per decision 1a; needs the held-terms copy in `tier_at`, an extra branch for a rare backfill case. |
| 6 | Payment day taken in the site zone while `effective()` documents a Madrid day | low | reject | The frozen block says "in the site zone"; differs only in the first hours after midnight on dev-ae at a term boundary. |
| 7 | The "Paid, no subscription" test runs with an Advanced doctor | low | patch | Fixture doctor is Advanced; test now uses Basic. |

Verification (2026-12-04, after the patches): portal 5868 passed, 17 skipped, plus the 11 known local WeasyPrint PDF failures in `invoices/tests`; `makemigrations --check` clean. Commits: abae9ee + db07f95.

## Staging

- Merged on 2026-12-04: portal #192 → 1c1fc7c (no core or admin change). CI was green. Deployed to dev and dev-ae.
- Checks on 2026-12-04, `fill_call_allowance` run twice on each site:
  1. dev, first run: 5 filled, 1 without calls or a doctor; second run: 0 and 0 (a second run changes nothing).
  2. dev counts: 6 paid work orders, all 6 recorded (`call_allowance_at` set), 0 unrecorded; 5 with calls (3-4 calls of 25 minutes), 2 Premium.
  3. dev-ae: no paid work orders; both runs 0 and 0.
- The cap that reads these fields (60 minutes with `call_premium`, else 30) was checked on staging through 12.1/12.2: a 45-minute call on 3abe4788 (not Premium) was refused.
