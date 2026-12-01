# Handoff: 8.10 and 5.18 merged and staged (2026-11-30)

For the next session after a `/clear`. Read this first. It supersedes `context-update-2026-11-30-8-9-8-14-done-next-8-10-5-18.md`, except for its standing delegations, which still apply.

## Standing delegations (unchanged)

- **Every story:**
  - `/bmad-build <ref>`, review lens `quick`.
  - Implementation by a Sonnet subagent. I read the diff, triage and run the full suites myself.
  - The user answers Open Questions; their answers plus a go-ahead count as plan approval.
- **Merging:** merge and stage every story built in the session: PR, merge when CI is green, then confirm deploy-staging. Use `gh api` REST only.
- **Docs-only changes:** push them straight to master.
- **Commit trailer:** `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` and `Claude-Session: https://claude.ai/code/session_01FQpV8RZjV4wGDa81fKvY4b`.

## Cross-repo release recipe (learned this session)

1. **Core:** merge the core PR first. Its CI tags `v<version>` on master by itself. Never push a local tag. If master took the version meanwhile (10.10 took 0.40.0), merge master in and bump.
2. **Re-vendor both sites from the GitHub tag:**
   `MYTP_CORE_REPO=https://github.com/mytreatplan/mytp-core.git scripts/vendor-mytp-core.sh vX.Y.Z`
   - The default repo URL is SSH, which does not work here.
   - The wheel differs from a local-tag build, because the build time is the tag commit's.
   - Version pins to update: admin `layout/tests/test_deploy.py` (a regex) and `interface/tests/test_vendored_core.py`; portal `integration/tests/test_vendored_core.py`.
3. **Merge order:** admin, then portal.
4. **Admin local tests need the CI environment** (`.github/workflows/ci.yml`):

   ```
   SECRET_KEY=ci-only-not-a-secret DEBUG=False SECURE_SSL_REDIRECT=False ALLOWED_HOSTS=localhost,127.0.0.1,testserver DATABASE_URL=postgres://mytp:mytp@localhost:5432/mytp_admin FIELD_ENCRYPTION_KEYS=test1:dGVzdC1vbmx5LWZpZWxkLWtleS1ub3Qtc2VjcmV0ISE= BLIND_INDEX_KEY=dGVzdC1vbmx5LWJsaW5kLWluZGV4LWtleS0zMmJ5dGU= ALLOW_FAKE_VERIFICATION=True
   ```
5. **Local clone fetch refspecs:** the local mytp-core and mytp-admin clones were set to fetch every branch. Their fetch refspec was master only, which made the Stop hook think new branches were unpushed.

## Done this session

- **8.10 "Subscriptions on the admin site": `built`, merged and staged.**
  - PRs: mytp-core#9 (0.41.0), mytp-admin#53, mytreatplan.com#172.
  - Plan: `epic-subscriptions/story-subscriptions-on-the-admin-site-plan.md`.
  - Decisions (user, 2026-11-30):
    - The admin site has a minimal client page, find by exact email.
    - A manual subscription ends a paid one at once (open orders cancelled, refunds are staff decisions).
    - A manual end date drops the doctor to Basic the next day, with the "ended" email.
    - Staff actions are "Assign" (which also replaces) and "End now".
    - A consent checkbox is required.
    - The doctor is emailed on assignment.
    - Saved-card removal is deferred.
    - Review: the `client.updated` subscription block is sent right after commit (`client_sync.emit_on_commit`), with no doctor-row lock in payment paths.
- **5.18 "Live-subscription safeguards": `built`, merged and staged.**
  - PRs: mytp-core#10 (0.42.0), mytp-admin#54, mytreatplan.com#173.
  - Plan: `epic-catalogue/story-live-subscription-safeguards-on-the-admin-site-plan.md`.
  - Decisions (user, 2026-11-30):
    - The holder count comes from 8.10's `ClientSubscription`.
    - A reason is required when products, discounts or prices change on a held row: Error, Force majeure, Fraud, Market-driven price update.
    - The deactivate confirmation names the holders.
    - `sold_until` cannot be back-dated.
  - Rejected low finding: the portal's sold check uses today, not a caller's `day`.

## Waiting on the user (server access)

The colleagues' runbook with every server step and check is `context-update-2026-12-01-8-10-5-18-server-steps-and-checks.md`. Point whoever has host access at it.

- **After the 8.10 deploy:** run `sync_clients --all` once on each portal (dev, dev-ae), so every doctor's subscription block reaches admindev. Until then the client page says the region has not sent it.
- **Dev checks owed:**
  - 8.10: a Commercial Manager assigns "Ormco Premium" to a paying Advanced doctor on admindev; dev shows it at once, hides the upgrade buttons, auto-renew is off; the client page and the audit log show it.
  - 5.18: `sold_until` = yesterday on a standard row, so dev stops offering it; editing a held row shows the warning and asks for the reason.
  - The older ones: 8.5–8.9, 8.13, 8.14, 7.11.
- **Spanish:** the 8.10 assignment email strings need a fluent read.
- **New ticket needed (bmad-ticket):** the doctor-side saved-card line and Remove (`deferred-work.md`, from 8.10).

## Next

The 8.x lane has two entries left, both now unblocked:
- 8.11 "Production checks for the EU go-live" (after 3 and 10). It writes the epic's production checks into epic-eu-golive.
- 8.12 "Refactor sweep" (after all the others).

10.x belongs to the colleague.

## Environment

- **Setup script:** still runs `scripts/web-setup.sh` from `/home/user` and fails. The user should change it to `cd mytreatplan.com && bash scripts/web-setup.sh`; until then, run it by hand.
- **PostgreSQL:** `service postgresql start`. Roles and databases `mytreatplan` and `mytp_admin` exist (user `mytp`/`mytp`).
