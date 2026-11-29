- source_plan: `epic-platform/story-site-aware-deploy-tooling-plan.md`
  summary: The browser test `signup/tests/browser/test_failure_policies.py::test_row5_email_in_a_pending_registration` is flaky in CI (page URL not yet /en/signup/legal/ when asserted).
  evidence: Failed in PR #49's CI run 41034239589 and passed on re-run with no code change; unrelated to the diff (deploy tooling only).

- source_plan: `epic-platform/story-mytp-core-package-with-field-encryption-and-kms-plan.md`
  summary: CI should fail fast with a clear message when the host's /usr/local/bin/mytp-release differs from the repo's deploy/release.sh, instead of failing later in the release.
  evidence: 1.4's release.sh change reached the server only after provision was re-run; the first deploy failed at pip install (run 41046629920), as documented in 1.1's README note on release-command updates.

- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-verification-provider-and-codes-in-mytp-core-plan.md`
  summary: Make the portal's provider checks (signup E001 Twilio credentials, mytp_publicsite E006 fake provider in deploy) recognise the provider by class, so the mytp-core 0.4.0 paths (`mytp_core.verification.FakeVerificationProvider`, `mytp_core.twilio_verify.TwilioVerifyProvider`) are checked too; best done with entry 4, when the admin site needs the same checks (possibly moved into mytp-core).
  evidence: Both checks compare `settings.VERIFICATION_PROVIDER` as a string against the `signup.*` paths; the core README presents the core paths as valid values. Nothing uses the core paths today (low); the fix needs check changes and new tests, which 3.2's "no test file changes" rule excludes.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-list-conventions-plan.md`
  summary: Add browser tests (Playwright/live_server, like the portal's) to mytp-admin so the htmx list behaviour (confirmation modal Cancel/Confirm, sort and pager POSTs keeping the search, the address bar never carrying a term) is exercised automatically, not only by markup asserts and the manual admindev check.
  evidence: 3.7 review: mytp-admin has no browser test setup; the implementer verified the flow once with a manual Chromium run. Low; the setup is new test infrastructure, outside 3.7's scope.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-fresh-code-check-for-sensitive-actions-plan.md`
  summary: Fix the mytp-core `policy.py` wording of `fresh_code` (the module docstring's "a fresh code at every sign-in" and the field comment): the flag turns on the fresh code of sensitive actions (mytp-admin's `staff.stepup`), not a code at every sign-in. Next core release.
  evidence: mytp-core 0.5.0 `policy.py` (ADMIN docstring and `fresh_code` comment); entry 5 builds the behaviour in mytp-admin only (no core release now, per its plan).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-fresh-code-check-for-sensitive-actions-plan.md`
  summary: Give the admin step-up (fresh-code) checks their own Twilio Verify service, so a code issued for sign-in can never confirm a sensitive action on Twilio (today one Verify service serves every purpose and shares its pending verification), before the patient-record download (epic-clinical-ops) relies on it.
  evidence: 3.5 review: mytp_core.twilio_verify posts only To and Code; purpose separation holds only in the fake provider. Practical exposure is small (a signed-in user's sign-in code is already used), but the separation is not guaranteed. Needs a second Verify SID setting and provider wiring (user creates the service).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-regions/story-region-suggestion-bar-plan.md`
  summary: Fix `accounts/tests/test_remembered_device.py::test_ticked_right_code_logs_in_and_sets_the_mark`: it asserts `str(doctor.pk) not in cookie.key`, but the cookie name is a hex digest, so a pk of 1 (SQLite) fails whenever the digest holds a "1" (it does with the CI SECRET_KEY); check that the name is not built from the pk some other way (e.g. compare with the expected digest, or use a pk with non-hex digits).
  evidence: fails identically on the untouched baseline in the 2.5 worktree with the CI environment on SQLite (`mtp_device_a55e6b7f73af1f96ea289524`); passes on CI's PostgreSQL, where the pk is not 1.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-refactor-sweep-plan.md`
  summary: Status (3.13, 2026-11-05) of "recognise the verification provider by its class": done on the admin site (mytp-admin `staff/checks.py:34-46`); the portal side remains (`signup/checks.py:14`, `mytp_publicsite/checks.py:137`).
  evidence: read in both repos during the epic-admin-access refactor sweep; the portal change needs its own story (checks plus tests).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-refactor-sweep-plan.md`
  summary: Status (3.13, 2026-11-05) of the browser tests for the htmx list behaviour (3.7): still open; mytp-admin has no browser-test setup.
  evidence: needs Playwright infrastructure in mytp-admin (new behaviour, out of a refactor sweep).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-refactor-sweep-plan.md`
  summary: Status (3.13, 2026-11-05) of the mytp-core `fresh_code` wording (3.5): still open; fix it in epic-admin-interface entry 3 (the admin's next mytp-core vendoring), then remove the workaround comment at mytp-admin `staff/signin.py:121-125`.
  evidence: user decision 2026-11-05 in the 3.13 plan.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-access/story-refactor-sweep-plan.md`
  summary: Status (3.13, 2026-11-05) of the separate Twilio Verify service for the fresh-code checks (3.5): still open, before epic-clinical-ops' patient-record download relies on it.
  evidence: needs the user to create the Verify service, then a second SID setting and the provider wiring.
- source_plan: `epic-platform/story-regional-object-storage-service-plan.md`
  summary: `StoredObject.owner` uses PROTECT, so once a real purpose sets an owner, `accounts.erasure.purge_erased` must delete (or detach) that user's objects first, or one owner blocks its whole purge batch.
  evidence: 1.11 review (2026-11-06): `purge_erased` deletes users in batches of 500 and clears only `LegalChoice`; a ProtectedError rolls the batch back on every run.
  status: resolved by epic-doctor-profile entry 4 (6.4, 2026-11-16): `accounts.erasure.purge_erased` detaches every object an account still owns and deletes the ones not marked yet through `storage.service.delete` before the accounts go (`_release_stored_objects`); `accounts/tests/test_profile_photo.py::test_row15_purge_detaches_and_deletes_objects_still_owned`.
- source_plan: `epic-catalogue/story-products-add-ons-quantities-calls-and-costs-plan.md`
  summary: Make the portal re-apply the current snapshot whenever its appliers change, without relying on a migration that clears the applied version.
  evidence: Entries 5 and 6 clear `ConfigState.version` in a migration; the previous release can pull between `migrate` and the switch (the `pullconfig` timer runs the previous release), or after a failed deploy that is retried, and record the current version without the new parts, after which the new release answers `unchanged` until the next admin write (review finding 7 of entry 6). A stored applier revision next to the applied version would close it.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-catalogue/story-refactor-sweep-plan.md`
  summary: Status (5.15, 2026-11-14) of "re-apply the current snapshot whenever the appliers change" (epic-catalogue entry 6, review finding 7): closed by `plan-reapply-snapshot-after-deploy.md` (status done).
  evidence: that plan's Implementation Notes say it closes this entry; the entry above stays as written (append-only).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-catalogue/story-refactor-sweep-plan.md`
  summary: Status (5.15, 2026-11-14) of the banned-country re-check at signup (epic-catalogue entry 3's follow-up: a pending registration that passed step 1 before its country was banned could still finish): closed by `plan-signup-banned-country-recheck.md` (status done).
  evidence: recorded as a follow-up in `epic-catalogue/story-country-groups-and-country-map-editing-plan.md`, not in this file; `signup/views.py::_create_account` re-reads the country map before the account is created.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-catalogue/story-refactor-sweep-plan.md`
  summary: Recorded and left (user decision 2026-11-14): mytp-admin's copied audited-write and view helpers across catalogue, billing and providers (each service's write-audit-rebuild steps; `catalogue.views`' `StatusColumn`, `EditColumn`, `RegionColumn`, `StyledForm`, `RegionFormMixin`, `PlainTextField` and `add_errors`, imported by billing, providers, vouchers and country_map; `catalogue.service`'s `region_of` and `plain_text`, imported by billing and vouchers). Only `_fixed_region` became public (`fixed_region`) in 5.15; `country_map.service` still imports the private `catalogue.service._lock_groups`.
  evidence: 5.15 sweep read of mytp-admin; a shared home (a common app or module) is a structural change, out of a behaviour-neutral sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-catalogue/story-refactor-sweep-plan.md`
  summary: Recorded and left, one entry, no ticket now (user decision 2026-11-14): the mytp-core contract cleanup: drop the two former TPS discount fields (`tps_discount_percent`, `tps_in_house_discount_percent`, superseded by a subscription's `discounts` map), drop the legacy `tps` / `other` category reading, fix the stale `money.py` docstring, and give the portal core's voucher checks instead of its own copy (`catalogue/resolver.py::voucher_state`).
  evidence: each needs a mytp-core release and a contract change on both sites; 5.15 changed no core file.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-catalogue/story-refactor-sweep-plan.md`
  summary: Recorded and left: the portal's `catalogue/management/commands/price_catalogue.py` is 627 lines; split it (by mode) when an entry next extends it.
  evidence: 5.15 plan's Never list (no split in the sweep).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Status (1.15, 2026-11-14) of the admin README's `/api/` allowlist sentence (deferred to mytp-admin by `plan-allowlist-fail-closed-and-restore-pg18.md`): closed by mytp-admin commit b453016; its `README.md:943-946` says a run without `API_PEER_IPS` is refused (exit 2) on a site that already has an allowlist and `API_PEER_IPS=none` removes the allowlist on purpose.
  evidence: read in mytp-admin during the epic-platform refactor sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Status (1.15, 2026-11-14) of raising `MIN_PG_MAJOR` in `deploy/restore-db.sh` (left to the user by entry 14's review, patch 7): closed by portal commit e0b6f81 (`plan-allowlist-fail-closed-and-restore-pg18.md`); `deploy/restore-db.sh:39` is `MIN_PG_MAJOR=18`.
  evidence: read in the portal during the epic-platform refactor sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Status (1.15, 2026-11-14) of the flaky browser test `signup/tests/browser/test_failure_policies.py::test_row5_email_in_a_pending_registration` (entry 1): still open.
  evidence: no fix since PR #49; a test fix is outside a cleanup sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Status (1.15, 2026-11-14) of the CI fail-fast when the host's `/usr/local/bin/mytp-release` differs from the repo's `deploy/release.sh` (entry 4): still open.
  evidence: `deploy-staging` has no such check; adding one is a CI step change, excluded by the sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Status (1.15, 2026-11-14) of `StoredObject.owner` PROTECT against `accounts.erasure.purge_erased` (entry 11, review finding 5): still open; due with the first purpose that sets an owner.
  evidence: no purpose sets `owner` yet; a behaviour change, outside the sweep.
  status: resolved by epic-doctor-profile entry 4 (6.4, 2026-11-16), the first purpose that sets an owner (`profile_photo`): see the entry above.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Recorded and left (2026-11-14): run the portal's CI test job in the Playwright container image instead of `python -m playwright install --with-deps chromium` on every run (that step sometimes takes 8-15 minutes on a slow Ubuntu mirror); the database service host changes, Python stays 3.13.
  evidence: portal `.github/workflows/ci.yml:58-59`; a CI infrastructure change, excluded by the sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Recorded and left (2026-11-14): `provision.sh` installs `postgresql-client-18` from the PostgreSQL apt repository (PGDG, entry 14) because admindev's database is PostgreSQL 18 and Debian 13 ships only the 17 client; drop PGDG (the three files the runbook names) once Debian ships the 18 client. mytp-core's CI also installs `postgresql-client-17` from PGDG for its restore e2e tests. mytp-admin's CI runs PostgreSQL 17 while admindev runs 18 (its `ci.yml` comment now says so; the image is unchanged).
  evidence: `deploy/README.md` "PostgreSQL client tools"; `epic-platform/epic-platform.md` entry 14 note; mytp-admin `.github/workflows/ci.yml:16-17`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Recorded and left (2026-11-14): mytp-admin's `deploy/run-job.sh` is a byte-for-byte copy of the portal's, and admindev is provisioned from a separate copy of the portal's `deploy/` on the host (`~/deploy-admindev`, with the admin's `jobs.conf` and `staging.env.example`); both copies must be refreshed by hand when the portal's change.
  evidence: entry 10's plan (2026-10-31 note); `diff deploy/run-job.sh ../mytp-admin/deploy/run-job.sh` is empty on 2026-11-14; a shared home is a server or mytp-core change, excluded by the sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Recorded and left (2026-11-14): ClamAV on the hosts is Debian 13's 1.4.3 (decision 2026-11-07, entry 12), not the architecture's "1.4.6 or later"; upgrade when Debian ships 1.4.6 (`apt-cache policy clamav`). The architecture and the epic now point to that decision.
  evidence: `epic-platform/story-virus-scanning-of-uploads-plan.md` Decisions; `deploy/README.md` "Scanning" checks print `ClamAV 1.4.3`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Recorded and left (2026-11-14): the backup bucket's old `staging/` lifecycle rule (`expire-dumps-30d`) may be dropped by the bucket owner after 2026-12-09, 30 days after dev moved to `staging-dev/` (entry 13); keep the per-site rules.
  evidence: `epic-platform/story-backups-and-monitoring-per-site-plan.md` staging step 13.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Recorded and left (2026-11-14): the `mytp-{site}-*` Sentry cron monitors (dev, dev-ae, admindev, the restoretest ones included) exist but are disabled on the Sentry Developer plan, so failed jobs and a stopped worker do not alert; on the upgrade, enable them all and set Notify to devops@ before production go-live.
  evidence: `epic-platform/epic-platform.md` Decision 2026-11-01; entries 9, 7 and 13's plans.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-platform/story-refactor-sweep-plan.md`
  summary: Recorded and left, one entry, no ticket (user decision 2026-11-14): code copied between the two sites that only mytp-core could share: the sample task (portal `mytp_publicsite/tasks.py` and `manage.py enqueue_sample_task`, admin `layout/tasks.py` and its `enqueue_sample_task`); the SQLite JSON-feature test patch (`supports_json_field`, both `conftest.py`) and the restore settings block (`BACKUP_AGE_RESTORE_RECIPIENT`, `RESTORE_AGE_IDENTITY_FILE`, `RESTORE_TEST_DATABASE_URL`, both `settings.py`); the site-name pattern `[a-z]([a-z0-9-]{0,18}[a-z0-9])?` in 7 places besides core's `jobs.SITE_RE` and `interface.SITE_RE` (both `settings.py`, portal `deploy/provision.sh` twice, `deploy/release.sh`, both `deploy/run-job.sh`); and the S3 address in Sentry breadcrumbs: core's `backupdb` boto3 calls leave `aws.request.url` (bucket host and object key), which `mytp_core/sentry.py:193-204` keeps (it strips only query strings and fragments); the portal's storage calls avoid it with `storage.s3.out_of_sentry()`.
  evidence: read in both repos and mytp-core on 2026-11-14; each needs a mytp-core release and re-vendoring, excluded by the sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-interface/story-production-checks-for-the-eu-go-live-plan.md`
  summary: The portal's `interface alert cleared: <kind>` line never reaches the `checkinterface` job's journal, though deploy/README.md "Interface alerts" says it does: the logger `integration.alerts` has no entry in `LOGGING`, so its INFO lines are dropped (only the command's `recovered` line is printed). Add the logger or correct the README, in epic-admin-interface's refactor sweep (entry 12).
  evidence: `integration/alerts.py:167` (`logger.info`), `mytreatplan/settings.py` `LOGGING` (lists `integration.calls`, `.outbox`, `.config`, `.clients`, `.contact_messages`, `.hub`, not `.alerts`); found by 4.11's review on 2026-11-14.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-subscriptions/story-upgrade-screen-and-welcome-page-plan.md`
  summary: On the upgrade screen the current level's name comes from the held subscription row while the listed levels and the card marked current come from the group of the doctor's profile country today; once a doctor can change country (epic-doctor-profile), a held row of another group shows a name and a marked card that disagree, and a button priced for the new group. Decide then what a held subscription of another group shows.
  evidence: `subscriptions/service.py` `upgrade_options` (`held.subscription` vs `resolver.subscription(country, tier)`); not reachable today: no profile page, `country` changes only in the Django admin; found by 8.2's review on 2026-11-14.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-subscriptions/story-upgrade-screen-and-welcome-page-plan.md`
  summary: Before the EU go-live, review the Cloudflare Turnstile widget (user, 2026-11-14): on Safari on an iPad the signup widget failed several times in a row on the Spanish page ("Hora del dispositivo incorrecta", then "La verificación falló") and passed after reloads; English seemed to work. Nothing reached the server (no `captcha` event, no Turnstile log line), so the cause is unknown. To do: record the widget's error code in the event log (the error callback discards it today); reset the widget when the page comes back from the browser's cache or its token expires; test iPad and iPhone Safari in both languages, a tab left open for hours included; add the widget's failure rate to the go-live checks.
  evidence: `static/js/turnstile.js` (`error-callback` and `timeout-callback` call `onFailure` without the code; no `expired-callback`, no `pageshow` handling); `templates/includes/_turnstile.html` (the page's language is the only difference between the Spanish and English widgets); dev's event log and service log on 2026-11-14.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-subscriptions/story-upgrade-screen-and-welcome-page-plan.md`
  summary: The upgrade screen's design is functional only: review it later against the corporate style (user, 2026-11-14, after the staging checks). Entry 5's purchase page and the welcome page are candidates for the same review.
  evidence: `subscriptions/templates/subscriptions/upgrade.html`, `upgrade_purchase.html`, `assets/css/site.css`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-interface/story-refactor-sweep-plan.md`
  summary: Status (4.12, 2026-11-14) of the `integration.alerts` logger missing from the portal's `LOGGING` (4.11's review): closed by 4.12; `mytreatplan/settings.py` `LOGGING` now lists `integration.alerts` and `integration.remote` (its remote read and write lines were dropped the same way), and `integration/tests/test_alerts.py::test_the_info_lines_reach_the_journal` proves an INFO line of each reaches the console handler.
  evidence: the 4.12 diff; deploy/README.md "Interface alerts" (`interface alert cleared: <kind>` in the job's journal) is true again.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-interface/story-refactor-sweep-plan.md`
  summary: Status (4.12, 2026-11-14) of the mytp-core `fresh_code` wording (3.5, and 3.13's status entry): closed by mytp-core 0.8.0 and mytp-admin commit fa47691; core `mytp_core/policy.py:11-15` (ADMIN docstring) and `:49-50` (the field comment) say the flag turns on a fresh code before each sensitive action, not a code at every sign-in, and mytp-admin commit fa47691 (entry 3, mytp-core 0.8.0 vendored) replaced the workaround comment at `staff/signin.py` with a plain pointer to `mytp_core.policy.ADMIN`.
  evidence: read in mytp-core and mytp-admin during the epic-admin-interface refactor sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-interface/story-refactor-sweep-plan.md`
  summary: Recorded and left, one entry, no core release (user decision 2026-11-14): epic-admin-interface's mytp-core leftovers: two names nothing uses (`contracts/checks.py:47` `PATIENT_FIELDS`, `interface.py:254` `signing_key_configured`), and the code copied between the sites that core could hold: the signed-endpoint checks and call log (portal `integration/calls.py`, admin `interface/calls.py`), the `purge_interface_calls` command (both sites, identical), and `client_ip` (portal `eventlog/service.py:34`, admin `interface/calls.py:44`).
  evidence: read in both repos and mytp-core (e3d95ef) on 2026-11-14; each needs a mytp-core release and re-vendoring, excluded by the sweep.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-admin-interface/story-refactor-sweep-plan.md`
  summary: Recorded and left (user decision 2026-11-14): the admin's event-ingest region guard needs an existing record, so a `client.*` or `contact_message.*` event for a uid the admin has no record of (never received, or deleted) is accepted from any region (an update then creates the record in the sender's region), and a wrong-region event at or below the stored version is `stale`, not `rejected`, as the version check comes before the applier.
  evidence: mytp-admin `interface/events.py:87-95` (`_locked_record`) and `:246-250` (the version check before the applier); its `README.md:1048-1052` "Known limits"; closing it changes what the ingest accepts (a behaviour change), out of the sweep.
- source_plan: `epic-admin-interface/story-refactor-sweep-plan.md`
  summary: mytp-admin's `layout/tests/test_pages.py::test_home_is_the_empty_adminlte_layout` fails at random: it asserts that the lower-cased home page HTML does not contain `cdn`, and the page carries random tokens that can spell it. Check the assets' addresses instead of the whole page.
  evidence: master run 43632718501 (commit 78aadf0) failed on that assertion and passed on the re-run of the same commit; both PR runs of the same change passed; the cause (a random token) is the likely one, not confirmed from the failing page. The portal has the same pattern (`'cdn'` in `mytp_publicsite/tests/test_home.py`).

- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-doctor-area-layout-and-home-plan.md`
  summary: The home's "Messages / Alerts" and "Welcome / Tutorials" tiles and the header's messages icon lead to "coming soon" pages (`/<lang>/messages/`, `/<lang>/tutorials/`) that no portal epic owns yet (user decision 2026-11-14): give them an owner, or remove them, before they are noticed as dead ends.
  evidence: `accounts/urls.py` (`messages`, `tutorials` on `accounts.views.coming_soon`), `accounts/templates/accounts/home.html`, `templates/doctor_base.html`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-doctor-area-layout-and-home-plan.md`
  summary: The corporate-style review of the upgrade screen, the purchase placeholder and the welcome page (8.2's entry above) now also covers the doctor layout and home (6.1): the gradient, the isotype, the avatar with initials (until 6.4's photo), the tiles and the handshake band follow the Annex I mockup by eye, with the theme's colours and arbitrary sizes, and the Spanish home uses the mockup's informal "tú" ("Aquí tienes…", "Solicita…") while the rest of the portal says "usted".
  evidence: `templates/doctor_base.html`, `accounts/templates/accounts/home.html`, `locale/es/LC_MESSAGES/django.po`.
- source_plan: `epic-doctor-profile/story-doctor-area-layout-and-home-plan.md`
  summary: Tests that mix a fixed calendar day with today's date fail once that day has passed; three in `subscriptions/tests/test_service.py` did on 2026-11-15 and were given an explicit start date in 6.1's PR. The other fixed days in the test trees (`catalogue/tests` `DAY` constants, `subscriptions/tests/helpers.py` `DAY`) have not been audited for the same pattern: do it in epic-subscriptions' refactor sweep (entry 12).
  evidence: `subscriptions/tests/helpers.py:25` `DAY = date(2026, 11, 14)`; `service.change` defaults `started_on` to today and refuses an end date before it; the full suite on 2026-11-15 gave 3 failed, 3138 passed before the fix.

- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-settings-shell-and-personal-data-plan.md`
  summary: The settings area's "Change password" tile (6.2) opens a "coming soon" page and no story owns a password change for a signed-in doctor (user decision 2026-11-15): give it an owner (epic-login or epic-doctor-profile) or drop the tile.
  evidence: `accounts/urls.py` (`settings_password` on `accounts.views.settings_coming_soon`), `accounts/views.py` `SETTINGS_SECTIONS`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-settings-shell-and-personal-data-plan.md`
  summary: The preferred language saved on the personal-data page (6.2) only switches the page after the save; a login does not land in it yet (the language still comes from the URL prefix). Land the doctor in `Profile.language` after login in a later story.
  evidence: `accounts/models.py` `Profile.language`; `accounts/views.py` `personal_data` (the redirect) and `LOGIN_REDIRECT`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-settings-shell-and-personal-data-plan.md`
  summary: The time zone saved on the personal-data page (6.2) is stored and sent to the admin site only; every page keeps the site's zone (`TIME_ZONE = REGION_PROFILE.time_zone`). Activating the doctor's zone (dates and times shown in it) is for a later story.
  evidence: `accounts/models.py` `Profile.time_zone`; `mytreatplan/settings.py` `TIME_ZONE`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-settings-shell-and-personal-data-plan.md`
  summary: Product/legal decision for when the final texts arrive: should a new version of an optional consent text (WhatsApp contact, commercial communications) require a fresh acceptance? Today (6.2) an acceptance given on an earlier version still shows as ticked on the personal-data page after a new version is published (the latest choice of the kind wins, whatever its version); only a save made on a page showing the older version is refused.
  evidence: `accounts/profile.py` `consents_of` (latest choice per kind), `accounts/forms.py` `PersonalDataForm.clean` (`consents_changed`).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-code-confirmed-mobile-and-contact-email-changes-plan.md`
  summary: Which address future doctor messages use (epic-case-lifecycle): 6.3 makes the contact (alternative) email code-confirmed, but nothing sends to it yet; the change notices go to the login email. Decide whether case messages go to the login email, the contact email, or both.
  evidence: `accounts/models.py` `Profile.alternative_email`; `accounts/profile.py` `notify_change` (to `user.email`).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-code-confirmed-mobile-and-contact-email-changes-plan.md`
  summary: A pending contact change lives 10 minutes from its start, like the first code; a code first sent later (a failed send retried after some minutes) can outlive the pending row, and the doctor then sees "This change has expired. Please start again." before the code expires. Refresh the row's start on each new code if this shows up in use.
  evidence: `accounts/profile.py` `PENDING_CHANGE_SECONDS`, `pending_change`; `accounts/views.py` `_change_code`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-code-confirmed-mobile-and-contact-email-changes-plan.md`
  summary: Change codes share Twilio Verify's one service with signup and login codes (as the open item above): a change code and a pending signup or login code to the same new contact are interchangeable at Twilio, and wrong tries count against both. Accepted as for login (control of the same contact); revisit with the provider-path item.
  evidence: `signup/twilio_verify.py` (module docstring), `accounts/profile.py` `CHANGE_PURPOSE`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-profile-photo-plan.md`
  summary: Staff will be able to see a doctor's profile photo later (user, 2026-11-16) in two places. The first is a doctor's file holding the rest of the doctor's personal and business data; no epic owns that file yet. The second is a support ticket (handoff in epic-support Notes). 6.4 keeps the photo owner-only and regional. A staff view must use the logged download path (AD-9) and serve the photo from the region, because AD-2 keeps it off the admin site.
  evidence: 6.4 plan Decisions; the `profile_photo` purpose allows download by the owner only.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-fiscal-entities-plan.md`
  summary: Should pricing and the subscription resolver use the default fiscal entity's billing country instead of the profile country? 6.5 left them on the profile country (user, 2026-11-16).
  evidence: `subscriptions/service.py` `_country` and `catalogue/pricing.py` read `user.country`, as their comments say.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-tax-id-checks-and-vies-plan.md`
  summary: Re-check VIES at checkout (epic-payments). 6.6 checks a VAT number when it is saved or changed and retries only while it is pending; there is no periodic re-check, so a `valid` status can be old when an order is priced with it. Decide whether checkout re-checks (and what to do when VIES is down).
  evidence: `accounts/fiscal.py` `vies_status`, `retry_due`; `accounts/vies.py` `fetch_vies`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-tax-id-checks-and-vies-plan.md`
  summary: Spanish person NIFs starting with K, L or M (minors, Spaniards living abroad, foreigners without an NIE) are refused for a person, since 6.6 accepts only a DNI-NIF or an NIE as the plan's decision says; a non-resident Spanish doctor billed as a person cannot save. The user was asked on 2026-11-17 whether to accept them.
  evidence: `accounts/taxid.py` (person ids: stdnum `es.dni`, `es.nie`); stdnum `es.nif` accepts `M1234567L`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-shipping-addresses-plan.md`
  summary: A "Use my fiscal address" button on the shipping address form, to copy the default fiscal entity's address into a new shipping address. Deferred by the user (2026-11-17): not built in 6.7.
  evidence: `accounts/views.py` `settings_shipping_add`; `accounts/fiscal.py` `default_entity`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-maker-logins-plan.md`
  summary: A doctor cannot see who revealed their maker login, or when. 6.8 records each reveal for staff in the region's `RemoteAccess` log only (actor, role, site, IP, resource, object, field names); a doctor-facing history on the maker-data page was deferred by the user (2026-11-18).
  evidence: `accounts/makers_remote.py`; `integration/models.py` `RemoteAccess`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-maker-logins-plan.md`
  summary: Field encryption's associated data binds only `<app>.<model>.<field>`, not the row (pk/user), so someone with database write access could move a maker-login ciphertext to another doctor's row and it would still decrypt; binding the pk (or user) needs a mytp-core crypto change and a re-encryption.
  evidence: 6.8 review finding 4; `mytp_core/crypto.py` `EncryptedFieldMixin.associated_data`. Low: needs DB write access, which already defeats most controls.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-profile-data-in-the-admin-client-record-plan.md`
  summary: Tax-id search on the admin site. 6.9 stores the fiscal entities encrypted with no blind index (user, 2026-11-18). Searching by tax id or VAT id comes with the client page in epic-sales-finance: add blind-index columns to `ClientFiscalEntity` (and an admin-side `BLIND_INDEX_KEY` index), then run a re-sync (`sync_clients --all` on each portal) to fill them.
  evidence: `clients/models.py` `ClientFiscalEntity`; the portal's `FiscalEntity.tax_id_index`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-doctor-profile/story-production-checks-for-the-eu-go-live-plan.md`
  summary: The scan worker's "object <uuid> scanned clean" INFO line probably never reaches the journal (no `storage` logger in `LOGGING`, so the default WARNING level drops it); deploy/README.md's staging recipe expects the UUID and outcome there. Check on dev and add a `storage` logger at INFO if the verdict should be visible.
  evidence: 6.10 review finding 4; `storage/tasks.py:327` logger.info, `mytreatplan/settings.py` LOGGING. Unverified: a journal read on dev settles it.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-order-model-checkout-and-a-paid-test-order-plan.md`
  summary: Flaky test `accounts/tests/test_makers.py::test_an_other_login_is_saved_listed_replaced_and_deleted`: `_no_secret` asserts the short values 'u2'/'p2' never occur in the page, but random tokens (CSRF, UUIDs) can contain them; use long distinctive test values.
  evidence: PR #113 CI run 44357663319 failed with `AssertionError: u2` on code 7.1 does not touch; the rerun and the twin run on the same commit passed.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-regions/story-production-checks-for-the-eu-go-live-plan.md`
  summary: www.mytreatplan.com should answer a 301 to https://mytreatplan.com/ (check 3ai), but `deploy/nginx/site.conf.template` names only the apex in server_name and EXTRA_DOMAINS holds the other EU domains; add www.mytreatplan.com to the redirect before the go-live: its DNS record, its name on the certificate (provision.sh issues it for `$DOMAIN $EXTRA_DOMAINS` only) and a redirect server block for ports 80 and 443.
  evidence: 2.8 investigation of the nginx template; the eu profile's domains list www.mytreatplan.com.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-redsys-adapter-plan.md`
  summary: `redsys_refund` (and `redsys.refund`) do not record refunds, so repeated partial refunds can add up past the payment and a timeout after Redsys refunded invites a re-run; entry 7 (credit notes and refunds) must record each refund and subtract it before the next.
  evidence: 7.3 review finding 7b. Settled on the test terminal (7.3 staging): Redsys itself refuses a cumulative over-refund (SIS0057) and a second refund within ~1 minute (SIS0295, duplicate), but its refund id (`Ds_Order:auth code`) is the same for every refund of a payment, so entry 7 needs its own refund key.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-redsys-adapter-plan.md`
  summary: Redsys's browser return (`/payments/.../redsys/ok/` and `/ko/`) carries `Ds_MerchantParameters` in the query string (masked card number, authorisation code, `Ds_Order`), and both nginx's and gunicorn's access logs keep the full URL; strip or mask the query string of these paths in the access log formats before production.
  evidence: 7.3 staging, the dev gunicorn journal of 2026-11-19.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-redsys-adapter-plan.md`
  summary: NGINX2Root (Xint, DSA-6642-1): the staging host was patched by hand on 2026-11-19 (nginx 1.26.3-3+deb13u11, full restart) and SCTP autoload blocked in `/etc/modprobe.d/disable-sctp.conf` (the kernel half of the chain, no Debian fix yet). Add the SCTP block to `deploy/provision.sh` so new hosts (production) get it, check the nginx package is at or above the fixed version at provision, and remove the block once a fixed kernel is installed and the host rebooted.
  evidence: staging host check of 2026-11-19 (http2 on + proxied upstream = CVE-2026-123007/123633 applied before the patch).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-bank-transfer-plan.md`
  summary: A bank transfer that arrives after its order expired or was cancelled cannot be recorded (`mark_transfer_paid` refuses it, user decision 2026-11-19); staff refund or re-sell by hand. Decide later whether staff may reopen an expired transfer order and mark it paid.
  evidence: 7.5 decision 4.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-bank-transfer-plan.md`
  summary: Bank details (and the SEPA creditor id and per-country gateway limits) on billing companies and rules, across mytp-core 0.29.0, the admin site and the portal: now epic-payments entry 14, built before entry 5.
  evidence: 7.5 plan was ~3000 tokens over three repos; the user chose to split (2026-11-20).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-invoices-plan.md`
  summary: Flaky test `accounts/tests/test_makers.py::test_an_other_login_is_saved_listed_replaced_and_deleted`: it asserts the two-character password `p2` (and its 6-character slices) never appears in the page HTML, which a random token can contain by chance.
  evidence: PR #119 pull_request run 44889811813 failed with `AssertionError: p2` at line 218 on commit 5a59cb1; the push run of the same commit and the re-run passed. Fix: use long, distinctive test values in that test.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-credit-notes-refunds-and-cancellation-plan.md`
  summary: Partial refunds: 7.7 refunds the whole order only (the credit note is the whole invoice negated). Add partial refunds (a credit note for part of the lines or amount, a running refunded total checked against the payment) once epic-sales-finance settles the refund conditions.
  evidence: 7.7 decision of 2026-11-21 (full refunds only).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-credit-notes-refunds-and-cancellation-plan.md`
  summary: Ask the tax advisor to confirm the credit-note series code (`R` before the digits, `<company>-<instance>-<year>-R<6 digits>`) and the rectification method (rectification by differences or by substitution, and the rectification code kept in `extensions["rectification_code"]`, empty today) before the EU go-live (7.12).
  evidence: 7.7 decision of 2026-11-21.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-credit-notes-refunds-and-cancellation-plan.md`
  summary: Resolving a `needs_attention` refund in the portal (mark it done with its credit note and the order refunded, or mark it failed) is needed before the admin refund button ships (epic-sales-finance); until then such an order stays `paid` and blocked for refunds.
  evidence: 7.7 review: nothing in 7.7 resolves a `needs_attention` refund.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-accounting-feed-plan.md`
  summary: Ask the tax advisor for the legal retention periods in Spain and the UAE for the accounting copy on the admin site (invoices, credit notes, payments, refunds, with the buyer's identity as issued) before any purge job exists. Until then the copy is never deleted.
  evidence: 7.8 decision of 2026-11-21 (retention: never deleted for now); `accounting` rows are append-only and `client.erased` never touches them.

- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/plan-legal-notice-and-conditions.md`
  summary: Show a product with its price on the public EU site (Santander's third Redsys requirement).
  evidence: Split from the legal-notice story by the user's answer (2026-11-21); the legal notice and conditions pages do not cover prices.

- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-patients-work-orders-and-a-first-ice-order-plan.md`
  summary: New story: logical deletion of a doctor's account and its patients, archived per region as an encrypted write-once export in long-term object storage, expired by lifecycle rules, restorable read-only on an admin-site request behind a fresh code. Plan it after 7.4 and 9.2.
  evidence: User decisions 2026-11-22: logical deletion only (legal, audit, compliance); retention 25 years for patient data (Dubai Health Authority, telehealth) and at least 5 years for fiscal data (Spanish tax authority); object storage chosen over a separate database (very low access frequency). Open then: retention per data type (EU clinical 25 years too? accountant on the 6-year commercial-code rule), storage tier (cold archive vs infrequent access), lawyer on GDPR Art. 17(3). Interim in 9.1: Patient.doctor PROTECT and purge_erased skips erased accounts with patients.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-revolut-adapter-plan.md`
  summary: Revolut webhooks for refund orders (unknown order id) get a 404 from the shared handler, so Revolut retries each one three times; answer 200-ignored for Revolut refund orders if staging shows them arriving.
  evidence: payments/webhooks.py answers 404 (WebhookLog.UNKNOWN) for unknown ids; Revolut retries non-2xx deliveries 3 times, 10 minutes apart; harmless noise only (7.4 review finding 7).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-patient-list-and-portrait-plan.md`
  summary: A portrait deletion finished by the hourly sweep (storage/sweep.py requeue_deletions) writes its DeletionTrace with a blank patient code and a system actor.
  evidence: The sweep re-enqueues delete_object_task with no patient_code after REDELETE_AFTER (45 min); nothing on StoredObject keeps the code. Rare (only when the task's own retries or its first enqueue failed); fixing it needs the code stored on the object or the sweep changed (9.2 review).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-patient-list-and-portrait-plan.md`
  summary: Decide what `inactive` means for ordering and invoices before epic-case-lifecycle adds the control that sets it.
  evidence: patients/service.py filters status=ACTIVE in patient_of (new orders refused), create_work_orders_for_order (payment rolled back) and names_for_invoice (name left off the PDF); latent today because nothing sets inactive (9.2 review).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-logical-account-deletion-with-a-regional-archive-plan.md`
  summary: The superuser's read-only archive report on the admin site behind a fresh code, now epic-ordering entry 13.
  evidence: Split from 9.12 by the user's answer (2026-11-23): the report needs mytp-core, the admin site and the portal's remote read; 9.12 stays portal-only.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-case-wizard-patient-and-tps-plan.md`
  summary: Show the remaining included branded-TPS cases in the wizard (9.3 shows the subscription's total per term) once 8.13 counts used cases.
  evidence: 9.3 review finding 2; `resolver.included_cases` returns the term total (catalogue/models.py:221-225).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-case-wizard-patient-and-tps-plan.md`
  summary: DONE by plan-9-3-ice-in-the-wizard.md (PR #132). The case wizard offers no ICE: the catalogue's ICE is category `initial_case_evaluation` with no size, and step 2 lists only `tps_branded`/`tps_in_house` sizes; add an ICE choice (the ICE product, no maker login check needed or the same one, as the user decides) to step 2.
  evidence: 9.3 staging on dev (2026-11-23): `offered_tps` returned only tps_* short/medium/long; `cart.service.SIZE_ORDER` expects an `ice` size that no product carries.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-product-pages-and-start-a-case-links-plan.md`
  summary: Education page (parked): the home has no education tile or page; 9.5 builds only the VirtuaOrtho and Planning Services product pages.
  evidence: User decision 2026-11-24: no products, no billing rule and no order path without a patient exist for education yet; plan it when its products and billing rule exist.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-cart-and-checkout-plan.md`
  summary: The "use an included case" tick on a branded-TPS cart item waits for 8.13 (it counts the used cases); until then 9.6 prices every case normally.
  evidence: User decision 2026-11-24 (9.6 plan, Decisions); `payments.models.OrderLine.included_case` exists but nothing sets it from the cart.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-cart-and-checkout-plan.md`
  summary: DONE by story-cart-on-transfer-approval-no-transfer-expiry-plan.md (9.17): "Finish order" no longer cancels a `pending_payment` order that ever had a bank transfer attempt. "Finish order" again cancels an earlier cart order even while its bank transfer is pending (the doctor may already have sent the money); only a live gateway attempt refuses with "payment in progress".
  evidence: 9.6 review finding 3; `payments.service.cancel` closes a bank-transfer attempt locally. Matches the user's 2026-11-24 decision as written; ask whether a pending transfer should refuse instead (the late transfer then lands on a cancelled order for staff).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-cart-and-checkout-plan.md`
  summary: DONE by 9.9 (pending-payment work orders) and 9.18 (the admin confirm button), after PARTLY DONE by story-cart-on-transfer-approval-no-transfer-expiry-plan.md (9.17): the cart is emptied on transfer approval (`transfer_approved` hook), transfer orders never expire automatically, and the day-7 reminder was re-checked (now one every 7 days while the transfer attempt is open); the pending-payment work orders and the admin confirm button were still to come then. Bank-transfer order flow (user decisions 2026-11-24, answering the entry above): when the doctor approves a cart order by bank transfer, the order is closed as pending payment and the cart is emptied; its work orders are created at once in a "pending payment" state, blocking new services for those patients like a live work order; staff confirm the money on the admin site, which pays the order and turns the work orders live; transfer orders no longer expire automatically (staff cancel by hand).
  evidence: User answers 1a 2b 3a 4b. Placement: (1a) a small follow-up story right after 9.6 empties the cart on transfer approval and drops the automatic expiry of transfer orders (7.5's day-14 expiry; the day-7 reminder to be re-checked); 9.8 records the pending-payment work orders as a decision (create on transfer approval, live on the paid hook, cancelled with the order); (4b) a new small mytp-admin story brings the "confirm payment received" button forward from epic-sales-finance, calling the portal's `payments.service.mark_transfer_paid` over remote writes. Needs bmad-ticket: two new entries (cart-on-transfer follow-up in epic-ordering; admin confirm-transfer button) and a 9.8 note.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-work-orders-per-service-and-order-emails-plan.md`
  summary: TICKETED as epic-ordering entry 20 (9.20 Order emails, 2026-11-26). Order emails split from 9.8: the order confirmation and payment receipt emails, patients named by code only, sent after commit (`transaction.on_commit`), in the doctor's language; a send failure never rolls back a payment and is logged by order UUID only. Only orders with patient lines (not subscription orders).
  evidence: User chose Split at the 9.8 size gate (2026-11-25) and answered the email questions then: (2A) a bank-transfer order gets an "order confirmation" at approval (`transfer_approved`) and every service order one "payment receipt" when paid; a card or free order gets the receipt only; (3A) the transfer confirmation includes the bank details, as the 7-day reminder does (`payments.bank_transfer.details`); (4A) the receipt attaches the invoice PDF (`invoices/pdf.py` `render`). Patterns: `payments/transfers.py` `build_message`, templates `payments/templates/payments/email/`, tests with mail.outbox (`payments/tests/test_bank_transfer.py`).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-work-orders-per-service-and-order-emails-plan.md`
  summary: The account purge (`accounts/erasure.py` `_delete_live_rows`) deletes work orders without a `work_order.*` event, so the admin site's `WorkloadEntry` rows of a purged account stay in their last stage for good; decide what the purge tells the admin site (e.g. a `cancelled` stage change before the delete, or a new deletion event) and whether a purge should wait while a work order is live or pending payment.
  evidence: 9.8 Quick review finding 1 (2026-11-25); the purge predates 9.8 (9.12) but 9.8 made work orders visible to the admin site; WorkloadEntry is never deleted (`mytp-admin/work_orders/models.py`).
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-work-orders-per-service-and-order-emails-plan.md`
  summary: NOT NEEDED (user, 2026-11-26): only staging data predates 9.8 and production starts empty; the stale staging rows are removed at 9.11's staging step. No backfill at the 9.8 deploy: work orders created before it never send `work_order.created` (the admin site learns of each one at its next stage change), and a bank-transfer order approved under 9.17 and still `pending_payment` at deploy has no `pending_payment` work order, so its patients are not blocked until it is paid.
  evidence: 9.8 Quick review finding 2; `patients/migrations/0004_work_order_order_and_closed.py` adds `order_id` with no data step. Only staging data exists today (dev, dev-ae); a one-off management command (create the hold rows for open transfer orders, emit `created` for existing rows) would settle it before production.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-ordering/story-work-orders-per-service-and-order-emails-plan.md`
  summary: DONE in the 9.8 PR (test now uses `timezone.localtime`). Flaky test `accounts/tests/test_personal_data.py::test_page_shows_the_form_the_read_only_data_and_the_tiles` (:103) fails between 23:00 and 24:00 UTC: it formats `doctor.date_joined` in UTC while the page shows it in the region's time zone (Europe/Madrid); format it with `timezone.localtime` in the test.
  evidence: Failed in the 9.8 full run at 23:25 UTC on 2026-11-25 and passes otherwise; pre-existing (the test is from 2026-11-20), unrelated to 9.8.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-payments/story-saved-cards-and-repeat-charges-on-redsys-plan.md`
  summary: Doctors cannot see or remove the card saved for renewals (7.11 stores it, one per doctor and gateway); a settings line "Saved card: brand ••••last4, expires MM/YY, Remove" (deleting our token, renewals then need a new card) belongs to epic-subscriptions 8.10 (cancellation and expiry).
  evidence: User decision 2026-11-26 while planning 7.11: keep 7.11 to the backend and the checkout consent line.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-named-stage-moves-from-the-admin-site-plan.md`
  summary: Work orders created before 10.1's deploy have no `StageChange` rows (no creation row, no earlier changes); 10.4's stage-history list must show them as starting at their first change after the deploy (or write one "history starts here" row at deploy).
  evidence: 10.1 review finding 7: migration 0006 only creates the table; earlier changes cannot be rebuilt from the work order row.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-named-stage-moves-from-the-admin-site-plan.md`
  summary: No move reassigns a case: `assign` only starts from pending_assignment, so a wrong or departed assignee leaves the case with nobody able to act as Clinical User; 10.10 (assignment proposal and confirmation) should add a reassign path and may check the assignee against the admin directory.
  evidence: 10.1 review finding 2.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-patient-list-and-file-with-stages-history-and-comments-plan.md`
  summary: The portrait writes (`patients.portrait`: attach, promote, remove) change the patient row without checking or raising `version` and without storing the actor; they should go through `patients.service` like the comments and status writes added in 10.4 (AD-15).
  evidence: 10.4 plan, Never list ("Fixing the portrait's missing version/actor (deferred)").
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-sms-fallback-for-case-messages-plan.md`
  summary: `notifications.E001` only reacts when `SMS_SENDER` equals the Twilio path exactly, so a mistyped value (dev had a trailing full stop) passes `manage.py check` and every SMS then fails with ModuleNotFoundError; the check should also refuse a value that cannot be imported (refactor sweep 10.12).
  evidence: 10.3 dev check 2, first run (2026-11-28): sms row failed ModuleNotFoundError until the setting was fixed.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-sms-fallback-for-case-messages-plan.md`
  summary: For 10.10 (assignment proposal and confirmation, which sends over both channels): an SMS row says `sent` as soon as Twilio accepts the request, but Twilio can fail it afterwards (dev, 2026-11-28: error 21703, no usable sender while "MyTreatPlan" awaited verification); add a Twilio status callback (StatusCallback URL, request signature checked) that stores the final delivery status and error code on the row, keeping the Twilio message SID.
  evidence: 10.3 dev check 2: row `sent`, Twilio Messages list showed status failed, error 21703, empty from. User decision 2026-11-28: defer to 10.10.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-records-upload-with-status-plan.md`
  summary: Resume of a records upload after a page reload (or a closed browser): the upload widget resumes only within the open page (it retries by itself when the browser comes back online); a reload loses the in-progress multipart upload and the doctor starts again. Resuming would need Uppy's golden-retriever or a stored upload id plus re-selecting the same file.
  evidence: User decision 2026-11-28 while planning 10.5: resume stays within the open page; the page asks the doctor to keep it open.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-case-approval-by-the-doctor-plan.md`
  summary: A third-party TPS case (`tps_branded`) in Pending approval has no way to reach Approved: the doctor gets no Approve button (10.8) and mytp-core has no staff move to `approved`. Epic-clinical-ops decides how such a case ends (a staff approve move in core, or close).
  evidence: User decision 2026-11-29 while planning 10.8: approval limited to `tps_in_house`, `virtuaortho_one`, `virtuaortho_digitaltwin`.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-case-approval-by-the-doctor-plan.md`
  summary: Flaky browser test `patients/tests/browser/test_chooser.py::test_search_by_code_and_name_on_the_patient_list` (:64): after `search.fill('zzz')` a row was still visible (count 0 expected); probably the filter's debounce or a random patient code/name containing "zzz"; a search term that cannot occur (e.g. '#') or waiting for the filter would settle it (refactor sweep 10.12).
  evidence: master CI run 46283486755 (210a101) failed once on it and passed on a rerun; 10.8 does not touch the patient list.
- source_plan: `_bmad-output/initiative-mytreatplan-portal-admin/epic-case-lifecycle/story-stl-files-for-approved-in-house-cases-plan.md`
  summary: For 10.7 (patient deletion): delete the patient's STL files too. They stay until the patient or the account is deleted (no job): 10.7 must delete each `stl.CaseStlFile` object of the patient's work orders through `storage.service.delete(obj, None, patient.code)` before the work orders go (account erasure already releases them by `owner`).
  evidence: User decision 2026-11-29 while planning 10.9: the files stay until the patient or the account is deleted, with no job.
