# 8.10 and 5.18 on staging: one server step and the pending checks (2026-12-01)

For an agent or a person with access to the staging host (as `debian`, or a user with sudo). Two stories are now merged and deployed by CI to **admindev**, **dev** and **dev-ae**, with mytp-core 0.42.0:
- **8.10 "Subscriptions on the admin site":** mytp-core#9, mytp-admin#53, mytreatplan.com#172.
- **5.18 "Live-subscription safeguards":** mytp-core#10, mytp-admin#54, mytreatplan.com#173.

Migrations ran on deploy: portal `subscriptions.0012` and `catalogue.0011`, admin `clients.0004` and `catalogue.0011`. There are no new timers and no `provision.sh` run.

**Source of truth:**
- Portal `deploy/README.md`: "Client record sync" and "Manual subscriptions on the admin site".
- Admin `README.md`: the 8.10 and 5.18 sections.
- Plans:
  - `epic-subscriptions/story-subscriptions-on-the-admin-site-plan.md`
  - `epic-catalogue/story-live-subscription-safeguards-on-the-admin-site-plan.md`

## 0. Check the deploys went through (read-only)

```sh
for s in dev dev-ae admindev; do cat /srv/mytp-$s/current/REVISION; done
# dev, dev-ae: 374dcf63ddd55235c34746a78b8303f038e51e3f or a newer master commit
# admindev:    3ef15ebe6a44e5c7e0cb0ce449581278effcbd1e or a newer master commit
for s in dev dev-ae; do
  sudo -u mytp-$s bash -c "cd /srv/mytp-$s/current && ./venv/bin/python manage.py showmigrations subscriptions catalogue | grep -E '0012_case_grant_manual_term|0011_subscription_sold_until'"
done   # both [X] on each site
```

If a REVISION is older, re-run the failed `deploy-staging` job in GitHub Actions. Do not deploy by hand.

## 1. Send every doctor's subscription to admindev (REQUIRED, once per portal)

8.10 added a `subscription` block to the `client.updated` event. Doctors only get it with their next change, so send it once for everyone:

```sh
for s in dev dev-ae; do
  cd /srv/mytp-$s/current && sudo -u mytp-$s ./venv/bin/python manage.py sync_clients --all
done
# each prints: "N client.updated, M client.erased, K skipped (not sent: staff or erased)"
```

- It is safe to repeat: every event is the full current state with a higher version.
- The events go out through each portal's worker within a minute or so.
- Until a doctor's event arrives, their client page on admindev says the region has not sent the subscription yet. If it still says so after a few minutes, check the worker (`journalctl -u mytp-dev-worker -n 50`) and admindev's refused events (admin `README.md`, "Refused events").

## 2. Data the checks need (on admindev, application data, not server setup)

- **A Commercial Manager staff user on admindev:** a Sysadmin creates or assigns it in the staff area. A Sysadmin can also do every check. The audit log list is Sysadmin-only.
- **A manual subscription "Ormco Premium":** the staging seed creates none. In admindev → Catalogue → Subscriptions, add one with these settings:
  - kind **manual**, tier **premium**;
  - country group of region **eu** (for example Spain's), active;
  - name "Ormco Premium", code e.g. `ORMCO-PREMIUM`;
  - optionally included cases for branded TPS (e.g. 2).

  Dev receives the snapshot within 5 minutes; check with `price_catalogue` on dev.
- **A paying Advanced test doctor on dev:** the quickest is the 8.5 path. The doctor buys Advanced upfront with a full-price voucher (e.g. amount 2000, created in admindev → Vouchers), which gives a paid standard record without Redsys.
  - Reset a test doctor first if needed: `cd /srv/mytp-dev/current && sudo -u mytp-dev ./venv/bin/python manage.py reset_to_basic <email>` (dev/dev-ae only; refuses staff accounts).
  - Read a doctor's record at any time: `sudo -u mytp-dev ./venv/bin/python manage.py doctor_subscription <email>`.

## 3. Checks for 8.10 (Subscriptions on the admin site)

Do them in this order with the paying Advanced test doctor.

1. **The client page.** On admindev, open Clients and find the doctor by exact email. The address is posted, never put in a URL.
   - Expected: the detail page shows name, region and the Subscription section: Advanced, its start and end dates, auto-renew on, included cases granted/used/left.
   - Without step 1 above it says "not sent yet".
2. **Assign Ormco Premium.** As the Commercial Manager:
   - Choose "Assign", pick "Ormco Premium" and leave the end date empty.
   - Tick "The doctor agreed to this change", go through the review page and enter the fresh code.
   - Expected on admindev: a success message. Within a minute or so the page shows Premium, manual, auto-renew off and today's start.
3. **Dev shows it at once.** On dev, signed in as the doctor:
   - the upgrade screen shows the manual note and no upgrade or downgrade buttons;
   - Premium products and discounts appear in a new cart;
   - the doctor received the email "Your MyTreatPlan subscription is now Ormco Premium" (EN or ES, in their language).

   `doctor_subscription <email>` shows tier premium, manual, auto_renew False, reason `manual_assigned`.
4. **Audit.** As Sysadmin, the audit log has the remote write: resource `subscription`, outcome applied, change `assign`, consent recorded.
5. **Refusals** (any order):
   - A Financial Manager or Clinical Manager sees the subscription but no buttons.
   - Not ticking consent sends nothing.
   - An end date in the past is a form error.
6. **End date.** Assign again with an end date (e.g. tomorrow):
   - the page shows it;
   - the day after that date, the 05:00 UTC `renewsubscriptions` job drops the doctor to Basic with the "subscription ended" email.

   To check sooner, assign with today's date and run the job tomorrow.
7. **End now.** "End now" on the manual record (consent and code again).
   - Expected: Basic at once, no email, an audit entry with change `end`.
   - "End now" is not offered on a standard record.

**Known limits:** assigning over a paid subscription ends it: its open renewal and month orders are cancelled and any refund is a staff decision (epic-sales-finance). The page shows what the region last sent, so it updates a moment after the write.

## 4. Checks for 5.18 (Live-subscription safeguards)

1. **"Sold until" reaches dev and stops sales.** In admindev → Catalogue → Subscriptions, edit a standard eu row that the test doctor does not hold (e.g. Premium monthly or upfront) and set "Sold until" to today.
   - Tomorrow, dev's upgrade screen no longer offers it. To see it the same day, set it on a row and check the next day.
   - A date in the past is refused with "The last day of sale cannot be in the past." Clearing the date is always allowed.
2. **Holders keep it, no renewal.** A doctor who holds a row past its date keeps it to their end date and is not renewed. They then drop to Basic through the existing "not sold" path. This is covered by tests; on dev it needs a held row and the passing of its end date, so it is optional.
3. **The warning on a held row.** Edit the products, discounts or a price of a row a dev doctor holds (after step 1 of section 1, so admindev knows the holders).
   - Expected: before saving, a warning names the number of doctors holding it, and a reason is required: Error, Force majeure, Fraud or Market-driven price update.
   - Without a reason nothing is saved. With one, the audit entry carries it.
   - Editing a row nobody holds shows no warning.
4. **Deactivate a held row.** The confirmation names the number of holders and says they keep it to the end of their commitment. Cancel it unless you mean it.
5. **Manual row past its date.** A manual row (e.g. Ormco Premium) with "Sold until" before today is no longer offered in the 8.10 assign form.

## 5. Report back

Tell the product owner which checks passed and paste anything unexpected (page text, `journalctl` lines, `doctor_subscription` output). Do not change data beyond the test doctor and the rows named above. Leave Ormco Premium in place for later checks.
