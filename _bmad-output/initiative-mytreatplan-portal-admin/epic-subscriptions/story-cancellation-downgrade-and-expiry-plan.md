---
title: 'Cancellation, downgrade and expiry'
type: 'feature'
ticket: '9'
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

**Problem:** A Premium subscriber cannot choose a lower level for their next term. The only exit is "Turn off automatic renewal" (8.6/8.7), which already gives the epic's cancellation terms: benefits to the end of the term, no refund, and a monthly payer charged to month 12. Expiry already drops the doctor to Basic (`drop_unrenewed`, `_drop`), but no test proves the epic's expiry promises: a case already paid keeps what was paid, and VirtuaOrtho products and the subscription discount disappear.

**Approach:** A self-service downgrade from Premium to Advanced that takes effect at the next renewal. The doctor sets it on the upgrade screen and can undo it until the renewal. The annual renewal order and the monthly renewal month are then priced at Advanced, and the new term holds Advanced. Cancellation and expiry stay as built, made explicit by the Open Questions' answers and pinned by end-to-end tests.

## Boundaries & Constraints

**Always:**
- Only standard (not manual) Premium records with a running term (`renewal_info` not None) whose country group sells Advanced for the record's billing period. Anything else is refused with a message, and the screen shows no button.
- The choice is stored on the record or a binding row and changes only through `subscriptions.service` (`_write`, version-checked, a new change reason). The current term is untouched: tier, held fee, included cases and `ends_on` all stay Premium to the end.
- At renewal (annual `_prepare`/`renew_now`, monthly `_prepare_month` renewal month and `_month_paid`), the new term uses the Advanced row at its catalogue price that day. The included cases are granted at Advanced's number. Neither the `Upgrade` row nor `_held_fee` of the old term leaks into the new one.
- The billing period is kept (annual stays annual, monthly stays monthly).

**Never:** No refunds or proration on a downgrade or a cancellation. No change to the drop timing, to grace or retries, or to the held-terms rules of 8.7. No admin-site work (8.10). No changes in epic-ordering, payments snapshots or the resolver.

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
| Cancel annual / monthly | auto-renew off | Advanced/Premium to `ends_on`, then Basic; monthly charged to month 12 | — |

</frozen-after-approval>

## Open Questions

1. **What is "cancel"?** (a) The existing "Turn off automatic renewal" is the cancellation. Optionally it is relabelled "Cancel subscription" / "Resume subscription" on the screen, and the unused `cancelled`/`expired` statuses stay unused. (b) A separate "Cancel subscription" action sets status `cancelled` and auto-renew off. The doctor cannot undo it (staff can), and turning auto-renew off stays a reversible switch. Recommended: (a). The terms are identical, (a) adds no second state that must agree with `auto_renew`, and `_counts` already treats `cancelled` correctly if staff ever need it.
2. **Which downgrades?** (a) Premium → Advanced only, with the same billing period; Advanced → Basic is cancellation. (b) Also switching the period at renewal (monthly ↔ annual). Recommended: (a). A period switch means a different renewal mechanism (a monthly renewal month vs an annual order) and is its own story.
3. **An email at expiry?** Today only a level no longer sold gets "your subscription has ended" (`send_month_ended`). (a) No new email: the drop is silent, as today for auto-renew off. (b) Every drop to Basic after a cancellation (auto-renew off) gets an "ended, you are on Basic now" email. Recommended: (a), unless you want (b). The doctor chose it, and the screen already says the date.
4. **Downgrade while upgraded mid-term (8.8)?** A doctor who upgraded Advanced → Premium this term asks to go back at renewal. Recommended: allowed, same rule. The `Upgrade` row only governs the current term.

## Code Map

- `subscriptions/service.py` -- `upgrade_options` :453 (`can_upgrade` only upward; add a `can_downgrade` on the Advanced level for a Premium doctor, plus the pending choice). `renewal_info` :1057 / `RenewalInfo` :1023 (add `renews_as`, the next term's level). `set_auto_renew` :1095 is the pattern for a `set_downgrade(user, on, *, expected_version)`. Annual: `_prepare` :1313 and `renew_now` :1253 pass `_sold_row(record)`; use a `_renewal_row(record)` that returns the Advanced row when a downgrade is set (sold check on that row). `_renew` :1192 accepts the line's row tier ≠ record tier only when the downgrade is set (today it reports at :1217-1226). Monthly: `_prepare_month` :1804 uses `record.subscription_id` for the renewal month (`renews`), so take `_renewal_row`. `_renews` :1691 and `due_reminders` :1280 check `_sold_row` (use the renewal row). `_month_paid` :1979 starts the new term; set tier/subscription_id from the order line and clear the downgrade. `_held_fee` :1762 / `_monthly_upgrade` :2523 must read only the current term (check `started_on`).
- `subscriptions/models.py` -- add `DoctorSubscription.renews_as` (catalogue subscription id or tier, nullable), not in `BUSINESS_FIELDS` unless the change rows must carry it (they should: add it). Migration `0009_renews_as`. Change reason `downgrade`.
- `subscriptions/views.py` + `upgrade.html` -- a "Switch to Advanced at renewal" button on the Advanced card (POST `upgrade_downgrade`, version), an "Undo" in the renewal block, and the renewal line naming the next level. Refusal texts via the 8.8 `upgrade_refusal_message` style. ES strings in `locale/es/LC_MESSAGES/django.po`.
- `subscriptions/emails.py` / renewal reminder templates -- the 30-day reminder names the next level and its price (`renewal_notice` :1537 uses the renewal row).
- `subscriptions/included.py` -- nothing new: the renewal grant uses the renewal order's row.
- Tests: new `subscriptions/tests/test_downgrade.py`, fixtures from `test_renewals.py` / `test_monthly.py` / `test_upgrade_midterm.py`. Expiry end-to-end in `subscriptions/tests/test_expiry.py`: a paid order's `OrderLine` snapshot unchanged after `_drop`; `cart` offers (`cart/tests/test_virtuaortho.py` fixtures, `patients/tests/conftest.py:84-152`) without VirtuaOrtho; `price_order_for` without the discount. Resolver gating is by product links (`catalogue/resolver.py` `linked` :340); re-pricing happens only for `checkout` orders (`payments/service.py` `choose_entity` :484); paid lines are never re-read (AD-6).

## Tasks & Acceptance

**Execution:**
- [ ] `subscriptions/models.py` + migration -- `renews_as`, change reason.
- [ ] `subscriptions/service.py` -- `set_downgrade`, eligibility, `_renewal_row` in annual and monthly renewal paths, `_renew`/`_month_paid` accept and clear it, held fee scoped to the term, `renewal_info`/`upgrade_options`/`renewal_notice` fields.
- [ ] `subscriptions/views.py`, `urls.py`, `upgrade.html`, reminder email templates, `django.po` -- button, undo, texts (and Q1's relabel if chosen).
- [ ] `subscriptions/tests/test_downgrade.py`, `test_expiry.py` -- every matrix row.

**Acceptance Criteria:**
- Given dev, when a Premium annual doctor sets the downgrade and the renewal runs, then the order is Advanced upfront and the doctor holds Advanced with Advanced's cases.
- Given the full suite on PostgreSQL, then 0 failures; `makemigrations --check`, `check` and `msgfmt --check` are clean.

## Implementation Notes

## Plan Change Log

## Review Triage Log

## Verification

**Commands:**
- `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures.
- `python manage.py makemigrations --check && python manage.py check && msgfmt --check locale/es/LC_MESSAGES/django.po` -- expected: clean.

**Manual checks:**
- dev: a cancelled annual subscription is Advanced until its end date, then Basic; a cancelled monthly one is charged to month 12; after expiry a running case keeps its paid services and VirtuaOrtho no longer appears.
