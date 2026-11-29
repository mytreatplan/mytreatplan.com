---
title: 'Monthly charges and failed payments'
type: 'feature'
ticket: '7'
created: '2026-11-27'
status: 'in-review'
baseline_revision: '499998d749a7bc9da659e5723ede006673369047'
route: 'full'
route_source: 'auto'
risk: 'high'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 1
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** A doctor who buys Advanced or Premium monthly (8.5) pays the first month only: nothing charges months 2–12, renews the 12-month commitment, handles a failed charge or ends the term, and the included cases they earn stay at month 1 (8.13 counts confirmed payments of the purchase order, which can be paid only once).

**Approach:** The daily `renew_subscriptions` job (8.6) also charges each monthly record on its monthly due date: one order per month (own invoice), created by the system and charged to the saved card, recorded in a `MonthlyCharge` row per record and due date so a rerun never charges twice. A failed charge sets the record `past_due` and is retried on days 1, 3 and 7 after the due date; still unpaid, the doctor drops to Basic. The first month after the commitment renews it for another 12 months unless auto-renew is off. Monthly included cases are earned from the paid months of the term.

## Boundaries & Constraints

**Always:**
- Only standard (not manual), monthly, paid-tier records with auto-renew or within their commitment; upfront records stay 8.6's.
- Due dates: month k of a term is due `started_on + k months` (relativedelta clamps 29–31); month 1 is the purchase or renewal order itself.
- Idempotent per record and due date: `MonthlyCharge(record, due_on)` unique, holding the current order id and the retry state; each retry uses a fresh order when the previous one is no longer payable; `charge_saved_card` runs outside `transaction.atomic()`.
- Every record in its own transaction; a failure for one record is logged and never stops the run; the record changes only through `subscriptions.service` (`_write`, version-checked).
- `past_due` keeps the level and the included cases (8.13 `counting_purchase`); the drop to Basic ends them.
- A paid month order goes through `activate`'s renewal-like branch (recognised by its `MonthlyCharge` row, never a purchase); the month after `ends_on` paid renews the term (reason `renewal`, new monthly grant).

**Never:** No change to `charge_saved_card`, order expiry or the payments hooks; no cancellation status or downgrade (8.9); no upgrade (8.8); no Revolut saved cards (7.16); no outbox events.

## Decisions

- ~~Decision (user, 2026-11-28): each month costs the catalogue's monthly price on its charge day.~~ Replaced by the decision of 2026-11-29 below.
- Decision (user, 2026-11-29): a subscription is a 12-month commitment binding both parts: the level, its products and its fee hold for the whole commitment. Every month of a commitment is charged the fee of its first month (the monthly price of the commitment's first order line, before any voucher); a renewed commitment starts at the catalogue's monthly price on its first day. Price changes to a live subscription apply only once its commitment ends.
- Decision (user, 2026-11-29): stopping sales of a level (deactivated, ended or removed) only blocks new sign-ups and renewals. A doctor mid-commitment on it keeps the level and is charged the held fee until `ends_on`; at the end the commitment is not renewed: no renewal charge, the doctor is emailed that the subscription has ended, and drops to Basic the day after `ends_on`.
- Decision (user, 2026-11-29): staff may change a doctor's level at any time (always with the doctor's prior consent); a staff change ends the held commitment as it does today. Staff may still edit a level's products for errors, force majeure or fraud, applied at once (out of this story: an admin-site warning, and holding the terms when a catalogue row is deleted or changed under the same id, are their own tickets).
- Decision (user, 2026-11-28): each failed attempt emails the doctor the order's payment link (open 24 h) and the next retry date; the doctor keeps the level until the day-7 retry fails, then drops to Basic that day.
- Decision (user, 2026-11-28): the upgrade screen shows a monthly payer the next charge date and the card, with "Turn off auto-renew": they keep paying until the commitment ends, then Basic.
- Decision (user, 2026-11-28): the 30-day reminder before the commitment renews, as for annual.
- Decision (user, 2026-11-28): each paid month emails the receipt with its invoice, as 8.6's renewal receipt.
- Decision (user, 2026-11-28): one plan, not split (about 2,300 tokens).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Month charged | monthly Advanced, month 2 due today, Redsys card | one order, one charge, one invoice; receipt email; included cases earned for 2 months | rerun: nothing more |
| Reminder | 30 days before month 13, auto-renew on | the 30-day reminder (annual's) | once |
| Due on the 31st | started 31 Jan | month 2 due 28/29 Feb | — |
| Declined | month 3 declined | record `past_due`; email with link and next retry date at each failed attempt; retries day 1, 3, 7 | — |
| Retry pays | paid on day 3 | record `active`; no more retries | — |
| Grace over | day-7 retry declined | record → Basic that day (reason `renewal_unpaid`); cases end | — |
| Commitment renews | month 13 due, auto-renew on, paid | term +12 months, new grant, status active | — |
| Auto-renew off | month 13 due | nothing charged; → Basic the day after `ends_on` | — |
| No card | card removed or expired | treated as declined (retries, then Basic) | — |
| Fee held | catalogue monthly price changed mid-commitment | months 2–12 charged the first month's fee; the renewed commitment at the new price | — |
| Level no longer sold | held row deactivated mid-commitment | months still charged at the held fee, level kept to `ends_on`; no renewal; "subscription has ended" email; Basic the day after `ends_on` | — |
| Unknown outcome | gateway unknown | no drop while staff decide | Sentry error |
| Upfront / manual | annual or manual record | ignored here | — |

</frozen-after-approval>

## Code Map

- `subscriptions/models.py` -- add `MonthlyCharge` (uuid pk, `record` FK, `due_on`, `order_id` uuid null unique, `outcome` pending/paid/declined/unknown, `attempts`, `next_try_on` null, timestamps; unique (record, due_on)). Migration `0007_monthly_charge`. `Renewal` (:168-202) unchanged.
- `subscriptions/service.py` -- 8.6 machinery to reuse/extend: `_prepare` (:1195-1243, lock order user → record, open-order handling), `_charge` (:1246-1271, outcome mapping), `_bind`/`_set_outcome`, `_sold_row`, `_card_last4`, `_warn`, drop write (:1326-1329, reason `renewal_unpaid`), `drop_unrenewed` (:1296-1334: extend to monthly records whose term ended without a paid next month), `_renew` (:1087/:1099 upfront-only: add the monthly renewal), `activate` (:682-742) renewal branch, `term_of` (:659-662), `_counts` (:257-264: `past_due` counts), `counting_purchase` (:274). New: `charge_months_due(day)` (charges + retries), `_month_due(record, day)`, status writes to `past_due`/`active`.
- `payments/service.py` `create_subscription_order` :441 (system actor, `period=monthly`, `save_card=True`), `months_paid` :669-674; `payments/repeat.py` `charge_saved_card` :232 (per (order, period); a paid order is `NOT_PAYABLE`, so one order per month), outcomes :45; `invoices` one per order on `paid`.
- `subscriptions/included.py` `earned` :85-92 -- monthly: `count × min(months paid in the term, 12) // 12`, months paid = the grant's order paid (1) + paid `MonthlyCharge` rows of the term (through a service read; `included` must not name the subscription models).
- Job: `subscriptions/management/commands/renew_subscriptions.py` (add the monthly step before the drop), `deploy/jobs.conf:74-78` unchanged schedule.
- Emails: `subscriptions/emails.py` :92-139, `tasks.py` :49-97 (`run_once`, period = due date + attempt): a failed-attempt email (link + next retry date), the monthly receipt (8.6 receipt pattern), the 30-day reminder before month 13 (8.6 `due_reminders` extended to monthly).
- Upgrade screen: `upgrade.html:17` renewal block, `renewal_info` (:964-970 returns None for monthly: extend with the next charge date), `set_auto_renew` (:986-987 refuses monthly: allow; off = no charge after `ends_on`). No "Renew now" for monthly.
- Held fee (loop 1): `catalogue/pricing.py` `price_subscription` (:291; refuses an inactive row, :307 `SUBSCRIPTION_NOT_OFFERED`) and `payments/service.py` `create_subscription_order` :441 -- add a way to price a month of a running commitment at the held fee for the held row, whatever its sale state (e.g. an explicit monthly amount from the term's first order line, `OrderLine.list_amount`), with VAT and gateways as today; purchases and renewals keep refusing a row no longer sold. The not-sold path in `_prepare_month` (in-term: charge at the held fee; renewal month: not renewed) and `upgrade.html` / `month_payment_failed` texts of pass 1 follow.
- Tests: `subscriptions/tests/test_renewals.py` fixtures, `subscriptions/tests/test_purchase.py` (`spanish`, `buy`, `pay_on_fake`), `payments/tests/test_repeat.py` (`saved_on_redsys`, `fake_charge`), `subscriptions/tests/test_included_cases.py` (monthly earning).

## Tasks & Acceptance

**Execution:**
- [x] Loop 1: held monthly fee and the discontinued level (see Plan Change Log, matrix rows "Fee held", "Level no longer sold") -- pricing/payments path for a held fee, `_prepare_month`, texts, tests.
- [x] `subscriptions/models.py` + migration -- `MonthlyCharge`.
- [x] `subscriptions/service.py` -- monthly charges, retries, `past_due`, drop, commitment renewal, `activate` branch.
- [x] `subscriptions/included.py` (+ a service read) -- monthly earning from paid months of the term.
- [x] command -- the monthly step in `renew_subscriptions`; `deploy/README.md`, `README.md` "Renewals" section.
- [x] `subscriptions/emails.py`, `tasks.py`, templates, `upgrade.html`, `locale/es/...django.po` -- failed-attempt email, monthly receipt, reminder before month 13, the monthly block (next charge, card, auto-renew).
- [x] `subscriptions/tests/test_monthly.py` -- every matrix row; rerun idempotence; included cases earned month by month; PostgreSQL-safe (row locks inside transactions).

**Acceptance Criteria:**
- Given dev with Redsys's test terminal, when a monthly Advanced doctor's month 2 is made due today and the job runs twice, then they are charged once and get the month's invoice.
- Given the full suite on PostgreSQL, then 0 failures; `makemigrations --check`, `check`, `msgfmt --check` clean.

## Implementation Notes

- Due dates: month n+1 of a term is due `started_on + n months` (n = 1..11, while within the
  term; relativedelta from `started_on`, so a 31st start never drifts); the renewal month is
  `ends_on + 1 day` (`_due_dates`), charged only with auto-renew on. The plan's "month k is due
  `started_on + k months`" is read with the matrix (month 2 due `started_on + 1 month`).
- `MonthlyCharge.outcome`: `pending`, `paid`, `declined`, `unknown` (as planned); no card, a
  refused charge and an order that could not be made (row no longer sold, no payment method:
  `order_id` null, a Sentry warning, an email saying to contact us) all count as `declined`.
  Charge period: the due date (ISO). One month per record per run (`_month_due` takes the first
  unpaid month of the term; a later month waits while an earlier one is retried).
- Retries: after a decline on `day`, `next_try_on` is the first of due + 1, 3, 7 days still after
  `day`; none left drops the record (`_drop`, reason `renewal_unpaid`) that day. A run that
  missed days therefore catches up on the schedule, never past day 7 + the first run after it.
  The same order is charged again while payable; an expired/cancelled one is replaced
  (`_bind_month` refuses to move off an open order).
- New change reasons: `month_unpaid` (active -> `past_due`, system) and `month_paid` (back to
  `active`, the change naming the order). A paid month of an `active` record writes no change
  (the `MonthlyCharge` row is the record of it; a repeated `paid` is a no-op through it).
  Writing `past_due` when the held row left the catalogue (`_check` refuses) is a Sentry
  warning; the attempt is still recorded.
- Lock order: doctor -> record -> charge (`_prepare_month`), record -> charge (`_after_charge`,
  `_month_paid` inside the `paid` hook). A `_CHARGING_MONTH` contextvar covers a 0.00 month
  order paid inside its creation (as 8.6's `_RENEWING`).
- Late payment after the drop: `_month_paid` restores the dropped monthly term from the
  `renewal_unpaid` change's `before` (its last change must be that drop), or renews it when the
  month was the renewal month.
- `drop_unrenewed` also drops a monthly record the day after `ends_on` when auto-renew is off;
  never with auto-renew on (the monthly step charges the renewal month, a skipped record next
  run, and drops it when day 7 fails) or while a charge needs staff attention. A renewal
  month of a row no longer sold goes the failed path (no order, retries, Basic on day 7).
- Review fixes (coordinator, 2026-11-28): not-sold texts on the screen (`drop_on`) and in the
  dropped email (`not_sold`); the past-due line names the link only with an open order
  (`pay_link`); `renewal_info` keeps a monthly record past `ends_on` while its renewal month
  is pending or retried; `_drop_monthly` never drops with auto-renew on.
- Loop 1 (2026-11-29, held fee): `catalogue.pricing.price_subscription(..., held=Money)` prices
  a month at the held fee (monthly only, no voucher), skipping the row's sale state but still
  needing the `subscription` rule (available, same currency); `payments.service.
  create_subscription_order(..., held=)` passes it as a third element of the line input, and
  `_inputs` re-reads a system-made monthly order's `list_amount` as its held fee so a checkout
  re-price keeps it (renewal-month orders included: their list amount is that day's catalogue
  price). `service._held_fee(record)`: the list amount of the first line of the term's order
  (`_purchase_of(record, started_on)`); None for a non-monthly order (a hand-moved record) ->
  the catalogue price. In-term months use the held row whatever its sale state; the renewal
  month needs `_sold_row` (`_renews`: auto-renew on and sold), so a level no longer sold is never
  charged, retried or reminded at the renewal; `_drop_monthly` drops it the day after
  `ends_on` and queues `send_month_ended` (`month_ended_notice`, `run_once` per record and term,
  template `month_ended`). Pass-1 texts follow: the not-sold screen line now says the level is
  kept at the same fee to `ends_on`, not renewed, Basic from `ends_on + 1` (`drop_on`); the
  past-due and next-charge lines show for a not-sold level too; the failed-attempt email's
  not-sold variant and `MonthNotice.not_sold` are removed (the case no longer arises), its ES
  strings replaced. A row gone from the catalogue (`subscription_by_id` None) still fails as
  before (its own ticket).
- Loop 1 review fixes (coordinator, 2026-11-29): `_held_fee` only when the term order's line
  names the row held now (a staff change of level -> catalogue price); in-term without a held
  fee and a row no longer sold -> the row's own `monthly_price`; a renewal month with a charge
  row carries on whatever the sale state since (`_renews(record, charge)`, used by
  `_month_due`, `_next_charge_on`, `_renewal_month_open`, `_drop_monthly`; a fresh order then
  at the row's own monthly price); `payments._inputs` re-prices at the held fee only an
  in-term month order (`service.is_held_month`), never a renewal-month order; the "has ended"
  email names the drop's actual day and goes for a level no longer sold whatever auto-renew
  is; the unsold screen line shows the day-7 drop date while a month is past due (its
  unreachable `else` removed); the failed email's `not_sold` branch and msgid removed.
- Included cases: monthly months paid = `payments.months_paid(source order)` (its confirmed
  payments: 1 for a paid order, keeping 8.13's test of repeat payments on one order) +
  `service.paid_months(doctor_uid, starts_on, ends_on)` (paid rows due after `starts_on`, up to
  `ends_on`), capped at 12. The renewal month's grant is accrual `monthly`.
- Emails: the reminder template takes `monthly` and `renews_on` (annual: `ends_on`, unchanged
  output); new `month_payment_failed` (link + next retry + last retry; dropped variant) and
  `month_receipt` (renewed variant) templates; tasks `send_month_failed(charge_id, attempt)`
  (`run_once` period `<due>#<attempt>`, only for the latest attempt) and
  `send_month_receipt(order_id)`. ES strings appended by hand to `django.po`.
- `RenewalInfo` gains `monthly`, `next_charge_on`, `past_due`, `renews_on`; `set_auto_renew`
  now accepts a running monthly record. `upgrade_purchase` for the held level redirects to the
  screen (no "Renew now": `can_renew_now` False).
- 8.6's `test_manual_and_monthly_records_are_ignored` became `test_manual_records_are_ignored`
  (monthly records now take part); the structure test scans `MonthlyCharge` and its table.
- Command output gains `months: <outcome> <count>` (`paid`, `declined`, `dropped`, `unknown`,
  `pending`). `deploy/jobs.conf` unchanged.

## Plan Change Log

- 2026-11-29, loop 1 (user renegotiated the intent: decisions of 2026-11-29). Trigger: review finding 1 (a level no longer sold mid-term was dropped after the grace period); the user decided the commitment binds both parts. Amended: Decisions (fee held per commitment; a discontinued level is charged the held fee to `ends_on`, not renewed, Basic the day after; staff changes allowed), matrix rows "Fee held" and "Level no longer sold", Code Map (pricing at a held fee). Avoided: dropping a doctor mid-commitment because the level stopped being sold; charging a changed catalogue price mid-commitment. KEEP (code committed up to cd85b2e, which passed the full suite on PostgreSQL): everything else, including the review fixes of pass 1 (texts, the monthly block during the renewal month's retries, no drop before the renewal month is tried) — only the not-sold-in-term path changes from "failed, retries, Basic on day 7" to "charged at the held fee"; a not-sold renewal month becomes "not renewed, ended email, Basic the day after `ends_on`" (never retried).

## Review Triage Log

Quick lens, pass 1 (2026-11-28): high 0, medium 3, low 0, false 0, maybe-false 0.

| # | Lens | Finding | Verdict | Route | Evidence |
|---|------|---------|---------|-------|----------|
| 1 | quick | A monthly record whose held row is no longer sold mid-term: the screen says the level ends on `ends_on` and mentions a link, the dropped email says the card could not be charged, but each month is treated as failed (past_due, retries, drop ~day 7) with no link | medium | patch | `_prepare_month` raises `OrderRefused` for no `_sold_row`; `_charge_month` counts it declined; `upgrade.html` not-sold branch and `month_payment_failed` texts disagree. Patch: texts say what happens. The behaviour (drop after grace vs keep the level to `ends_on`) is not settled by the frozen intent: put to the user. |
| 2 | quick | During the renewal month's retries the upgrade screen's monthly block disappears and auto-renew cannot be turned off | medium | patch | `renewal_info` returns None for `day > ends_on`; the renewal month is due `ends_on + 1` and retried to `ends_on + 8` while past_due counts. Decision 3 asks for the next charge date and the button. |
| 3 | quick | A renewal month skipped or failing before its charge row exists is dropped to Basic by the same run, with no attempt, email or grace | medium | patch | `_prepare_month` returns/raises before a `MonthlyCharge` row in several paths; `_drop_monthly` drops when `renewing is None` regardless of auto-renew. Matrix: a failed renewal is retried, then Basic. |

Quick lens, pass 2 after loop 1 (2026-11-29): high 1, medium 1, low 5, false 1, maybe-false 0.

| # | Lens | Finding | Verdict | Route | Evidence |
|---|------|---------|---------|-------|----------|
| 4 | quick | A staff level change keeps the held fee of the old level | high | patch | `_held_fee` reads the term order via `_purchase_of`, unchanged by a staff `change`; no check of the line's `subscription_id` against the record's. Decision 2026-11-29: a staff change ends the hold. |
| 5 | quick | A renewal month already attempted, then the level deactivated: abandoned, dropped with a wrongly dated "ended" email, its open order still renews when paid; `_inputs` re-prices it through `held`, skipping the sold check | medium | patch | `_month_due` returns None once `_renews` is False; `_drop_monthly` skips the open order; `_dropped_term` accepts it; `_inputs` matches any system monthly order. |
| 6 | quick | No held fee (term order not monthly) and the level not sold: the month still fails and drops | low | patch | `held=None` takes the normal pricing path, refused `SUBSCRIPTION_NOT_OFFERED`. Use the row's `monthly_amount`. |
| 7 | quick | Held fee in a currency the doctor's rule no longer uses fails every month | low | reject | Needs a billing-country change across currency groups mid-commitment; a fix needs conversion or a fallback outside the decisions. |
| 8 | quick | Dead `not_sold` branch and msgid in the failed-payment email | low | patch | `build_month_failed` no longer passes `not_sold`; loop-1 note says it is removed. |
| 9 | quick | No "has ended" email for an unsold level with auto-renew off | low | patch | `_drop_monthly` sends only when `auto_renew`; the decision has no exception. |
| 10 | quick | Unsold level past due: the screen shows `ends_on` dates though day 7 drops earlier; unreachable `else` branch | low | patch | `renewal_info` sets `drop_on = ends_on + 1` always; `_drop_on` removed. |
| 11 | quick | PostgreSQL full suite and Redsys check not evidenced | false | - | The implementer ran the full suite on PostgreSQL (4,809 passed); I rerun it after the patches. The Redsys check is the plan's manual check. |

## Verification

**Commands:**
- `DATABASE_URL=postgres://... python -m pytest -q -p no:cacheprovider --tb=line` (CI runs PostgreSQL) -- expected: 0 failures.
- `python manage.py makemigrations --check && python manage.py check` -- expected: clean.

**Manual checks:**
- dev (Redsys test terminal): a month charged, a rerun, a declined card through the retries to Basic, a commitment renewal.
