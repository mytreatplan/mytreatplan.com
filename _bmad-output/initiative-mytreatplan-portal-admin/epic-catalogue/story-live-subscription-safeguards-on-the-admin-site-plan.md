---
title: 'Live-subscription safeguards on the admin site'
type: 'feature'
ticket: '18'
created: '2026-11-30'
status: 'built'
baseline_revision: '23eb92b3ee9b8990b4564c58f8e79357b3673fba'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Staff cannot stop selling a subscription from a given date. They also get no warning when they edit the products, discounts or prices of a subscription that doctors hold. On the portal, product and discount edits reach holders at once, and price edits reach them only from their next commitment (8.7 held fee, annual paid upfront).

**Approach:** Three repos, released in this order: core, then admin, then portal.
- mytp-core 0.42.0 adds an optional `sold_until` date (inclusive, Madrid time) to the catalogue subscription contract.
- The admin site gains a field on the subscription form, writes it into the snapshot, and warns before saving a held subscription.
- The portal stores the date and treats a row past it as not sold. That blocks new purchases, upgrades to that level, "Renew now", the downgrade choice and renewals, through the existing sold checks.

## Boundaries & Constraints

**Always:**
- Past `sold_until`, a row behaves exactly like a deactivated row on the portal:
  - holders keep it to `ends_on`;
  - their term is not renewed, so they drop to Basic with the existing `NOT_SOLD` path and email;
  - a running monthly commitment is charged to month 12 at its held fee.
- The field is optional and left out of the snapshot when empty, so older snapshots sign identically. `SNAPSHOT_READER`/`min_reader` stay 1.
- The portal column is nullable (the previous release applies snapshots during a deploy).
- "Held" means at least one doctor holds the row right now. On the admin site this comes from 8.10's stored client subscription data (`subscription_id`, still counting).
- Admin edits go through `catalogue/service.py` `_update`, are audited, and rebuild the snapshot as today.

**Never:**
- Do not freeze products or discounts for holders: edits still apply at once, by the 2026-11-29 decision.
- No change to how prices reach holders: they already apply only from the next commitment.
- No delete of subscriptions (deactivate only, as today).
- No portal-side warning.

## Decisions

- Decision (user, 2026-11-30): the admin site counts holders from 8.10's stored client subscription data (no remote call). 5.18 is built after 8.10 is merged.
- Decision (user, 2026-11-30): when products, discounts or prices change on a held row, the edit form shows a warning with the holder count and requires a reason. The reasons are Error, Force majeure, Fraud and Market-driven price update. The reason is stored in the audit entry; without one the save is refused.
- Decision (user, 2026-11-30): the deactivate confirmation of a held row names the holder count and says holders keep it to the end of their commitment.
- Decision (user, 2026-11-30): `sold_until` must be today or later when it is set or changed (Madrid date); clearing it is always allowed.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Sold until reached | `sold_until` = yesterday | portal upgrade screen hides the level; purchase, mid-term upgrade, Renew now, downgrade choice refused | — |
| Renewal after date | annual holder, `ends_on` after `sold_until` | not renewed (`NOT_SOLD`), Basic after `ends_on` | — |
| Monthly commitment | monthly holder mid-commitment | charged to month 12 at held fee, then not renewed | — |
| Date in the future | `sold_until` = next month | still sold today | — |
| Empty date | not set | snapshot without the key; behaviour unchanged | — |
| Edit held row | 3 doctors hold it; staff change products, discounts or prices | warning first (count + what applies when); saved after confirming | — |
| Edit held row without a reason | 3 holders; products changed, no reason | not saved | form error |
| Edit unheld row | no holder | no warning, no reason asked | — |
| Back-dated stop | `sold_until` set to yesterday on save | not saved | form error |
| Deactivate held row | 3 holders | the confirmation names 3 holders who keep it to the end of their commitment | — |
| Manual row past date | 8.10 assign form | row not offered | — |

</frozen-after-approval>

## Code Map

**mytp-core** (0.41.0 from 8.10 → 0.42.0)
- `mytp_core/contracts/catalogue.py` -- `CatalogueSubscription` :1004-1085: add `sold_until: IsoDate | None`, copying product `valid_to` :697-698 and its Madrid-date helper :738-741, and `SUBSCRIPTION_OPTIONAL` :1001.
- Regenerate `schemas/config_snapshot.json` (`export_contract_schemas`).
- README 0.42.0 note with the release order; `pyproject.toml`; tests beside the 5.17 ones.

**mytp-admin**
- `catalogue/models.py` `Subscription` :474 -- `sold_until = DateField(null=True, blank=True)`; migration after `0010`.
- `catalogue/service.py` -- `SUBSCRIPTION_FIELDS` :95, `_subscription_values` :801, `update_subscription` :882; the audit `after` carries the reason code (`error`, `force_majeure`, `fraud`, `market_price_update`).
- `catalogue/views.py`:
  - `SubscriptionForm` :657: the field, `clean()` :763 (date not in the past when changed), and the reason choice field, required only when the row is held and products, discounts or prices changed;
  - `_initial_for` :1104;
  - `_render_form` :1079: pass `warning` (rendered by `_form.html:12-14`) and a held-aware `question`;
  - `_subscription_details` :950: show the date and the holder count;
  - deactivate text `detail.html:41`.
- Holder count -- a helper in `clients/` over 8.10's `clients.models.ClientSubscription` (merged; one row per client, `subscription_id`, `status`, `ends_on`): active or past_due, or cancelled with `ends_on` ≥ today.
- `catalogue/snapshot.py` `subscription_entry` :100 -- add the key when set (as :132-134).
- Vendor core 0.42.0: for local work tag it locally and use `MYTP_CORE_REPO=/home/user/mytp-core`; at release, after the core PR merges and CI tags it, re-vendor from `MYTP_CORE_REPO=https://github.com/mytreatplan/mytp-core.git` (never push the local tag).

- Branches (already created): core and admin `feat/5-18-live-subscription-safeguards`, portal `claude/gallant-goldberg-3yuwxl`. Do not commit in the portal or admin; in core commit only what the local tag needs. Baselines: core `4e1b525b04c919fba7fcf4f4d8a1705986df0e1a`, admin `26764c47f4964fc55e63877ea721cd521f4747b1`. Admin tests need the CI environment of `.github/workflows/ci.yml` (`SECRET_KEY`, `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytp_admin`, the field keys, `ALLOW_FAKE_VERIFICATION`). The admin's `layout/tests/test_deploy.py` and both sites' `test_vendored_core.py` pin the core version.

**Portal**
- `catalogue/models.py` `Subscription` :241 -- nullable `sold_until`; migration. `catalogue/applier.py` `_subscription` :119-148 maps it.
- `catalogue/pricing.py` `subscription_sold` :280 -- false after `sold_until` (Madrid today). The `held` branch (:~315) stays unchecked.
- `subscriptions/service.py` `_sold_row` :1190 and `_buyable` :~2950 -- the same date test (one helper on the model, e.g. `Subscription.sold_on(day)`). 8.10's assign refuses a row past its date.
- Do not touch `HeldTerms`, `_held_fee` or the drop paths.

## Tasks & Acceptance

**Execution:**
- [ ] mytp-core -- field, schema, tests, README, 0.42.0; local tag.
- [ ] mytp-admin -- vendor; model, migration, service, form, warning and reason, details, snapshot; tests for the held and unheld edits, deactivate text and date validation.
- [ ] portal -- vendor; model, migration, applier, sold checks; tests for every matrix row.

**Acceptance Criteria:**
- Given admindev and dev, when staff set `sold_until` to yesterday on a standard row, then dev's upgrade screen no longer offers it and its holders are not renewed.
- Given a row held on dev, when staff edit its products on admindev, then the warning with the holder count shows before saving.
- Given every repo's suite (the portal's on PostgreSQL), then 0 failures and `makemigrations --check` is clean.

## Implementation Notes

## Plan Change Log

## Review Triage Log

Quick lens, pass 1 (2026-11-30): high 0, medium 1, low 4, false 0, maybe-false 0.

| # | Lens | Finding | Verdict | Route | Evidence |
|---|------|---------|---------|-------|----------|
| 1 | quick | Admin `catalogue/seed_staging.py:344` calls `update_subscription` without a reason, so re-seeding a held row whose terms drifted raises and rolls the seed back | medium | patch | Confirmed: `_held_guard` requires a reason for any held-terms change; the seed command catches only `SeedError`; admindev rows become held once dev's blocks arrive (8.10). Fix: the seed passes reason `error` (staging reset). |
| 2 | quick | The conditional `reason` select is added after `StyledForm.__init__`, so it renders without `form-select` | low | patch | Confirmed (`views.py:351-356` styles only fields present at init; the per-category fields are styled by hand). One attribute. |
| 3 | quick | Portal `subscription_sold`, `_sold_row` and `assign_manual` test `sold_until` against today, not the caller's `day` | low | reject | Real, but the daily job passes `resolver.today()` (`renew_subscriptions.py:36`) and every request path runs on today, so no user meets it; the plan's Code Map chose "Madrid today"; threading `day` through `subscription_sold` and `_sold_row` adds parameters to public functions. |
| 4 | quick | `clients/holders.py` duplicates `madrid_today`/the Madrid zone of `clients/subscriptions.py` | low | patch | Confirmed (`clients/subscriptions.py:77,105-106`); two sources of "today" in one app. Fix: one helper, imported. |
| 5 | quick | `test_a_mid_term_upgrade_to_a_level_past_its_date_is_refused` accepts NOT_ELIGIBLE and never checks eligibility before the date | low | patch | Confirmed; the sibling downgrade test shows the pattern (assert None first, then exactly NOT_SOLD). |

Pass 1 outcome: findings 1, 2, 4, 5 patched by the implementer; 3 rejected. Verified after the patches: core 2,085 passed; admin 1,811 passed, `makemigrations --check` clean; portal 5,213 passed on PostgreSQL, `makemigrations --check` and `check` clean. Released as mytp-core 0.42.0 (mytp-core#10, mytp-admin#54 merged).

## Verification

**Commands:**
- core: `python -m pytest -q` -- 0 failures; the exported schemas have no diff.
- admin: `python -m pytest -q` -- 0 failures; `python manage.py makemigrations --check`.
- portal: `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line` -- 0 failures; `python manage.py makemigrations --check && python manage.py check`.

**Manual checks:**
- The 5.18 Verify on admindev/dev, once the user has server access.
