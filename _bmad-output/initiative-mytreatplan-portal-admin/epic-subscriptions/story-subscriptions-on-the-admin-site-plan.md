---
title: 'Subscriptions on the admin site'
type: 'feature'
ticket: '10'
created: '2026-11-30'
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

  It is sent inside the same transaction as the change, through `accounts.client_sync.emit`.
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

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Assign over paid annual | Advanced annual, auto-renew on; CM assigns Ormco Premium, no end date | record manual Premium from today, auto-renew off, Premium offers in cart, upgrade buttons hidden, client page updated, audit entry | — |
| Assign with end date | end date given | `ends_on` set; on the day after, the doctor drops to Basic (see Q3) | end date in the past → form error |
| Stale version | someone changed the record meanwhile | 409 → "changed meanwhile, reload" | form dropped, nothing applied |
| Same key twice | resubmit | applied once, the same answer replayed | — |
| Wrong role | Financial Manager or regional CM | no button; a crafted POST gets 403 on both sites | audited as refused |
| Inactive or standard row | row not `manual` or not `active` | 422-style refusal message | nothing applied |
| Portal unreachable | timeout | "may or may not have been applied", retry with the same key | — |
| Case use | doctor uses an included case | new `client.updated`, used +1, remaining −1 | — |

</frozen-after-approval>

## Open Questions

1. **Client page.** The admin site has no client page, and the full clients area belongs to epic-sales-finance. (a) 8.10 adds a minimal page: a box to find a client by exact email (the blind index exists), and a detail page showing name, region and the Subscription section with the assign form. epic-sales-finance later grows it into the list. (b) Only a subscription page per client, reached by URL or uid. Recommended: (a).
2. **Paid monthly or annual record replaced mid-term.** (a) The manual subscription ends the paid one: open renewal or month orders are cancelled, no further monthly charges, the remaining paid time is lost unless staff refund it. (b) The monthly commitment keeps charging to month 12 while the doctor holds the manual one. Recommended: (a). It matches "applies immediately over a paid one, stops its auto-renew, refunds are a staff decision".
3. **Manual subscription end date reached.** (a) The daily job drops the doctor to Basic the day after `ends_on`, with the 8.9 "subscription ended" email. (b) The same drop without an email. Recommended: (a).
4. **Other staff actions.** (a) Assign, which also replaces an existing manual subscription, plus "End now" (back to Basic at once). (b) Assign only; ending early means assigning with today's date. Recommended: (a).
5. **Doctor's consent (2026-11-29 decision: staff level changes need the doctor's prior consent).** (a) A required checkbox "The doctor agreed to this change", whose tick is stored in the audit entry. (b) Nothing on the form; consent is handled outside the system. Recommended: (a).
6. **Email the doctor on assignment?** (a) Yes, a short "Your subscription is now X (until Y)" email. (b) No email. Recommended: (a).
7. **Saved-card removal**, which deferred-work points at 8.10 (from 7.11): a separate doctor-side settings feature. (a) Leave it out of 8.10 and record it as its own deferred goal. (b) Include it. Recommended: (a).

## Code Map

**mytp-core** (`/home/user/mytp-core`, 0.39.0 → 0.40.0)
- `mytp_core/contracts/clients.py` -- `ClientUpdated` / `ClientUpdatedReader` (:165-240): add optional `subscription: SubscriptionItem | None` (`None` = not sent, `_without_absent`), the same way 0.28.0 added the lists. Regenerate `schemas/payload_client_updated.json`.
- `mytp_core/contracts/remote.py` -- add `SubscriptionData` (reader, in `RESOURCE_READERS`) and closed `SubscriptionChanges` (`subscription_id`, `ends_on`, `end_now`, `consent`) in `RESOURCE_WRITERS`, copying `PatientData` :247 and `PatientChanges` :448. `contracts/__init__.py`: exports, `SCHEMA_MODELS`, `__all__`.
- `mytp_core/access.py` -- `SUBSCRIPTION` resource (area `clients`), rules for sysadmin and commercial_manager only, copying `PATIENT` :162-175.
- `tests/test_subscription.py` (copy `tests/test_patient.py`); `README.md` 0.40.0 note with the release order; `pyproject.toml` version.

**Portal** (`/home/user/mytreatplan.com`)
- `integration/subscriptions.py` (new; copy `integration/patients.py`) and `remote_subscriptions` in `integration/views.py` (copy :295-316), `integration/urls.py`. `update` calls `service.assign_manual(...)` or the end action, translating `service.StaleVersion` / `ChangeRefused`.
- `subscriptions/service.py`:
  - `assign_manual` :881 (already: manual, auto-renew off, reason `MANUAL_ASSIGNED`): add cancelling the open renewal or month orders (Q2) and the manual grant.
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
- `clients/views.py`, `urls.py`, templates (new) -- find by email (Q1) and the detail page. Add `clients` to `IMPLEMENTED_AREAS` (`permissions/urls.py:11-31`). Layout from `providers/templates/providers/detail.html`.
- `clients/subscriptions.py` (new; copy `orders/transfers.py` `_write` :215, `can_change` :66, views :241-257): the form lists active `kind=manual` catalogue rows of the client's region. Uses `@area_required`, `@fresh_code_required`, key and version in the URL, `interface.remote.write`, `audit.record_remote` with a change code.
- `audit/registry.py` -- `AUDITED_VIEWS`. Vendor the core wheel (`scripts/vendor-mytp-core.sh v0.40.0`) in both sites.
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

## Plan Change Log

## Review Triage Log

## Design Notes

The data reaches the admin site only through `client.updated` (AD-15 full state). The admin site never reads the portal record for display. It reads it only for the write's `expected_version`, from the stored block's version, which is the client aggregate version, not the subscription version. To be settled at implementation: send the subscription record's own `version` inside the block, and use that as `expected_version`.

## Verification

**Commands:**
- core: `python -m pytest -q` -- 0 failures; the exported schemas have no diff.
- portal: `DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytreatplan python -m pytest -q -p no:cacheprovider --tb=line` -- 0 failures; `python manage.py makemigrations --check && python manage.py check`.
- admin: `python -m pytest -q` -- 0 failures; `makemigrations --check`.

**Manual checks:**
- The Verify of 8.10 on admindev/dev, after the user has server access.
