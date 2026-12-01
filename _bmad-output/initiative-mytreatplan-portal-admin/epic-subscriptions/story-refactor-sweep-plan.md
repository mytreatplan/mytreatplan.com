---
title: 'Refactor sweep (epic-subscriptions)'
type: 'refactor'
ticket: '12'
created: '2026-12-01'
status: 'built'
baseline_revision: '9b29f42f9017576db70fd25eb6e953d083721a44'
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

**Problem:** epic-subscriptions left cleanup and four small defects behind. Three system-made subscription orders repeat the same creation block, and `subscriptions/tasks.py`/`emails.py` repeat their send boilerplate. The purchase email still says "To cancel your subscription, please contact us" (cancelling is the upgrade screen's switch since 8.9), and docstrings/README still say "until 8.10". "Renew now" after a chosen downgrade links to the current level's URL. A drifted held row is logged as an error on every page view. An annual renewal paid but refused by the record keeps the doctor's money with only a Sentry warning (8.6 review).

**Approach:** One portal PR: dedupe without behaviour change; correct the email copy and stale texts; link "Renew now" to the renewal level; log a drifted held row once per record and day; refund automatically, after commit, an annual renewal order `_renew` refused, and email the doctor.

**Decisions (user, 2026-12-01):**
- 1: dedupe only, `service.py` stays one module.
- 2: fix the purchase email's cancel wording now (EN, ES for a fluent read) and the stale "until 8.10" texts.
- 3: fix "Renew now"'s level, the drift-log noise and "paid but not renewed".
- 3b: paid but not renewed: a task after commit refunds the order in full through `payments.refunds.refund` (system actor, reason `error`, credit note), then emails the doctor that the renewal could not be applied and was refunded; a gateway with no usable answer leaves the refund `needs_attention` and Sentry warns, as `refund_order`.
- 4: portal only; the admin's duplicated no-store helper (`clients/subscriptions.py` `_page` vs `clients/views.py` `_response`) is recorded in deferred-work.

## Boundaries & Constraints

**Always:** every money path behaves as before except the refund of 3b; logs and Sentry name UUIDs only (AD-23); the refund never runs inside the payment's transaction (`refunds.refund` refuses `atomic`); a refund failure never touches the record; tests on PostgreSQL.

**Never:** a split of `service.py`; a migration or a new `Renewal` outcome (a refunded order is no longer `PAID`, so `drop_unrenewed` drops at term end as for an unpaid one); changes to month, upgrade or purchase refusals (they keep their Sentry report; recorded in deferred-work); mytp-core or mytp-admin changes; the cart/notifications files 10.12 is changing (`cart/emails.py`, `cart/tasks.py`, `notifications/`); public signature changes.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Renewal refused | renewal order paid; record now manual, or its term changed | after commit: refund `done`, credit note, order `refunded`; email "We could not renew your MyTreatPlan {Level} subscription" (refund named); Sentry report kept | — |
| Refund no answer | gateway gives no usable answer | refund `needs_attention`, Sentry warning; no email | logged by UUID |
| Replay | `paid` delivered twice / task run twice | one refund, one email | refund of a refunded order is caught |
| Renewal applied | normal paid renewal | unchanged: no refund | — |
| Drift | held row gone, five page views same day | one error log line for that record and day | cache unavailable → log as today |
| Renew now after downgrade | Premium annual, `renews_as` advanced, last 30 days | link `/upgrade/advanced/` opens the renewal page at Advanced; `/upgrade/premium/` still does too | — |

</frozen-after-approval>

## Code Map

- `subscriptions/service.py` -- `_renew` (~1706-1770): the `_report(...)`/`return None` refusals after `renewal.outcome = RENEWAL_PAID` (not a paid standard row, not a doctor, record cannot take it, `_write` refused); `_report` (1217). System order blocks to share: renew now (~1663), month (~2363), monthly upgrade (~2992): `ContextVar.set / atomic / payments.create_subscription_order / bind / reset`. `effective` (535-565): `logger.error` drift lines under `log_drift`. Stale comment ~265. Repeated function-level imports (`from payments import service as payments`): hoist only where no import cycle.
- `subscriptions/tasks.py` -- ten tasks with the same `try/except Exception: logger.error; return None` wrapper; four repeat `Invoice.objects.filter(order=…, kind=ORDER).get()` + `build_*(…).send()` (:33, :89, :131, :190). Add the refund task here, queued with the module's existing on-commit helper.
- `subscriptions/emails.py` -- `build_confirmation` renders inline instead of `_render` (:105-113); four builders repeat the PDF attach; module docstring :5-6 "until 8.10". New builder for the refund email.
- `subscriptions/templates/subscriptions/email/purchase_confirmation.txt:17` -- cancel line; new `renewal_refunded_subject.txt`/`.txt`.
- `subscriptions/templates/subscriptions/upgrade.html:68` -- `renewal.tier` → `renewal.renews_as`; `subscriptions/views.py:194` `upgrade_purchase` dispatches `level in (renewal.tier, renewal.renews_as)` to `_renewal`.
- `payments/refunds.py` -- `refund(order, *, expected_version, actor, reason, manual=False, note='')`, `RefundFailed`, `Refund.NEEDS_ATTENTION`; `payments/management/commands/refund_order.py` shows the call.
- `locale/es/LC_MESSAGES/django.po` -- new and changed strings (append; compile).
- `README.md:177` -- "until 8.10" line; `deploy/README.md` subscriptions section: one line on the automatic refund.
- `deferred-work.md` -- status lines (append-only): the refund decision; month/upgrade refusals still kept; admin no-store helper; fixed-day test audit (`subscriptions/tests/helpers.py:25` `DAY` vs `timedelta` `DAY` elsewhere) done or recorded.

## Tasks & Acceptance

**Execution:**
- [ ] `subscriptions/service.py` -- one private helper for the three system order blocks; `_renew` refusals after PAID call `_refund_later(order)` (enqueue on commit); drift logging via `cache.add('subscriptions:drift:<record>:<day>', 1, 2 days)`; stale comment.
- [ ] `subscriptions/tasks.py` -- a shared wrapper and invoice-send helper; `refund_renewal(order_id)` task (refund, then email only when `done`; an already refunded order is a no-op).
- [ ] `subscriptions/emails.py` + templates -- `_render` everywhere, one PDF-attach helper, `build_renewal_refunded`, purchase cancel line, docstring.
- [ ] `subscriptions/views.py`, `upgrade.html` -- renew-now level.
- [ ] `django.po`, `README.md`, `deploy/README.md` -- texts.
- [ ] Tests -- every matrix row; existing suites unchanged except where texts changed.
- [ ] `deferred-work.md` -- status lines.

**Acceptance Criteria:**
- Given the full portal suite on PostgreSQL, when it runs, then it passes with no test removed.
- Given a purchase, when the confirmation email is sent, then it tells the doctor to turn off automatic renewal on the upgrade screen, in their language.

## Design Notes

- The refund needs its own transaction after the payment commits; the task re-reads the order and passes its current version.
- Drift once a day uses the shared database cache (`CACHES` default), so all processes agree.

## Verification

**Commands:**
- `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan .venv/bin/python -m pytest -q -p no:cacheprovider --tb=line` -- expected: all pass.
- `.venv/bin/python manage.py makemigrations --check --dry-run` -- expected: no changes.

## Review Triage Log

Step-03 audit (Opus): the "Refund no answer" row had no Sentry check: patched, then the extra warning removed (`refunds.refund` already reports an error through `payments.service.report_attention`); an email failure after a done refund was logged as "refund failed": patched (logged as an email not sent).

Quick lens (Opus), 5 findings: 3 patched (1 medium, 2 low), 2 rejected.

- medium, patched: the matrix's "record now manual" refusal had no test: one added.
- low, patched: both READMEs said "Sentry warning" for `needs_attention`: it is an error from the refund, as `refund_order`.
- low, patched: `effective`'s docstring said "Reads only" though the drift key is written to the database cache.
- low, rejected: a renewal `refunds.refund` cannot refund (paid by a voucher, by hand) only logs: `logger.error` reaches Sentry ("subscription renewal refund failed: order <uuid> (BadRefund)"), the record is untouched and staff refund by hand; extra handling would add a branch for a rare case.
- low, rejected: an email failing after a done refund is not retried: the module's one-try convention (`_attempt`), logged as an email not sent; a retry would need a new mark outside the order state.
