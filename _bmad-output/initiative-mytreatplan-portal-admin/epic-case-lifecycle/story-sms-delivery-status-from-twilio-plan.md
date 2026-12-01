---
title: 'SMS delivery status from Twilio'
type: 'feature'
ticket: '13'
created: '2026-11-30'
status: 'done'
baseline_revision: '7bea157f4019ec92d265bc77ab36ec72a8ede850'
route: 'full'
route_source: 'auto'
risk: 'medium'
review: 'quick'
review_source: 'pinned'
lenses_ran: ['quick']
review_loop_iteration: 1
context:
  - '{project-root}/_bmad-output/initiative-mytreatplan-portal-admin/architecture-portal-admin/architecture-portal-admin.md'
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** An SMS row (10.3) reads `sent` as soon as Twilio accepts the request, but Twilio can fail it afterwards (dev, 2026-11-28: error 21703, no usable sender). Nobody can tell from our side that the doctor got nothing.

**Approach:** Keep Twilio's message SID on the row when the send is accepted and ask Twilio for status callbacks to a public route on the instance. The route checks Twilio's request signature and stores the delivery status on the row; a final failure turns the row `failed` with Twilio's error code.

## Boundaries & Constraints

**Always:**
- The signature is checked before anything is read or written: `X-Twilio-Signature` = base64(HMAC-SHA1(Auth Token, callback URL + every POST field name and value, sorted by name)), compared with `hmac.compare_digest`. The URL is the one we sent (`SITE_URL` + the route's path), never rebuilt from the request's Host. A callback whose `AccountSid` is not ours is refused too.
- Statuses can arrive out of order: once the row holds a final status (`delivered`, `undelivered`, `failed`), a later non-final one (`queued`, `sending`, `sent`, `accepted`) changes nothing. The row update runs under `select_for_update`.
- AD-23: logs carry the row UUID, the status and Twilio's error code only; never the mobile, the body, the signature or the token. The route answers 200 with an empty body to Twilio for accepted and unknown-SID callbacks (no retries for SIDs we do not hold).
- Tests never reach Twilio; signatures in tests are computed with a test token.

**Never:**
- Retrying or re-sending a failed SMS, or a staff alert screen (a final failure is a `logger.warning`, which reaches Sentry like 10.3's refusals).
- Status for emails, or for the Verify codes (signup/login).
- The Twilio SDK (urllib + hmac, as `notifications.sms`).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|---|---|---|---|
| Accepted send | Twilio 201 with `sid` | row `sent`, `provider_id` = SID | — |
| Delivered | signed callback, `MessageStatus=delivered` | `delivery_status` delivered, state stays `sent` | 200 |
| Failed later | signed callback, `failed`/`undelivered`, `ErrorCode=21703` | `delivery_status` set, state `failed`, reason `twilio 21703` | 200, warning log with row UUID + code |
| Late non-final | row already `delivered`, callback `sent` | nothing changes | 200 |
| Bad signature | header missing or wrong, or foreign AccountSid | nothing changes | 403, warning log (no values) |
| Unknown SID | signed, SID not on any row | nothing changes | 200 |
| Too large | body > 64 KB | nothing read | 413 |
| No 201 body SID | 2xx without parsable `sid` | row `sent`, `provider_id` empty | warning log with row UUID |

## Decisions

- Decision (user, 2026-11-30): 1a — status callback signed with the account's Auth Token; new setting `TWILIO_AUTH_TOKEN` on each server, required by notifications.E001 with the Twilio sender (the user types it into settings.env).
- Decision (user, 2026-11-30): 2a — a final `failed`/`undelivered` turns the row `failed` with reason `twilio <code>`.
- Decision (user, 2026-11-30): 3b — the dev check uses a signed fake callback on a real row (the "MyTreatPlan" sender is not yet verified); the real SMS stays owed by the user (with 10.3's resend).
- Decision (user, 2026-11-30): 4 yes — delegated as 10.10: push + PR, merge after "merge", re-provision dev + dev-ae and dev checks over SSH, completion commit.

</frozen-after-approval>

## Code Map

- Callback URL (amended after review, loop 1): `SITE_URL` + `reverse('twilio_sms_status', args=[row UUID])`, i.e. `/notifications/twilio/status/<uuid>/`. The view locks the row by pk (`select_for_update`, so it waits for `send()`'s commit) and then compares `MessageSid` with `provider_id`; no row, or a different SID, changes nothing and answers 200 (the matrix's unknown-SID row).
- `notifications/sms.py` -- `TwilioSmsSender.send` ignores the 2xx body today; make `send` return the SID (read ≤ `_MAX_BODY`, `_json`), add `StatusCallback` to the POST form when the callback is configured; `FakeSmsSender.send` returns `''`. `CREDENTIAL_SETTINGS` feeds E001.
- `notifications/service.py:101` `_send_sms` / `_outcome` (l.72) -- store the returned SID with the `sent` outcome (one save).
- `notifications/models.py` -- add `provider_id` (CharField 64, blank, indexed) and `delivery_status` (CharField 20, blank); new migration `0004`.
- `notifications/checks.py` -- E001 also names `TWILIO_AUTH_TOKEN` when the Twilio sender is selected.
- `payments/webhooks.py` -- pattern to copy: body-size limit (413), `csrf_exempt` + `require_POST` + `never_cache`, refusal = warning without values. Do not import from it.
- `payments/urls.py:21` + `mytreatplan/urls.py:47` -- public route outside the language prefixes; add `notifications/twilio/status/` the same way.
- `deploy/nginx/site.conf.template:119` -- copy the `/payments/webhook/` block for `^~ /notifications/twilio/` (auth_basic off, 64k).
- `mytreatplan/settings.py:178-202` -- add `TWILIO_AUTH_TOKEN` next to the other Twilio settings; `settings.env.example`, `deploy/staging.env.example`, `deploy/README.md` ("Twilio Messaging sender") document it.
- `conftest.py` -- blanks Twilio settings; set a test token where the callback tests need one.
- `notifications/tests/test_sms_fallback.py` -- existing sender tests (l.120-140) to extend for the SID and `StatusCallback`.

## Tasks & Acceptance

**Execution:**
- [ ] `notifications/models.py`, `notifications/migrations/0004_*.py` -- the two fields.
- [ ] `notifications/sms.py` -- return the SID; `StatusCallback` = `SITE_URL` + `reverse('twilio_sms_status')` when `TWILIO_AUTH_TOKEN` is set; a `callback_url()` helper used by both sides.
- [ ] `notifications/service.py` -- keep the SID on the `sent` row.
- [ ] `notifications/callbacks.py` (new) + `notifications/urls.py` + `mytreatplan/urls.py` -- the view: size limit, signature, AccountSid, status update per the matrix.
- [ ] `notifications/checks.py`, `mytreatplan/settings.py`, env examples, `deploy/README.md` -- the token setting.
- [ ] `deploy/nginx/site.conf.template` -- the public location.
- [ ] `notifications/tests/test_delivery_status.py` (new) -- every matrix row, plus the signature function against Twilio's documented example vector.

**Acceptance Criteria:**
- Given the Twilio sender with all settings including the token, when `manage.py check` runs, then it passes; with the token empty it fails with E001 naming `TWILIO_AUTH_TOKEN`.
- Given dev re-provisioned and the sender verified, when an SMS fallback is sent to the test doctor, then the row gets its SID and, within minutes, Twilio's final status.

## Design Notes

Signature (Twilio's documented scheme; form-encoded bodies only):

```python
def signature(token, url, params):
    data = url + ''.join(k + v for k, v in sorted(params.items()))
    return base64.b64encode(hmac.new(token.encode(), data.encode(), hashlib.sha1).digest()).decode()
```

A repeated field name: its values deduplicated and sorted, as Twilio's own validator (`for value in sorted(set(values))`). Twilio signs with the account's primary Auth Token, not the API key the sender uses: a new secret on each server.

## Verification

**Commands:**
- `../.venv/bin/python -m pytest -q notifications` -- all pass
- full suite (local-dev-notes command) -- 0 failures beyond the known WeasyPrint ones

**Manual checks (if no CLI):**
- Dev, after the deploy and re-provision (nginx): a POST with a wrong signature to `https://dev.mytpdso.com/notifications/twilio/status/` gets 403 without the team password prompt; a signed fake callback (computed in a dev shell with the token) for an SMS row of patient EU-YE7YS2WX given a test SID turns it `failed` with `twilio 21703`, inside a rolled-back transaction. The real SMS stays owed (3b).

## Implementation Notes

- Implementer: the first final status wins; a later different final status is ignored too (avoids a row flipping between failed and delivered).

## Plan Change Log

- Loop 1 (review F1, 2026-11-30): the callback looked rows up by `provider_id` only, but `send()` saves the SID inside the transaction that holds the row during the Twilio call, so a fast callback could see the old empty `provider_id`, answer 200 and lose the status (Twilio does not retry status callbacks). Amended: the callback URL carries the row UUID and the view locks the row by pk, then checks the SID. Also the repeated-field rule of the signature (F2). Known-bad state avoided: a fast `failed` callback lost and the row stuck at `sent`. KEEP: everything else in the first implementation (signature function and vector test, size limit, AccountSid check, final-status rule, E001, settings and docs, tests per matrix row); the code was amended in place instead of reverted, since the change is local to the URL and the lookup.

## Review Triage Log

Loop 1, quick lens (Opus): 7 findings: 1 medium (bad_plan), 1 medium patch, 3 low patches, 2 low rejected.

| # | Finding | Verdict | Route | Evidence / action |
|---|---------|---------|-------|-------------------|
| F1 | A callback that arrives before `send()` commits finds no row by SID and is lost | medium | bad_plan | `service.send` holds `select_for_update` and saves `provider_id` in the same atomic block; under READ COMMITTED the callback's filter sees `''`. Plan amended (row UUID in the URL, lock by pk) |
| F2 | Repeated field values not deduped and sorted as Twilio's validator does | low | patch | Fails closed (403), status callbacks do not repeat fields; direct correction in `signature()` |
| F3 | Refusals log a Sentry warning without limit on a public route | medium | patch | Copy payments' failed-signature counter per hashed IP: 429 after 20 in 10 min |
| F4 | A late failure keeps `sent_at` | low | patch | Intended: it records the hand-over to Twilio; say so in the model comment |
| F5 | `provider_id` not unique | low | reject | One send per row; a constraint adds schema for an unlikely case |
| F6 | Lines over 100 columns, double "or" in the settings comment and README | low | patch | Wrap and reword |
| F7 | nginx prefix wider than the route | low | patch | Narrow to `^~ /notifications/twilio/status/` (the path now carries the UUID) |

Suite after the patches (SQLite, local): 5129 passed, 17 skipped, 11 failed = the known WeasyPrint OSErrors in invoices/tests/test_pdf.py and test_pending_documents.py.

## Staging

- Portal PR #174 merged 2026-11-30 as c6ba30c; master CI run 46475224240 green (test, deploy-staging dev and dev-ae). `TWILIO_AUTH_TOKEN` typed into dev's settings.env by the user (checked without printing: 32 hex, Twilio accepts it for dev's account). dev-ae keeps the fake sender. dev and dev-ae re-provisioned 2026-12-01: nginx location `^~ /notifications/twilio/status/` (auth_basic off, 64k) on both.
- Dev checks, 2026-12-01: 1 `check --deploy` has no `notifications.E001` (the only error left is staging's known `mytp_publicsite.E001`, draft legal texts) passed; 2 a wrong-signature POST to `/notifications/twilio/status/<uuid>/` got 403 with no password prompt, `/notifications/twilio/other` 401 passed; 3 in a rolled-back dev shell an SMS row on EU-YE7YS2WX's work order with a test SID, a callback signed with dev's token (`failed`, 21703) through the test client turned it `failed` / `twilio 21703`, a late `sent` changed nothing, no row left passed. Check 2 raised the expected Sentry warning "twilio status callback refused".
- Check 4 (a real SMS through Twilio with its SID and final status): owed by the user once the "MyTreatPlan" sender is verified.
