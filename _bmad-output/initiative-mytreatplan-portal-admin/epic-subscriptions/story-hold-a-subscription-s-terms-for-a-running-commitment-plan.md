---
title: "Hold a subscription's terms for a running commitment"
type: 'feature'
ticket: '14'
created: '2026-11-30'
status: 'built'
baseline_revision: '1b21785887674202c4c1ea7886c8bf8fab2ee629'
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

**Problem:** When the catalogue row a doctor holds is removed from the snapshot, or changed under the same id to another tier or to manual, the portal prices the doctor as Basic at once (`effective()` falls back to the group's Basic). The monthly job also cannot charge the held fee because it has no row to build the order from. That breaks the 2026-11-29 decision that a 12-month commitment binds both parts.

**Approach:** When each commitment starts (purchase, annual renewal, monthly renewal month, mid-term upgrade), copy the row's terms onto the portal. While the live row is missing or no longer matches the record's tier and kind, `effective()` and the monthly charge use that copy until `ends_on`. A live row that still matches is used as today, so staff edits for errors, force majeure or fraud apply at once. A staff level change gives the record another `subscription_id`, which ends the hold.

## Boundaries & Constraints

**Always:**
- Only standard (not manual) Advanced/Premium records with an `ends_on`. The copy is valid only for the record's current `subscription_id`, `started_on` and `ends_on`, and for days up to `ends_on` (and through the grace of a failed month, as `_counts` allows).
- The copy holds what the resolver and pricing read from a row: id, tier, manual, code, texts, country group, products, discounts, both TPS discount fields, currency, monthly/upfront amounts, call extras, included cases. It is passed to the existing resolver/pricing functions as a frozen row-like object. No resolver signature changes.
- A held row is never sold and never renewed: `_sold_row` stays None for it, so the term ends and the doctor drops to Basic as 8.7/8.9 already do.
- The drift log of `effective()` stays, worded as "held terms used" when a copy applies.

**Never:** No catalogue history table, and no change to the applier or the snapshot contract. No admin-site warning (5.18). No hold for manual or Basic records. Order-line snapshots stay as they are (AD-6).

## Decisions

- Decision (user, 2026-11-30): a data migration copies the live row of each running standard paid record (only when the row still matches the record's tier and kind), so today's holders are protected at once.
- Decision (user, 2026-11-30): one plan, not split (about 1,800 tokens).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Row removed | Advanced annual mid-term, row gone from snapshot | Advanced offers, discounts, cases and call extras until `ends_on`; then Basic, not renewed | log "held terms used" |
| Changed tier | row changed to Premium under same id | doctor keeps Advanced terms (the copy) until `ends_on` | log |
| Changed to manual | row made manual | copy used | log |
| Staff edit | row still Advanced, a product removed / discount changed | the live row applies at once | — |
| Monthly, row gone | month 5 due | charged the held fee to `ends_on`; renewal month not charged; Basic after | — |
| Staff level change | `change()` to another subscription | new row's terms at once; copy ignored | — |
| Renewal / upgrade | new term starts | a new copy replaces the old | — |

</frozen-after-approval>

## Code Map

- `catalogue/models.py` `Subscription` :199-299 -- the fields to copy (`products` None = every product, `discounts` None, `tps_discount_percent`, `tps_in_house_discount_percent`, `price_currency`, `monthly_amount`, `upfront_amount`, `call_extras`, `included_cases`, `texts`, `code`, `country_group_id`, `active`), and properties `free`, `monthly_price`, `upfront_price`, `name_in`, `description_in` that the frozen object must reproduce (reuse the model's own methods where they are pure, e.g. through a small mixin, rather than duplicating them).
- `catalogue/applier.py` `apply` :183-219 -- deletes and re-creates every row with stable ids. A row missing from the snapshot is hard-deleted. Do not change it.
- `catalogue/resolver.py` -- `linked` :340, `discount_percent` :347, `calls` :365, `included_cases` :376, `price` :410, `offers_under` :487 (`held=True` bypasses `.active`), `subscription_rule` :298. All read attributes only. `subscription_by_id` stays the live lookup.
- `catalogue/pricing.py` `subscription_sold` :280, `price_subscription` :291 -- accept the frozen object (`held=` monthly path).
- `subscriptions/models.py` + migration -- `HeldTerms(record FK, subscription_id, started_on, ends_on, terms JSON, created_at)`, unique (record, started_on), with a reader that builds the frozen object. Money as strings of Decimal (AD-6).
- `subscriptions/service.py` -- take the copy in `activate` (purchase), `_renew`, `_month_paid` (renewal month starts a term), and the upgrade's `_apply_upgrade`/`_switch_monthly` (Premium terms, same term). Use it in `effective()` :336-366 (replace the Basic fallback when a copy matches), in `_prepare_month` (row None → held object, so `create_subscription_order` gets a row), and in `renewal_info`/notices that call `subscription_by_id` for the name. `_sold_row` keeps reading only the live row. 8.9's `renews_as`/`_renewal_row` (built just before this) must keep working: a downgrade renewal copies the Advanced row.
- `payments/service.py` `_inputs` :222 -- repricing a checkout order of a held month must find the held object (through a `subscriptions_service` hook, as `is_held_month`).
- `subscriptions/emails.py` :87, :156 -- level names from the held object when the row is gone.
- Tests: new `subscriptions/tests/test_held_terms.py`. Update the drift tests that pin today's Basic fallback: `test_service.py:288`, `:483`, `:498`; `test_reminder.py:281`; check `test_renewals.py:502`, `test_monthly.py:515-700`, `test_structure.py:66-73`. Cart pricing through `cart/tests/test_virtuaortho.py` fixtures.

## Tasks & Acceptance

**Execution:**
- [x] `subscriptions/models.py` + migration + the backfill data migration -- `HeldTerms`, the frozen row-like object.
- [x] `subscriptions/service.py` -- copy at every term start; use in `effective`, `_prepare_month`, names and notices.
- [x] `payments/service.py` -- the repricing hook.
- [x] `subscriptions/tests/test_held_terms.py` and the updated drift tests -- every matrix row, annual and monthly.

**Acceptance Criteria:**
- Given a doctor mid-commitment whose row is removed from the snapshot, when they price a cart, then they get their level's products and discount as before the removal.
- Given the full suite on PostgreSQL, then 0 failures; `makemigrations --check` and `check` are clean.

## Implementation Notes

- `catalogue/models.py`: the pure methods of `Subscription` (`name_in`, `description_in`, `public_name`, `description`, `free`, `monthly_price`, `upfront_price`) moved to a plain mixin `SubscriptionTerms` the row inherits; no field or migration change, applier and snapshot contract untouched.
- `subscriptions/models.py`: `HeldTerms(record, subscription_id, started_on, ends_on, terms, created_at)`, unique (record, started_on); `terms_of(row)` (money and percentages as Decimal text, UUIDs as text) and `HeldSubscription`, a frozen dataclass on the same mixin with every attribute the resolver and pricing read (`pk`, `id`, `country_group_id`, ...). Its `active` is always False (never sold; `offers_under` reads it through `held=True`), `held_copy` True. Migrations `0010_held_terms` (table) and `0011_hold_running_terms` (backfill: running standard paid records with an end date, not expired, whose live row still matches tier and kind; idempotent).
- `subscriptions/service.py`: `_hold_terms` at every term start (`activate`, `_renew` with the order's row and the new term's dates — a downgrade copies Advanced —, the renewal month of `_month_paid`, `_apply_upgrade`, `_switch_monthly`; an upgrade replaces the term's copy). `_held_copy(record, day)` in `effective` (only standard Advanced/Premium, counting, up to `ends_on` or while `past_due`, matching `subscription_id`/`started_on`/`ends_on`); the drift log says "held terms used until <ends_on>" or, without a copy, still "priced with the Basic of its country group". `_prepare_month` and `_month_paid` use the copy for a month of the commitment (never for a renewal month). `_check` accepts a record write whose id and dates match a copy while the live row is gone or changed (otherwise the past_due / month_paid / auto-renew writes of a held record were refused). Names: `_current_row` (renewal_info, reminder notice) and `subscription_named` (month/ended/upgrade notices, link notice, emails). `_sold_row` / `_renewal_row` unchanged (live only).
- `payments/service.py` `_inputs`: a held month is priced again with `subscriptions_service.held_month_row` (live row while it matches the copy, else the copy).
- `subscriptions/emails.py`: purchase confirmation and renewal receipt name the level through `service.subscription_named`.
- `doctor_subscription` command prints "(held terms: the row is gone or changed)" for a copy.
- Drift tests in `test_service.py` kept (their records have no end date, so no copy: Basic still applies) and now also pin the "priced with the Basic" wording; `test_structure.py` lists `HeldTerms` among the service-only names and allows 0011 as a reader that writes only held terms.

## Plan Change Log

- 2026-11-30 (review fixes): `_terms_for` falls back to the Premium copy of the term just before while an annual downgrade renewed in advance is pending (effective before the new term, and `_check` for the renewal write); `_pending_switch` falls back to the Advanced copy of the new term; `subscription_named` returns the live row only while it matches the copy's tier and kind (the record's copy first); `_month_paid` takes the copy whenever the live row does not match it and refuses to renew a renewal month whose row is no longer of the next term's level. Tests added; `test_reminder.py` drift test parametrized with and without held terms; `test_renewals.py` row-gone test pins held terms to `ends_on`, then Basic.

## Review Triage Log

Quick lens, pass 1 (2026-11-30): high 0, medium 4, low 1, false 0, maybe-false 0.

| # | Lens | Finding | Verdict | Route | Evidence |
|---|------|---------|---------|-------|----------|
| 1 | quick | A downgrade renewal paid before the new term: the record names Premium with the new dates, so no copy matches; Premium removed in that window → Basic early, and a renewal paid after Premium is gone is refused by `_check` | medium | patch | `_renew` deferred path writes the new dates and keeps tier/subscription_id; `_terms_for` keys on all three. Patch: keep the Premium hold through the window and let the write pass. |
| 2 | quick | `_pending_switch` ignores the Advanced copy: Advanced removed before the new term → no switch, record stays Premium | medium | patch | It reads only the live row with a tier match. Patch: fall back to the stored copy. |
| 3 | quick | `subscription_named` returns a changed live row, so month emails name Premium for a held Advanced month | medium | patch | No tier/kind match, unlike `_current_row`. Patch: same rule. |
| 4 | quick | `_month_paid` uses the copy only for row None/Basic/manual: a renewal month of a row changed to Premium renews at the live row | medium | patch | Inconsistent with `_matches` in `_prepare_month`/`held_month_row`. Patch: use `_matches`. |
| 5 | quick | `test_reminder.py:281` and `test_renewals.py:502` no longer pin what they describe | low | patch | Their records now get a copy; assertions updated to the held behaviour. |

After the patches: full suite on PostgreSQL 5,040 passed; `makemigrations --check`, `check`, `msgfmt --check` clean. Manual dev check not done.

## Verification

**Commands:**
- `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line` -- expected: 0 failures.
- `python manage.py makemigrations --check && python manage.py check` -- expected: clean.

**Manual checks:**
- dev: remove a held row from the admin catalogue and apply; the doctor still sees their level's offers and fee; after `ends_on` they are Basic and not renewed.
