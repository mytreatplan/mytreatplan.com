---
title: 'Cancellation, downgrade and expiry'
type: 'feature'
ticket: '9'
created: '2026-11-29'
status: 'in-review'
baseline_revision: '181964364591f68bf7ff0310678a6de8019e31f7'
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

**Problem:** A Premium subscriber cannot choose a lower level for their next term. The only exit is "Turn off automatic renewal" (8.6/8.7), which already gives the epic's cancellation terms: benefits to the end of the term, no refund, and a monthly payer charged to month 12. Expiry already drops the doctor to Basic (`drop_unrenewed`, `_drop`), but no test proves the epic's expiry promises: a case already paid keeps what was paid, and VirtuaOrtho products and the subscription discount disappear.

**Approach:** A self-service downgrade from Premium to Advanced that takes effect at the next renewal. The doctor sets it on the upgrade screen and can undo it until the renewal. The annual renewal order and the monthly renewal month are then priced at Advanced, and the new term holds Advanced. Cancellation stays turning auto-renew off, with a warning and an "ended" email at the drop; expiry stays as built, pinned by end-to-end tests.

## Boundaries & Constraints

**Always:**
- Only standard (not manual) Premium records with a running term (`renewal_info` not None) whose country group sells Advanced for the record's billing period. Anything else is refused with a message, and the screen shows no button.
- The choice is stored on the record or a binding row and changes only through `subscriptions.service` (`_write`, version-checked, a new change reason). The current term is untouched: tier, held fee, included cases and `ends_on` all stay Premium to the end.
- At renewal (annual `_prepare`/`renew_now`, monthly `_prepare_month` renewal month and `_month_paid`), the new term uses the Advanced row at its catalogue price that day. The included cases are granted at Advanced's number. Neither the `Upgrade` row nor `_held_fee` of the old term leaks into the new one.
- The billing period is kept (annual stays annual, monthly stays monthly).

**Never:** No refunds or proration on a downgrade or a cancellation. No change to the drop timing, to grace or retries, or to the held-terms rules of 8.7. No admin-site work (8.10). No changes in epic-ordering, payments snapshots or the resolver.

## Decisions

- Decision (user, 2026-11-30): cancelling is turning automatic renewal off (no `cancelled` status, no second action). The upgrade screen warns before and while it is off, worded per period: annual "You will have to renew your subscription by hand, or it ends on X and your account moves to Basic"; monthly (which has no "Renew now") "Turn automatic renewal back on before X, or your subscription ends then and your account moves to Basic". The Turn off button asks for confirmation with the same text.
- Decision (user, 2026-11-30): downgrades are Premium → Advanced only, keeping the billing period; Advanced → Basic is cancelling.
- Decision (user, 2026-11-30): every drop to Basic after a cancellation (auto-renew off, annual or monthly) emails the doctor that the subscription has ended and they are on Basic now, once per record and term (as `send_month_ended`, which stays for a level no longer sold).
- Decision (user, 2026-11-30): a doctor who upgraded to Premium mid-term (8.8) may choose Advanced for the next term, same rule.
- Decision (user, 2026-11-30): one plan, not split (about 2,000 tokens).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Annual downgrade | Premium upfront, downgrade set, auto-renew on | renewal order = Advanced upfront; paid → Advanced term, Advanced cases | — |
| Monthly downgrade | Premium monthly, downgrade set | months to `ends_on` at Premium's held fee; renewal month at Advanced monthly; record Advanced from `ends_on + 1` | — |
| Undo | downgrade set, then undone before renewal | renews at Premium | — |
| Renew now | annual, downgrade set, last 30 days | "Renew now" renews at Advanced | — |
| Downgrade + auto-renew off | both set | auto-renew off wins: drop to Basic after `ends_on` | — |
| Not eligible | Basic, Advanced, manual, Advanced not sold, past_due | refused with a message | — |
| Expiry, paid case | Advanced doctor's paid VirtuaOrtho case, then dropped | its order lines unchanged; new carts show no VirtuaOrtho and no discount | — |
| Cancel annual / monthly | auto-renew off | warning shown; level to `ends_on`, then Basic + "ended" email; monthly charged to month 12 | — |

</frozen-after-approval>

## Code Map

- `subscriptions/service.py` -- `upgrade_options` :453 (`can_upgrade` only upward; add a `can_downgrade` on the Advanced level for a Premium doctor, plus the pending choice). `renewal_info` :1057 / `RenewalInfo` :1023 (add `renews_as`, the next term's level). `set_auto_renew` :1095 is the pattern for a `set_downgrade(user, on, *, expected_version)`. Annual: `_prepare` :1313 and `renew_now` :1253 pass `_sold_row(record)`; use a `_renewal_row(record)` that returns the Advanced row when a downgrade is set (sold check on that row). `_renew` :1192 accepts the line's row tier ≠ record tier only when the downgrade is set (today it reports at :1217-1226). Monthly: `_prepare_month` :1804 uses `record.subscription_id` for the renewal month (`renews`), so take `_renewal_row`. `_renews` :1691 and `due_reminders` :1280 check `_sold_row` (use the renewal row). `_month_paid` :1979 starts the new term; set tier/subscription_id from the order line and clear the downgrade. `_held_fee` :1762 / `_monthly_upgrade` :2523 must read only the current term (check `started_on`).
- `subscriptions/models.py` -- add `DoctorSubscription.renews_as` (catalogue subscription id or tier, nullable), not in `BUSINESS_FIELDS` unless the change rows must carry it (they should: add it). Migration `0009_renews_as`. Change reason `downgrade`.
- `subscriptions/views.py` + `upgrade.html` -- a "Switch to Advanced at renewal" button on the Advanced card (POST `upgrade_downgrade`, version), an "Undo" in the renewal block, and the renewal line naming the next level. Refusal texts via the 8.8 `upgrade_refusal_message` style. ES strings in `locale/es/LC_MESSAGES/django.po`.
- `subscriptions/emails.py` / renewal reminder templates -- the 30-day reminder names the next level and its price (`renewal_notice` :1537 uses the renewal row).
- `subscriptions/included.py` -- nothing new: the renewal grant uses the renewal order's row.
- Tests: new `subscriptions/tests/test_downgrade.py`, fixtures from `test_renewals.py` / `test_monthly.py` / `test_upgrade_midterm.py`. Expiry end-to-end in `subscriptions/tests/test_expiry.py`: a paid order's `OrderLine` snapshot unchanged after `_drop`; `cart` offers (`cart/tests/test_virtuaortho.py` fixtures, `patients/tests/conftest.py:84-152`) without VirtuaOrtho; `price_order_for` without the discount. Resolver gating is by product links (`catalogue/resolver.py` `linked` :340); re-pricing happens only for `checkout` orders (`payments/service.py` `choose_entity` :484); paid lines are never re-read (AD-6).

## Tasks & Acceptance

**Execution:**
- [x] `subscriptions/models.py` + migration -- `renews_as`, change reason.
- [x] `subscriptions/service.py` -- `set_downgrade`, eligibility, `_renewal_row` in annual and monthly renewal paths, `_renew`/`_month_paid` accept and clear it, held fee scoped to the term, `renewal_info`/`upgrade_options`/`renewal_notice` fields.
- [x] `subscriptions/views.py`, `urls.py`, `upgrade.html`, reminder email templates, `django.po` -- button, undo, texts (the auto-renew warning and confirmation).
- [x] `subscriptions/service.py`, `tasks.py`, `emails.py`, email templates -- the "subscription ended" email on a drop after auto-renew off (annual in `drop_unrenewed`, monthly in `_drop_monthly`), once per record and term.
- [x] `subscriptions/tests/test_downgrade.py`, `test_expiry.py` -- every matrix row.

**Acceptance Criteria:**
- Given dev, when a Premium annual doctor sets the downgrade and the renewal runs, then the order is Advanced upfront and the doctor holds Advanced with Advanced's cases.
- Given the full suite on PostgreSQL, then 0 failures; `makemigrations --check`, `check` and `msgfmt --check` are clean.

## Implementation Notes

- `renews_as` is a tier (`''` or `advanced`), in `BUSINESS_FIELDS`; `_check` refuses it on anything but a standard Premium record and clears it on any change of level (drop, staff change, renewal at Advanced). Reason `downgrade` for the doctor's choice/undo and for the system's switch below.
- The annual renewal is charged on `ends_on` (or earlier by "Renew now"), the day before the new term starts. To keep the current term Premium to its end, `_renew` of a downgrade paid before the new term starts writes only the new dates (tier, row and `renews_as` kept); the daily job's new step `switch_renewed_terms` moves the record to the order's Advanced row on the new term's first day (`_pending_switch` tells it from the term's `renewal` change: its order's row is Advanced while the change left the tier Premium). Paid on or after the new term's first day, `_renew` switches at once. The screen shows "Your renewal is paid: your subscription is Advanced from X" meanwhile, with no Undo.
- The choice and its undo are locked once the renewal is attempted (annual `Renewal` row other than an abandoned "Renew now", a monthly renewal-month charge, renewed in advance, a switch pending), so a renewal order is never priced at one level and applied at another. Both run under the doctor's row lock (as the renewal job).
- `_renewal_row(record)` (the group's Advanced row when it can be bought for the period, else `_sold_row`) replaces `_sold_row` in `_prepare`, `renew_now`, `due_reminders`, `_renews`, `renewal_info` (`sold`, `price`, `can_renew_now`) and the reminder; Advanced no longer sold by the renewal: not renewed (NOT_SOLD, Basic), as the plan says.
- "Subscription ended" email: new task `send_subscription_ended` (`run_once` per record and term), queued by the annual drop when auto-renew was off and by `_drop_monthly` when it was off (or the chosen level is not sold); a monthly level no longer sold keeps `send_month_ended` (never both).
- Turn off confirmation: the Turn off button opens a `<dialog>` (static/js/dialog.js) with the warning and the real POST; without JS the button posts at once (the warning is shown next to it). The renewal receipt now names the order's level.

## Plan Change Log

## Review Triage Log

Quick lens, pass 1 (2026-11-30): high 0, medium 1, low 2, false 0, maybe-false 0.

| # | Lens | Finding | Verdict | Route | Evidence |
|---|------|---------|---------|-------|----------|
| 1 | quick | With a downgrade chosen and auto-renew off, the Advanced card still says "Your level from your renewal" and Undo stays (its message says it renews as Premium) | medium | patch | `_next_term` sets `downgrade`/`can_undo` from `renews_as` and the lock only; the renewal block checks `auto_renew`, the card does not. Patch: both also require auto-renew on, page assertion added. |
| 2 | quick | Advanced stops selling after it was chosen: the screen and the `NOT_SOLD` email say the current Premium is no longer offered, and the Turn off button disappears | low | reject | Real (`renewal_info.sold` reads `_renewal_row`), but needs staff to stop selling Advanced inside a Premium doctor's chosen-downgrade window; the fix adds a wording branch to the screen and the email. The doctor still drops to Basic on the right day. |
| 3 | quick | "Renew now" links to `/upgrade/premium/` while renewing at Advanced | low | reject | Cosmetic: the page shows "Renew Advanced" and the right price; `/upgrade/advanced/` goes to the mid-term path, so a fix adds a routing branch. |

## Verification

**Commands:**
- `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures.
- `python manage.py makemigrations --check && python manage.py check && msgfmt --check locale/es/LC_MESSAGES/django.po` -- expected: clean.

**Manual checks:**
- dev: a cancelled annual subscription is Advanced until its end date, then Basic; a cancelled monthly one is charged to month 12; after expiry a running case keeps its paid services and VirtuaOrtho no longer appears.
