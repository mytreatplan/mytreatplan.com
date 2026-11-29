---
title: 'Upgrade to Premium mid-term'
type: 'feature'
ticket: '8'
created: '2026-11-29'
status: 'draft'
baseline_revision: ''
route: 'full'
route_source: 'auto'
risk: 'high'
review: ''
review_source: ''
lenses_ran: []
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
- [ ] `subscriptions/models.py` + migration -- binding row, change reason, included source.
- [ ] `catalogue/pricing.py`, `payments/service.py` -- prorated upfront amount, re-price hook.
- [ ] `subscriptions/service.py` -- `upgrade`, eligibility, proration, `activate` branch, monthly switch, held fee after an upgrade, stale-order guard.
- [ ] `subscriptions/included.py` -- top-up grant.
- [ ] `subscriptions/views.py`, `upgrade.html`, emails, tasks, `django.po` -- confirmation, receipt, refusal texts.
- [ ] `subscriptions/tests/test_upgrade_midterm.py` -- every matrix row; update the tests that pin the old refusal.

**Acceptance Criteria:**
- Given dev with Redsys's test terminal, when an annual Advanced doctor upgrades halfway, then they pay half the upfront difference, keep the end date, see Premium products, and get the invoice.
- Given a monthly Advanced doctor upgrades, when the job charges the next month, then it charges Premium's monthly fee.
- Given the full suite on PostgreSQL, then 0 failures; `makemigrations --check`, `check` and `msgfmt --check` are clean.

## Implementation Notes

## Plan Change Log

## Review Triage Log

## Open Questions

1. **Remaining months: how are they counted?**
   - (a) *Recommended:* whole months not yet started. The month in progress counts as used, so remaining = 12 − months started since `started_on`. A doctor on day 1 of month 7 pays 6/12. This is simple, never charges for time already used, and matches monthly billing.
   - (b) The month in progress counts as remaining. On any day of month 7 the doctor pays 6/12; this favours the company.
   - (c) Days: (`ends_on` − today + 1) / days in the term. This is exact, but the amounts are odd and don't match "months".
2. **The difference: between which prices?**
   - (a) *Recommended:* Premium's catalogue upfront price on the upgrade day, minus the Advanced upfront list price the doctor's term was bought at (the held price, ignoring any voucher).
   - (b) Both prices from today's catalogue.
3. **Monthly payer: when do they become Premium?**
   - (a) *Recommended:* at once, with no charge now. The rest of the current month at Premium is free; the next charge and every month to `ends_on` are at Premium's monthly fee on the upgrade day, which is then the held fee.
   - (b) On the next charge date. Until then they stay Advanced, and the upgrade is scheduled.
4. **Included cases for a monthly payer after an upgrade.**
   - (a) *Recommended:* the Advanced grant stops earning at the upgrade month. A Premium top-up grant earns (Premium − Advanced count) × months paid at Premium ÷ 12, so the total earned per month follows the level paid that month.
   - (b) Recompute the whole term at Premium's count from the upgrade on, including months already paid at Advanced.
   For annual payers the top-up is (Premium − Advanced count granted) × remaining months ÷ 12, rounded down like `earned` today. This is assumed unless you say otherwise.
5. **Eligibility edge cases:** refuse while `past_due`, or during an annual renewal or renewal month that is still unpaid. Allow it in the last month (remaining 0 under 1a, so a 0.00 order that pays immediately)? *Recommended:* refuse when remaining months are 0, with "Your subscription renews on X; you can choose Premium then".

## Verification

**Commands:**
- `DATABASE_URL=postgres://... python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures.
- `python manage.py makemigrations --check && python manage.py check` -- expected: clean.

**Manual checks:**
- dev (Redsys test terminal): an annual upgrade halfway, paid; a monthly upgrade, then the next month charged at Premium.
