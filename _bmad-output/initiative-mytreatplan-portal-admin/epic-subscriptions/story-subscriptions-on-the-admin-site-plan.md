---
title: 'Subscriptions on the admin site'
type: 'feature'
ticket: '10'
created: '2026-11-30'
status: 'built'
baseline_revision: 'fdd8cbe265b662a652593e52badeb1bd13220931'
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

**Problem:** Staff cannot see a doctor's subscription on the admin site and cannot give a doctor a special subscription (for example 'Ormco Premium'). The portal's `service.assign_manual` has no caller. `client.updated` carries no subscription data. The admin site has no client page: the clients area is a placeholder, and its full list belongs to epic-sales-finance.

**Approach:** Three repos, released core → admin → portal.
- **mytp-core 0.40.0** adds an optional `subscription` block to `client.updated` and a `subscription` remote resource that only Sysadmin and Commercial Manager can write.
- **The portal** sends the block whenever a doctor's subscription or included-case use changes. It applies staff assignments through `assign_manual`, gives a manual subscription its included cases, and ends it on its end date.
- **The admin site** stores the block. It adds a minimal client page showing the subscription and an assign form, which sends a versioned remote write and records it in the audit log.

## Boundaries & Constraints

**Always:**
- Every change to the doctor's subscription record goes through `subscriptions.service._write`: version-checked, a `SubscriptionChange` row, actor = the staff UUID from `admin_actor`.
- The assignment takes effect at once, in the remote write's transaction. `auto_renew` is turned off and the doctor's self-service switches are locked (`ManualLocked`, the upgrade screen with no buttons, as already built).
- The `subscription` block is full-state:
  - level, the catalogue row's id and code, `manual`, `status`, `started_on`, `ends_on`, `billing_period`, `auto_renew`;
  - included cases granted or earned, used, and remaining as of the send.

  It is sent right after the change commits, in its own transaction (`transaction.on_commit`, once per doctor per transaction), through `accounts.client_sync.emit`.
- Manual subscription included cases: the row's own number, granted per rolling 12 months from `started_on` (to `ends_on` when set), through the 8.13 grant ledger (a new `manual_term` source). The pricing line stays source-neutral.
- Admin side:
  - the role check is in core's access rules (Sysadmin and Commercial Manager only), not the `clients` area's CHANGE grant;
  - step-up code on submit;
  - `audit.record_remote` for every outcome;
  - stale, reused key and unreachable are handled as in `orders/transfers.py`.

**Never:**
- No refund or credit note: refunds are staff decisions in epic-sales-finance.
- No client list, search page, contact messages or edits to other client fields (epic-sales-finance).
- No catalogue changes: manual rows already exist (`kind=manual`).
- No change to standard purchase, renewal, upgrade or downgrade rules beyond what is needed when a manual subscription replaces them.
- No 10.x work.

## Decisions

- Decision (user, 2026-11-30): 8.10 adds a minimal admin client page. It finds a client by exact email (the blind index) and shows a detail page with name, region and the Subscription section with its forms. epic-sales-finance later grows it into the clients list.
- Decision (user, 2026-11-30): a manual subscription assigned over a paid one ends the paid one at once:
  - open renewal and month orders of the paid record are cancelled;
  - there are no further monthly charges (the commitment ends);
  - the remaining paid time is lost unless staff refund it (epic-sales-finance).
- Decision (user, 2026-11-30): when a manual subscription's `ends_on` passes, the daily job drops the doctor to Basic the next day and sends the 8.9 "subscription ended" email, once per record and term.
- Decision (user, 2026-11-30): two staff actions.
  - "Assign", which also replaces an existing manual subscription.
  - "End now", which takes the doctor back to Basic at once. It is available only on a manual record and sends no "ended" email.
- Decision (user, 2026-11-30): both forms require the checkbox "The doctor agreed to this change" (2026-11-29 consent rule). The tick is sent in the write and stored in the audit entry; without it the write is refused.
- Decision (user, 2026-11-30): the doctor is emailed on assignment: "Your subscription is now X" (+ "until Y" when there is an end date). The email is in EN and ES, queued on commit.
- Decision (user, 2026-11-30): saved-card removal (deferred from 7.11) is out of 8.10 and recorded as its own deferred goal.
- Decision (user, 2026-11-30): one plan across the three repos (about 2,300 tokens).
- Decision (user, 2026-11-30, review pass 1): the subscription block is sent right after the change commits, not inside its transaction, so subscription, payment and included-case paths take no lock on the doctor's account row. A crash between the commit and the send leaves the admin copy stale until the doctor's next change or `sync_clients`. The code is kept and fixed in place, not re-derived.

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Assign over paid annual | Advanced annual, auto-renew on; CM assigns Ormco Premium, no end date | record manual Premium from today, auto-renew off, Premium offers in cart, upgrade buttons hidden, client page updated, audit entry | — |
| Assign over paid monthly | Advanced monthly in month 4, an unpaid month order open | open order cancelled, no further charges, manual Premium from today | — |
| Assign with end date | end date given | `ends_on` set; the day after, Basic + "ended" email | end date in the past → form error |
| Replace manual | doctor already on a manual row | new row and dates from today, new manual grant | — |
| End now | manual record | Basic at once, no "ended" email, audit entry | refused on a standard record |
| No consent | checkbox not ticked | refused on both sites | form error, nothing sent |
| Stale version | someone changed the record meanwhile | 409 → "changed meanwhile, reload" | form dropped, nothing applied |
| Same key twice | resubmit | applied once, the same answer replayed | — |
| Wrong role | Financial Manager or regional CM | no button; a crafted POST gets 403 on both sites | audited as refused |
| Inactive or standard row | row not `manual` or not `active` | 422-style refusal message | nothing applied |
| Portal unreachable | timeout | "may or may not have been applied", retry with the same key | — |
| Case use | doctor uses an included case | new `client.updated`, used +1, remaining −1 | — |

</frozen-after-approval>

## Code Map

**mytp-core** (`/home/user/mytp-core`, 0.39.0 → 0.40.0)
- `mytp_core/contracts/clients.py` -- `ClientUpdated` / `ClientUpdatedReader` (:165-240): add optional `subscription: SubscriptionItem | None` (`None` = not sent, `_without_absent`), the same way 0.28.0 added the lists. Regenerate `schemas/payload_client_updated.json`.
- `mytp_core/contracts/remote.py` -- add `SubscriptionData` (reader, in `RESOURCE_READERS`) and closed `SubscriptionChanges` (`subscription_id`, `ends_on`, `end_now`, `consent`) in `RESOURCE_WRITERS`, copying `PatientData` :247 and `PatientChanges` :448. `contracts/__init__.py`: exports, `SCHEMA_MODELS`, `__all__`.
- `mytp_core/access.py` -- `SUBSCRIPTION` resource (area `clients`), rules for sysadmin and commercial_manager only, copying `PATIENT` :162-175.
- `tests/test_subscription.py` (copy `tests/test_patient.py`); `README.md` 0.40.0 note with the release order; `pyproject.toml` version.

**Portal** (`/home/user/mytreatplan.com`)
- `integration/subscriptions.py` (new; copy `integration/patients.py`) and `remote_subscriptions` in `integration/views.py` (copy :295-316), `integration/urls.py`. `update` calls `service.assign_manual(...)` or the end action, translating `service.StaleVersion` / `ChangeRefused`.
- `subscriptions/service.py`:
  - `assign_manual` :881 (already: manual, auto-renew off, reason `MANUAL_ASSIGNED`): add cancelling the paid record's open renewal/month orders (through the payments order service, as `_drop` does), the manual grant, and the assignment email (`emails.py`, `on_commit`). New `end_manual(user, *, expected_version, actor)` → Basic, reason `manual_ended`.
  - `_write` :823: call `client_sync.emit(user)` after the change row.
  - `_annual` :1176 / `_monthly` exclude manual records already.
  - Add a manual-expiry step to the daily job (`drop_unrenewed` :1660 / `_drop` :1766 pattern).
  - `effective` :507 / `_counts` :353: an active manual record past `ends_on` must stop counting.
- `subscriptions/included.py` -- `_grant` :82 with source `manual_term`. `counting_purchase` :363 returns None for manual records today, so `_term_sources` :136 must include manual grants. Re-grant each 12 months (a daily step or lazily).
- `subscriptions/models.py` -- `CaseGrant.SOURCES` :519 add `manual_term`; migration.
- `accounts/client_sync.py` -- `payload_of` :62 adds `subscription_payload(user)`. `included.py` `_set` :253 (use state changes) emits too.
- Do not touch HeldTerms (8.14 ignores manual records), the catalogue applier or pricing.

**mytp-admin** (`/home/user/mytp-admin`)
- `clients/models.py` -- `ClientSubscription` (one-to-one to `ClientRecord`, CASCADE), or fields on the record. Migration.
- `interface/events.py` -- `_apply_client_updated` :119 stores the block when it is not None.
- `clients/views.py`, `urls.py`, templates (new) -- find by exact email and the detail page. Add `clients` to `IMPLEMENTED_AREAS` (`permissions/urls.py:11-31`). Layout from `providers/templates/providers/detail.html`.
- `clients/subscriptions.py` (new; copy `orders/transfers.py` `_write` :215, `can_change` :66, views :241-257): the assign form lists active `kind=manual` catalogue rows of the client's region (optional end date, required consent); "End now" shows only on a manual record. Uses `@area_required`, `@fresh_code_required`, key and version in the URL, `interface.remote.write`, `audit.record_remote` with a change code.
- `audit/registry.py` -- `AUDITED_VIEWS`. Vendor the core wheel in both sites from the LOCAL core checkout: commit core on its branch, `git -C /home/user/mytp-core tag v0.40.0`, then `MYTP_CORE_REPO=/home/user/mytp-core scripts/vendor-mytp-core.sh v0.40.0` in each site and reinstall it in that site's venv (the tag is pushed and the wheel re-vendored from GitHub at release; no push now).
- Branches (already created): core and admin `feat/8-10-subscriptions-admin`, portal `claude/gallant-goldberg-3yuwxl`. Do not commit in the portal or admin; commit in core only what the local tag needs. Baselines: core `ad9de84924f6e9ca98338acb215b6d59fc5d6291`, admin `2112bbfb1e2f8174670dc9fe8e9f92b11e1127e3`.
- Tests: copy `orders/tests/test_pending_transfers.py`, `FakeTransfers` in `conftest.py:600`.

## Tasks & Acceptance

**Execution:**
- [ ] mytp-core -- contract block, remote resource, access rules, schemas, tests, README, 0.40.0; tag.
- [ ] portal -- vendor 0.40.0; remote endpoint; `assign_manual` / end; emit from `_write` and case use; manual grants and expiry; tests for every matrix row; Spanish strings.
- [ ] mytp-admin -- vendor 0.40.0; ingest and store the block; client find and detail page; assign and end forms with step-up, audit and error handling; tests.

**Acceptance Criteria:**
- Given admindev and dev, when a Commercial Manager assigns 'Ormco Premium' to a paying Advanced doctor, then dev shows Premium at once with no upgrade buttons and auto-renew off, the admin client page shows the subscription and its dates, and the audit log has the write.
- Given every repo's suite (the portal's on PostgreSQL), then 0 failures; `makemigrations --check` is clean in both sites; `msgfmt --check` is clean.

## Implementation Notes

- Design Notes settled: the block carries the subscription record's own `version`; the admin site stores it (`ClientSubscription.version`) and sends it as `expected_version`. The remote resource is keyed by the doctor's `uid` (the client aggregate id), so no record id reaches the admin site.
- core 0.40.0 (commit on `feat/8-10-subscriptions-admin`, tag `v0.40.0`, not pushed): `SubscriptionItem`/`Reader` in `contracts/clients.py`; `SubscriptionData` and the closed `SubscriptionChanges` (exactly one of `subscription_id` / `end_now`; `ends_on` only with `subscription_id`; `consent` required, true only) in `contracts/remote.py`; `access.SUBSCRIPTION` (area `clients`, Sysadmin and Commercial Manager). `end_now` and `consent` are write-only names, null in an answer (as `case_stl`).
- A refusal the record cannot take (not an active manual row, end date in the past, `end_now` on a standard record) is a 400 `invalid_body` (new `integration.remote.InvalidChange`), not 422: core has no other refusal code. The admin site shows "not available for this region".
- The fresh code re-posts without the form body, so the admin forms go through a review page (`clients.subscriptions.review`, sends nothing) whose button posts to an action URL carrying the version, key, row and (query) end date and consent. The role check is a guard before the step-up (`_only_writers`), audited as `forbidden`.
- `record_remote` gained an optional `consent` (stored in the audit entry); `permissions.matrix.REMOTE_EXCEPTIONS` lists the four roles the `clients` area grants but core's rule does not.
- Portal: `_write` locks the doctor's row first (as `upgrade` and `emit` do) and takes an `after` hook, so the order cancellation and the first manual grant are in the block it sends. A grant created (`_grant`) and a month paid (`_month_paid`) send the block too (`included.announce_cases`), as does every use reserved, consumed, released or given back. Signup and the Django admin's add record Basic before `client.updated`, so the first event carries the block.
- Open orders cancelled on assignment: the record's renewal, month and upgrade orders (not a plain purchase checkout). One with a live payment attempt is logged and left.
- Existing tests changed on purpose: `test_service` (a manual record past its end no longer counts and the doctor may switch), `test_renewals::test_manual_records_are_ignored` (the day after its end date the manual step drops it), `test_client_sync` (the signup and admin-add payloads carry the Basic block).
- After the deploy run `sync_clients --all` on each portal: a doctor's block reaches the admin site with their next event or that re-sync.

## Plan Change Log

- 2026-11-30, review pass 1, findings 1-2 (lock inversion): the frozen line "sent inside the same transaction" was changed by the user to "right after the change commits" (decision above). Amended: Always, Decisions. Avoids: a doctor-row lock taken after the record, order or grant locks in payment hooks (deadlock with user-first paths; a failed payment confirmation). Also: `assign_manual` cancels open orders before it locks the record (order → record, as the payment hooks). KEEP: all the rest of the implementation (contract, endpoint, admin pages, grants, expiry, emails, tests); fixed in place by the same implementer.

## Review Triage Log

Quick lens, pass 1 (2026-11-30): high 2, medium 3, low 1, false 0, maybe-false 0.

| # | Lens | Finding | Verdict | Route | Evidence |
|---|------|---------|---------|-------|----------|
| 1 | quick | Lock inversion: `_write` now locks the doctor row then the record, and `_cancel_open_orders` then locks orders; payment hooks lock order → record → (emit) doctor row | high | intent_gap | Confirmed: `payments.service._move` holds the order lock while `paid` hooks lock the record (service.py :1426, :1718, :2566, :3051) and now the user row via `_write`/`announce_cases`; pre-8.10 `_write` read the user without a lock, and user-first paths (`upgrade` :2963, :1343, :1792, :2387, :3351) exist. A staff assign or a doctor action racing a gateway callback can deadlock; PostgreSQL aborts one side (a payment confirmation may fail). The frozen block requires the emit "inside the same transaction as the change", which forces a user-row lock into every record-first payment path; resolving it needs either a global lock order across 8.5–8.14 or sending after commit. |
| 2 | quick | Same inversion through `included.reserve/consume/release/refund` → `announce_cases` → user lock after grants | high | intent_gap | Same root cause as 1 (grants locked before the user row in the order hooks; user before grants in `_write` → `grant_manual_term`). |
| 3 | quick | Re-assigning the same row on the same day reuses the old grant with its old `ends_on` | medium | patch | Confirmed: `_manual_source` omits `ends_on`; `_grant` returns the existing grant unchanged; the window then has no live grant after the first end date. Fix: include `ends_on` in the source id (only the current source counts, so no double count). |
| 4 | quick | Core `SubscriptionChanges` docstring says refusals are 409 `stale_version` | low | patch | Confirmed: the portal answers 400 `invalid_body` (`integration/remote.py` `InvalidChange`) and the admin maps `invalid_body`; one-line docstring fix. |
| 5 | quick | Core README 0.40.0 note says release order core → portals → admin | medium | patch | Confirmed against the plan and both sites' deploy notes (core → admin → portal); portals first would drop blocks at the old admin reader until a resync. One-line fix. |
| 6 | quick | Admin `review` view refuses another role with 403 but no audit entry | medium | patch | Confirmed: `review` raises `PermissionDenied` directly, unlike `assign`/`end` (`_only_writers`); the matrix requires "audited as refused". Fix: same refusal path as `_only_writers`, test asserts the entry. |

Pass 1 outcome: findings 1-2 fixed after the user's decision (send after commit, orders cancelled before the record lock); 3-6 patched by the implementer. Verified after the patches: core 2,025 passed; admin 1,793 passed, `makemigrations --check` and `check` clean; portal 5,169 passed on PostgreSQL, `makemigrations --check`, `check` and `msgfmt --check` clean. Release: 10.10 took mytp-core 0.40.0 meanwhile, so 8.10 ships as 0.41.0.

## Design Notes

The data reaches the admin site only through `client.updated` (AD-15 full state). The admin site never reads the portal record for display. It reads it only for the write's `expected_version`, from the stored block's version, which is the client aggregate version, not the subscription version. To be settled at implementation: send the subscription record's own `version` inside the block, and use that as `expected_version`.

## Verification

**Commands:**
- core: `python -m pytest -q` -- 0 failures; the exported schemas have no diff.
- portal: `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line` -- 0 failures; `python manage.py makemigrations --check && python manage.py check`.
- admin: `python -m pytest -q` -- 0 failures; `makemigrations --check`.

**Manual checks:**
- The Verify of 8.10 on admindev/dev, after the user has server access.
