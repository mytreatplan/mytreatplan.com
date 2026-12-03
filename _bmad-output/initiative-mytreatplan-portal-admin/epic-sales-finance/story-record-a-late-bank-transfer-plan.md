---
title: 'Record a late bank transfer'
type: 'feature'
ticket: '2'
created: '2026-12-03'
status: 'built'
baseline_revision: '296d86a857bc3b145f60c1e3c45b04c1abf5e0be'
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

**Problem:** A bank transfer can arrive after staff cancelled its order (or, before 9.17, after it expired). Today nothing can pay such an order: `mark_transfer_paid` refuses anything but `pending_payment`, so finance cannot record money that is in the bank.

**Approach:** Three repos, released core → admin → portal. mytp-core makes the `sale_order` "reopen and pay" a second closed change. The portal reopens the order and pays it in one transaction, re-taking what the cancellation released, or refuses with a reason and moves nothing. The admin order file gets **Record late transfer** for a Financial Manager or Sysadmin, behind a fresh code and audited.

## Boundaries & Constraints

**Always:**
- Only a `cancelled` or `expired` case (`service`) order whose payment method was bank transfer (it has a `bank_transfer` Payment). The amount is always the order's own total, as `mark_transfer_paid`; prices and the invoice snapshot are never recomputed.
- Decision (user, 2026-12-01): reopening restores what the cancellation released: the voucher redemption, the included-case uses, the ICE deductions, and the order's cancelled work orders (as new `pending_payment` rows that the `paid` receiver turns live, since `cancelled` is final).
- Decision (user, 2026-12-03): when anything released can no longer be taken back, the reopen is refused and nothing moves. The reasons are `voucher_taken` (used by another order, expired or deactivated), `included_taken` (the allowance is spent), `ice_taken`, `patient_busy` (the patient has another live or pending-payment case) and `patient_gone` (deleted or no longer the doctor's). The file names the reason; staff resolve it by hand (for example, refund the transfer from the bank).
- One transaction: re-take, reopen, pay (the `paid` hooks: invoice, consume, work orders live, receipt email). A refusal anywhere rolls all of it back.
- Core (next free version after 0.50.0; check open core PRs first):
  - `SaleOrderChanges` also accepts `{"state": "paid"}` (no refund fields), the reopen. Same writers (Sysadmin, Financial Manager).
  - `SaleOrderData` gains `reopen_block`: null when the order can be reopened and paid, else one of `not_reopenable`, `voucher_taken`, `included_taken`, `ice_taken`, `patient_busy`, `patient_gone`.
  - New refusal codes, all 409: `not_reopenable` and the five re-take reasons. README compatibility entry; schemas regenerated.
- Admin: the button shows only when `reopen_block` is null and the user can change `state`. Otherwise, for a cancelled or expired transfer order, the file says why. Confirm-only form, fresh code, `idempotency_key` in the URL (the `orders.transfers` pattern). Audit `record_remote` with outcome and change code `reopened_paid`.
- Patient codes only; Sentry and logs by UUID only.

**Never:**
- No reopen of a card or other gateway order, of a subscription order, or of a `refunded` order.
- No partial amount, no new price, no change to `mark_transfer_paid`'s own rules for pending orders.
- No automatic reopen from bank data; staff decide.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Cancelled transfer order | FM, cancelled transfer order, voucher and included case released, work orders cancelled | order `paid`, invoice issued (dated today), voucher and included case consumed, new work orders live, receipt email, audit row | — |
| Legacy expired order | expired transfer order | same as above | — |
| Not reopenable | a pending, paid, refunded, card or subscription order | no button | forced write → `not_reopenable`, nothing written |
| Voucher gone | the voucher used by another order, expired or deactivated | no button, file says why | forced write → `voucher_taken`, nothing written |
| Included case gone | the subscription's allowance spent | no button, file says why | `included_taken`, nothing written |
| ICE taken | the ICE credit deducted by another order | no button, file says why | `ice_taken`, nothing written |
| Patient busy | a patient of the order now has another live or pending-payment case | no button, file says why | `patient_busy`, nothing written |
| Patient gone | a patient deleted or no longer the doctor's | no button, file says why | `patient_gone`, nothing written |
| Changed between read and write | a voucher taken after the file was read | the service re-checks under the lock | the matching code, nothing written |
| Stale / replay | old version; same key again | 409 `stale_version`; replay returns the stored answer | — |
| Numbering on hold | portal restore hold | nothing written | 503 `numbering_on_hold` |
| Other roles | Commercial Manager, regional, clinical | no button | portal 403 `forbidden` |

</frozen-after-approval>

## Code Map

- **mytp-core** (`/home/user/mytp-core`, master `c4ae217`, v0.50.0):
  - `mytp_core/contracts/remote.py` `SaleOrderChanges` (l.~702: closed refund change), `SaleOrderData`, `SALE_ORDER_CANCEL_BLOCKS` (pattern for `SALE_ORDER_REOPEN_BLOCKS`).
  - `contracts/errors.py` (13.4 codes block); `access.py` `SALE_ORDER` rules (writable already `state`); schemas via `DJANGO_SETTINGS_MODULE=tests.settings python -m django export_contract_schemas`; README compatibility; version in `pyproject.toml`, `__init__.py`, `tests/test_hub.py`.
- **Portal** (`/home/user/mytreatplan.com`):
  - `payments/service.py`:
    - `mark_transfer_paid` (:845), `mark_paid` (:617), `_move` (:593, `_stamp`, `_change`), `cancel` (:624, closes the transfer Payment to CLOSED), `expire` (:637), `lock_order`, `_check_version` (:318).
    - `_patients_still_free` (:378) for the patient check.
    - `payments_payment_one_open`: at most one OPEN attempt per order. The reopen opens a new bank-transfer attempt, or confirms the closed one directly; choose one and document it.
  - Re-take paths (none exists today; `consume` treats RELEASED as final and only logs):
    - `subscriptions/vouchers.py` `reserve` (:91; idempotent, returns a RELEASED row), `consume` (:114), `check_use`, constraints `voucher_red_try_me_live_per_doctor`, `voucher_red_subscription_live_once`, validity in `catalogue/models.py:141,195`.
    - `subscriptions/included.py` `_reserve_line` (:276), `consume` (:321), `release` (:359), `available`, `NotEnough`.
    - `patients/ice.py` `reserve` (:131), `consume` (:143), `ice_deduction_live_once`, `IceTaken`.
    - `patients/service.py`:
      - `cancel_work_orders_for_order` (:1043; a manual work order loses its `order_id` and stays `pending_payment`);
      - `create_work_orders_for_order` (:1013) / `_line_work_order` skip a line whose row is `cancelled`: the reopen must create the new rows first, or the receiver must treat a cancelled row as absent;
      - `_create_work_order` raises `LiveWorkOrderExists`; `blocking_work_order` (:488); `_case_lines` raises `WorkOrderRefused` for a deleted patient.
  - `payments/hooks.py`, the receivers in `subscriptions/apps.py:29-45`, `patients/apps.py:23-39`, `cart/apps.py`, `invoices/apps.py`. Check that `cart_paid` does not empty a cart the doctor has filled since.
  - `invoices/service.py` `issue_for_order` (:195; `issued_at = paid_at`, so the invoice dates to the reopen; `NumberingOnHold`).
  - `integration/sale_orders.py`:
    - `cancel_block` and `cancel_with_refund` (13.4) are the patterns for `reopen_block` and `reopen_and_pay`;
    - `build_one` fills the read fields and the list sends null (13.4 review finding 2);
    - `integration/views.py` `remote_sale_orders` POST branches on the change's `state`. A reopen is an ordinary atomic write (no gateway), so it uses `remote_write` with `update`, not `outside`.
  - `integration/tests/test_vendored_core.py`.
- **Admin** (`/home/user/mytp-admin`):
  - `orders/transfers.py` (confirm-only fresh-code write: `action_url`, `_write`, `_audit`, `DONE`, `RELOAD_CODES`) is the pattern; `orders/refunds.py` `file_context` is the why-not pattern.
  - `orders/sales.py` `order_file` (:329-379), `orders/templates/orders/order_file.html`, `orders/urls.py` (new name `sales_orders_reopen`), `audit/registry.py` `AUDITED_VIEWS`, `interface/remote.py` `WRITE_MESSAGES`, `interface/tests/test_vendored_core.py`, `layout/tests/test_deploy.py` (wheel pin).

## Tasks & Acceptance

**Execution:**
- [ ] mytp-core -- the reopen change, `reopen_block`, refusal codes, schemas, tests, README, version -- the contract.
- [ ] Portal `payments` -- `reopen_and_pay(order, *, expected_version, actor)`: lock, check, re-take, reopen, pay; one transaction -- the service.
- [ ] Portal `subscriptions`, `patients` -- re-take functions for voucher, included case, ICE and work orders, each refusing with its typed reason (no partial re-take) -- what the cancellation released.
- [ ] Portal `integration` -- `reopen_block` helper shared by the single read and the write; the POST branch; refusal mapping; vendor -- the route.
- [ ] Admin `orders` -- the button and why-not text, fresh code, write, messages, audit; vendor -- the screen.
- [ ] Tests in each repo, one per matrix row; READMEs and the `deploy/README.md` staging check -- tests and docs.

**Acceptance Criteria:**
- Given a cancelled dev transfer order with a voucher and an included case, when a Financial Manager records the late transfer with a fresh code, then the order is `paid` with an invoice, the voucher and the included case are consumed again, its patients have live work orders, and one audit row names who and when.
- Given a Commercial Manager, then the file shows no button and a forged write is refused 403.

## Implementation Notes

- Baselines: portal `296d86a857bc3b145f60c1e3c45b04c1abf5e0be` (branch `claude/gallant-goldberg-3yuwxl`); mytp-core `c4ae217569e5f19c39910f369f9c694376658357` (branch `feat/13-2-late-transfer`, v0.50.0); mytp-admin `df517e009120ef4753f170739fe9b3af00d1ccc9` (branch `claude/gallant-goldberg-3yuwxl`).
- Core version: 0.51.0 (no open core PR, latest tag v0.50.0, 2026-12-03). The orchestrator re-checks before release.
- Until the real tag exists, vendor from the local checkout: commit the core work on `feat/13-2-late-transfer` (the one commit the implementer may make), add a LOCAL tag `v0.51.0` (never push it), then in each site `MYTP_CORE_REPO=/home/user/mytp-core scripts/vendor-mytp-core.sh v0.51.0` and `.venv/bin/pip install --force-reinstall --no-deps vendor/mytp_core-0.51.0-py3-none-any.whl`. Update the version pins: `integration/tests/test_vendored_core.py`, `interface/tests/test_vendored_core.py`, admin `layout/tests/test_deploy.py`.
- Release: 0.51.0 went to 11.14 (core #19) while 13.2 was in review, so 13.2 was renumbered to 0.52.0 (reserved in `coordination.md`) and released as mytp-core#20 (tag v0.52.0). 0.52.0 carries 11.14's `case_file` writer, so both apps' `test_vendored_core.py` pin it. Portal full suite 5629 passed and admin 2265 passed on the local 0.51.0 wheel; after the re-vendor, admin 2264 passed plus the corrected pin and portal 162 targeted tests passed.
- Work core first (its suite green), then portal, then admin. Commit nothing else; no pushes.
- Environment: PostgreSQL is running (password `mytp`); each repo has its own `.venv`. Admin tests need the env vars of `mytp-admin/.github/workflows/ci.yml`. Run `manage.py compilemessages` in the portal before its tests (a stale `.mo` fails the Spanish email tests). Never run two suites on one test DB at once. Run targeted tests while iterating; the orchestrator runs the full suites.

## Plan Change Log

## Review Triage Log

Quick lens, iteration 0 (2026-12-03). Two findings; no unmet acceptance criterion, no broken rule.

| # | Finding | Verdict | Route | Evidence |
|---|---------|---------|-------|----------|
| 1 | `included.retake_block` disagrees with `retake` | medium | patch | `retake` (l.450) and `reserve` (l.316) call `service.grant_manual_term` first; `retake_block` (l.411) does not. A doctor whose current manual window has no grant yet reads `included_taken` until the daily job grants it, and `reopen_and_pay` asks `reopen_block` under the lock, so the write is refused too. Fix: the same grant inside a rolled-back savepoint in the read. |
| 2 | `included_taken` / `ice_taken` untested at the route; AC 1 (voucher + included case on one order) untested | low | patch | The route tests cover only the voucher reasons and patients; the service tests check `ReopenRefused.reason` only. Adding tests is a direct correction. |

Also checked by the orchestrator, no finding:
- `cart_paid` skips orders that ever had a bank transfer, so the doctor's current cart is kept (a test covers it).
- The admin applies voucher events of any higher version (`interface.events` l.327), so `reserved` v3 and `consumed` v4 are accepted.

## Design Notes

`reopen_block(order)` is the one eligibility rule: the read, the write's pre-check and the service share it. The service re-checks under the order lock; a concurrent change is a 409, never a half-paid order. The work-order restore creates new rows for the order's lines, because `cancelled` is final, and the old cancelled rows stay for history.

## Verification

**Commands:**
- Core: `.venv/bin/python -m pytest -q` in `/home/user/mytp-core`, and `export_contract_schemas` gives no diff.
- Portal: full suite on PostgreSQL (`DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan`); run `compilemessages` first if `.mo` is stale.
- Admin: full suite on PostgreSQL with the CI env of `.github/workflows/ci.yml`. Never two suites on one test database at once.
- `makemigrations --check --dry-run` in both sites.

## Staging

- Released 2026-12-03:
  - mytp-core #20 merged as `9e53e2ae4f295fb102882e408f2fdb45b5e13022` (auto-tag `v0.52.0`, reserved in `coordination.md`). 13.2 was built as 0.51.0, which 11.14 took first, so it was renumbered; 0.52.0 includes 0.51.0.
  - mytp-admin #68 merged as `03766309e788c8ecbadc490dda757824c2c1410d`; portal #187 merged as `9e925e513f068d0a9b1151407cb5c042b80ca3cf`. Both merged after 11.14 (admin #67, portal #186), as the user asked, and both keep 11.14's `case_file` in `test_vendored_core.py`.
  - Full suites after the master merge: portal 5722 passed, admin 2311 passed. CI was green on all three, and the deploys to admindev, dev and dev-ae succeeded.
- Checks owed: they need someone with server access; this session has no SSH. The scripts are in the portal's `.handoff/`, which is git-ignored and exists only in this container:
  - `check_132_find.py` (dev);
  - `check_132_admin.py` (admindev, `APPLY` off by default);
  - `check_132_after.py` (dev).
  The checks themselves are in `deploy/README.md` ("Staging check for recording a late bank transfer"). The doctor's receipt, the single `reopened_paid` audit row, the Commercial Manager's screen and the `journalctl` check are done by hand.
- 2026-12-03, first run (the user, dev): `check_132_find.py` ran fine, but dev has no cancelled or expired bank-transfer order yet (0 and 0), and numbering is not on hold.
  - Still to do:
    - on dev, order a test case by bank transfer (with a try-me voucher if at hand) and cancel it from admindev (pending transfers);
    - run find again, then admin with `APPLY` off then on (or press "Record late transfer" on the screen with a fresh code), then after;
    - optionally a refusal (`voucher_taken` or `patient_busy`);
    - by hand: the receipt, the one `reopened_paid` audit row, the Commercial Manager seeing no button, and `journalctl`.
- Done only when those checks are reported passed.
