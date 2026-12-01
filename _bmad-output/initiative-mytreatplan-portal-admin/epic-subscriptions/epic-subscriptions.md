---
type: epic
title: "Doctors choose and keep a subscription level"
parent: initiative-mytreatplan-portal-admin
covers: [P6, P8]
after: []
assignee: ""
risk: high
---

# Doctors choose and keep a subscription level

## Description

The subscription club on the portal: the Basic default assigned at signup, the upgrade screen then the welcome/onboarding page (reusing part-1's welcome route), the upgrade reminder, buying Advanced or Premium upfront or monthly, renewal, upgrade, cancellation and expiry, and the lock for manually assigned special subscriptions. It builds the voucher redemption logic (subscription vouchers first), the part of P8 that epic-ordering reuses.

## Outcome

Doctors move up a level on their own; the signal is a doctor on staging upgrading to Advanced with a voucher and seeing the Advanced products and discounts.

## Requirements

Source: the initiative's P6 and P8 (subscription vouchers), the requirements document's subscription section, and the architecture spine, AD-6, AD-8, AD-15, AD-16, AD-20.

- S1 (P6): The Basic default for the doctor's country group at signup.
- S2 (P6): The doctor's subscription record and the effective-tier rule, including the manual lock.
- S3 (P6): The upgrade screen after signup, then the welcome page.
- S4 (P6): The upgrade reminder in the navigation and on the home page.
- S5 (P8): Voucher redemption: reserve, consume, release (AD-20).
- S6 (P6): Buying Advanced or Premium, upfront or monthly with a 12-month commitment.
- S7 (P6): Renewals and monthly charges.
- S8 (P6): Upgrades, cancellation, downgrade, failed payments and expiry.
- S9 (P6): The subscription in the admin client record and manual special subscriptions.
- S10 (P6, P8): The included-case allowance of a paid subscription: granted per term, counted per doctor, reserved, consumed and released like a voucher.

## Done when

1. A new doctor gets the Basic default for their country, sees the upgrade screen then the welcome page, whether they skip or pay.
2. A doctor upgrades to Advanced (upfront and monthly), with and without a subscription voucher, and is invoiced correctly; the reminder disappears for Premium.
3. Renewal, upgrade, cancellation and expiry follow the terms settled at inception.
4. A doctor with a manually assigned special subscription cannot switch on their own.

## Boundaries

The subscription a doctor holds. Not defining subscriptions (epic-catalogue).

## References

- parent — _bmad-output/initiative-mytreatplan-portal-admin/initiative-mytreatplan-portal-admin.md, section Requirements (P6, P8)
- reqs — ../MyTP_Reqs_Def_V1_21Oct2026_v3.docx (parent folder of the repo)
- architecture — architecture-portal-admin/architecture-portal-admin.md, AD-6, AD-8, AD-15, AD-16, AD-20

## Notes

- Tracer bullet: entry 1 (Basic at signup priced by the resolver); it owns the subscription service and the effective-tier rule the others call.
- Lanes: one lane (1 → … → 10), with 2 and 3 on the screens and 4 → 10 on purchase and lifecycle.
- Decision (user, 2026-10-30): monthly payment is a 12-month commitment, renewing for another 12 unless cancelled; a monthly payer who cancels keeps paying until the commitment ends.
- Decision (user, 2026-10-30): annual plans renew automatically with a reminder 30 days before; the doctor can turn it off; a payment link when the card cannot be charged.
- Decision (user, 2026-10-30): Advanced to Premium mid-term pays the difference for the remaining months, end date kept.
- Decision (user, 2026-10-30): cancelling stops the next renewal, benefits until the end of the paid term, no refund; a downgrade takes effect at renewal.
- Decision (user, 2026-10-30): a failed monthly payment gets 7 days of grace with retries on days 1, 3 and 7, then Basic; at expiry the doctor drops to Basic and cases already bought continue with what was paid.
- Decision (user, 2026-10-30): a manual special subscription applies immediately over a paid one, stops its auto-renew, and refunds are a staff decision.
- Decision (user, 2026-10-30): the upgrade screen shows net prices with '+ VAT where applicable'.
- Decision (user, 2026-10-30): a voucher may cover the whole price; the €0 order skips the gateway and gets a €0 invoice.
- Decision (2026-10-30): an annual renewal still unpaid on the end date drops the doctor to Basic that day.
- Decision (user, 2026-11-15): paid subscriptions include free branded-TPS cases; the full rule is in the initiative's Notes (2026-11-15). Entry 13 owns the per-doctor allowance: the number granted is frozen on the subscription record at purchase, renewal and upgrade (catalogue edits apply from the next term); a regional use row per order line is reserved when the order is created, consumed when it is paid and released when it is cancelled or expires; remaining = granted (monthly payers: number × months paid ÷ 12) − reserved − consumed within the term.
- Handoff (2026-11-15): entry 5 records the granted number at purchase; entry 6 grants a new allowance at renewal (no carry-over); entry 7: a doctor past due keeps the allowance during grace and loses it on the drop to Basic; entry 8 adds the prorated difference at an upgrade; entry 9: unused cases end with the term; entry 10 sends used and remaining to the admin client record and handles manual subscriptions (their own number, rolling 12 months without an end date); entry 4's redemption record is designed so entry 13 can reuse reserve, consume and release.
- Decision (user, 2026-11-15): entry 13 builds the allowance as a per-doctor ledger of case-credit grants with a source (a subscription term now; a prepaid package order line later), not as counters on the subscription record; each use points at a grant, the soonest-expiring grant is used first, and the pricing function's included line is source-neutral. Packages themselves are not in this initiative yet (initiative Notes, 2026-11-15).
- Handoff (2026-11-15): epic-ordering shows the remaining count in the wizard (9.3) and lets the doctor tick "use an included case" in the cart (9.6), where the ICE deduction is not used up on an included line (9.7); epic-payments shows the included line on the invoice at list price with a deduction to 0.00 (7.6, 7.10) and gives the case back through the order hooks (7.1) and refunds (7.7); epic-sales-finance shows usage and counts the provider cost of free cases in margin reports.
- Handoff: epic-payments' order service accepts €0 orders without a gateway (7.1); epic-sales-finance shows voucher usage received here (entry 4); epic-appointments counts Premium call extras from the order-line snapshot; epic-ordering prices pending-payment orders with the effective tier when they are added to an order.
- Handoff: epic-ordering reuses the voucher redemption logic for try-me vouchers.
- Waits on epic 5 because: it needs subscriptions, vouchers and the resolver.
- Waits on epic 7 because: it needs order model, payments, invoices.
- Decision (user, 2026-11-24): monthly billing (S6) is offered only where the doctor's gateway can save cards (the registry's save-card flag from 7.11, on for Redsys); Revolut-country doctors get annual upfront only until 7.16 turns the flag on for Revolut. Done when 2 is checked on Redsys.
- Decision (user, 2026-11-29): a subscription is a 12-month commitment binding both parts. The level, its products and its fee hold until the commitment ends; price changes to a held subscription apply only from the next commitment. Stopping sales of a level (an end-of-validity date, deactivated or deleted) only blocks new sign-ups and renewals. Staff may still edit products for errors, force majeure or fraud, and may change a doctor's level at any time, always with the doctor's prior consent. Applied by 8.7 (held monthly fee, a discontinued level charged to the end), 8.14 (held terms when the row is removed or changed) and epic-catalogue 18 (admin safeguards).
- Decision (user, 2026-12-01, entry 11): this epic's production checks are epic-eu-golive's 3at–3az: real Redsys payments by the test doctor, each refunded; renewals and expiry only on paths that charge no card; the first real card renewals and monthly retries are watched in production; the manual assignment uses a real manual row.
