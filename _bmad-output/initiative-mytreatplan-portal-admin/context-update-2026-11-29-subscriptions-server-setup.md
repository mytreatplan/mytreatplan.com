# Server setup for the subscriptions lane (2026-11-29)

For an agent or a person with access to the staging host as `debian`. It lists every server-side step
that stories 8.5, 8.13, 8.6 and 8.7 need on **dev** and **dev-ae**, now that they are merged to master
(last: PR #161, d08212c). Nothing here touches **admindev**.

What already happens without you, on every merge to master (CI `deploy-staging`): the release is built
(CSS included), `migrate` runs (subscriptions migrations up to `0007_monthly_charge`), `compilemessages`
runs, and the gunicorn and worker services restart. So no step below is about migrations, translations or
static files.

Source of truth for every command: `deploy/README.md` ("Scheduled jobs", "Sentry (errors and scheduled
jobs)" step 5, and "Doctor subscriptions": "Included cases", "Annual renewals", "Monthly charges").

## 0. Check the deploys went through (read-only)

```sh
for s in dev dev-ae; do
  cat /srv/mytp-$s/current/REVISION          # d08212ce2ca4cb77fe20b28f4dfa82da6b873ab3 or a newer master commit
  sudo -u mytp-$s bash -c "cd /srv/mytp-$s/current && ./venv/bin/python manage.py showmigrations subscriptions | tail -3"
done                                           # [X] 0005_included_cases, [X] 0006_renewal, [X] 0007_monthly_charge
```

If REVISION is older than d08212c, re-run the failed `deploy-staging` job in GitHub Actions; do not
deploy by hand.

## 1. Give the product owner's own user sudo (one time, host-wide)

The product owner has a user on the host with sudo rights but no password, so `sudo` cannot be used.
As `debian` (passwordless sudo), do one of these for `<their-user>` (ask them which they prefer):

```sh
sudo passwd <their-user>                       # they choose a password at the prompt
```

or, without a password:

```sh
echo '<their-user> ALL=(ALL) NOPASSWD:ALL' | sudo tee /etc/sudoers.d/90-<their-user> \
  && sudo chmod 440 /etc/sudoers.d/90-<their-user> && sudo visudo -c   # visudo -c must say "parsed OK"
```

## 2. Install the new scheduled job `renewsubscriptions` (8.6, also runs 8.7) — REQUIRED

`deploy/jobs.conf` gained one line: `renewsubscriptions | renew_subscriptions | *-*-* 05:00:00 UTC`
(every site). A deploy does not install timers: `provision.sh` must run again for each portal site
(`release.sh` printed a warning about it).

From your own machine, with the merged master checked out:

```sh
ssh debian@<instance-ip> 'rm -rf ~/deploy'
scp -r deploy debian@<instance-ip>:~/deploy
```

Then on the host, as `debian`:

```sh
bash ~/deploy/provision.sh dev dev.mytpdso.com mytp-team < /dev/null
bash ~/deploy/provision.sh dev-ae dev-ae.mytpdso.com mytp-team < /dev/null
systemctl list-timers 'mytp-dev-job@renewsubscriptions*' 'mytp-dev-ae-job@renewsubscriptions*'   # both listed, next run 05:00 UTC
```

- Each run should end by reporting the new timer installed and nothing else changed.
- Staging has no `/api/` allowlist, so `API_PEER_IPS` is not needed. If a run stops with exit 2
  about an installed allowlist, stop and ask: do not pass `API_PEER_IPS=none` without the owner's say-so.
- Do not re-run admindev's `provision.sh`: its `jobs.conf` did not change.

## 3. Sentry cron monitors for the new job — REQUIRED

Nothing to create by hand: the first run creates the monitors `mytp-dev-renewsubscriptions` and
`mytp-dev-ae-renewsubscriptions`. Trigger that first run now instead of waiting for 05:00 UTC.
It is safe: it only acts on paid Advanced/Premium subscriptions that are due, and today there are none.

```sh
for s in dev dev-ae; do
  sudo systemctl start mytp-$s-job@renewsubscriptions
  sudo journalctl -u mytp-$s-job@renewsubscriptions -n 5 --no-pager
done
# renew_subscriptions: 0 reminder(s) queued; renewals: none; months: none; 0 dropped to Basic
```

Then in Sentry → Crons, for each of the two monitors: Edit → **Notify** devops@mytreatplan.com (failed,
missed and timed-out check-ins).

## 4. Backfill of included cases (8.13) — NOT NEEDED today

`grant_included_cases` only gives grants to subscriptions bought before 8.13 shipped. The owner confirmed
there were no subscription purchases on dev. If a dry run ever shows a non-zero count, run it for real:

```sh
cd /srv/mytp-dev/current && sudo -u mytp-dev ./venv/bin/python manage.py grant_included_cases --dry-run   # expected: 0 doctor(s)
```

## 5. Tools the owner will use for the checks (no setup; for reference)

- `reset_to_basic` puts a test doctor back on standard Basic so one account can repeat a purchase. It runs
  only where `SENTRY_ENVIRONMENT` is `dev` or `dev-ae`, refuses staff/superuser accounts, and leaves
  orders, payments and cards untouched:

  ```sh
  cd /srv/mytp-dev/current && sudo -u mytp-dev ./venv/bin/python manage.py reset_to_basic <doctor email or uid>
  ```

- `doctor_subscription <email or uid>` prints a doctor's record (read-only).
- `price_catalogue --voucher <CODE>` shows whether dev has received a voucher.
- Run the renewal job on demand: `sudo systemctl start mytp-dev-job@renewsubscriptions`.

## 6. Test vouchers on admindev (application data, not server setup)

For the 8.5/8.6 checks the owner needs subscription vouchers. They are created in admindev's **Vouchers**
area (not on the server), and dev receives them within 5 minutes. Each is single-use and applies to a
year paid upfront only. Suggested set (region eu, EUR, active, valid from today, no end date; client = the
test doctor or empty):

| For | Amount |
|---|---|
| 8.5 partial voucher on Advanced upfront | 100 |
| 8.5 voucher covering the whole price | 2000 |
| 8.6 "Renew now" with a voucher | 100 |

## 7. What is NOT on the server (so nobody looks for it)

- No settings.env change, no new secret, no new nginx rule, no new service, no new package.
- The Redsys public test terminal is already configured (7.11); 8.6/8.7 reuse it.
- Spanish texts of 8.6/8.7 still need a fluent review: that is a code change, not a server step.

## Done when

- [ ] Both sites run d08212c or newer, with subscriptions migrations up to `0007_monthly_charge`.
- [ ] The owner can `sudo` with their own user.
- [ ] `mytp-dev-job@renewsubscriptions` and `mytp-dev-ae-job@renewsubscriptions` timers are listed, have
      run once OK, and their Sentry monitors notify devops@mytreatplan.com.
- [ ] (Optional) The three test vouchers exist on admindev and dev shows them with `price_catalogue --voucher`.
