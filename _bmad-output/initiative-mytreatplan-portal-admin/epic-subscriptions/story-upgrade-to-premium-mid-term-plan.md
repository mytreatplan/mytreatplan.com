---
title: 'Upgrade to Premium mid-term'
type: 'feature'
ticket: '8'
created: '2026-11-29'
status: 'built'
baseline_revision: '9bf2b40641bdc5c26d7160a586a2ace197b9d77f'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** An Advanced subscriber sees "Upgrade to Premium" but is sent back with "please contact us" (`purchase` refuses any paid holder), so nobody can move up mid-term, and the included cases cannot follow the new level.

**Approach:** A self-service upgrade from Advanced to Premium in the same commitment, with the end date kept. An annual (upfront) payer pays one order for the difference, prorated over the remaining months. The record becomes Premium when that order is paid. A monthly payer switches with no payment now and is charged Premium's monthly fee from the next charge. Both get the prorated difference in included cases.

## Boundaries & Constraints

**Always:**
- Only standard (not manual), `active` Advanced records with a paid term running today, whose group sells Premium in the same period. Anything else is refused with a message.
- The record keeps `started_on`, `ends_on`, `billing_period` and `auto_renew`. It changes only through `subscriptions.service` (`_write`, version-checked), with a new change reason `upgrade` that names the order (annual) or none (monthly).
- Proration uses the remaining months of the term (per Decisions). Money is Decimal, rounded to cents half-up, net, with VAT and gateways as today.
- One open upgrade order per record. A rerun or double click returns the open order. Paying a stale order after the record changed (renewed, dropped, already Premium) does not upgrade; it raises a Sentry error so staff can refund.
- The held fee after an upgrade is the Premium price for the rest of the commitment, which follows the 2026-11-29 hold decision.

**Never:** No downgrade or cancellation (8.9). No Basic → paid changes (8.5 owns them). No change to `charge_saved_card`, order expiry or the payments hooks beyond the re-price hook. No outbox events. No refunds.

## Decisions

- Decision (user, 2026-11-29, restated after implementation): remaining months = the whole months from the upgrade day to `ends_on`, rounded down; a month partly used is never charged. Term 1 Jan–31 Dec: 1 Jul → 6/12, 15 Jul → 5/12, 31 Dec → refused (none left).
- Decision (user, 2026-11-29): the difference is Premium's catalogue upfront price on the upgrade day minus the Advanced upfront list price the term was bought at (the held price, before any voucher), × remaining ÷ 12.
- Decision (user, 2026-11-29): a monthly payer becomes Premium at once with no charge now; every later month to `ends_on` is charged Premium's catalogue monthly price of the upgrade day, held for the rest of the commitment.
- Decision (user, 2026-11-29): included cases. Annual: a top-up of (Premium − Advanced count granted) × remaining ÷ 12, rounded down. Monthly: months paid at Advanced earn at Advanced's number; months paid at Premium earn at Premium's (the top-up grant earns the difference per Premium month paid).
- Decision (user, 2026-11-29): refused while `past_due`, while an annual renewal or renewal month is unpaid, and when no months remain ("Your subscription renews on X; you can choose Premium then").
- Decision (user, 2026-11-29): one plan, not split (about 2,300 tokens).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Annual halfway | Advanced 600 upfront, started 1 Jan, upgrade 1 Jul, Premium 1,200 | order 300.00 + VAT; paid → Premium, `ends_on` unchanged, invoice, receipt | — |
| Annual not paid | upgrade order expires | record stays Advanced | — |
| Monthly | Advanced 60/month, month 4 paid | record Premium today, no order now; month 5 charged 120 | — |
| Included cases | Advanced 6, Premium 12, halfway | +3 cases, ending with the term (monthly: earned as Decisions say) | — |
| Not eligible | Basic, Premium, manual, past_due, renewal month pending, Premium not sold | refused with a message; the screen shows no button | — |
| Voucher | code entered | refused: no vouchers on upgrades | — |
| Race | upgrade order and annual renewal on the same day | the stale one does not apply | Sentry error |

</frozen-after-approval>

## Code Map

- `subscriptions/service.py` -- `purchase` :787 refuses paid holders at :824-827: branch to a new `upgrade(user, subscription)`. `activate` :712 (refuses paid tiers at :748-751): add an upgrade branch recognised by a binding row, mirroring 8.6/8.7's `_RENEWING`/`_CHARGING_MONTH` contextvar for 0.00 orders. `_write` :592, change reasons :185-200 (add `upgrade`). `_purchase_of` :847 must still return the term's PURCHASE/RENEWAL, so the upgrade must not be a PURCHASE change. `_held_fee` :1718 returns None when the term order's line names another row, so after an upgrade it must return the fee of the upgrade instead. `is_held_month` :2115 is the pattern for a re-price hook. `upgrade_options` :426 (`can_upgrade`), `renewal_info` :1013.
- `subscriptions/models.py` -- a binding row `Upgrade(record, order_id unique, from/to subscription_id, amount, remaining_months, outcome, timestamps)`, or reuse `SubscriptionChange` plus a contextvar if a row is not needed. Migration `0008_upgrade` (plus the included-source choice).
- `catalogue/pricing.py` `price_subscription` :291 -- `held=` allows MONTHLY only (:312-321). Add a prorated upfront amount (e.g. `amount=` for an upgrade), still applying the `subscription` rule, currency and VAT.
- `payments/service.py` `create_subscription_order` :447 (pass the amount through), `_inputs` :227-231 (keep the upgrade amount on re-price through a `subscriptions_service.is_upgrade(order_id)` hook).
- `subscriptions/included.py` -- `grant_term` :57, `earned` :86-99, `_term_sources` :106-111 (one order today). Add a top-up grant with a new source (`subscription_upgrade`, `source_id` = upgrade order, or the record + day for monthly), with the same `ends_on`. `_term_sources` includes it. `included` must not import the subscription models.
- `subscriptions/views.py` `upgrade_purchase` :124-127 (the "contact us" redirect) and `upgrade.html` :77-78 -- a confirmation showing the amount, remaining months and end date (annual) or the next charge date and Premium fee (monthly). ES strings go in `locale/es/LC_MESSAGES/django.po`.
- `subscriptions/emails.py`, `tasks.py` -- an upgrade receipt (annual: invoice attached, following the 8.6 receipt) and a confirmation (monthly).
- Tests: `subscriptions/tests/test_upgrade_midterm.py` (new). Fixtures from `test_purchase.py` (`loaded`, `spanish`, `buy`, `pay_on_fake`, `ADVANCED_URL`/`PREMIUM_URL`) and `test_monthly.py` (`monthly`, `month`, `pay_months`). Update `test_upgrade.py:372` and `test_purchase.py:339-340`, which pin today's refusal.

## Tasks & Acceptance

**Execution:**
- [x] `subscriptions/models.py` + migration -- binding row, change reason, included source.
- [x] `catalogue/pricing.py`, `payments/service.py` -- prorated upfront amount, re-price hook.
- [x] `subscriptions/service.py` -- `upgrade`, eligibility, proration, `activate` branch, monthly switch, held fee after an upgrade, stale-order guard.
- [x] `subscriptions/included.py` -- top-up grant.
- [x] `subscriptions/views.py`, `upgrade.html`, emails, tasks, `django.po` -- confirmation, receipt, refusal texts.
- [x] `subscriptions/tests/test_upgrade_midterm.py` -- every matrix row; update the tests that pin the old refusal.

**Acceptance Criteria:**
- Given dev with Redsys's test terminal, when an annual Advanced doctor upgrades halfway, then they pay half the upfront difference, keep the end date, see Premium products, and get the invoice.
- Given a monthly Advanced doctor upgrades, when the job charges the next month, then it charges Premium's monthly fee.
- Given the full suite on PostgreSQL, then 0 failures; `makemigrations --check`, `check` and `msgfmt --check` are clean.

## Implementation Notes

- Remaining months: counted as `12 − n`, where n is the number of month starts after `started_on` up to the day (month n + 1 starts `started_on + n months`, as its monthly charge is due; relativedelta clamps the 29th-31st). So any day of month 7 gives 6, as the Decision's example and the matrix (1 Jan → 1 Jul: 300.00) say; the first month of the term gives 12, month 12 gives 1.
- Binding row `Upgrade` (`subscriptions/models.py`, migration `0008_upgrade`), outcomes `pending`, `applied`, `stale`, `expired`. A monthly switch writes an `applied` row with no order, which also holds the Premium fee (`_held_fee` reads it first) and is the `source_id` of its included-case top-up. `_UPGRADING` contextvar for a 0.00 upgrade order paid inside its creation.
- Refusals are `service.UpgradeRefused(reason, on=None)`; the views word them (`views.upgrade_refusal_message`). `service.purchase` of a standard paid holder branches to `upgrade` (period ignored). The Premium button and the upgrade reminder show for an Advanced doctor only while `upgrade_quote` accepts.
- Monthly: refused while a month of the term due by today is not paid (`month_pending`), so every month due after the upgrade day is a Premium month; the top-up (Premium − Advanced count, accrual monthly) earns by `paid_months` after the upgrade day only, the term grant keeps earning Advanced's number over all months.
- Annual renewal: refused while the term's `Renewal` row is declined, no card, unknown, not sold, or pending with its order still open; an abandoned "Renew now" order does not block. A term renewed in advance (started_on in the future) is `no_months_left` with `on` = its start ("renews on X").
- Stale payment: `_apply_upgrade` checks the record is still the same standard Advanced upfront row, active, same `ends_on`, and the payment day within the term; else `stale` + `_report` (Sentry error, "subscription purchase upgrade record changed: refund it: order <uuid>").
- `test_upgrade.py` / `test_reminder.py`: the Advanced doctors of the button and reminder tests now hold a running monthly term (`running`), since an Advanced record without a paid term is not eligible; the parametrised "paid level goes back" test is unchanged (an Advanced record without a term is now refused with a message, still a redirect). `test_purchase.py`'s refusal test now expects `UpgradeRefused(not_eligible)`.

## Plan Change Log

- 2026-11-29, before review (user restated decision 1 after implementation). Trigger: the decision's "month in progress counts as used" disagreed with its "any day of month 7 pays 6/12" example; the implementer followed the example (completed months only). Amended: Decision 1 (whole months from the upgrade day to `ends_on`, rounded down). Code: `_months_started` replaced by `_months_left(day, ends_on)`; 15 Jul now 5/12, the last month refused. Avoided: charging a partly used month. KEEP: everything else.

## Review Triage Log

Quick lens, pass 1 (2026-11-29): high 0, medium 0, low 7, false 0, maybe-false 0 (one finding rejected as a plan edit).

| # | Lens | Finding | Verdict | Route | Evidence |
|---|------|---------|---------|-------|----------|
| 1 | quick | `purchase` now hands a paid holder to `upgrade()`; `_purchase` view does not catch `UpgradeRefused` → 500 in a double-submit race | low | patch | `views._purchase` catches only `OrderRefused`, `NoPaymentMethod`, `OrderError`; `purchase` reads the record before the lock. Patch: catch it and show the refusal. |
| 2 | quick | Implementation Notes still describe the old proration rule | low | reject | The fix is an edit of this plan; the Plan Change Log records the change. |
| 3 | quick | Premium not sold: `_midterm` redirects with no message | low | reject | The screen shows no Premium button then (`upgrade_options` lists only buyable rows), so only a typed URL meets it; a fix adds a branch. |
| 4 | quick | "Renews on X" refusal is false with auto-renew off | low | patch | Message text is unconditional; reworded neutrally (direct correction). |
| 5 | quick | An open upgrade order paid across a month boundary charges the month just started | low | reject | Needs an order made in the last ≤24 h of a month and paid after it; the doctor pays the price quoted at the order; a fix adds re-quote/expiry branches. |
| 6 | quick | `month_pending` wording misleading for an `unknown` charge awaiting staff | low | patch | `upgrade_quote` raises it for any non-paid charge; wording corrected. |
| 7 | quick | `_grant_upgrade` Sentry text calls a monthly `Upgrade` row an order | low | patch | `_report` formats `order {id}`; `found.pk` passed for monthly. Direct correction. |
| 8 | quick | Rounding not tested through the service; monthly renewal-month refusal untested; race simulated | low | patch | Tests added for the first two; the simulated race exercises the same `_apply_upgrade` checks (rest rejected). |

After the patches: full suite on PostgreSQL 4,868 passed; `makemigrations --check`, `check`, `msgfmt --check` clean. Manual Redsys check on dev not done.

## Verification

**Commands:**
- `DATABASE_URL=postgres://... python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures.
- `python manage.py makemigrations --check && python manage.py check` -- expected: clean.

**Manual checks:**
- dev (Redsys test terminal): an annual upgrade halfway, paid; a monthly upgrade, then the next month charged at Premium.
