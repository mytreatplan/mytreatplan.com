---
type: epic
title: "Sales and finance run orders and accounts"
parent: initiative-mytreatplan-portal-admin
covers: [P12]
after: []
assignee: ""
risk: high
---

# Sales and finance run orders and accounts

## Description

The Commercial/Sales and Financial areas: the clients list (extending the client record) with contact messages, sale orders with cancel (refund or credit note) and mark as paid, manual orders and billing for an existing customer, voucher usage, sales, costs and margin reports, and the accounting export, all with patient codes only.

## Outcome

Sales and finance work from one place for all regions; the signal is a manual order billed, a bank transfer marked paid, an order cancelled with a credit note, and an accounting export, all on staging.

## Requirements

From the initiative's P12, the requirements document (admin site, Commercial/Sales and Financial) and AD-2, AD-6, AD-7, AD-11, AD-17, AD-18; settled with the user at inception (Notes).

- S1 Clients list and client page for every role: the Commercial Regional Manager limited by home region; fiscal entities and shipping addresses with role masking; tax-id search; subscription and included cases; the client's orders, contact messages and voucher uses. The clinical view of clients (epic 11) adds its sections to it.
- S2 Contact messages: list and detail.
- S3 Sale orders: a live list per region with filters; mark a bank transfer paid; reopen an expired or cancelled transfer order to record a late transfer.
- S4 Cancel a paid order (Financial Manager or Sysadmin, while its cases are not approved; subscriptions within 15 days): full or partial money refund with a credit note, or credit as a one-time voucher for that doctor.
- S5 Manual order, type chosen at creation: (a) a staff order for an existing doctor for any product, paid through the portal; (b) a manual invoice for a sale made outside the site, the buyer possibly without an account.
- S6 Voucher usage.
- S7 Sales, costs and margin reports from the provider cost snapshotted on each order line (free cases included).
- S8 Accounting: the accounting copy's invoices, credit notes, payments and refunds with filters and a CSV export holding patient codes only.

## Done when

1. A Commercial Regional Manager sees only their region's clients and orders; a Commercial Manager and a Financial Manager see all.
2. Mark as paid closes a bank-transfer order; cancel issues a refund or credit note per the conditions settled at inception.
3. A manual order for an existing customer (new patient created through epic-clinical-ops' service) is billed by the right company.
4. Margin reports use the linked provider costs; the accounting export shows patient codes only.

## Boundaries

The admin side of sales and money. The services underneath are epic-payments's.

## References

- parent — _bmad-output/initiative-mytreatplan-portal-admin/initiative-mytreatplan-portal-admin.md, section Requirements (P12)
- reqs — ../MyTP_Reqs_Def_V1_21Oct2026_v3.docx (parent folder of the repo)
- architecture — the part-2 architecture document (bmad-architecture), once written

## Notes

- Handoff (2026-10-30, epic-subscriptions inception): voucher usage events are received and stored on the admin site by epic-subscriptions entry 4; this epic shows them.
- Handoff (2026-11-15, included cases): the client record shows a doctor's used and remaining included cases (events from epic-subscriptions entry 10); the cancel button gives an included case back only while the term runs; margin reports count the provider cost of free cases.
- Handoff (2026-11-18, epic-doctor-profile 6.9): the admin site stores each doctor's fiscal entities and shipping addresses as child rows of the client record (`ClientFiscalEntity`, `ClientShippingAddress`, encrypted, synced from `client.updated`; `ClientRecord.active_*` and `archived_*` querysets). 6.9 builds no page. The client record page shows both lists, active ones by default with a "Show archived" filter for auditing (the portal sends the 100 most recently archived of each list, with `archived_at`). It masks per role: the tax id and the VAT id show only their last 4 characters for roles without fiscal duties. The rows have no blind index: a tax id search on this page adds one (a `sync_clients` re-sync fills it). Maker logins and the photo never reach the admin site. The child rows order by default flag, then UUID (not the portal's creation order), so the page must choose its own order (for example `used_at` or `archived_at`, or a portal order field added later).
- Idea (user, 2026-11-21): a manual order can be paid through a payment link that staff send to the doctor (Santander Redsys "TPV Get Link & Pay": email, SMS, WhatsApp or QR). It is part of the paid "Servicios Venta +" add-on, priced by the number of stored cards, which also brings recurring payments (epic-payments entry 11). Weigh it at slicing: whether a link-paid order goes through the epic-payments gateway interface and webhook like any other payment, and whether Revolut offers an equivalent for the IE and AE companies.
- Open question: cancellation and refund conditions ("provided later" in the source); settled with the user at inception. SETTLED (user, 2026-12-01): see the Decision lines below.
- Waits on epic 4 because: it needs client record and contact-message events.
- Waits on epic 5 because: it needs vouchers.
- Waits on epic 7 because: it needs invoices, refunds, credit notes, paid state.
- Waits on epic 9 because: it needs orders and work orders.
- Waits on epic 11 because: it needs admin-side patient creation (11.7, for the manual orders only; 13.11 does not wait on epic 11).
- Handoff (user, 2026-11-24): the bank-transfer 'mark as paid' button and a cancel button for pending transfer orders are built early by epic-ordering entry 18 (a 'Pending bank transfers' list, fresh code, audit log); this epic's orders view reuses or replaces them. Cancel with a refund or credit note for paid orders stays here.
- Handoff (2026-12-01, from epic-clinical-ops inception): superseded by the decision below: this epic (13.11) builds the one clients list and page, and 11.9 adds its clinical sections to it. The admin-side patient creation is entry 7 (11.7).
- Decision (user, 2026-12-01): cancellation of a paid order is done by a Financial Manager or a Sysadmin, and is allowed until the case is approved (work finished). Both full and partial refunds are offered.
- Decision (user, 2026-12-01): a "credit note" may also take the form of credit for later use: a one-time voucher for that doctor only, usable on the site. Assumption until confirmed: an option at cancel beside the money refund, as its own story.
- Decision (user, 2026-12-01): the Commercial Regional Manager is limited by the client's home region (AD-17), not the signing portal; `clients/scope.py` changes accordingly.
- Decision (user, 2026-12-01): the sales-orders view reads each region live (no order copy on the admin site, AD-2); CSV export only from the accounting copy.
- Decision (user, 2026-12-01): margin reports use the provider cost snapshotted on each portal order line, sent with the accounting feed (a mytp-core contract change and a backfill), not a recompute on the admin site.
- Decision (user, 2026-12-01): a manual order offers both, chosen when it is created: (a) an order built by staff for an existing doctor for any product, billed by the right company and paid through the doctor's portal (normal checkout); (b) a manual invoice for a sale made outside the site, possibly to a buyer without an account (the portal's `issue_manual`). Redsys pay-by-link stays out (deferred-work).
- Decision (user, 2026-12-01): the clinical view of clients is only a link to this epic's clients list and client page (one clients screen for every role). Agreed with epic-clinical-ops' owner (user, 2026-12-01, option 1, supersedes 11's 7a): 13.11 builds the single clients list and page for every role, including the Clinical User limit (clients of their assigned live work orders) beside the Commercial Regional Manager's home region in `clients/scope.py`, and hides the financial sections from clinical roles; 11.9 then adds maker logins, observations and patients to it and waits on 13.11.
- Decision (user, 2026-12-01): staff may reopen an expired or cancelled bank-transfer order to record a transfer that arrived late (deferred-work l.197) in this epic; a payment the subscription record refuses is NOT refunded automatically (deferred-work l.304): staff use the refund button.
- Sequencing (2026-12-01): 11.1, being built, releases mytp-core 0.43.0; this epic's core releases come after it and check open core PRs first.
- Decision (user, 2026-12-01): 13.11 builds the one clients list and client page first; 11.9 then shrinks to adding its clinical sections to it (11.9 after 13.11). Handoff written to epic-clinical-ops.
- Decision (user, 2026-12-01): an order with several cases cancels only the lines whose work orders are not approved. Retainers (an add-on that has a work order) count as approved once staff request them from the maker: the retainer work order goes straight to approved, with no planning or other stages.
- Decision (user, 2026-12-01): a subscription order can be cancelled and refunded only within the first 15 days of the subscription; after that the commitment is in full effect and cannot be cancelled, staff can only turn automatic renewal off.
- Decision (user, 2026-12-01): reopening an expired or cancelled bank-transfer order to record a late transfer restores what the cancellation released (voucher, included case, its cancelled work orders).
- Decision (user, 2026-12-01): manual orders are created by the clinical team and by Sysadmin.
- Decision (user, 2026-12-01): a voucher used on an order stays used when the order is refunded (as 7.7).
- Decision (user, 2026-12-01): "the clinical team" that creates manual orders is the Clinical Manager and the Clinical User (plus Sysadmin).
- Inception (2026-12-01): 15 entries in tickets.toml, approved by the user. Tracer: 1. Lanes: orders 1 -> 2; refunds 3 -> 4 -> 5 -> 6; accounting 7 -> 8 -> 9; clients 10 -> 11; manual orders 12 -> 13. Core releases 1 -> 4 -> 8 -> 12. Entry 11 waits on 11.1; 12 on 11.7 and 11.8.
- Decision (user, 2026-12-01, entry 6): the credit note is always issued when the order is cancelled, whatever the reimbursement; the one-time voucher is only a way of paying the reimbursement that credit note gives (instead of a money refund). Still open for entry 6: the voucher's validity period.
- Decision (user, 2026-12-01, entry 6): the credit voucher is valid for 12 months from its issue. Entry 6 has no open point left.
- Decision (user, 2026-12-04, entry 16): a subscription order refunded within the first 15 days ends the subscription at once and the doctor is back on Basic. Entry 16 risk high, entry 17 risk medium.
- Breakdown change (2026-12-04, approved by the user): entry 16 "Cancel a paid subscription order within 15 days" (split from 4, after 4) and entry 17 "Client orders on the client page" (split from 11, after 1 and 11) added before 14; 14 and 15 now wait on them too. Both release mytp-core outside the 1 -> 4 -> 8 -> 12 lane, serialised by coordination.md's ledger.
