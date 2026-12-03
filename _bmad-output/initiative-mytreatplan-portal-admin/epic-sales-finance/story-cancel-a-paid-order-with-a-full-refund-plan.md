---
title: 'Cancel a paid order with a full refund'
type: 'feature'
ticket: '4'
created: '2026-12-02'
status: 'built'
baseline_revision: 'e7cb10915709fc717e7f93f9c3df2df04068ec7d'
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

**Problem:** A paid case order can be refunded today only with the portal's `refund_order` command. Finance needs to cancel it from the admin order file (13.1) while the work has not been approved, with the money back, a credit note and the work stopped.

**Approach:** Three repos, released core → admin → portal. mytp-core 0.46.0 makes `sale_order` writable (a closed "refund" change) with new refusal codes and two new read fields. The portal applies it through `payments.refunds.refund` outside the generic write transaction, and a `refunded` receiver cancels the order's live work orders. The admin order file gets **Cancel with refund** for a Financial Manager or Sysadmin: reason, a note when the refund is by hand, fresh code, audit.

## Boundaries & Constraints

**Always:**
- Case (`service`) orders only. A subscription order never offers or accepts the cancel (split, user 2026-12-02: deferred-work).
- Allowed only while the order is `paid`, no refund of it is pending or `needs_attention`, and **none of its work orders is `approved`** (a retainers work order is `approved` once requested from the maker: 11.13, core 0.45.0). The portal checks this before calling the gateway (the only guard). Decision (user, 2026-12-02, renegotiated at implementation): the `refunded` receiver never refuses: an `approved` work order is final and is left as it is, with a Sentry alert by order UUID, so a refund that reached the gateway (a race, the `refund_order` command, a 13.3 resolve `done`) always settles.
- Decision (user, 2026-12-02): the refund cancels every live (non-final) work order of the order, manual ones included, in the settlement transaction (`refunded` receiver in `patients`, by the system actor, as `cancel_work_orders_for_order`); the work-order events go out as for any move.
- Decision (user, 2026-12-02): a paid order with no gateway payment that can refund (a bank transfer, a 0.00 order) is refunded by hand: `manual=True` with a required note (≤500). A gateway order is refunded through the gateway; a note there is optional and stored.
- Reason: one of `cancellation`, `goodwill`, `error` (`Refund.REASONS`).
- Core 0.46.0 (0.45.0 is 11.13's):
  - `sale_order` rules: Sysadmin and Financial Manager writable `{state, refund_reason, refund_note}`; others read-only as today. Closed `SaleOrderChanges`: `state` = `refunded`, `refund_reason` required, `refund_note` optional (≤500). Registered in `RESOURCE_WRITERS`.
  - `SaleOrderData` gains `refund_state` (state of the order's latest refund or null) and `cancel_block` (null, or one of `not_paid`, `subscription`, `case_approved`, `refund_open`) and `refund_by_hand` (bool).
  - New refusal codes: `case_approved` 409, `subscription_order` 409, `refund_open` 409, `refund_refused` 409 (gateway refused, nothing moved), `note_required` 400, `numbering_on_hold` 503. Schemas regenerated; README compatibility entry; release order core → admin → portal.
- Portal route: same signature, closed body, `decide_write`, idempotency key and access log as the generic write, but the key and the log are committed before `refund()` runs outside any transaction; the answer is stored on the key so a replay returns it. A gateway with no usable answer is a success answer whose record shows `refund_state = needs_attention` and `cancel_block = refund_open`.
- Admin: the button shows only when `cancel_block` is null and the user can change `state`; otherwise the file says why (approved case, subscription order, refund open, with `refund_state`). The form (reason, note) is kept server-side in the session under a one-time token before the fresh-code step; the note never goes into a URL, the log or the audit row. Audit `record_remote` with outcome and reason code only. After a `needs_attention` answer the file says to resolve it (13.3, `resolve_refund`).
- Patient codes only; Sentry and logs by UUID only.

**Never:**
- No subscription refunds, no auto-renew control (deferred), no partial refunds (13.5), no credit voucher (13.6).
- No change to `refunds.refund`'s own rules or to 13.3's `resolve`.
- No refund inside `transaction.atomic()`; no free text in URLs or audit.
- Do not start implementing before 11.13's PRs (portal #180, admin #59) are merged: 0.46.0 builds on 0.45.0 and both sites must vendor it.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Card order, nothing approved | FM, paid fake/Redsys order, work orders in `in_development` | gateway refunds; credit note; order `refunded`; work orders `cancelled`; audit row; file shows refunded | — |
| Bank transfer | paid transfer order, note given | manual refund done, credit note, order `refunded` | no note → `note_required`, nothing written |
| Approved case | a work order `approved` (incl. requested retainers) | no button, file says why | forced write → `case_approved`, nothing written |
| Approved between check and settle | approved after the pre-check (or `refund_order` / resolve `done` on an approved case) | refund settles: credit note, order `refunded`, other live work orders `cancelled`, the approved one left as it is, Sentry alert by order UUID | — |
| Subscription order | paid subscription order | no button | forced write → `subscription_order` |
| Refund already open | pending or `needs_attention` refund | no button, `refund_state` shown | `refund_open` |
| Gateway refuses | `GatewayError` | refund `failed`, order `paid` | `refund_refused`, file message, can retry |
| Gateway no answer | timeout | success answer, `refund_state=needs_attention` | admin warning to resolve |
| Stale / replay | old version; same key again | 409 `stale_version`; replay returns the stored answer | — |
| Numbering on hold | portal restore hold | nothing written | `numbering_on_hold` |
| Other roles | Commercial Manager, regional, clinical | no button | portal 403 `forbidden` |

</frozen-after-approval>

## Code Map

- **mytp-core** (`/home/user/mytp-core`, master f58691a, v0.45.0):
  - `mytp_core/access.py:132-145,284-295` `SALE_ORDER` rules (make writable as `PENDING_TRANSFER` l.120-130, 272-283).
  - `mytp_core/contracts/remote.py`: `SaleOrderData` l.351-377 (new fields), `PendingTransferChanges` l.539 (pattern for `SaleOrderChanges`), `RESOURCE_WRITERS` l.698, `StaleVersion` l.716.
  - `mytp_core/contracts/errors.py:46-60` new codes.
  - Schemas: `mytp_core/schemas/remote_sale_order*.json` via `export_contract_schemas`; list in `contracts/__init__.py:197-208`.
  - Tests: `tests/test_sale_orders.py`, `test_remote_lists.py`, `test_remote_writes.py`, `test_contracts.py:324`.
  - README: remote writes (~l.1033), compatibility entry (pattern l.1463-1482), version in `pyproject.toml`, `__init__.py`, long description.
- **Portal** (`/home/user/mytreatplan.com`):
  - `integration/remote.py:330-472` generic write (`_apply` is atomic: do not route `refund()` through it; reuse its checks, key and log helpers).
  - `integration/transfers.py:109-147` writer pattern.
  - `integration/sale_orders.py:115-153` `build`/`build_one` (new fields).
  - `integration/views.py:194-211`, `integration/urls.py:14-17` (sale-orders POST).
  - `payments/refunds.py` `refund`, `RefundPending`, `RefundFailed`, `BadRefund`, `NumberingOnHold`.
  - `payments/service.admin_actor`.
  - `patients/service.py:955` `cancel_work_orders_for_order` (pattern), `_move_locked`, `stages.FINAL_STAGES`, `APPROVED`.
  - `patients/apps.py:23-34` hook registration.
  - `integration/tests/test_vendored_core.py` (version, writers).
  - `scripts/vendor-mytp-core.sh`.
- **Admin** (`/home/user/mytp-admin`):
  - `orders/sales.py:323-375` `order_file`; `orders/transfers.py` (`confirm_payment`, `cancel_order`, `can_change`, `_write`, `action_url`) to copy.
  - `orders/templates/orders/order_file.html:36-46`, `orders/urls.py`.
  - `staff/stepup.py:82` `fresh_code_required` (re-posts without the body: keep the form in the session).
  - `audit/service.py:276` `record_remote`.
  - `permissions/matrix.py:236-298` (`READ_ONLY_RESOURCES` l.248: remove `sale_order`).
  - `interface/tests/test_vendored_core.py:24,87,265`.
  - Tests: `orders/tests/test_pending_transfers.py` (`fake`, `conftest.FakeTransfers`), `test_sale_orders.py`.

## Tasks & Acceptance

**Execution:**
- [ ] mytp-core -- rules, `SaleOrderChanges`, writer registration, `SaleOrderData` fields, error codes, schemas, tests, README, 0.46.0 -- the contract.
- [ ] Portal `patients` -- `refunded` receiver: cancel every non-final work order (system actor); never refuse; an `approved` one is left and reported to Sentry by order UUID -- the work stops with the money.
- [ ] Portal `integration` -- sale-order write path outside the atomic block; eligibility pre-check (`cancel_block` helper shared with `build`); refusal mapping; stored answer for replays; vendor 0.46.0 -- the route.
- [ ] Admin `orders` -- button and why-not text, form → session token → fresh code → write, refusal and `needs_attention` messages, audit; matrix change; vendor 0.46.0 -- the screen.
- [ ] Tests in each repo -- one per matrix row (portal with the fake gateway and a fake Redsys timeout; admin with a fake portal) -- the matrix.
- [ ] READMEs (core, portal, admin) and `deploy/README.md` staging check -- docs.

**Acceptance Criteria:**
- Given a paid fake-card order with live work orders, when a Financial Manager cancels it with reason `cancellation` and a fresh code, then the order is `refunded` with a credit note, its work orders are `cancelled`, and one audit row holds the outcome and the reason code only.
- Given a Commercial Manager, then the order file shows no cancel and a forged write is refused 403.

## Implementation Notes

- Baselines: portal `e7cb10915709fc717e7f93f9c3df2df04068ec7d` (branch `claude/gallant-goldberg-3yuwxl`); mytp-core `f58691a15b547872fce6a71d8878988999b5d254` (branch `feat/13-4-cancel-refund`); mytp-admin `5ed4c2f81519f89cdcc673398b70a65b0c854bf0` (branch `claude/gallant-goldberg-3yuwxl`).
- No open mytp-core PR at start (2026-12-02): this release is 0.46.0. Re-check before tagging; if 11.6 took 0.46.0 first, merge core master in and release 0.47.0.
- Until the real tag exists, vendor from the local checkout: commit the core work on `feat/13-4-cancel-refund`, add a LOCAL tag `v0.46.0` (never push it), then in each site `MYTP_CORE_REPO=/home/user/mytp-core scripts/vendor-mytp-core.sh v0.46.0` and reinstall requirements. The orchestrator deletes the local tag and re-vendors from the pushed tag before the site PRs.
- Exception to "commit nothing": the implementer may make that one local core commit (needed for the tag); no pushes anywhere.
- Work order of repos: core first (its suite green), then portal, then admin. Commit nothing else; the orchestrator commits.
- Environment: PostgreSQL is running (password `mytp`); portal venv `/home/user/mytreatplan.com/.venv`. Admin tests need the env vars of `mytp-admin/.github/workflows/ci.yml`. Never run two suites on one test DB at once. Full suites take ~20 min: run targeted tests while iterating; the orchestrator runs the full suites.

## Plan Change Log

- 2026-12-02 (user decision at implementation): the `refunded` receiver never refuses. Refusing after a gateway refund was a dead end: the refund stays `needs_attention`, and 13.3's resolve `done` fires the same receiver, so it could never settle; `approved` is final, so it cannot be cancelled either. The same trap hit the `refund_order` command (no pre-check). Now an approved work order is left as it is with a Sentry alert; the pre-check before the gateway is the only guard. Frozen Boundaries line and matrix row updated with the user's approval.

## Review Triage Log

Quick lens, iteration 0 (2026-12-02). Eight findings.

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | Admin refund write times out at 3 s while the portal waits up to 30 s on Redsys | high | patch | `interface.remote.write` passes no timeout, so core uses `EXTERNAL_CHECK_TIMEOUT` = 3 (`mytp_admin/settings.py:146`); `payments/redsys.py:87` `REFUND_TIMEOUT = 30`. Worse than filed: the portal's gunicorn `--timeout 30` and nginx `/api/` `proxy_read_timeout 30s` equal the gateway timeout, so a slow Redsys gets the worker killed mid-refund with the refund left `pending`. Patched as a timeout budget (gateway 20 s, admin wait 27 s) rather than a re-plan: three constants and one keyword. |
| 2 | Sale-order list runs ~5 queries per order for the new fields | medium | patch | `integration/views.py:223` lists with `sale_orders.build`, which now calls `refund_state`, `cancel_block`, `refund_by_hand`; `load_all` prefetches none; up to 500 orders; the admin list reads none of the three. |
| 3 | A claimed key keeps an empty answer if the request dies after the refund | low | reject | Real but rare (build or save failure, worker killed after `outside()` returned); the replay then says `refund_open` while the order shows `refunded` on reload, misleading only. The fix needs new branches. The stuck-`pending` refund behind the same crash is deferred (deferred-work). |
| 4 | `patients/apps.py` comment says an approved work order refuses the refund | low | patch | Contradicts the change log decision and the receiver's code. |
| 5 | `cancel_block` docstring says the receiver re-checks and refuses | low | patch | The receiver calls neither helper and never refuses. |
| 6 | Core `SaleOrderData` gains five fields, docs say three; comment moved off `SALE_ORDER_STATES` | low | patch | `refund_reason`, `refund_note` are needed (core requires writable ⊆ fields) but undocumented; the `#:` comment now sits above the new constants. |
| 7 | Admin refund view lacks `sensitive_post_parameters('note')` | low | patch | House pattern in `staff/stepup.py:225`; Sentry already sends no bodies (`max_request_body_size='never'`), so only Django's own error report is exposed. One decorator. |
| 8 | Double full stop in the "refund open" text | low | patch | `WHY['refund_open']` ends with "." before " (refund state: …)." is appended. |

## Design Notes

Eligibility lives in one portal helper (`cancel_block(order)`) used by the read (`build`), the write pre-check and, for `case_approved`, the receiver. The receiver is the only guard inside the settlement lock; the pre-check only spares a gateway call.

## Verification

**Commands:**
- Core: `pytest -q` in `/home/user/mytp-core`.
- Portal: full suite on PostgreSQL (`DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan`).
- Admin: full suite on PostgreSQL with the CI env of `.github/workflows/ci.yml`. Never two suites on one test database at once.
- `makemigrations --check --dry-run` in both sites.

## Staging

- Released 2026-12-03:
  - mytp-core #18 merged as `c4ae217569e5f19c39910f369f9c694376658357` (auto-tag `v0.50.0`). 13.4 started as 0.46.0; 11.6, 11.7, 11.8 and 11.5 took 0.46.0 to 0.49.0 first, so master was merged in twice.
  - mytp-admin #66 merged as `df517e009120ef4753f170739fe9b3af00d1ccc9`; portal #185 merged as `24cd2e358840f4839b41187bba8ce657480763bf`. Both re-vendored from the tag.
  - CI was green on all three, and the deploys to admindev, dev and dev-ae succeeded.
- Checks owed: run by the user or a colleague with server access; this session has no SSH. The scripts are in the portal's `.handoff/` (git-ignored, this container only): `check_134_find.py` (dev), `check_134_admin.py` (admindev, `APPLY` off by default) and `check_134_after.py` (dev). The screen's fresh-code step is a check by hand. The checks themselves are in `deploy/README.md` ("Staging check for the sale order refund").
- 2026-12-03, first run (the user, dev): `check_134_find.py` ran fine. Four refundable orders: three redsys orders with no work order, and FR-780840 (`77ff22a8-…`, fake). One bank-transfer order: CY-800532 (`62245ef5-f1df-4cb7-94ce-8b29557989ad`), by hand. ED-965597 is correctly blocked (`subscription`). No order with an approved work order yet.
  - FR-780840 is not usable: the order is `paid`, but its only payment is still `open`, so `refund_by_hand` is True. Every product path that marks an order paid also confirms the payment, so this was left behind by a shell or script (`check_97.py` style), not by the product.
  - Still to do:
    - pay a fresh case order with the fake card on dev and run admin then after on it;
    - the bank-transfer path on CY-800532, with a note;
    - set up an approved work order, for `case_approved`;
    - the screen's fresh-code step and the `journalctl` check, by hand.
- Done only when those checks are reported passed.
