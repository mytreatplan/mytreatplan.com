---
title: 'Production checks for the EU go-live (epic-subscriptions)'
type: 'chore'
ticket: '11'
created: '2026-12-01'
status: 'built'
baseline_revision: '94d282ff439a85811b24aa13a6cd001c1cac4e7c'
route: 'oneshot'
route_source: 'auto'
risk: 'low'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 0
context: []
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** epic-eu-golive's Done when 3 has no production checks for epic-subscriptions: Basic at signup, the upgrade screen and reminder, voucher redemption for one doctor, buying upfront and monthly, renewals, monthly failures, the upgrade, cancellation and expiry, and the manual assignment on the admin site.

**Approach:** Add a sub-list "epic-subscriptions (entry 11)" under Done when 3 of `epic-eu-golive/epic-eu-golive.md`, after epic-case-lifecycle's, in the same form (header, Before, lettered checks from 3at, After), one runnable check per epic-subscriptions Done when item (DW1–DW4), on production portal-eu and admin. Add one Decision line to epic-eu-golive's Notes and one Notes line to epic-subscriptions. Docs only, one commit pushed straight to master (standing rule for docs-only changes).

**Decisions (user, 2026-12-01):**
- 1a: real Redsys card payments by the test doctor: Advanced upfront with a partial subscription voucher for that doctor only, and Advanced monthly (needs Santander's "Servicios Venta +"; a named prerequisite); both refunded with `refund_order`, which also checks the credit note.
- 2a: renewals and expiry only on paths that charge no card (30-day reminder, auto-renew off then the drop to Basic), dates moved back in a portal-eu shell and the job started by hand; card renewals and the day 1/3/7 retries are watched on the first real renewals in Sentry.
- 3a: the Advanced → Premium mid-term upgrade is paid for real by card, then refunded.
- 4a: the manual assignment uses a real manual row staff typed (e.g. Ormco Premium); without one at go-live, that check waits for the first.
- The checks use the temporary test doctor of 3k (an ES doctor, so Redsys), before its erasure in 3x.

</frozen-after-approval>

## Code Map

- `epic-eu-golive/epic-eu-golive.md`: Done when 3 sub-lists per epic; epic-case-lifecycle's (entry 11) is the last, checks up to 3as, then its After line; Notes' last Decision line at the end. Next label 3at. 3x holds the test doctor's erasure and must also wait for these checks if they use that doctor.
- `epic-subscriptions/epic-subscriptions.md`: Done when 1 (Basic at signup, upgrade screen, welcome), 2 (Advanced upfront and monthly, with and without voucher, invoiced; reminder gone for Premium; checked on Redsys), 3 (renewal, upgrade, cancellation, expiry), 4 (manual subscription locks the doctor).
- Facts for the checks (read, not changed):
  - Commands: `doctor_subscription <uid> [--offers]` (read-only; `record:` and `effective:` lines); `reset_to_basic` refuses on any site but dev/dev-ae (`... runs on a staging site only, not on "portal-eu".`); `sync_clients`; `price_catalogue --voucher <code>`, `--buy monthly|upfront --country <C> --tier advanced` (prints the gateways); `refund_order <ref> --reason ...`.
  - Job `renewsubscriptions` (05:00 UTC, every site; Sentry monitor `mytp-portal-eu-renewsubscriptions`), prints `renew_subscriptions: N reminder(s) queued; renewals: ...; months: ...; N dropped to Basic; ...`. Service functions take a `day` (`due_reminders`, `renew_due`, `charge_months_due`, `drop_unrenewed`); records move with `service.change(..., reason='test', started_on=, ends_on=)`.
  - Pages: `/<lang>/upgrade/`, `/<lang>/upgrade/<level>/`, `/<lang>/welcome/`, header pill "{Level} · Upgrade", home "Level: ..." and "N of M included cases left this term", POST `/upgrade/auto-renew/`, `/upgrade/downgrade/`, `/<lang>/invoices/`. Email subjects in `subscriptions/templates/subscriptions/email/*_subject.txt`.
  - Monthly only where the gateway saves cards (Redsys; not Revolut until 7.16). Redsys recurring charges need Santander's "Servicios Venta +" (not signed on 2026-11-26, `epic-payments.md` Notes). `payments.E001/E002/E004` forbid the fake gateway and test terminal in production, so no simulated decline.
  - 8.10 on the admin site: Clients → find by exact email; Assign / End now with consent tick and a fresh code; audit resource `subscription`, change `assign`/`end`. The production catalogue holds no test rows (epic-catalogue Decision 2026-11-14), and that decision left "a voucher for one doctor" to this check.
- Model plan: `epic-case-lifecycle/story-production-checks-for-the-eu-go-live-plan.md`.

## Implementation Notes

- Oneshot: docs only (~15 lines in two epic files).
- `epic-eu-golive/epic-eu-golive.md`: sub-list "epic-subscriptions (entry 11)" after epic-case-lifecycle's (header, Before, 3at–3az, After); 3x's erasure and epic-admin-interface's After line now also wait for 3at–3az; one Decision line in Notes. `epic-subscriptions/epic-subscriptions.md`: one Notes line.
- Order follows the doctor's path, since production has no `reset_to_basic`: Basic (3at) → Advanced upfront with voucher (3au) → Premium mid-term, both refunded (3av) → reminder, auto-renew off, drop to Basic (3aw) → Advanced monthly, refunded (3ax) → manual assignment over it, then End now back to Basic (3ay) → job and refusal (3az).
- Checked in code: an upfront Redsys purchase saves the card (`save_card=monthly_possible`), so 3aw turns automatic renewal off before moving dates; a refund leaves the record alone (staff decision); `refund_order` prints `refund <state> for order <ref>: credit note <number>`; vouchers apply to upfront only (`payments/views.py`); `due_reminders(day)` and `drop_unrenewed(day)` read the term dates.

## Review Triage Log

Quick lens (Opus), 7 findings: 6 medium patched, 1 false.

- medium, patched: `period year`/`period month` do not exist: `upfront`/`monthly` (`DoctorSubscription.BILLING_PERIODS`).
- medium, patched: `doctor_subscription` prints no reason: 3ay reads `record.changes.latest('version').reason` in a shell.
- medium, patched: the order reference is not on `/en/invoices/` for paid orders: taken from the emails' "Order: <ref>" line (purchase, upgrade receipts) or the checkout page, for all three orders.
- medium, patched: 3aw contradicted itself: only moving `ends_on` to today or earlier with auto-renew on is forbidden (`renew_due` charges when `ends_on <= day`).
- medium, patched: 3at's signup observations happen at 3k: Before now tells the operator to record them then.
- medium, patched: the epic-payments check is not written yet: Before names the live terminal, with epic-payments' checks once written.
- false: the saved card left for 3x's erasure: `accounts/erasure.py` deletes saved cards (`payments.repeat.delete_cards`), so 3x needs no extra step.
