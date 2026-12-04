# Staging: server setup and deploys

Every push to `master` that passes CI is deployed to **https://dev.mytpdso.com**, the
staging host's `dev` site, and to **https://dev-ae.mytpdso.com**, the `dev-ae` site (the
same build with `REGION=ae`), by the `deploy-staging` job in `.github/workflows/ci.yml`
(one matrix leg per site). The sites sit behind a team password (basic auth) and send `X-Robots-Tag: noindex, nofollow`.

The staging host runs several **sites** side by side (`dev`, `dev-ae` and `admindev`,
the admin repo's site; architecture AD-12), each with its own user, home, units, timers,
Nginx site and database. This file uses `dev`; for another site replace `dev` in every
name (see [Sites on the staging host](#sites-on-the-staging-host)).

| What | Where |
|------|-------|
| Server | `mytp-staging-1` (OVHcloud GRA11, b2-7, Debian 13, Python 3.13), login user `debian` |
| Site | `dev` (`SITE=dev` in its `settings.env`) |
| App user | `mytp-dev` (no password; SSH with the deploy key only) |
| Releases | `/srv/mytp-dev/releases/<git-sha>/` (each with its own `venv/` and `static_root/`) |
| Live release | `/srv/mytp-dev/current` → one of the releases |
| Settings | `/srv/mytp-dev/shared/settings.env` (mode 600), linked into every release |
| DB CA | `/srv/mytp-dev/shared/db-ca.pem` |
| App service | `mytp-dev-gunicorn.service` on socket `/run/mytp-dev-gunicorn.sock` (`mytp-dev-gunicorn.socket`) |
| Web server | Nginx, `/etc/nginx/sites-available/mytp-dev.conf`, password file `/etc/nginx/mytp-dev.htpasswd` |
| Deploy rights | `/etc/sudoers.d/mytp-dev-deploy`: `mytp-dev` may only restart `mytp-dev-gunicorn` and stop or restart `mytp-dev-worker` |
| Release command | `/usr/local/bin/mytp-release <site> <sha> <tarball>` (host-wide, from `release.sh`) |
| Certificate | Let's Encrypt via certbot; renewed by `certbot.timer` |
| Firewall | ufw: 22, 80, 443 only |
| Scheduled jobs | `mytp-dev-job@<name>.timer` → `mytp-dev-job@<name>.service`, one per line of `jobs.conf` |
| Background tasks | `mytp-dev-worker.service` (`manage.py db_worker`, django-tasks-db); heartbeat on Sentry monitor `mytp-dev-worker` ("Background tasks"); `mytp-dev-scan-worker.service` for the virus scans only, stopped and started with it ("Scanning") |
| Health URL | `https://<site>.mytpdso.com/healthz` (no password), one UptimeRobot monitor per site (dev, dev-ae, admindev) |
| Object storage | doctors' files in the region's bucket (`mytp-dev-files`, GRA), `STORAGE_*` in `shared/settings.env`; `storage_bucket --apply/--inspect`; the doctor's profile photo on "My details" ("Object storage" -> "Profile photo"); every upload virus-scanned by ClamAV (host-wide `clamav-daemon`, `clamav-freshclam`; `STORAGE_CLAMD_SOCKET`) before it can be downloaded ("Scanning") |
| Off-region backups | nightly `backupdb` job → Object Storage SBG under `staging-<site>/` (`age`-encrypted); weekly `restoretest` job on the server; manual restore test: `restore-db.sh` |
| Field keys | KMS-wrapped: `FIELD_KMS_KEYS`, `BLIND_INDEX_KMS_KEY` in `shared/settings.env` (`FIELD_KEY_PROVIDER=accounts.crypto.KMSKeyProvider`); password manager: key ids and wrapped values, never plain keys (step 12, "Keys (KMS)") |
| Keys (KMS) | OVHcloud KMS (France), staging service key; access certificate in `/srv/mytp-dev/shared/kms-client.*`; daily `kmscheck` job |
| Signup and login codes | Twilio Verify (email via SendGrid, WhatsApp, SMS); credentials in `shared/settings.env` ("Twilio Verify") |
| Geo-IP | DB-IP Lite country database `/srv/mytp-dev/shared/geoip/dbip-country-lite.mmdb` (CC BY 4.0), monthly `geoipupdate` job ("Geo-IP database") |
| Interface with the admin site | signed `/api/v1/` (no password), `INTERFACE_*` in `shared/settings.env`, `manage.py ping_peer admindev`, call log kept 90 days; outbox of events to the admin site, `dispatchoutbox` job every minute; configuration snapshot pulled from it, `pullconfig` job every 5 minutes, `show_config`; `checkinterface` job every 5 minutes, one Sentry warning per outage of either; the catalogue it carries, `price_catalogue`; the country map it carries ("Interface with the admin site", "Interface alerts", "Outbox", "Configuration snapshot", "Catalogue", "Country map") |
| Payment webhooks | `/payments/webhook/<gateway>/` (no password: signed by the gateway, checked by Django; 64 KB), Redsys settings `REDSYS_*` in `shared/settings.env` ("Payment webhooks"; the repo README "Payments: Redsys") |
| Doctor subscriptions | one record per doctor (Basic from signup; migration `subscriptions.0002` for existing doctors), `assign_basic` after a deploy, `grant_included_cases` once after the included-cases deploy, `doctor_subscription` to read one ("Doctor subscriptions") |
| Errors and job alerts | Sentry (EU region), one environment per site (`dev`, `dev-ae`, `admindev`), alerts to devops@mytreatplan.com |

Files in this folder:

- `provision.sh <site> <domain> <htpasswd-user>`: idempotent setup of one site. Host-wide:
  packages, SSH hardening, firewall, certificate renewal and the release command.
  Per site: user and directories, systemd units (Gunicorn and the task worker), scheduled
  job timers, sudoers, basic auth, Nginx, certificate.
- `release.sh`: installs one release of one site; `provision.sh` installs it as
  `/usr/local/bin/mytp-release`, which CI runs.
- `jobs.conf`: the scheduled jobs (name, `manage.py` command, schedule).
- `run-job.sh <site> <name>`: runs one job in the site's live release (started by
  `mytp-<site>-job@.service`).
- `restore-db.sh`: the manual restore test for the off-region backups (run on a team Mac;
  the weekly automatic one is `manage.py restoretest` on the server).
- `nginx/site.conf.template`, `systemd/*.template`, `sudoers/deploy.template`: rendered
  per site by `provision.sh` (`__SITE__` becomes the site name).
- `staging.env.example`: template for `shared/settings.env` (written for `dev`).

## First-time setup (human steps)

Never put secrets, keys or the password file in the repo.

### 1. DNS

Create an A record `dev.mytpdso.com` → the instance's public IPv4. Wait until
`dig +short dev.mytpdso.com` returns it (step 3 only requests the certificate once it does).

### 2. Database (OVHcloud Managed PostgreSQL, GRA11)

1. Create the service, a database `mytreatplan` and a user for the app.
2. Add the instance's public IPv4 to the service's IP allowlist.
3. Download the service CA certificate. After step 3 has created `/srv/mytp-dev/shared`, copy it
   to the server:

   ```sh
   scp ca.pem debian@<instance-ip>:/tmp/db-ca.pem
   ssh debian@<instance-ip> 'sudo install -m 640 -o mytp-dev -g mytp-dev /tmp/db-ca.pem /srv/mytp-dev/shared/db-ca.pem && rm /tmp/db-ca.pem'
   ```

### 3. Provision the server

```sh
scp -r deploy debian@<instance-ip>:~/
ssh debian@<instance-ip>
CERTBOT_EMAIL=<ops-address> bash ~/deploy/provision.sh dev dev.mytpdso.com <htpasswd-user>
```

It asks for the basic auth password (not echoed). `CERTBOT_EMAIL` is optional (expiry
notices). Running it again must end with **"No changes."**; if DNS was not ready, it skips
the certificate with a warning, so fix DNS and run it again.

Make sure you can still log in as `debian` with your key in a second terminal before
closing the first one: the script turns off SSH passwords and root login.

### 4. Settings

```sh
sudo install -m 600 -o mytp-dev -g mytp-dev ~/deploy/staging.env.example /srv/mytp-dev/shared/settings.env
sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env
```

Keep `SITE=dev` (the release command refuses a `settings.env` whose `SITE` is not the
site it deploys). Fill in `SECRET_KEY` (e.g. `python3 -c "import secrets; print(secrets.token_urlsafe(50))"`)
and `DATABASE_URL` (from step 2), and `SENTRY_DSN` once step 8 gives you one (empty
leaves Sentry off). Leave the other values as they are.

### 5. Deploy key and host key

On your machine:

```sh
ssh-keygen -t ed25519 -N '' -C 'github-actions deploy-staging' -f ./mytp_deploy_staging
```

Add the public half to `mytp-dev`'s keys on the server:

```sh
cat mytp_deploy_staging.pub | ssh debian@<instance-ip> 'sudo tee -a /srv/mytp-dev/.ssh/authorized_keys >/dev/null'
```

The key belongs to `mytp-dev` only. Then get the host key
**from a trusted network path** and compare its fingerprint with the one in the OVHcloud
console or `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the server:

```sh
ssh-keyscan -t ed25519 <instance-ip> > staging_known_hosts
ssh-keygen -lf staging_known_hosts
```

Test: `ssh -i ./mytp_deploy_staging -o UserKnownHostsFile=./staging_known_hosts mytp-dev@<instance-ip> true`.

### 6. GitHub environment

Repository → Settings → Environments → New environment `staging` (optionally restrict
deployments to the `master` branch). Add three environment secrets:

| Secret | Value |
|--------|-------|
| `STAGING_HOST` | the instance's IPv4 (the same name/IP used in `ssh-keyscan`) |
| `STAGING_SSH_KEY` | contents of `mytp_deploy_staging` (private key) |
| `STAGING_KNOWN_HOSTS` | contents of `staging_known_hosts` |

Then delete the local private key copy (`mytp_deploy_staging`); a new one can be made at any time.

`STAGING_SSH_KEY` is dev's key. Each other portal site has its own key and secret, picked
by its matrix leg in `deploy-staging` (`STAGING_SSH_KEY_DEV_AE` for dev-ae, see
[Add dev-ae](#add-dev-ae)).

### 7. First deploy and checks

Push (merge) to `master`. When the `deploy-staging` job is green:

```sh
curl -sI https://dev.mytpdso.com/en/                    # 401 (no password)
curl -sI -u <user> https://dev.mytpdso.com/en/          # 200, has X-Robots-Tag: noindex, nofollow
curl -sI http://dev.mytpdso.com/x                       # 301 to https://dev.mytpdso.com/x
curl -sI http://dev.mytpdso.com/.well-known/acme-challenge/test  # 404, not 401
```

Open the site in a browser: valid certificate, password prompt, pages render with styles.

```sh
curl -s https://dev.mytpdso.com/healthz                  # ok, site: dev, region: eu (no password needed)
```

### 8. Sentry (errors and scheduled jobs)

1. In Sentry, use (or create) an organisation whose **data storage region is EU**
   (Germany). The region is chosen when the organisation is created and cannot change.
2. Create a project: platform **Django**, name `mytreatplan`. Copy its DSN from Project
   Settings → Client Keys. It must point at `*.de.sentry.io`
   (`https://<key>@o<org>.ingest.de.sentry.io/<project>`).
3. Project Settings → Security & Privacy: turn on **Data Scrubber** and
   **Prevent Storing of IP Addresses** (the app already strips personal data before
   sending; this is a second layer).
4. Alerts → Create Alert → Issues, with the conditions "A new issue is created" **or**
   "The issue changes state from resolved to unresolved" (a regression), environment
   **All Environments** (each site reports to its own: `dev`, `dev-ae`, `admindev`; see
   "Per-site backups, restore test and monitoring") → send an email to
   **devops@mytreatplan.com**. Add the address as a team member or use
   Settings → Notifications so it can receive mail.
5. Crons: nothing to create by hand. The first run of each job creates its monitor
   (`mytp-<site>-<name>`, e.g. `mytp-dev-clearsessions`, schedule taken from `jobs.conf`, 30 min margin, 60 min max
   runtime). After the first run, open Crons → the monitor → Edit and set
   **Notify** to devops@mytreatplan.com (failed, missed and timed-out check-ins).
6. On the server, put the DSN in `/srv/mytp-dev/shared/settings.env`:

   ```sh
   sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env   # SENTRY_DSN=https://...ingest.de.sentry.io/...
   sudo systemctl restart mytp-dev-gunicorn mytp-dev-worker
   ```

   `SENTRY_ENVIRONMENT=dev` is already there (the site's name; `dev-ae` and `admindev` on
   theirs). The release is the git SHA (each release's `REVISION` file, written by
   `release.sh`).
7. Check: force an error and see it arrive (no personal data) and the email go out:

   ```sh
   cd /srv/mytp-dev/current
   sudo -u mytp-dev ./venv/bin/python manage.py shell -c "import sentry_sdk
   try:
       1 / 0
   except ZeroDivisionError:
       sentry_sdk.capture_exception()
   sentry_sdk.flush()"
   ```

   Then check the jobs (after `provision.sh` has installed the timers):

   ```sh
   sudo systemctl start mytp-dev-job@clearsessions          # Sentry Crons: ok check-in
   # A failing run (unreachable database; the env var beats settings.env):
   sudo -u mytp-dev DATABASE_URL=postgres://x@127.0.0.1:1/x ./venv/bin/python manage.py runjob clearsessions
   ```

   The second command exits non-zero and Sentry records an error check-in plus an issue;
   devops@mytreatplan.com gets the alert. The next scheduled run turns the monitor ok again.

   The retention jobs (signup entry 10) are `purgepending` (hourly at :15, `manage.py
   purge_pending_signups`: deletes signups left unfinished for 24 h, ends their event
   log attempts as `timeout`, deletes expired cache rows) and `eventlogretention` (daily
   at 03:45 UTC, `manage.py eventlog_retention`: clears the event log's personal values
   30 days after an attempt ends, deletes attempts 2 years after they end; login and
   page records (epic-login entry 8) are never anonymized, keep their IP and User-Agent,
   and are deleted 5 calendar years after they end, also after their account is purged).
   On a server provisioned before them, run `provision.sh` again (see
   [Scheduled jobs](#scheduled-jobs)) to install their timers, then check:

   ```sh
   systemctl list-timers 'mytp-dev-job@*'                # lists purgepending and eventlogretention
   sudo systemctl start mytp-dev-job@purgepending        # Sentry Crons: mytp-dev-purgepending ok
   sudo systemctl start mytp-dev-job@eventlogretention   # Sentry Crons: mytp-dev-eventlogretention ok
   sudo journalctl -u mytp-dev-job@purgepending -n 20    # counts only, no personal values
   sudo journalctl -u mytp-dev-job@eventlogretention -n 20
   ```

   Then set both monitors' notifications in Sentry → Crons (step 8.5).

Personal data never goes to Sentry: `mytp_core.sentry` (the mytp-core package) sets
`send_default_pii=False`, sends no request bodies or local variables, and in
`before_send` strips cookies, headers, query strings, user email and IP, redacts emails,
IPs and phone numbers in messages and data, and replaces the values of named sensitive
fields (password, token, key, email, phone, name, patient, address, iban, ...) in extra
data, contexts, tags and breadcrumbs. The `signup.verification` logger never reaches
Sentry (`MYTP_SENTRY_IGNORED_LOGGERS` in settings). Locally and in CI `SENTRY_DSN` is unset, so nothing is sent.

### 9. UptimeRobot

1. Create the UptimeRobot account with **devops@mytreatplan.com** (or add it as an alert
   contact) and confirm the address from the email it sends; keep the login in the team
   password manager.
2. New monitor: type **HTTP(s)** (not Ping or Port: those stay green when only Gunicorn is
   down), URL `https://dev.mytpdso.com/healthz`, interval 5 min, alert contact
   devops@mytreatplan.com. Optionally a **Keyword** monitor for `ok`. Wait until it shows Up.
   Each site has its own monitor, the same way: `https://dev-ae.mytpdso.com/healthz` and
   `https://admindev.mytpdso.com/healthz` (epic-platform entry 13).
3. Check: `sudo systemctl stop mytp-dev-gunicorn.service mytp-dev-gunicorn.socket`, then confirm
   from your machine that `curl -s -o /dev/null -w '%{http_code}\n'
   https://dev.mytpdso.com/healthz` prints `502`. Keep it stopped for **at least 10
   minutes** (two check intervals plus UptimeRobot's re-check) until the down alert
   arrives; then `sudo systemctl start mytp-dev-gunicorn.socket` (the service starts on the
   next request) → an up alert. Staging is unavailable to the team meanwhile.

`/healthz` answers `ok` and `site: <site>` (200) when the app can run `SELECT 1` on the
database, else `unavailable` (503); the first line is always `ok` or `unavailable`. It reveals nothing else, and is the only path without the password.

### 10. Off-region backups

Two layers: OVHcloud's managed backups (same region as the database, GRA) and a nightly
encrypted `pg_dump` to Object Storage in **SBG** (`manage.py backupdb`). See
[Backups and restore](#backups-and-restore) for how they work.

1. **Managed backups.** OVHcloud Control Panel → Public Cloud → Databases → the
   PostgreSQL service → *Backups*: check that daily backups are listed, and note the
   retention and the backup location shown for the plan. Write both in the table under
   "Backups and restore" (they depend on the plan; nothing here changes them).
2. **Admin S3 user and bucket.** Public Cloud → Users & Roles → add a user, e.g.
   `mytp-backup-admin` (role *ObjectStore operator*); Object Storage → *S3 users* →
   generate its S3 credentials and keep them in the team password manager (they set the
   lifecycle rule; never put them on the server). Then Object Storage → *Create object
   container*: S3 API, region **SBG** (Strasbourg), private, name e.g.
   `mytp-backups-staging`, and **link `mytp-backup-admin` as its owner** in the wizard.
   Only the bucket owner can set its lifecycle rule: with another user linked, step 3
   fails with `AccessDenied` even under an `s3:*` policy. Copy the S3 endpoint
   (e.g. `https://s3.sbg.io.cloud.ovh.net`) and region (`sbg`).
3. **Retention: 30 daily dumps.** Add a lifecycle rule that expires objects after 30
   days. Each site has its own prefix, `staging-<site>/`, and its own rule (the rules
   for all three staging sites are in "Per-site backups, restore test and monitoring";
   the one below is the first one, from before the per-site prefixes). In your own terminal (keys never pasted into chats or tickets), with the admin
   user's keys in `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (never the server's user):

   ```sh
   export AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
   aws --endpoint-url https://s3.sbg.io.cloud.ovh.net --region sbg s3api put-bucket-lifecycle-configuration \
       --bucket mytp-backups-staging --lifecycle-configuration '{"Rules": [{
         "ID": "expire-dumps-30d", "Status": "Enabled", "Filter": {"Prefix": "staging/"},
         "Expiration": {"Days": 30},
         "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 2}}]}'
   aws --endpoint-url https://s3.sbg.io.cloud.ovh.net --region sbg s3api get-bucket-lifecycle-configuration \
       --bucket mytp-backups-staging
   ```

   **If SBG refuses the rule or does not support expiration, stop here and raise it with
   the team** before going on: `backupdb` never deletes, so without the rule the bucket
   grows forever, and the server's key must not get delete rights to work around it.
4. **S3 user for the server (write and read, no delete).** Public Cloud → Users & Roles →
   add a user (role *ObjectStore operator*), then Object Storage → *S3 users* → generate
   its S3 credentials and *import* this policy (replace the bucket name):

   ```json
   {
     "Statement": [{
       "Sid": "BackupWriteReadNoDelete",
       "Effect": "Allow",
       "Action": [
         "s3:PutObject", "s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation",
         "s3:ListBucketMultipartUploads", "s3:ListMultipartUploadParts",
         "s3:AbortMultipartUpload"
       ],
       "Resource": ["arn:aws:s3:::mytp-backups-staging", "arn:aws:s3:::mytp-backups-staging/*"]
     }]
   }
   ```

   No `s3:DeleteObject`. This does not make old dumps safe from the server: `s3:PutObject`
   can still overwrite an existing object. Bucket versioning or object lock would close
   that; decide on it for production (story 1.12). Keep the access and secret key in the team password manager
   (they go on the server in step 6). Restore tests may use the same keys from the
   password manager, or a separate read-only user.
5. **Encryption key (age).** On a team Mac (`brew install age`):

   ```sh
   age-keygen -o mytp-backup-staging.key     # prints "Public key: age1..."
   ```

   Store the **whole file** (it holds the private identity) in the team password manager
   as "MyTreatplan staging backup key (age)", then delete the local file
   (`rm mytp-backup-staging.key`). The private key never goes to the server: without it no
   dump can be read, and if it is lost every dump is useless, so check the password
   manager entry before deleting the file. The `age1...` public key is
   `BACKUP_AGE_RECIPIENT`.
6. **Settings and provision.** On the server, fill in the `BACKUP_*` keys in
   `/srv/mytp-dev/shared/settings.env` (see `deploy/staging.env.example`). One `KEY=value`
   per line with **no comment after the value**: the settings loader keeps a trailing
   `# ...` as part of the value, and the upload then fails (`S3UploadFailedError`).

   ```sh
   sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env
   ```

   Then, from a copy of the merged `deploy/`, re-run
   `bash ~/deploy/provision.sh dev dev.mytpdso.com <htpasswd-user>`: it installs
   the PostgreSQL client tools (`postgresql-client-18`, see
   [PostgreSQL client tools](#postgresql-client-tools)) and `age`, creates
   `/srv/mytp-dev/shared/backup-tmp` (0700, `mytp-dev`) and the
   `mytp-dev-job@backupdb.timer` (02:30 UTC). Check `pg_dump --version` says 18: at least
   the major version of every site's database service (dev and dev-ae: 17, admindev: 18);
   `backupdb` refuses a client older than its server.
7. **First backup by hand.**

   ```sh
   sudo systemctl start mytp-dev-job@backupdb           # waits until it finishes
   sudo journalctl -u mytp-dev-job@backupdb -n 20       # "backupdb: uploaded staging-dev/mytreatplan-...dump.age"
   ```

   The object appears in the SBG container. Downloaded, it starts with
   `age-encryption.org/v1` and is unreadable without the key. In Sentry, Crons now has
   `mytp-dev-backupdb` with an ok check-in: set its **Notify** to
   devops@mytreatplan.com (step 8.5).
8. **Alert check.** A run with wrong bucket credentials must fail and alert (the env var
   beats `settings.env`):

   ```sh
   cd /srv/mytp-dev/current
   sudo -u mytp-dev BACKUP_S3_SECRET_KEY=wrong ./venv/bin/python manage.py runjob backupdb
   ```

   It exits non-zero; Sentry shows an error check-in and an issue (without the keys), and
   devops@mytreatplan.com gets the alert. The next nightly run turns the monitor ok again.
9. **First restore test**: follow "Restore test" under
   [Backups and restore](#backups-and-restore) and record it. The weekly automatic
   restore test on the server needs its own setup: "Per-site backups, restore test and
   monitoring".

### 11. KMS (OVHcloud Key Management Service)

Field encryption (signup, story 2.12) wraps its data keys with a **service key** in an
OVHcloud KMS domain in France. This step creates the domain and the staging key, gives
only this server an access certificate for it, and proves the server can use it with
`manage.py kmscheck`. See [Keys (KMS)](#keys-kms) for how it works, renewal and rotation.

1. **KMS domain.** OVHcloud Control Panel → *Identity, Security & Operations* → *Key
   Management Service* → order a KMS in region **GRA** (`eu-west-gra`, Gravelines, the
   same region as the server and database). On the domain's *General information* tab,
   copy the **domain id** (`okmsId`, a UUID), check the **REST endpoint** is
   `https://eu-west-gra.okms.ovh.net`, and copy the domain's **URN** (for the policy in
   step 4).
2. **Staging service key.** In the domain → *Encryption keys* → generate a key: name
   `mytp-staging`, type **`oct`** (symmetric), size **256**, operations **wrapKey**,
   **unwrapKey**, **encrypt** and **decrypt**, protection level **`SOFTWARE`**
   (production, story 1.12, may choose `HSM`). Creating and unwrapping data keys needs
   `wrapKey`/`unwrapKey`: a key with only `encrypt`/`decrypt` makes `kmscheck` fail at
   `generate` with HTTP 400, and a key's operations cannot be changed later (replace the
   key while nothing uses it). `encrypt`/`decrypt` are for re-wrapping during rotation. Copy its **key id** (a UUID). Never delete or deactivate it
   from here on without following "Rotate the service key".
3. **Server identity and access certificate.** IAM is at account level, not in the
   Public Cloud project (its *Users & Roles* is something else): account menu (top
   right) → *Identity and Access Management (IAM)* → *Identities* (or *My account* →
   *Users management*) → add a local user `mytp-kms-staging` (no console login needed; it is
   only the certificate's identity). Then create the private key and a CSR **on the
   server**, so the key is born there:

   ```sh
   sudo -u mytp-dev sh -c 'umask 077 && openssl req -new -newkey rsa:3072 -nodes \
       -subj "/CN=mytp-kms-staging" \
       -keyout /srv/mytp-dev/shared/kms-client.key -out /srv/mytp-dev/shared/kms-client.csr'
   sudo cat /srv/mytp-dev/shared/kms-client.csr
   ```

   In the KMS domain → *Generate an access certificate*: validity **365 days** (or the
   maximum offered), paste the CSR, and link **only** the identity `mytp-kms-staging`
   (never the account's root identity: it would bypass the IAM policy). Download the
   certificate (PEM) and copy it to the server:

   ```sh
   scp kms-client.crt debian@<instance-ip>:/tmp/kms-client.crt
   ssh debian@<instance-ip> 'sudo install -m 600 -o mytp-dev -g mytp-dev /tmp/kms-client.crt /srv/mytp-dev/shared/kms-client.crt && rm /tmp/kms-client.crt && sudo rm /srv/mytp-dev/shared/kms-client.csr'
   ```

   **No backup copy of the private key:** it is created on the server and never leaves
   it (not to a laptop, the password manager, chats or tickets). If it is lost, for
   example when the server is rebuilt, issue a new certificate ("Renew the access
   certificate" below); the data stays readable, because what protects it is the service
   key inside the KMS. In the team password manager, keep only a reference entry
   "MyTreatplan staging KMS" with the expiry date, domain id, endpoint and key id (none
   of them secret). Delete any local copy of the certificate. The credential files live
   only in `/srv/mytp-dev/shared/` (owner `mytp-dev`, mode 600), never in the repo.
4. **IAM policy.** *Identity, Security & Operations* → *Policies*
   (https://www.ovh.com/manager/#/iam/policy) → *Create a policy*
   `mytp-kms-staging-datakeys`: identity `mytp-kms-staging`; product type **Key
   Management Service** first (the resource list is filtered by it, and a policy without
   a resource grants nothing: the KMS then answers "Domain was not found or no actions
   have been granted for your identity"); resource: **this KMS domain only**
   (`urn:v1:eu:resource:okms:<domain id>`); actions **only**, typed in by hand with
   "Authorise all actions" off:

   - `okms:apikms:serviceKey/get`
   - `okms:apikms:serviceKey/dataKey/create`
   - `okms:apikms:serviceKey/dataKey/decrypt`

   Nothing that creates, updates, imports, activates, deactivates or deletes keys, and
   no `okms:apiovh:*` actions. The server can then make and unwrap data keys but cannot
   manage keys.
5. **Settings.** Fill in the `KMS_*` keys in `/srv/mytp-dev/shared/settings.env` (see
   `deploy/staging.env.example`; no comment after a value):

   ```sh
   sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env
   # KMS_ENDPOINT=https://eu-west-gra.okms.ovh.net
   # KMS_OKMS_ID=<domain id>
   # KMS_SERVICE_KEY_ID=<key id>
   # KMS_CLIENT_CERT=/srv/mytp-dev/shared/kms-client.crt
   # KMS_CLIENT_KEY=/srv/mytp-dev/shared/kms-client.key
   # KMS_CA_FILE stays empty (system CAs):
   # KMS_CA_FILE=
   sudo ls -l /srv/mytp-dev/shared/kms-client.*     # -rw------- mytp-dev mytp-dev, both files
   ```

6. **Check by hand.**

   ```sh
   cd /srv/mytp-dev/current
   sudo -u mytp-dev ./venv/bin/python manage.py kmscheck
   # kmscheck: client certificate expires 2027-10-.. ..:.. UTC (364 days)
   # kmscheck: service key <key id> state active
   # kmscheck: round trip ok
   ```

   A failure names its step: `settings` (a key is missing or a file unreadable/not
   600), `cert` (expiry unreadable), `connect` (DNS, TLS, timeout), `auth` (the
   certificate or key could not be loaded, the KMS refused the certificate in the TLS
   handshake, or HTTP 401/403: check the identity and the IAM policy),
   `get`/`generate`/`unwrap` (HTTP status, e.g. 404 unknown key, 400 deactivated key),
   `mismatch`.
7. **Daily job.** From a copy of the merged `deploy/`, re-run
   `bash ~/deploy/provision.sh dev dev.mytpdso.com <htpasswd-user>`; it installs
   `mytp-dev-job@kmscheck.timer` (04:00 UTC). Then:

   ```sh
   systemctl list-timers 'mytp-dev-job@*'          # lists kmscheck
   sudo systemctl start mytp-dev-job@kmscheck      # Sentry Crons: mytp-dev-kmscheck ok
   ```

   Set the monitor's **Notify** to devops@mytreatplan.com (step 8.5).

### 12. Field encryption keys (before merging story 2.2)

From story 2.2 the app encrypts personal fields (the users' email and names, the pending
registrations' email) with AES-256-GCM, and finds emails through a blind index
(HMAC-SHA256). It needs two keys in `/srv/mytp-dev/shared/settings.env`:

- `FIELD_ENCRYPTION_KEYS`: `<key_id>:<base64 32-byte key>` entries, comma-separated. The
  first encrypts; the others only decrypt (during a rotation).
- `BLIND_INDEX_KEY`: its own base64 32-byte key.

Do this **before the merge**: the deploy runs `migrate`, which refuses to run without
valid keys (check errors `mytp_core.E001` / `mytp_core.E002`, naming the setting), and
whose data migration encrypts the existing users and pending registrations in place. A
deploy without the keys fails at `migrate` and the previous release stays live.

**Steps 1–2 below are the plain-key setup: staging before story 2.12, and the plain keys'
transition role during "Move to the KMS provider" only.** They are not the normal setup
any more. A new environment (production, story 1.12) never gets plain keys: after step 11
it starts directly with KMS keys, generated with `manage.py generate_kms_field_key` as in
"Move to the KMS provider" step 1 (with nothing to re-encrypt, steps 2, 4 and 5 there do
not apply).

1. **Generate the keys on the server**, straight into the settings file, so they never
   show on a screen, a laptop or a chat (the release before 2.2 has no
   `generate_field_keys` yet; this is the same thing):

   ```sh
   sudo -u mytp-dev sh -c 'umask 077
   k() { python3 -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"; }
   printf "FIELD_ENCRYPTION_KEYS=k%s:%s\nBLIND_INDEX_KEY=%s\n" "$(date -u +%Y%m%dT%H%M)" "$(k)" "$(k)" \
       >> /srv/mytp-dev/shared/settings.env'
   sudo grep -c -E '^(FIELD_ENCRYPTION_KEYS|BLIND_INDEX_KEY)=.' /srv/mytp-dev/shared/settings.env   # 2
   sudo ls -l /srv/mytp-dev/shared/settings.env                                                    # -rw------- mytp-dev mytp-dev
   ```

   If the file already has empty `FIELD_ENCRYPTION_KEYS=` / `BLIND_INDEX_KEY=` lines, delete
   them (`sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env`). Once 2.2 is live,
   `manage.py generate_field_keys` prints new keys the same way (to the terminal only).
2. **Copy them to the team password manager**, entry **"MyTreatplan staging field keys"**:
   open the file with `sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env`, copy the two
   lines into the entry, add the date and the key id (`k<UTC date>T<time>`, e.g. `k20261013T0812`), close without saving.
   Nowhere else: not the repo, a ticket, a chat, Sentry or a local file. Record that it
   was done in the pull request ("field keys in the password manager, <date>, <who>").
3. **Merge**, let the deploy run, then check:

   ```sh
   cd /srv/mytp-dev/current
   sudo -u mytp-dev ./venv/bin/python manage.py check                 # no issues
   sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from accounts.models import User; print(User.objects.by_email('<staging user email>').exists())"   # True
   ```

**Rolling back past 2.2 needs the migrations reversed first.** Once `migrate` has run
accounts 0003–0005 and signup 0002–0004, a pre-2.2 release reads ciphertext as emails and
names and cannot create users (it does not set `email_index`). This includes
`release.sh`'s automatic rollback after a failed health check. To go back, keep the keys
set and, **from the 2.2 release** (it has the reverse migrations), decrypt first, then
switch:

```sh
cd /srv/mytp-dev/releases/<2.2 sha>
sudo -u mytp-dev ./venv/bin/python manage.py migrate accounts 0002
sudo -u mytp-dev ./venv/bin/python manage.py migrate signup 0001
# then point `current` at the older release and restart (see "Rollback")
```

If an automatic rollback already switched back, run the same two commands from the 2.2
release directory right away.

**Losing a key makes the data unreadable.** AES-256-GCM has no back door: without the
`FIELD_ENCRYPTION_KEYS` entry a value was encrypted with, nobody (us included) can read
that value again, and a lost key cannot be reissued. Without `BLIND_INDEX_KEY` no one can
log in or be found by email until every index is recomputed (which needs the encryption
key). With the plain keys, the password manager copy is their only backup; with the KMS
provider (below) what protects the data is the KMS service key ("Keys (KMS)",
"Disaster recovery").

**Backups need the same keys.** The nightly `backupdb` dumps (and OVHcloud's managed
backups) hold the ciphertext, not the plaintext. A restored database is readable only with
the `FIELD_ENCRYPTION_KEYS` entries its values were encrypted with, and logins work only
with the same `BLIND_INDEX_KEY`. So a key stays in the password manager for as long as any
backup encrypted with it may be restored (30 days of dumps after a rotation), and a
restore needs the keys as they were when the dump was taken.

**Rotate the encryption key** (e.g. yearly, or at once if a key may have leaked):

1. `cd /srv/mytp-dev/current && sudo -u mytp-dev ./venv/bin/python manage.py generate_field_keys --rotate`
   prints one new entry. Put it **first** in `FIELD_ENCRYPTION_KEYS`, keeping the current
   entries after it (comma-separated, no spaces), and add it to the password manager entry.
2. `sudo -u mytp-dev ./venv/bin/python manage.py check` (no issues: the edited list parses),
   then `sudo systemctl restart mytp-dev-gunicorn` (new values now use the new key; old ones
   still decrypt). A bad key would stop Gunicorn from starting.
3. `sudo -u mytp-dev ./venv/bin/python manage.py reencrypt_fields` rewrites every encrypted
   value with the new key (and recomputes the blind indexes). It prints row counts and key
   ids only, and fails if any value is still on an older key.
4. Remove the old entry from `settings.env` only once no backup encrypted with it can
   still be needed (30 days); keep it in the password manager until then.

`BLIND_INDEX_KEY` is not rotated routinely. If it must change (leak), change it and run
`reencrypt_fields` right after the restart: until it finishes, email lookups and logins
fail.

The rotation above is for the plain keys (development, or staging before the move
below). With the KMS provider, see "Keys (KMS)", "Rotate a field key".

#### Move to the KMS provider (story 2.12)

From story 2.12 staging keeps no plain field key: `settings.env` holds only data keys
wrapped by the KMS service key (step 11), and the app unwraps them through the KMS once
per process, keeping the plain keys in memory only. `check --deploy` fails
(`mytp_publicsite.E004`) while `DEBUG` is off and `FIELD_KEY_PROVIDER` is not
`accounts.crypto.KMSKeyProvider`.

- `FIELD_KMS_KEYS`: `<key_id>:<wrapped key>` entries, comma-separated. The first encrypts;
  the others only decrypt (during a rotation).
- `BLIND_INDEX_KMS_KEY`: the blind index key, one wrapped value. It replaces
  `BLIND_INDEX_KEY`.
- With the KMS provider, `FIELD_ENCRYPTION_KEYS` may still hold the plain keys during the
  move, **for decryption only**: a KMS key is always current. `BLIND_INDEX_KEY` is ignored.

`check` (and so `migrate`) only parses these settings, without calling the KMS; the
daily `kmscheck` job unwraps every one of them and fails if one cannot be unwrapped. A KMS
failure when the app first needs a key raises an error naming the step and the key id
(`FIELD_KMS_KEYS: cannot unwrap key 'kms...' through the KMS: step connect failed: ...`);
it is not kept, so the next request retries.

The staging move is a rotation (decision 2026-10-14). Run every command yourself, in your
own terminal on the server, once the 2.12 release is live and step 11's `kmscheck` passes:

1. **Generate the KMS keys** straight into the settings file (the wrapped keys are useless
   without the KMS service key, but they still belong only in `settings.env`). The command
   asks the KMS for a new 256-bit data key, prints only the wrapped key and discards the
   plain one:

   ```sh
   cd /srv/mytp-dev/current
   sudo -u mytp-dev sh -ec 'umask 077
   f=$(./venv/bin/python manage.py generate_kms_field_key "kms$(date -u +%Y%m%dT%H%M)")
   b=$(./venv/bin/python manage.py generate_kms_field_key --blind-index)
   printf "FIELD_KEY_PROVIDER=accounts.crypto.KMSKeyProvider\nFIELD_KMS_KEYS=%s\nBLIND_INDEX_KMS_KEY=%s\n" "$f" "$b" \
       >> /srv/mytp-dev/shared/settings.env'
   sudo grep -c -E '^(FIELD_KEY_PROVIDER|FIELD_KMS_KEYS|BLIND_INDEX_KMS_KEY)=.' /srv/mytp-dev/shared/settings.env   # 3
   ```

   If the file already had any of these three lines, delete the older ones
   (`sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env`).
2. **Keep the plain keys as transition keys**: leave `FIELD_ENCRYPTION_KEYS` as it is
   (existing values still decrypt with it) and `BLIND_INDEX_KEY` until step 5 (ignored by
   the KMS provider).
3. **Turn signups off, check and restart.** Between this restart and the end of step 4
   email and phone lookups miss (the blind indexes still use the old key), so a signup
   with an already registered email would get through and create a second user. Its new
   index then collides with the old row's recomputed one (`email_index` is unique) and
   `reencrypt_fields` aborts. Set `PORTAL_ENABLED=False` in `settings.env` first:

   ```sh
   sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env           # PORTAL_ENABLED=False
   sudo -u mytp-dev ./venv/bin/python manage.py check            # no issues (parses only)
   sudo -u mytp-dev ./venv/bin/python manage.py kmscheck         # ... field key kms... unwrap ok
                                                             # ... blind index key blind-index unwrap ok
   sudo systemctl restart mytp-dev-gunicorn
   ```

   New values are now encrypted with the KMS key. **Email and phone lookups (login, the
   signup duplicate checks, the admin search by email) fail from this restart until
   step 4 finishes**, because the blind indexes still use the old key. That is accepted on
   staging; do steps 3 and 4 back to back.
4. **Re-encrypt:**

   ```sh
   sudo -u mytp-dev ./venv/bin/python manage.py reencrypt_fields   # ... done, N rows on key kms...
   ```

   It rewrites every value with the KMS key and recomputes every blind index with the KMS
   blind index key, and fails if any value is still on an older key. Once it reports
   every value on the new key, set `PORTAL_ENABLED=True` again in `settings.env` and
   `sudo systemctl restart mytp-dev-gunicorn`. Then log in to staging and open a user in the
   admin.

   **If it aborts with an `IntegrityError` on `email_index`** (a duplicate user was created
   in the window anyway), find the newer user by its new index and delete it, then run
   `reencrypt_fields` again (it is safe to repeat):

   ```sh
   sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from accounts.crypto import email_index; from accounts.models import User; print(list(User.objects.filter(email_index=email_index('<the email>')).values_list('pk', 'date_joined')))"
   # the one listed is the duplicate (the old row still has its old index); delete it:
   sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from accounts.models import User; User.objects.get(pk='<its pk>').delete()"
   ```

   The error does not name the email; the duplicate is the user who signed up during the
   window (newest `date_joined` in the admin).
5. **Retire the plain keys.** Delete the `FIELD_ENCRYPTION_KEYS` and `BLIND_INDEX_KEY`
   lines from `settings.env`, then:

   ```sh
   sudo -u mytp-dev ./venv/bin/python manage.py check                # no issues
   sudo -u mytp-dev ./venv/bin/python manage.py check --deploy       # no mytp_publicsite.E004
   sudo systemctl restart mytp-dev-gunicorn
   sudo grep -c -E '^(FIELD_ENCRYPTION_KEYS|BLIND_INDEX_KEY)=.' /srv/mytp-dev/shared/settings.env   # 0
   ```

   Add the key ids and the wrapped values of `FIELD_KMS_KEYS` and `BLIND_INDEX_KMS_KEY`
   (wrapped only, never a plain key) to the reference entry "MyTreatplan staging KMS".
   Keep the entry "MyTreatplan staging field keys" (the plain keys) in the team password
   manager for 30 days, until the last `backupdb` dump taken with them expires, then delete
   it; note the deletion date in it now. Record it in the pull request ("plain field keys
   retired from settings.env, <date>, <who>; password manager entry to delete on <date>").
   Until then, a dump taken before step 4 is restored with those plain keys as
   `FIELD_ENCRYPTION_KEYS` (transition keys) and `BLIND_INDEX_KEY`; afterwards it can no
   longer be read. A release older than 2.12 can no longer start (it needs the plain keys
   in `settings.env`).

Production (story 1.12) follows the same steps with its own KMS domain, service key and
certificate.

## How a deploy works

1. CI (`test`) passes on a push to `master`. Pull requests and other branches never deploy.
2. `deploy-staging` builds `release.tar.gz` (`git archive` of the commit plus the built
   `static/css/site.css` and, last, the marker `deploy/release-ready`; both are
   git-ignored). If `master` has moved on to a newer commit by then, the job
   ends green without deploying (the newer push deploys itself). Otherwise it copies the
   tarball to `/srv/mytp-dev/incoming/` and runs, as `mytp-dev`,
   `/usr/local/bin/mytp-release dev <sha> <tarball>` (the host's copy of `release.sh`,
   installed by `provision.sh`; a change to `release.sh` reaches the host when
   `provision.sh` is run again from the merged `deploy/`).
3. The release command refuses a site that was never provisioned (no `/srv/mytp-<site>`),
   another user than `mytp-<site>`, or a `settings.env` whose `SITE` differs. It unpacks
   to `releases/<sha>/`, refuses a tarball without `manage.py` or `deploy/release-ready`
   (so any site repo's CI build deploys, not only the portal's), links `settings.env`, builds the
   venv, runs `compilemessages`, `collectstatic`, stops the task worker
   (`sudo systemctl stop mytp-dev-worker`), runs `migrate`, `createcachetable`.
   If any step fails, the half-built release is removed, `current` is unchanged, the
   worker is started again and the job is red with that step's output.
4. It switches `current`, runs `sudo systemctl restart mytp-dev-gunicorn` and requests
   `/robots.txt` through the socket, then starts the worker
   (`sudo systemctl restart mytp-dev-worker`) and checks it is still running 3 seconds
   later; these are the only sudo rights `mytp-dev` has. The worker is stopped from
   `migrate` to here, so it never runs the old code on the new schema. If either check
   fails, it switches back to the previous release, restarts both, and the job is red. A
   site whose worker unit is not enabled (not yet provisioned with it) skips the worker.
5. It keeps the newest 5 releases (plus the live and previous one).

Deploys of a site run one at a time (concurrency group `deploy-staging-<site>`, one per
matrix leg; the release command also holds a lock per site). dev and dev-ae deploy in
parallel, each from its own leg: one failing never cancels or rolls back the other. If
several pushes queue up, GitHub keeps only the newest pending one, and a job whose commit is no longer
the tip of `master` skips the deploy, so the latest commit is what goes live even when an
older push's tests finish last. Each leg checks the tip on its own: if `master` moves
between the two checks, one site may skip a commit the other released; the next push
brings both to the same commit.

Note: migrations run before the switch, so the previous release briefly runs against the
new schema, and a failed health check does not undo migrations. Keep migrations
backwards-compatible.

## Scheduled jobs

Jobs are listed in `deploy/jobs.conf`, one per line: `name | manage.py command | schedule`,
optionally `| sites` (comma-separated: the line applies only to those sites; mytp-core
0.18.0). dev and dev-ae read the same file, so a job they must run at different times
(the weekly `restoretest`) has one line per site; `provision.sh` installs only the site's
own lines, and each site gets its own Sentry monitor.
The schedule is a systemd `OnCalendar` in UTC, e.g. `*-*-* 03:30:00 UTC` (daily) or
`Mon *-*-* 02:00 UTC` (weekly); `mytp_core/jobs.py` (mytp-core) lists the forms supported
(they must also map to the Sentry monitor's crontab, and the tests check every line).

`provision.sh` installs the timers and a copy of the `jobs.conf` it used at
`/srv/mytp-dev/shared/jobs.conf`. `runjob` reads the job list and schedules from that copy
(falling back to the release's own file only when it is missing, e.g. locally), so the
Sentry monitors always match the timers. A deploy that changes `jobs.conf` does not change
the timers: `release.sh` prints a warning, and you must re-run `provision.sh`.

Each job runs as `mytp-dev` in `/srv/mytp-dev/current` via `deploy/run-job.sh dev <name>` →
`manage.py runjob <name>` (from mytp-core), which sends Sentry cron check-ins (in progress,
then ok or error) to the monitor `mytp-<site>-<name>`, e.g. `mytp-dev-clearsessions`. The
site name (`SITE`) tells the monitors apart; each site also reports to its own Sentry
environment, named after it (`dev`, `dev-ae`, `admindev`). A missed run (host down, timer gone) shows as a missed check-in in Sentry; a
failed run exits non-zero, so the unit is marked failed. Timers are `Persistent=true`:
a run missed while the host was down happens at boot.

**Rollback below mytp-core 0.18.0:** a release with an older mytp-core cannot read a
`jobs.conf` with site-scoped lines (the fourth field). Re-provision the site from the
older commit's `deploy/` first, then roll back ("Per-site backups, restore test and
monitoring", last paragraph).

To add a job:

1. Add a line to `jobs.conf` (the command must exist in the app) and merge it.
2. On the server, from a copy of the merged `deploy/`, run `bash ~/deploy/provision.sh
   dev dev.mytpdso.com <htpasswd-user>`. It installs and starts the new timer, updates
   changed schedules and removes this site's timers no longer listed (never another
   site's).
3. After its first run, set the Sentry monitor's notifications (step 8.5).

To remove a job: delete its line, merge, re-run `provision.sh` (it stops and removes the
timer), then in Sentry → Crons delete (or disable) the monitor `mytp-<site>-<name>`;
otherwise it keeps raising missed check-in alerts.

Run a job by hand / read its logs:

```sh
systemctl list-timers 'mytp-dev-job@*'             # next and last run of each job
sudo systemctl start mytp-dev-job@clearsessions    # run now (waits until it finishes)
systemctl status mytp-dev-job@clearsessions        # last result
sudo journalctl -u mytp-dev-job@clearsessions -n 100
systemctl list-units --failed 'mytp-dev-job@*'
```

## Geo-IP database

The region suggestion (epic-regions entry 5) needs the visitor's country. `regions.geoip`
looks the client IP up on the instance, in the DB-IP Lite country database (MMDB, CC BY
4.0) at `GEOIP_DB_PATH` (default `/srv/mytp-<site>/shared/geoip/dbip-country-lite.mmdb`);
no IP leaves the server. Until the file exists every lookup answers "unknown" (None).

The `geoipupdate` job (`manage.py update_geoip`, 04:45 UTC on the 3rd of each month)
downloads `https://download.db-ip.com/free/dbip-country-lite-YYYY-MM.mmdb.gz` for the
current month (the previous one while it is not out yet), checks it is a DB-IP country
database that answers 8.8.8.8 as US and 2001:4860:4860::8888 as some country (DB-IP
says CA), and only then swaps it in
with an atomic rename; the app picks up the new file without a restart. Any failure keeps
the installed file, logs an error to Sentry and fails the job. The job prints only the
month, the size and the result. Its Sentry monitor `mytp-<site>-geoipupdate` stays
disabled for now (the Developer-plan gap, epic-platform Notes): the first run creates it
enabled, so install step 3 disables it.

Staging only: with `GEOIP_OVERRIDE_HEADER_ENABLED=True` (`deploy/staging.env.example`) a
request header `X-MyTP-Geo-Country: SA` fakes the visitor's country. `check` fails
(`regions.E001`) when it is on while `ROBOTS_NOINDEX` is off, so it cannot reach a public
site.

**Install (each site, once; after the merge of epic-regions entry 4):**

1. From a copy of the merged `deploy/`, re-run `provision.sh` for the site (it creates
   `shared/geoip` and installs the `geoipupdate` timer; see [Scheduled jobs](#scheduled-jobs)).
   On dev and dev-ae, add `GEOIP_OVERRIDE_HEADER_ENABLED=True` to `shared/settings.env`
   and restart the app (`sudo systemctl restart mytp-dev-gunicorn`).
2. Run the job once (it waits until it finishes):

   ```sh
   systemctl list-timers 'mytp-dev-job@*'           # lists geoipupdate
   sudo systemctl start mytp-dev-job@geoipupdate    # or: sudo -u mytp-dev bash /srv/mytp-dev/current/deploy/run-job.sh dev geoipupdate
   sudo journalctl -u mytp-dev-job@geoipupdate -n 20  # "update_geoip: installed DB-IP country lite YYYY-MM (... MB)"
   sudo ls -l /srv/mytp-dev/shared/geoip/            # dbip-country-lite.mmdb, owned by mytp-dev
   ```

3. In Sentry → Crons, disable the monitor `mytp-<site>-geoipupdate` (e.g.
   `mytp-dev-geoipupdate`) that this first run created, for each site: the Developer plan
   has a single cron monitor (accepted gap, epic-platform Notes).
4. Check in the shell (in `/srv/mytp-dev/current`):

   ```sh
   sudo -u mytp-dev ./venv/bin/python manage.py shell -c "
   from django.test import RequestFactory
   from regions.geoip import request_country
   rf = RequestFactory()
   print(request_country(rf.get('/', HTTP_X_MYTP_GEO_COUNTRY='SA')))  # SA (override on)
   print(request_country(rf.get('/', REMOTE_ADDR='88.0.0.1')))        # ES (a Spanish IP, Telefónica)
   print(request_country(rf.get('/', REMOTE_ADDR='10.0.0.1')))        # None (private)"
   ```

A failed run (e.g. no network) leaves `dbip-country-lite.mmdb` unchanged (same size and
time in `ls -l`) and no `.tmp` file in `shared/geoip`.

## Background tasks

On-demand work (outbox delivery, emails and SMS, webhooks, scans, timers on records) runs
as Django `django.tasks` tasks (architecture AD-8), queued in the site's own database
(django-tasks-db) and run by **one worker per site**: `mytp-dev-worker.service`, which
runs `manage.py db_worker` in `/srv/mytp-dev/current` as `mytp-dev` with the site's
`settings.env`. No Redis, no Celery. For now only a sample task and the heartbeat exist.

- **Start, stop, restart.** `provision.sh` installs, enables and starts the unit
  (`deploy/systemd/worker.service.template`) once the live release ships the worker
  (django-tasks-db in its `requirements.txt`). Every release stops it before `migrate`
  and starts it after the switch (`release.sh`); a release whose worker cannot start or
  exits within 3 seconds is rolled back. systemd restarts a worker that dies
  (`Restart=always`, 5 s apart) but gives up after 10 starts in 5 minutes (the unit is
  then `failed` and the heartbeat alerts; fix the cause, then
  `sudo systemctl restart mytp-dev-worker`). It runs the tasks of every queue of the
  `default` backend; the virus scans are a second backend (`scans`) run by the second
  worker `mytp-dev-scan-worker`, which follows this one (see "Object storage" ->
  "Scanning").
  The worker reads `settings.env` at start: after editing it, restart both,
  `sudo systemctl restart mytp-dev-gunicorn mytp-dev-worker`.
- **Interrupted tasks.** Before each start, `manage.py requeue_interrupted_tasks`
  (ExecStartPre) puts back in the queue any task still marked running: only this worker
  runs the site's tasks, so such a task was interrupted (the worker was killed). Its
  effects are idempotent, so none happens twice. Never run `manage.py db_worker` (or
  that command) by hand while the unit runs.
- **Idempotency.** Every task is keyed by its record's UUID (and by period for periodic
  effects such as renewals) and wraps each effect in `mytp_core.tasks.run_once`, which
  records it in the `mytp_core_taskeffect` table in the same transaction. Code enqueues a
  task with `mytp_core.tasks.enqueue_on_commit`, so a rolled-back transaction enqueues
  nothing. Retries that matter (outbox, webhooks, messages) are tracked on those business
  rows; a failed task is not retried by the worker, and its ERROR reaches Sentry.
- **Heartbeat.** The `workerheartbeat` job (every 5 minutes, `jobs.conf`) enqueues a
  task; when the worker runs it, it checks in on the Sentry cron monitor
  **`mytp-dev-worker`** (schedule `*/5 * * * *`, 3 minutes' margin). If the worker is down
  or stuck, check-ins stop and Sentry raises a missed check-in alert. A heartbeat that
  waited in the queue over 5 minutes is skipped, so a worker coming back does not report
  its backlog as alive. The job itself has its own monitor (`mytp-dev-workerheartbeat`),
  which tells a stopped timer apart from a stopped worker.
- **Pruning.** The `prunetasks` job (daily at 04:30 UTC) deletes task results finished
  more than 14 days ago (failed ones after 30 days); tasks waiting or running are kept.

Check the worker and read its logs (task ids, task paths and record UUIDs only; never
personal data):

```sh
systemctl status mytp-dev-worker
sudo journalctl -u mytp-dev-worker -n 100
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py enqueue_sample_task   # prints the record UUID
sudo journalctl -u mytp-dev-worker -n 20        # "sample task effect for <uuid>", SUCCESSFUL
```

Enqueue it again with `--record <that uuid>`: the worker runs the task again but logs
`effect sample.logged for <uuid> already done; skipped`.

Check that a killed worker comes back and nothing runs twice:

```sh
sudo systemctl kill mytp-dev-worker              # SIGTERM: finishes its task, exits
sleep 7; systemctl is-active mytp-dev-worker     # active (systemd restarted it)
sudo systemctl kill -s KILL mytp-dev-worker      # killed outright, mid-task if busy
sleep 7; sudo journalctl -u mytp-dev-worker -n 20   # "requeued N interrupted task(s)"
```

## Twilio Verify

Signup codes (the email code, the mobile code and the resume code) and the login code (the
second factor) are sent and checked by Twilio Verify (`signup/twilio_verify.py`). Twilio
generates, stores, expires and counts the codes: 6 digits, valid 10 minutes, invalid after
5 wrong attempts. Email goes through Verify's email channel (SendGrid), mobile through
WhatsApp, else SMS. One Verify service serves every purpose (signup, resume and login): a
login code and a pending signup or resume code to the same contact share Twilio's pending
code and its 5-attempt count (accepted: each proves control of the same contact). Our own
cooldown and hourly limits are kept per purpose. Until it is set up, staging stays on the fake
provider, which writes each code to the journal; `check --deploy` fails while the fake is
selected (`mytp_publicsite.E006`).

**Order** (not everything on Twilio's side is ready at once):

1. Create the Verify service and the SendGrid email integration (console steps below).
2. Type the credentials into `settings.env` and switch `VERIFICATION_PROVIDER` (below).
   `TWILIO_WHATSAPP_ENABLED` stays `False`: mobile codes go by SMS.
3. Once Meta approves the WhatsApp sender, set `TWILIO_WHATSAPP_ENABLED=True` and restart.

### Twilio console

In the Twilio console (account owned by the team, 2FA on):

1. **Verify → Services → Create**: friendly name `MyTreatPlan` (it appears in the SMS
   text). Settings: **code length 6**, **Fraud Guard on**, default TTL (10 minutes). Copy
   the service SID (`VA...`).
   The SMS sender is Twilio's generic pool (shown as `TWVerify` or `AUTHMSG`) unless a
   branded sender ID is requested from Twilio and set as the default. Even then, Twilio
   uses it on a best-effort basis only in countries that don't require sender ID
   pre-registration, and falls back to the generic pool elsewhere.
2. **Trust Hub → Customer Profiles → Primary Customer Profile**: submit the company's
   legal name, registration number, address, website and an authorised representative,
   exactly as in the company register. Until Twilio approves it (usually 1 to 3 business
   days), a paid account still sends SMS only to the account's **Verified Caller IDs**,
   and other numbers fail with Twilio code `21608` (HTTP 403). To test before approval,
   add the test mobile under Phone Numbers → Manage → Verified Caller IDs. Verify it **by
   voice call**: Twilio blocks verification by SMS in some countries, Spain among them.
3. **Messaging → Settings → Geo permissions** (SMS): allow only the countries signup
   accepts numbers from; everything else blocked.
4. **Email integration**: in SendGrid, verify the sender domain and create one **dynamic
   template** that switches on `{{locale}}` (`en`, `es`), showing the code
   (`{{twilio_code}}`) in English or Spanish. In Twilio, Verify → Email Integration →
   Create: the SendGrid API key (restricted to Mail Send), the template id, the from
   address and name. Then attach the integration to the service (Service → Email).
   The template id lives in the console only, not in our settings.
5. **WhatsApp**: Verify → Service → WhatsApp: connect the approved WhatsApp sender. While
   it is pending, leave `TWILIO_WHATSAPP_ENABLED=False`.
6. **API key**: Account → API keys & tokens → Create API key, type **Standard**, name
   `mytp-staging-verify`. The secret is shown once.

### Credentials on the server

Type them by hand straight into the server's settings file; never paste them anywhere
else (chat, tickets, commits, tests). A lost API secret is replaced by a new API key.

```sh
sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env
#   VERIFICATION_PROVIDER=signup.twilio_verify.TwilioVerifyProvider
#   TWILIO_ACCOUNT_SID=AC...
#   TWILIO_API_KEY_SID=SK...
#   TWILIO_API_KEY_SECRET=...
#   TWILIO_VERIFY_SERVICE_SID=VA...
#   TWILIO_WHATSAPP_ENABLED=False
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py check            # no signup.E001
sudo -u mytp-dev ./venv/bin/python manage.py check --deploy   # no mytp_publicsite.E006
sudo systemctl restart mytp-dev-gunicorn
```

With the Twilio provider selected and any of the four empty, every `check` and `migrate`
(and so the next deploy) fails with `signup.E001`, naming the setting.

### Twilio Messaging sender

When a case email (10.2) cannot be sent (no login email, or the mail server refuses it), the
doctor gets one SMS instead: "MyTreatPlan: patient TPS-..., <stage>. <patient page link>"
(no name; the patient by code only). It goes through a Twilio Messaging Service, with the
account SID and API key of "Twilio Verify" above. Until it is set up, `SMS_SENDER` stays on
the fake, which logs the message UUID only.

1. **Messaging → Services → Create**: friendly name `MyTreatPlan`, use case "Notify my
   users". Copy the service SID (`MG...`).
2. In the service's **Sender Pool**, add the alphanumeric sender `MyTreatPlan` and a
   fallback phone number (for countries that do not accept alphanumeric senders). The
   countries it may reach are set in **Messaging → Settings → Geo permissions** and in each
   sender's registration, never in code.
3. Type the service SID into the server's `settings.env` and switch the sender:

```sh
sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env
#   SMS_SENDER=notifications.sms.TwilioSmsSender
#   TWILIO_MESSAGING_SERVICE_SID=MG...
#   TWILIO_AUTH_TOKEN=...      # the account's primary Auth Token (Console, Account info)
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py check            # no notifications.E001
sudo systemctl restart mytp-dev-gunicorn mytp-dev-worker
```

With the Twilio sender selected and any of `TWILIO_ACCOUNT_SID`, `TWILIO_API_KEY_SID`,
`TWILIO_API_KEY_SECRET`, `TWILIO_MESSAGING_SERVICE_SID` or `TWILIO_AUTH_TOKEN` empty, every
`check` and `migrate` fails with `notifications.E001`, naming the setting. A refused SMS is kept on its message row
as `failed` with `twilio <error code>` (the HTTP status is in the worker journal); there is
no retry.

Twilio's message SID is kept on the row (`provider_id`), and the send asks for status callbacks
at `SITE_URL/notifications/twilio/status/<message UUID>/` (public: Nginx's `/notifications/twilio/status/` location
has no team password; Django checks the `X-Twilio-Signature`, made with the Auth Token). The
last status is kept as `delivery_status`; a final `failed` or `undelivered` turns the row
`failed` with `twilio <error code>` and a warning in Sentry. There is no retry and no screen.

### Sentry alert on failed sends

Every failed send logs the error `Signup code send failed` (channel, purpose, and
Twilio's error code and HTTP status only); a failed check logs `Signup code check failed`.
In Sentry, create a **metric monitor**, not an issue alert. All failed sends group into
one issue (one message template), and an issue alert only runs when an issue changes
state (created, resolved, escalating, regressed). Further failures on an existing issue
would never trigger it. A metric monitor counts the errors continuously:

- Monitors → Create → **Metric** (Number of Errors), project of the portal, environment
  `staging`.
- Filter: `message:"Signup code send failed"`.
- Interval **10 minutes**, Critical threshold **above 4** (5 or more).
- Action: email the member devops@mytreatplan.com (Sentry emails only its members).

Name it "Signup code sends failing".

### Checks on staging

1. Sign up with a real email: the code arrives by email, in English; again with the page
   in Spanish (`/es/`): the email is in Spanish.
2. With WhatsApp off: the mobile code arrives by SMS. With WhatsApp on: by WhatsApp, and
   the page shows "Didn't get it on WhatsApp?" next to "Send by SMS instead"; a number
   without WhatsApp gets it by SMS. In Spanish, the messages are in Spanish.
3. A wrong code shows "This code is not correct"; 5 wrong codes, "no longer valid".
4. The journal has no codes or contacts: `sudo journalctl -u mytp-dev-gunicorn -n 100`.
5. Alert: set `TWILIO_VERIFY_SERVICE_SID` to a wrong `VA...` value, restart, and ask for
   codes 5 times within 10 minutes (resend, other signups): each shows "We couldn't send
   the code"; Sentry has the issue and devops@mytreatplan.com gets the alert. Put the
   right value back and restart.

A wrong `TWILIO_VERIFY_SERVICE_SID` shows first as send failures and the alert: Twilio
answers a code check against a wrong service with the same 404 as "no pending code", so
checks only say "This code is no longer valid" and log no Sentry error.

## Email

The portal's transactional email (the password reset, the contact form) goes over SMTP
through the company's own mail service, sent from `MyTreatPlan <noreply@mytreatplan.com>`
(epic-login entry 9). Signup's verification codes don't: they go through Twilio Verify
("Twilio Verify" above). With `EMAIL_HOST` empty, mail is only written to the journal and
`check --deploy` fails with Django's `mail.E001`.

Type the connection by hand into the server's settings file; the password never goes
anywhere else:

```sh
sudo -u mytp-dev nano /srv/mytp-dev/shared/settings.env
#   EMAIL_HOST=<the mail service's SMTP host>
#   EMAIL_USE_SSL=False            # True for implicit TLS; False means STARTTLS
#   EMAIL_PORT=587                 # optional: 465 with SSL, 587 without, by default
#   EMAIL_HOST_USER=noreply@mytreatplan.com
#   EMAIL_HOST_PASSWORD=<the mailbox password>
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py check --deploy   # no mail.E001
sudo systemctl restart mytp-dev-gunicorn
sudo -u mytp-dev ./venv/bin/python manage.py sendtestemail <your address>
```

The test email arrives from `noreply@mytreatplan.com`. If it doesn't, the command
prints the SMTP error (authentication, TLS mode or port). Each socket operation waits at
most `EMAIL_TIMEOUT` seconds (default 10). `EMAIL_PORT`, `EMAIL_USE_SSL` and
`EMAIL_TIMEOUT` need a value or no line at all: an empty `EMAIL_PORT=` stops the app
at startup. `DEFAULT_FROM_EMAIL` and `SERVER_EMAIL` default to the noreply address.

**The contact form's inbox.** Each message sent from the home page's contact form is
stored (Admin → Contact messages) and mailed to `CONTACT_INBOX`, from the noreply
address, with Reply-To the sender. It has no default: set it in the same file,

```sh
#   CONTACT_INBOX=webform@mytreatplan.com
```

and restart `mytp-dev-gunicorn`. While it is empty, `check --deploy` fails
(`mytp_publicsite.E007`) and messages are only stored. A message whose mail failed stays in
the admin with its mail "Failed" (filter by mail), and the failure is reported to Sentry
without values. admindev keeps a copy of every message (see "Outbox", "Contact
messages"); the mail does not depend on it.

## Erase an account

A registered user is never deleted in the admin (its legal choices are kept as evidence):
it is **erased**, for example when the user asks (GDPR art. 17).

- **Who:** staff with the `accounts.delete_user` permission (superusers have it). Plain
  delete is off for users.
- **How:** Admin → Users → select the accounts → action **Erase account** → tick "I
  understand this can't be undone" → **Erase**. Your own account and accounts already
  erased are skipped. There is no undo.
- **What happens:** the account is deactivated (no staff or superuser flag, no groups or
  permissions), gets an unusable password (its sessions end), and loses how-found-us and
  the last login. Its email, title, names, country, phone, date joined and legal choices
  are kept as evidence; the commercial consent is recorded as withdrawn. The same email
  (and mobile) can sign up again at once. The admin log records "Erased" with `User <pk>`
  and the staff member, no personal values.
- **Finding it later:** the user list hides erased accounts; set the "status" filter to
  "Erased" (or "All") and search by the exact email.
- **Retention:** `ACCOUNT_ERASURE_RETENTION_DAYS` in `shared/settings.env` (days). It has
  no default, as the lawyer sets it: while it is unset the action refuses, and `check
  --deploy` fails (`mytp_publicsite.E005`). Staging uses `1` until the lawyer gives the
  value. Restart `mytp-dev-gunicorn` after changing it.
- **Purge:** the `purgeerased` job (daily at 04:15 UTC, `manage.py purge_erased_accounts`)
  archives (see [Account archive](#account-archive)) and then deletes each erased account
  once its `purge_after` has passed, and prints only the count (and the count kept for the
  next run when an archive failed). On a server provisioned before it, re-run `provision.sh`
  (see [Scheduled jobs](#scheduled-jobs)), then:

  ```sh
  sudo systemctl start mytp-dev-job@purgeerased      # Sentry Crons: mytp-dev-purgeerased ok
  sudo journalctl -u mytp-dev-job@purgeerased -n 20  # the count only
  ```

  and set the monitor's notifications in Sentry → Crons (step 8.5).
- **Backups:** the nightly dumps still hold an erased (or purged) account until they
  expire, 30 days later (see [Backups and restore](#backups-and-restore)).

## Contact changes: mobile and contact email (epic-doctor-profile entry 3)

A doctor changes their mobile, or their contact (alternative) email, from Settings → My
details → "Change". They type the new value and their current password; a code (purpose
`change`) goes to the new value: the mobile's as signup's (WhatsApp when
`TWILIO_WHATSAPP_ENABLED`, otherwise SMS, with "Send by SMS instead"), the email's through
Verify's email channel. The value is written only once the code is accepted; meanwhile it
waits, encrypted, in `accounts_pendingcontactchange` (10 minutes; the session holds only
the row's id). The login email and the country are not changed here (support changes the
login email).

- **Checks:** a wrong password counts on the login's password lockout (5 lock the account
  for 10 minutes, as at login; the session stays). A mobile already used by another
  account is refused. A code dies after 5 wrong tries; the account is not locked.
- **Limits:** the per-contact cooldown and hourly limits and the per-IP limit of every
  code, plus 8 change codes per account per hour, whatever the numbers or addresses
  (`signup.limits.ACCOUNT_CHANGE_SENDS`).
- **After a mobile change:** every remembered device of the account is forgotten
  (`User.devices_valid_after`), this browser's too; the doctor stays signed in (the
  account has only one session anyway). An email change forgets nothing.
- **Notice:** a plain-text mail to the login email after each change (in the page's
  language), naming what changed with the new value masked.
- **Admin site:** the change travels in `client.updated` as any personal-data save.

### Unique mobile (migration accounts 0017)

No two accounts may share a mobile: a database rule on the mobile's blind index
(`accounts_user_phone_index_unique`; erased accounts and accounts without a mobile are left
out). The staff admin (`/admin/`) shows the mobile read-only and refuses one in use where a
form edits it. If accounts already share a mobile when the release migrates, migration
`accounts.0017_user_phone_index_unique` **stops** and `release.sh` fails with:

```
RuntimeError: These accounts share a mobile (each group one number): 12, 40. Give each a
different mobile, or erase the unused account, then migrate again.
```

It names account ids only (never the number); nothing is changed and the previous release
stays live. To resolve: in the admin, open each listed account (Admin → Users →
`/admin/accounts/user/<id>/change/`), decide with the doctor (or support) which account
keeps the number, and erase the account that is not used (see
[Erase an account](#erase-an-account): its mobile is freed), or, for a real account,
ask its doctor to change their mobile first (the code goes to the new number, so the
shared number is freed). Then deploy again (re-run the workflow): the migration passes
when no number is shared.

### Checks on staging (the fake provider)

dev uses Twilio Verify, and with `DEBUG` off the fake provider is refused for the site
(`mytp_publicsite.E006`). The code steps are checked on the server, in one Django shell
process that uses the fake provider for itself only, on a test account (never a real
doctor's). As `debian`: `cd /srv/mytp-dev/current`, then
`sudo -u mytp-dev ./venv/bin/python manage.py shell`, and in it:

```python
from django.test import Client, override_settings
from django.contrib.auth import get_user_model
from signup.verification import FAKE_PROVIDER, FakeVerificationProvider, SMS, EMAIL
from accounts import profile
from accounts.models import Profile
User = get_user_model()
user = User.objects.by_email('<the test account email>').get()
NEW = '+34622000111'           # a mobile no account has
with override_settings(VERIFICATION_PROVIDER=FAKE_PROVIDER, ALLOWED_HOSTS=['testserver']):
    c = Client(); c.force_login(user)
    r = c.post('/en/settings/mobile/', {'phone_prefix': 'ES', 'phone': NEW[3:],
                                        'password': '<the test account password>'})
    print(r.status_code, r['Location'])                    # 302 /en/settings/mobile/code/
    code = FakeVerificationProvider.current_code(SMS, NEW, profile.CHANGE_PURPOSE)
    r = c.post('/en/settings/mobile/code/', {'code': code})
    print(r.status_code, r['Location'])                    # 302 /en/settings/
user.refresh_from_db(); print(user.phone == NEW, user.devices_valid_after is not None)
```

The same with `/en/settings/email/` (`{'email': ..., 'password': ...}`) and
`FakeVerificationProvider.current_code(EMAIL, <address>, profile.CHANGE_PURPOSE)`; then
`Profile.objects.get(user=user).alternative_email`. Each change sends the notice to the
test account's login email (SMTP). The fake writes the code to the journal for these
calls only: run `sudo journalctl -u mytp-dev-gunicorn -n 100` and check the site's own
lines hold no code or contact. A real change in a browser, with Twilio, is the same pages
from Settings → My details.

## Legal texts: from provisional to final (epic-regions 2.6)

Each site shows its own region's company (`company` in `regions/profiles.py`: name,
registration line, registered office) in the footer, the home page's structured data and
the public Privacy and Terms pages. Until the lawyer's texts arrive, every legal text is
**provisional** and says so:

- **Signup documents** (Terms, Conditions, Ormco TPS contract, commercial consent) belong
  to a region: each site lists, numbers and offers only its own (dev: `eu`, dev-ae: `ae`;
  the rows that existed before took the site's region at the migration, unchanged, and
  are provisional). A final text lands as a **new version** in Admin → Legal documents →
  Add: the kind, both titles and bodies, `published_at`, and **Provisional unticked**. It
  applies at once (no deploy); earlier acceptances keep pointing at the version they
  accepted. A version with "provisional" ticked shows a "Provisional text" notice beside
  it on the signup legal step. A document with an empty region (inserted by the previous
  release during a deploy) is read as the site's own.
- **The public Privacy and website Terms pages** are templates
  (`mytp_publicsite/templates/publicsite/legal/_privacy_body.html`, `_terms_body.html`,
  one text for both regions; the company, registration and office come from the profile).
  They show a "Provisional text" notice, and `check --deploy` fails
  (`mytp_publicsite.E001`), while `LEGAL_TEXTS_FINAL` is `False` in
  `mytreatplan/settings.py`. The final texts land as a code change: replace the bodies
  (and add `_privacy_body_es.html` and `_terms_body_es.html` for Spanish), set
  `LEGAL_TEXTS_FINAL = True`, and deploy.

## Backups and restore

| Layer | Where | Retention | Who restores |
|-------|-------|-----------|--------------|
| OVHcloud managed backups | same provider region as the database (GRA) | 2 days (staging plan, checked 2026-10-12; stored in Gravelines and Strasbourg) | OVHcloud panel (restore or fork the service); a portal restore then needs [invoice numbering](#after-a-restore-invoice-numbering-restore-safe-numbering-ad-7) |
| Nightly `backupdb` dump | Object Storage **SBG**, `staging-<site>/<basename>-<UTC>.dump.age` (`mytreatplan` for dev and dev-ae, `mytp-admin` for admindev) | 30 daily dumps (one bucket lifecycle rule per prefix) | `deploy/restore-db.sh` by hand; checked weekly by the `restoretest` job; a portal restore then needs [invoice numbering](#after-a-restore-invoice-numbering-restore-safe-numbering-ad-7) |

The managed backups cover everyday mistakes; the SBG dumps cover losing the GRA region or
the managed service, or a managed backup that does not restore.

Both hold personal fields encrypted: a restored database is readable only with the field
keys it was encrypted with (step 12, "Backups need the same keys").

**Nightly job.** `backupdb | backupdb | *-*-* 02:30:00 UTC` in `jobs.conf`, so it runs via
`runjob` with Sentry check-ins (a failed or missed run alerts devops@mytreatplan.com).
`manage.py backupdb`:

1. stops with the missing key's name if any `BACKUP_*` setting is empty, and fails if
   `pg_dump` is older (major version) than the server;
2. runs `pg_dump --format=custom --no-owner --no-privileges` over TLS (`DB_SSLMODE`,
   `DB_SSLROOTCERT`), with the password only in its environment, piped straight into
   `age -r $BACKUP_AGE_RECIPIENT -r $BACKUP_AGE_RESTORE_RECIPIENT` (the team's key and
   the site's restore-only key; the second only once it is set); only ciphertext is
   written, in
   `/srv/mytp-dev/shared/backup-tmp` (0700, `mytp-dev`);
3. uploads it as `<BACKUP_PREFIX>mytreatplan-<yyyymmddThhmmssZ>.dump.age`, checks the object
   exists with the same size, and removes the temp file whatever happened.

It never deletes anything; old dumps expire through the lifecycle rule (step 10.3). Its key
cannot delete, but it can still overwrite an existing object (no versioning or object lock
yet; to decide for production, story 1.12). Its
error messages never contain the database password or the S3 keys.

```sh
sudo systemctl start mytp-dev-job@backupdb          # back up now
sudo journalctl -u mytp-dev-job@backupdb -n 50      # last runs
```

### PostgreSQL client tools

`pg_dump`, `pg_restore` and `psql` are host-wide; every site's jobs use them. They must
be at least the major version of every database service on the host (`backupdb` refuses
an older client; a client serves its own major and older):

| Site | Database service (checked 2026-11-09) |
|------|---------------------------------------|
| dev, dev-ae | one Managed PostgreSQL service, PostgreSQL 17 (17.11), each with its own database |
| admindev | its own Managed PostgreSQL service, PostgreSQL 18 (18.6) |

Debian 13 ships only the 17 client, so `provision.sh` adds the official PostgreSQL apt
repository (PGDG) and installs `postgresql-client-18` from it (epic-platform entry 14;
until then admindev's nightly `backupdb` failed with "pg_dump 17 is older than the
database server (18)"). `/usr/bin/pg_dump` and the others are Debian's wrapper, which
runs the newest major installed: 18, for the 17 service too. Debian's
`postgresql-client-17` may stay installed; it is not used.

- **The source:** `/etc/apt/sources.list.d/mytp-pgdg.sources` (deb822, suite
  `<codename>-pgdg`, `Architectures` the host's, `Signed-By` the key below, so apt trusts
  that key for this source only) and `/etc/apt/keyrings/mytp-pgdg.asc`. `provision.sh`
  fetches the key at each run and installs it only when its one primary key has the
  fingerprint pinned in the script (`PGDG_KEY_FINGERPRINT`, `B97B 0AFC AA1A 47F0 44F2
  44A0 7FCC 7D46 ACCC 4CF8`), is neither expired nor revoked, and differs from the
  installed one. Anything else that downloads (another key, an expired or revoked one,
  or a page that is no key at all) stops the run with an ERROR before anything is
  installed; the installed key stays. If the key cannot be downloaded at all, the
  installed one is kept (a WARNING). Each file is written only when it differs, and
  `apt-get update` runs only then.
- **Pinned in apt:** `/etc/apt/preferences.d/mytp-pgdg` puts every PGDG package at
  priority 100 (below Debian's 500: never installed or upgraded from PGDG unless asked
  for), except `postgresql-client-18`, `postgresql-client-common` and `libpq5` at 500, so
  the client and its dependencies resolve at PGDG's versions and get its updates.
- **libpq comes from PGDG too:** `postgresql-client-18` needs PGDG's `libpq5` (18), which
  replaces Debian's for the whole host. psycopg is installed without its binary extra,
  so every site's database connections (TLS `verify-full` included) go through that
  library, and its security fixes now come from PGDG's updates, not Debian's security
  archive (an `apt upgrade` takes them; unattended-upgrades, if set up, covers Debian's
  origins only).
- **One explicit major:** `PG_CLIENT_PACKAGES=(postgresql-client-18)` in `provision.sh`,
  never the `postgresql-client` metapackage (from PGDG it follows the newest major). A
  service moving to a later major gets its client first: add `postgresql-client-<n>`
  there (and to the preferences' second entry), re-provision, then upgrade the service.
- **Check:**

  ```sh
  pg_dump --version                                  # pg_dump (PostgreSQL) 18.x
  apt-cache policy libpq5 postgresql-client-18       # both Installed: 18.x-...pgdg13+1, from apt.postgresql.org (500)
  apt-cache policy postgresql-common                 # Candidate: Debian's (PGDG's at 100 only)
  gpg --show-keys /etc/apt/keyrings/mytp-pgdg.asc    # B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8, not [expired]/[revoked]
  sudo -u mytp-dev /srv/mytp-dev/current/venv/bin/python -c \
      "import psycopg; print(psycopg.pq.__impl__, psycopg.pq.version())"   # python 18xxxx (PGDG's libpq)
  cd /srv/mytp-dev/current && sudo -u mytp-dev ./venv/bin/python manage.py check --database default
  #   no issues: a real connection with the site's DB_SSLMODE=verify-full and DB_SSLROOTCERT
  curl -s https://dev.mytpdso.com/healthz             # ok (SELECT 1 through the same library)
  ```

**One-off on the staging host (epic-platform entry 14).** First refresh both copies of
the merged `deploy/`: `~/deploy` as usual, and `~/deploy-admindev` as the admin README's
"Server setup" step 3 says (from your machine, in up-to-date checkouts of both repos):

```sh
ssh debian@<instance-ip> 'rm -rf ~/deploy ~/deploy-admindev'
scp -r deploy debian@<instance-ip>:~/deploy
scp -r deploy debian@<instance-ip>:~/deploy-admindev
scp ../mytp-admin/deploy/jobs.conf ../mytp-admin/deploy/staging.env.example debian@<instance-ip>:~/deploy-admindev/
```

Then on the host, as `debian`:

```sh
grep -c '^PG_CLIENT_PACKAGES=' ~/deploy/provision.sh ~/deploy-admindev/provision.sh   # 1 each
bash ~/deploy/provision.sh dev dev.mytpdso.com mytp-team < /dev/null      # installs postgresql-client-18
bash ~/deploy/provision.sh dev-ae dev-ae.mytpdso.com mytp-team < /dev/null          # No changes
WSGI_MODULE=mytp_admin.wsgi bash ~/deploy-admindev/provision.sh admindev admindev.mytpdso.com mytp-team < /dev/null   # No changes
pg_dump --version                                    # 18.x
sudo apt-get remove postgresql-client                # Debian's metapackage only (it would follow PGDG's newest major)
for s in dev dev-ae admindev; do
    sudo systemctl restart mytp-$s-gunicorn mytp-$s-worker   # load the new libpq5
    sudo systemctl start mytp-$s-job@backupdb
    sudo journalctl -u mytp-$s-job@backupdb -n 5 --no-pager | grep 'backupdb: uploaded'
done   # staging-dev/..., staging-dev-ae/..., staging-admindev/mytp-admin-..., each 2 recipient(s)
apt-cache policy postgresql-client | head -2        # Installed: (none)
```

Then the "Check" commands above, for each site (`dev`, `dev-ae`, `admindev`).
`apt-get remove postgresql-client` leaves `postgresql-client-17` installed (a later
`apt autoremove` may remove it; either is fine). Then admindev's restore test, once
`admindev_restore_test` is on admindev's own service ("Per-site backups, restore test and
monitoring" steps 5–7): `sudo systemctl start mytp-admindev-job@restoretest`, and
`restoretest: ok site=admindev ...` in its journal.

**Dropping PGDG** once Debian ships `postgresql-client-18` (from Debian 14 "forky"; check
on the host after its upgrade that `apt-cache policy postgresql-client-18` lists a Debian
version). The package name stays the same:

1. In `provision.sh`, delete the "PostgreSQL apt repository (PGDG)" step and the
   `PGDG_*` and `OS_RELEASE` settings, and the tests of that step in
   `mytp_publicsite/tests/test_deploy.py`; `PG_CLIENT_PACKAGES` stays.
2. On each host:

   ```sh
   sudo rm /etc/apt/sources.list.d/mytp-pgdg.sources /etc/apt/keyrings/mytp-pgdg.asc \
       /etc/apt/preferences.d/mytp-pgdg
   sudo apt-get update
   apt-cache policy postgresql-client-18 libpq5     # candidates from Debian only
   ```

   The packages already installed from PGDG stay until Debian has a newer version; to
   take Debian's at once: `sudo apt-get install --allow-downgrades
   postgresql-client-18/<codename> postgresql-client-common/<codename>
   libpq5/<codename>`, then restart each site's Gunicorn and worker.
3. Re-provision: "No changes" in the packages steps, `pg_dump --version` still 18.

### Restore test (weekly, on the server)

The `restoretest` job (mytp-core 0.18.0, `manage.py restoretest`) proves every week that
the site's latest dump restores. Sunday night, staggered: dev 21:30, dev-ae 22:30,
admindev 23:30 UTC. On the server, as the site's user, it:

1. takes the newest `staging-<site>/<basename>-<UTC>.dump.age` (prefix **and** basename:
   another site's dump is never taken; none, or the newest older than 8 days, fails);
2. downloads it (ciphertext only) into `shared/backup-tmp`, unwraps the site's
   restore-only `age` identity through the KMS **in memory** and pipes
   `age --decrypt | pg_restore --single-transaction` into the scratch database
   `<site>_restore_test` (on the site's PostgreSQL service, with its own user, never the
   site's database or user);
3. checks it: applied migrations, all known to the live database (a dump of another site
   fails), and the site's user table (`accounts_user`; `staff_user` on admindev);
4. empties the scratch database and removes the file, whatever happened.

Success is one journal line, `restoretest: ok site=<site> dump=<UTC time> (<n> h old,
<n> bytes) migrations=<restored>/<live> users=<n> in <n>s`, and an ok check-in on the
Sentry monitor `mytp-<site>-restoretest` (disabled on the current plan, like the other
monitors). A failure is one Sentry error in the site's environment, `restoretest:
site=<site> code=<code>: <detail>`, and the unit fails. The codes: `settings`, `tools`,
`tmp-dir`, `identity`, `scratch-db`, `list`, `no-dump`, `stale-dump`, `download`,
`decrypt`, `restore`, `check`, `cleanup`, `interrupted`. No message holds a password, a
key, the identity, the endpoint or a row of the dump.

**Two keys.** Every dump is encrypted to the team's key (`BACKUP_AGE_RECIPIENT`, private
half in the team password manager only, never on a server) and to the site's own
restore-only key (`BACKUP_AGE_RESTORE_RECIPIENT`). The restore identity exists only in
`/srv/mytp-<site>/shared/restore-identity.json` (mode 600), encrypted under a data key
wrapped by the site's KMS service key: it is useless without the KMS, never printed and
never written in plain. It is not copied anywhere: if it is lost, make a new one (step 7
below); the team key still opens every dump. Dumps made before the restore key was set
open with the team key only, so the restore test fails with `decrypt` until the next
nightly backup.

```sh
sudo systemctl start mytp-dev-job@restoretest        # run now (waits until it finishes)
sudo journalctl -u mytp-dev-job@restoretest -n 20     # "restoretest: ok site=dev ..."
```

### Per-site backups, restore test and monitoring (epic-platform entry 13)

The one runbook for all three staging sites (dev, dev-ae and admindev; the admin site's
README points here). One-off, in this order, once the mytp-core 0.18.0 releases are
live (admindev after the admin site's merge, dev and dev-ae after this repo's). Run every
command yourself, in your own terminal; nothing below prints a secret. Never `cat` a
`settings.env`.

1. **Lifecycle rules, as the bucket owner** (step 10.3: your own terminal, the admin S3
   user's keys in `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`). First read the rules
   that are there now:

   ```sh
   export AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
   aws --endpoint-url https://s3.sbg.io.cloud.ovh.net --region sbg s3api get-bucket-lifecycle-configuration \
       --bucket mytp-backups-staging --query 'Rules[].[ID,Filter.Prefix]' --output text
   # expected, nothing else: expire-dumps-30d  staging/   and   expire-dev-ae-dumps-30d  staging-dev-ae/
   ```

   **If any other rule is listed, stop**: the command below replaces the whole set, so
   add that rule to it first. Then put one 30-day rule per prefix, keeping the two
   existing IDs (the `staging/` rule stays: dev's and admindev's old dumps expire under
   it):

   ```sh
   rule() { printf '{"ID": "%s", "Status": "Enabled", "Filter": {"Prefix": "%s"}, "Expiration": {"Days": 30}, "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 2}}' "$1" "$2"; }
   aws --endpoint-url https://s3.sbg.io.cloud.ovh.net --region sbg s3api put-bucket-lifecycle-configuration \
       --bucket mytp-backups-staging --lifecycle-configuration "{\"Rules\": [$(rule expire-dumps-30d staging/), \
       $(rule expire-dev-dumps-30d staging-dev/), $(rule expire-dev-ae-dumps-30d staging-dev-ae/), \
       $(rule expire-admindev-dumps-30d staging-admindev/)]}"
   aws --endpoint-url https://s3.sbg.io.cloud.ovh.net --region sbg s3api get-bucket-lifecycle-configuration \
       --bucket mytp-backups-staging --query 'Rules[].[ID,Filter.Prefix,Expiration.Days]' --output text
   # four rules: staging/, staging-dev/, staging-dev-ae/, staging-admindev/; 30 each
   ```

   Once the last `staging/` dump has expired (30 days after step 2), that rule can go:
   read the rules again and put the three per-site ones only.
2. **Prefixes.** On the host, as `debian`: dev and admindev move from `staging/` to
   their own prefix (dev-ae already has `staging-dev-ae/`). Nothing is printed; check
   each file with its own value:

   ```sh
   sudo -u mytp-dev sed -i 's#^BACKUP_PREFIX=.*#BACKUP_PREFIX=staging-dev/#' /srv/mytp-dev/shared/settings.env
   sudo -u mytp-admindev sed -i 's#^BACKUP_PREFIX=.*#BACKUP_PREFIX=staging-admindev/#' /srv/mytp-admindev/shared/settings.env
   sudo grep -c -x 'BACKUP_PREFIX=staging-dev/' /srv/mytp-dev/shared/settings.env               # 1
   sudo grep -c -x 'BACKUP_PREFIX=staging-dev-ae/' /srv/mytp-dev-ae/shared/settings.env         # 1
   sudo grep -c -x 'BACKUP_PREFIX=staging-admindev/' /srv/mytp-admindev/shared/settings.env     # 1
   sudo grep -c '^BACKUP_PREFIX=' /srv/mytp-dev/shared/settings.env /srv/mytp-dev-ae/shared/settings.env /srv/mytp-admindev/shared/settings.env   # 1 each
   ```

3. **Sentry alerts first** (so none goes dark when the environments change in step 4).
   In Sentry: the issue alert of step 8.4 → environment **All Environments** (it was
   `staging`). The metric monitors filtered on `staging` → **All Environments** too
   (their message filters are already site-specific): "Signup code sends failing"
   (portal, "Sentry alert on failed sends"), and the admin site's
   `message:"Admin sign-in code send failed"` monitor and `staff account` alert (its
   README, "Sentry"). They can be narrowed to `dev`/`dev-ae` and `admindev` once step 4
   is done.
4. **Sentry environments**, each site's own, then restart its processes (the jobs read
   the file at each run). Check each file with its own value:

   ```sh
   sudo -u mytp-dev sed -i 's#^SENTRY_ENVIRONMENT=.*#SENTRY_ENVIRONMENT=dev#' /srv/mytp-dev/shared/settings.env
   sudo -u mytp-dev-ae sed -i 's#^SENTRY_ENVIRONMENT=.*#SENTRY_ENVIRONMENT=dev-ae#' /srv/mytp-dev-ae/shared/settings.env
   sudo -u mytp-admindev sed -i 's#^SENTRY_ENVIRONMENT=.*#SENTRY_ENVIRONMENT=admindev#' /srv/mytp-admindev/shared/settings.env
   sudo grep -c -x 'SENTRY_ENVIRONMENT=dev' /srv/mytp-dev/shared/settings.env                   # 1
   sudo grep -c -x 'SENTRY_ENVIRONMENT=dev-ae' /srv/mytp-dev-ae/shared/settings.env             # 1
   sudo grep -c -x 'SENTRY_ENVIRONMENT=admindev' /srv/mytp-admindev/shared/settings.env         # 1
   sudo systemctl restart mytp-dev-gunicorn mytp-dev-worker mytp-dev-ae-gunicorn mytp-dev-ae-worker \
       mytp-admindev-gunicorn mytp-admindev-worker
   ```

   (A file with no `SENTRY_ENVIRONMENT` line, count 0: add it with `echo
   SENTRY_ENVIRONMENT=<site> | sudo -u mytp-<site> tee -a /srv/mytp-<site>/shared/settings.env
   >/dev/null`.) Then a test message from each site, which must show under its own
   environment:

   ```sh
   for s in dev dev-ae admindev; do
       (cd /srv/mytp-$s/current && sudo -u mytp-$s ./venv/bin/python manage.py shell -c \
           "import sentry_sdk; sentry_sdk.capture_message('environment check $s'); sentry_sdk.flush()")
   done
   ```

   Sentry → Issues, filtered per environment: one `environment check <site>` in each of
   `dev`, `dev-ae`, `admindev`, and the alert email for each.
5. **Scratch databases and their users**, each on its site's own Managed PostgreSQL
   service: `dev_restore_test` and `dev_ae_restore_test` on the service that serves dev
   and dev-ae (PostgreSQL 17), `admindev_restore_test` on admindev's own service
   (PostgreSQL 18; never on the 17 one: admindev's dump comes from an 18 server and is
   restored on the same version). In each service's panel, add the databases and
   **plain** users of the same names; keep each password in the team password manager
   ("MyTreatplan staging restore test databases"). Never use the service admin (`avnadmin`) or any
   user that can create roles or databases: `restoretest` refuses a role with
   `rolsuper`, `rolcreaterole` or `rolcreatedb` (code `scratch-db`). Then make each user
   the owner of its database and of its `public` schema (the panel makes them the service
   admin's; the job drops and makes `public` again at each run). From the host, as each
   service's admin (psql asks for its password, once per database; the host and port
   are that service's, from its panel):

   ```sh
   owners() {   # <db-host> <db-port> <database>...
       local host=$1 port=$2 d; shift 2
       for d in "$@"; do
           psql "host=$host port=$port dbname=$d user=avnadmin sslmode=require" \
               -c "ALTER DATABASE $d OWNER TO $d" -c "ALTER SCHEMA public OWNER TO $d" \
               -c "SELECT rolname, rolsuper, rolcreaterole, rolcreatedb FROM pg_roles WHERE rolname = '$d'"
       done
   }
   owners <dev-db-host> <dev-db-port> dev_restore_test dev_ae_restore_test     # the 17 service
   owners <admindev-db-host> <admindev-db-port> admindev_restore_test          # admindev's 18 service
   # each: <name>|f|f|f
   ```

   These users get no right on the sites' own databases (they own nothing there).
6. **The scratch database URL** in each `settings.env`. First delete an empty
   `RESTORE_TEST_DATABASE_URL=` line copied from a template (one line per key: the
   settings loader keeps the last, and the counts below expect 1), then append the real one: this asks for the host and port
   (from the panel of the site's service: admindev's is its own) and the user's password
   (not echoed), and URL-encodes the password.
   Run it once per site (`dev` / `dev_restore_test`, `dev-ae` / `dev_ae_restore_test`,
   `admindev` / `admindev_restore_test`):

   ```sh
   site=dev; db=dev_restore_test
   sudo -u mytp-$site sed -i '/^RESTORE_TEST_DATABASE_URL=$/d' /srv/mytp-$site/shared/settings.env
   sudo -u mytp-$site DB=$db SITE_NAME=$site python3 -c '
   import getpass, os, urllib.parse
   db, site = os.environ["DB"], os.environ["SITE_NAME"]
   host = input("Database host: ").strip()
   port = input("Database port: ").strip()
   password = urllib.parse.quote(getpass.getpass(f"{db} password: "), safe="")
   with open(f"/srv/mytp-{site}/shared/settings.env", "a") as f:
       f.write(f"RESTORE_TEST_DATABASE_URL=postgres://{db}:{password}@{host}:{port}/{db}?sslmode=require\n")
   '
   sudo grep -c '^RESTORE_TEST_DATABASE_URL=' /srv/mytp-$site/shared/settings.env    # 1
   ```

   `DB_SSLMODE=verify-full` and `DB_SSLROOTCERT` apply to it too (the site's service and
   its CA). Check the connection as the site's user (prints names only):

   ```sh
   sudo -u mytp-$site sh -ec 'url=$(sed -n "s/^RESTORE_TEST_DATABASE_URL=//p" /srv/mytp-'$site'/shared/settings.env)
   psql "$url" -qAt -c "SELECT current_user, current_database(),
       (SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = '\''public'\'')"'
   # e.g. dev_restore_test|dev_restore_test|dev_restore_test
   ```

7. **The restore identity of each site**, made on the server with the live release (it
   needs mytp-core 0.18.0 and the site's KMS settings; dev-ae's is wrapped by dev's EU
   service key, like its field keys). The identity goes straight into the KMS-wrapped
   file; only the public key is printed, and it goes straight into `settings.env`, after
   an empty `BACKUP_AGE_RESTORE_RECIPIENT=` line is deleted:

   ```sh
   for s in dev dev-ae admindev; do
       sudo -u mytp-$s sed -i '/^BACKUP_AGE_RESTORE_RECIPIENT=$/d' /srv/mytp-$s/shared/settings.env
       (cd /srv/mytp-$s/current && sudo -u mytp-$s sh -ec \
           "line=\$(./venv/bin/python manage.py generate_restore_identity)
           printf '%s\n' \"\$line\" >> /srv/mytp-$s/shared/settings.env")
       sudo ls -l /srv/mytp-$s/shared/restore-identity.json                                  # -rw------- mytp-<site>
       sudo grep -c '^BACKUP_AGE_RESTORE_RECIPIENT=' /srv/mytp-$s/shared/settings.env        # 1
       sudo grep -c '^BACKUP_AGE_RESTORE_RECIPIENT=age1' /srv/mytp-$s/shared/settings.env    # 1
   done
   ```

   Nothing goes to the password manager: the team key is the backup of every dump. To
   replace a lost or damaged identity later, run the command with `--replace` and
   replace the `BACKUP_AGE_RESTORE_RECIPIENT` line with the one it prints.
8. **Timers.** First check that each site's **live** release runs mytp-core 0.18.0 or
   newer: an older one cannot read the new `jobs.conf` (its fourth field), and once
   `provision.sh` installs that file every job of the site would fail:

   ```sh
   for s in dev dev-ae admindev; do
       printf '%s ' $s; sudo -u mytp-$s /srv/mytp-$s/current/venv/bin/python -c 'import mytp_core; print(mytp_core.__version__)'
   done   # 0.18.0 (or newer) for each; otherwise wait for that site's deploy
   ```

   Then re-provision each site from up-to-date copies: dev and dev-ae from the merged
   portal `deploy/` (`~/deploy`); admindev from `~/deploy-admindev`, the same merged
   portal `deploy/` with the admin repo's `jobs.conf` and `staging.env.example` copied
   in (the admin README, "Server setup" step 3), always with
   `WSGI_MODULE=mytp_admin.wsgi`:

   ```sh
   bash ~/deploy/provision.sh dev dev.mytpdso.com mytp-team < /dev/null
   bash ~/deploy/provision.sh dev-ae dev-ae.mytpdso.com mytp-team < /dev/null
   WSGI_MODULE=mytp_admin.wsgi bash ~/deploy-admindev/provision.sh admindev admindev.mytpdso.com mytp-team < /dev/null
   systemctl list-timers 'mytp-*-job@restoretest.timer'    # three: Sun 21:30 (dev), 22:30 (dev-ae), 23:30 (admindev) UTC
   ```

9. **First backup of each site**, now with both keys and under its own prefix:

   ```sh
   for s in dev dev-ae admindev; do
       sudo systemctl start mytp-$s-job@backupdb
       sudo journalctl -u mytp-$s-job@backupdb -n 5 --no-pager | grep 'backupdb: uploaded'
   done
   # "uploaded staging-dev/mytreatplan-...dump.age (... bytes) to ..., 2 recipient(s)", and
   # staging-dev-ae/mytreatplan-..., staging-admindev/mytp-admin-..., each with 2 recipient(s)
   ```

10. **First restore test of each site**, one after the other:

    ```sh
    for s in dev dev-ae admindev; do
        sudo systemctl start mytp-$s-job@restoretest
        sudo journalctl -u mytp-$s-job@restoretest -n 5 --no-pager | grep restoretest
    done
    # restoretest: ok site=dev dump=... migrations=<n>/<n> users=<n> in ...s (then dev-ae, admindev)
    ```

    Compare the user counts with the live ones ("Restore test (manual)" below has the
    command). Then the failure path, once, on dev (an unreachable scratch database; the
    variable beats `settings.env`):

    ```sh
    cd /srv/mytp-dev/current
    sudo -u mytp-dev RESTORE_TEST_DATABASE_URL=postgres://dev_restore_test@127.0.0.1:1/dev_restore_test \
        ./venv/bin/python manage.py runjob restoretest
    # exits non-zero: "restoretest: site=dev code=scratch-db: could not connect (OperationalError ...)"
    ```

    Sentry shows one issue in environment `dev` with that text and no password, host or
    key; the alert email goes to devops@mytreatplan.com.
11. **Sentry monitors.** `mytp-dev-restoretest`, `mytp-dev-ae-restoretest` and
    `mytp-admindev-restoretest` appear at their first run: disable them as the others
    while the plan has no crons (enable them, with **Notify** devops@mytreatplan.com,
    after the plan upgrade).
12. **UptimeRobot.** Add two monitors as in step 9: `https://dev-ae.mytpdso.com/healthz`
    and `https://admindev.mytpdso.com/healthz` (HTTP(s), 5 minutes, alert contact
    devops@mytreatplan.com). The dashboard shows three monitors Up.
13. **The next morning**, as the bucket owner (step 1's terminal): one fresh dump under
    each prefix, nothing new under `staging/`:

    ```sh
    for p in staging-dev/ staging-dev-ae/ staging-admindev/ staging/; do
        aws --endpoint-url https://s3.sbg.io.cloud.ovh.net --region sbg s3api list-objects-v2 \
            --bucket mytp-backups-staging --prefix "$p" --query 'Contents[-1].[Key,LastModified]' --output text
    done
    ```

**Rollback below mytp-core 0.18.0.** Once step 8 has installed the new `jobs.conf`
(`/srv/mytp-<site>/shared/jobs.conf`, with the per-site `restoretest` lines), a release
with an older mytp-core cannot read it, and every job of that site fails (`runjob`
reads the installed copy). Before pointing `current` back at such a release ("Rollback"),
re-provision the site from the `deploy/` of that older commit (`git archive <sha>
deploy`; admindev: with the admin repo's `jobs.conf` of its commit), so the installed
`jobs.conf` and timers match it; then roll back. Rolling forward again needs step 8.

### Restore test (manual)

Proves the dumps can be restored, by hand (before a production go-live, after a change
to the backups, or when the weekly job fails and the cause is unclear). On a team Mac,
never on the server, into a local, empty database. Needs `age`, PostgreSQL 18 client tools (`pg_restore`, `psql`: the
server's `pg_dump` is 18 since epic-platform entry 14, and `pg_restore` cannot read a dump
from a newer `pg_dump`), a local PostgreSQL 18, and either the `aws` CLI with the S3 keys
or a dump downloaded by hand (a Mac with `postgresql@17`: `brew services stop
postgresql@17` first, then install 18 as below):

```sh
brew install age postgresql@18 awscli
export PATH="$(brew --prefix postgresql@18)/bin:$PATH"   # keg-only formula
brew services start postgresql@18
createdb mytp_restore_test
# The bucket keys from the password manager, in the environment (never as arguments):
export AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=...
export BACKUP_S3_ENDPOINT=https://s3.sbg.io.cloud.ovh.net BACKUP_S3_REGION=sbg BACKUP_S3_BUCKET=mytp-backups-staging BACKUP_PREFIX=staging-dev/
# The private key from the password manager, in a temp file only for the run. Never
# inside the repository folder or another synced folder (Google Drive, iCloud):
KEY=$(mktemp) && nano "$KEY"     # paste the whole key entry
bash deploy/restore-db.sh --identity "$KEY" --latest
#   or --object staging-dev/mytreatplan-<...>.dump.age, or --file <downloaded>.dump.age
#   --dry-run runs every check without restoring.
#   admindev: BACKUP_PREFIX=staging-admindev/ and --basename mytp-admin --user-table staff_user
rm "$KEY"; unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
```

The script refuses any target whose name does not end in `_restore_test` (default
`mytp_restore_test`), any target that is not empty, and a non-local `PGHOST`. `--latest`
takes the newest `<BACKUP_PREFIX><basename>-<UTC time>.dump.age` by the time in its name
(prefix and basename: the admin site's `mytp-admin-...` dumps are never taken for the
portal, nor the reverse). It decrypts
in a pipe straight into `pg_restore --single-transaction` (no plaintext file), then prints
the number of applied migrations and of users. Compare them with staging:

```sh
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from django.db.migrations.recorder import MigrationRecorder; from django.contrib.auth import get_user_model; print(MigrationRecorder.Migration.objects.count(), get_user_model().objects.count())"
```

(Anything that changed on staging after the dump was taken shows up as a difference;
run `backupdb` by hand just before the test to compare like with like.) Afterwards:
`dropdb mytp_restore_test`. Record the test below in a pull request.

| Date | Object restored | Migrations / users (dump vs staging) | By |
|------|-----------------|--------------------------------------|----|
| 2026-10-12 | `staging/mytreatplan-20261012T155153Z.dump.age` | 19 / 0 vs 19 / 0 | devops |

To recover for real (region lost): restore the latest dump the same way, by hand,
into the new database service with `age --decrypt -i <key> <dump> | pg_restore --no-owner
--no-privileges -d <new database>`; `restore-db.sh` only restores into `*_restore_test`
on purpose. Then follow "After a restore: invoice numbering" below before the site serves
traffic.

### After a restore: invoice numbering (restore-safe numbering, AD-7)

A restored portal database rewinds each invoice and credit-note counter (`InvoiceSeries`),
and the next invoice would reuse a number already issued and already in the admin site's
accounting copy. So after **any** restore of a portal database (dev, dev-ae or a
production region; a restore from a `backupdb` dump, or an OVHcloud managed restore or
fork, see "Backups and restore" above), before the site serves traffic. `<site>` is the
site's name (`dev`, `dev-ae`, a region's site):

1. Right after the restore, **before starting the services**, apply migrations (a dump
   older than migration `invoices.0003` has no hold table) and put numbering on hold. The
   hold is a database row, so it survives restarts. If the site is **still running**
   against the restored database (an in-place OVHcloud restore or a fork the site was
   pointed at), run `--hold-only` at once, as the very first thing:

   ```sh
   cd /srv/mytp-<site>/current
   sudo -u mytp-<site> ./venv/bin/python manage.py migrate
   sudo -u mytp-<site> ./venv/bin/python manage.py resume_invoice_numbering --hold-only
   ```

   While the hold is on, no invoice or credit note is numbered and no refund starts: a
   payment confirmed meanwhile rolls back (the order stays pending payment) and the
   expiry job expires nothing.
2. Once the admin site is reachable, resume:

   ```sh
   sudo -u mytp-<site> ./venv/bin/python manage.py resume_invoice_numbering
   ```

   It asks the admin site (hub lookup `invoice-series-highest`, this region only) for the
   highest number of each series, raises every counter that is behind, creates a series
   the admin knows and the portal lacks, lifts the hold and prints each series. Then it
   re-checks every order still pending payment that has an open gateway attempt (even one
   whose session has expired), re-reading it at the gateway (the gateway's webhook retries give up after about 2 h 42 min, so
   a payment made during a long hold would otherwise stay unconfirmed), and prints one line
   per order confirmed and a count; a failure on one order is reported and does not stop
   the others. Counters only go up, so running it again changes nothing. If the admin site
   cannot answer, the hold stays on and the command exits non-zero: run it again later.
   (`manage.py hub_lookup invoice-series` prints the same answer without changing
   anything.)

Known gap, accepted: an invoice issued in the seconds before the failure that never
reached the admin site through the outbox is lost in both places and its number can be
reused; point-in-time recovery keeps that window to seconds. The admin site logs a Sentry
error (`accounting.events`, "issued twice") when an `invoice.issued` arrives with a number
it already holds under another invoice, and does not apply it.

## Object storage

Doctors' files (records, STL files, photos; up to 1 GiB each) go from the browser
straight to the region's bucket with presigned S3 multipart (AD-9, the `storage` app).
The site signs every S3 request with its own S3 user's keys (the browser never sees
them), keeps one `StoredObject` per completed upload (the file name field-encrypted) and
deletes through a background task that leaves a `DeletionTrace` (kept for good).

| What | dev |
|------|-----|
| Bucket | `mytp-dev-files`, OVHcloud Object Storage **GRA** (the database's region; never the backup bucket), owner `mytp-backup-admin` |
| Keys | `STORAGE_*` in `shared/settings.env` (`deploy/staging.env.example`): the site's S3 user `mytp-dev-files`, limited to this bucket |
| Object keys | `quarantine/<uuid>` on upload; `clean/<uuid>` once scanned clean (entry 12, "Scanning"); a rejected file is deleted. Server-made; never a file name |
| Downloads | `clean` objects only, for every purpose (decision 2026-11-07); never one in quarantine or rejected |
| Signed URLs | 15 minutes per upload request; downloads 5 minutes, each recorded first in the access log (`integration_remoteaccess`, resource `stored_object`: object UUID and purpose, reason, the user's UUID, IP and browser, never the name; see [Remote reads and the access log](#remote-reads-and-the-access-log)); eventlog kind `file` before entry 5 |
| Uploads | multipart only, 16 MiB parts; 1 GiB limit per file by default (per purpose) |
| Abandoned uploads | aborted by the bucket's lifecycle rule after `STORAGE_ABORT_INCOMPLETE_DAYS` (7) days |
| Sweep | hourly `sweepstorage` job (`manage.py sweep_storage`, :20 UTC): deletes `quarantine/` objects with no `StoredObject` row older than a day (an upload whose recording never came) or over their purpose's limit, forgets expired pending uploads, enqueues again deletions not done yet (`delete_requested_at`) and scans of objects still in quarantine after an hour, and deletes (as the system) the uploads a purpose never claimed (`unclaimed_after`: a profile photo not attached 6 hours after its upload); prints counts only. Its timer reaches a site when `provision.sh` runs again; on a site without the bucket settings it skips the bucket step |
| Encryption at rest | SSE-S3 (AES256) by default on the bucket |
| Purposes | `profile_photo` (the doctor's profile photo, epic-doctor-profile entry 4, "Profile photo" below). The staging-only sample purpose and its page `/en/storage/sample/` were retired with it (now 404); a leftover `STORAGE_SAMPLE_UPLOADS` line in `settings.env` is ignored, and its old `sample` objects are never served (no purpose); delete them with `manage.py shell` if wanted |
| dev-ae | none yet: its own EU bucket and S3 user come later (`STORAGE_*` stay unset there) |

No key, URL, file name or credential goes into a task argument, a log line or Sentry
(AD-23); the admin site shows no files.

### Bucket and S3 users

The bucket exists (made for the upload spike, entry 2), owned by the admin user
`mytp-backup-admin`, whose keys stay in the team password manager and never go on the
server: only the bucket **owner** can set its lifecycle rule (another user gets
`AccessDenied` even with `s3:*`). For a new region's bucket, do the same: Object Storage →
*Create object container*, S3 API, the region's location, private, linking the admin user
as owner.

The site's S3 user (`mytp-dev-files`; Public Cloud → Users & Roles, role *ObjectStore
operator*, then Object Storage → *S3 users* → generate its credentials) gets only this
policy (import it; replace the bucket name). No bucket-configuration actions: the owner
sets those.

```json
{
  "Statement": [{
    "Sid": "PortalFiles",
    "Effect": "Allow",
    "Action": [
      "s3:PutObject", "s3:GetObject", "s3:DeleteObject", "s3:ListBucket",
      "s3:GetBucketLocation", "s3:ListBucketMultipartUploads",
      "s3:ListMultipartUploadParts", "s3:AbortMultipartUpload"
    ],
    "Resource": ["arn:aws:s3:::mytp-dev-files", "arn:aws:s3:::mytp-dev-files/*"]
  }]
}
```

OVHcloud applies a new policy gradually: for several minutes after an import, requests may
get `403 AccessDenied` (the widget retries a refused part once, then the upload fails).
Wait about ten minutes before testing.

### CORS, lifecycle and encryption

`manage.py storage_bucket --apply` sets, one at a time, the CORS rule (the origins in
`STORAGE_CORS_ORIGINS`, default `SITE_URL`; methods GET, PUT, POST, DELETE; header
`Content-Type`; `ETag` exposed), the lifecycle rule `abort-incomplete-multipart-uploads`
(abort uploads not finished `STORAGE_ABORT_INCOMPLETE_DAYS` days after they started;
this replaces the spike's 1-day rule) and default encryption SSE-S3, then reads each back.
A refusal prints `set <name>: REFUSED <code> (HTTP <status>): <message>` and the command
exits naming it. Its output never contains the keys.
`STORAGE_ABORT_INCOMPLETE_DAYS` defaults to 7; set it only to change the lifecycle period
(then run `--apply` again).

Staff uploads from the admin site (STL files, epic-case-lifecycle 10.9; case study files,
epic-clinical-ops 11.14; later the treatment videos and the STL screen): the admin site's
browser sends each file straight to the region's bucket with one presigned PUT (15 minutes, up
to 1 GiB). Add the admin origin (for example `https://admin.mytpdso.com`, on staging
`https://admindev.mytpdso.com`) to that region's `STORAGE_CORS_ORIGINS`, next to the site's own
origin (the setting replaces the default `SITE_URL`, so keep it in the list), and run
`manage.py storage_bucket --apply` again; the rule's methods already include PUT. Without the
admin origin the browser refuses the upload before it starts. The doctor's downloads are
unchanged.

It needs the bucket owner's keys, passed in the environment for that one command (the
environment overrides `settings.env`). Typed at a prompt (not echoed, not in the shell
history), on the staging host:

```sh
cd /srv/mytp-dev/current
read -rs OWNER_ACCESS_KEY; read -rs OWNER_SECRET_KEY     # paste each, then Enter
sudo -u mytp-dev env STORAGE_ACCESS_KEY="$OWNER_ACCESS_KEY" STORAGE_SECRET_KEY="$OWNER_SECRET_KEY" \
    ./venv/bin/python manage.py storage_bucket --apply
unset OWNER_ACCESS_KEY OWNER_SECRET_KEY
```

(While it runs, the keys are visible in the host's process list to its administrators.)
Read it back at any time with the site's own keys:

```sh
sudo -u mytp-dev ./venv/bin/python manage.py storage_bucket --inspect
#   CORS: 1 rule(s) ... expose ['ETag'] ...; lifecycle: ... abort-incomplete-after 7 day(s);
#   encryption: AES256; incomplete uploads: <n> (each quarantine/<uuid> with its start time)
```

If the site's user may not read the bucket configuration, those three lines show
`AccessDenied`; run `--inspect` the same way as `--apply` instead.

### Staging checks (dev, with the sample page)

> These checks (1.11, 1.12) ran on the staff sample page, retired with epic-doctor-profile
> entry 4. To repeat one, upload through the profile photo (5 MiB, images only) instead;
> the large-file checks need a purpose of up to 1 GiB, which only later stories bring.

Log in at `https://dev.mytpdso.com/admin/` with a staff account, open
`https://dev.mytpdso.com/en/storage/sample/` and copy the page's event log into the
story's results after each test. Test files only, never patient data
(`dd if=/dev/urandom of=~/Desktop/storage-1g.bin bs=1m count=1024; shasum -a 256 ~/Desktop/storage-1g.bin`).

- **T1** Chrome, 1 GB: the log ends with `stored <uuid>: 1073741824 bytes (matches)`.
  Record the measured time and MiB/s (the `uploaded ... in <s> s, <n> MiB/s` line) in the
  story's results, against the spike's 4.7 MiB/s. Uppy 6.0.5 sends one file's 16 MiB parts
  one after another (`limit: 3` is across files; user decision after review).
- **T3** Network drop: turn Wi-Fi off for about 30 s at about 30 %, back on, then press
  Uppy's retry. Record whether it **resumed** (`signed ListParts`, no new
  `signed CreateMultipartUpload`) or restarted, and that it completes.
- **T4** Checksum: once the scan has passed the T1 (or T3) object (state `clean`;
  Reload), Download it within 5 minutes; `shasum -a 256` matches the original.
- **T5** Abandoned upload: start a 1 GB upload, close the tab at about 20 %;
  `storage_bucket --inspect` lists it. More than 7 days later (OVHcloud may apply the
  rule a day late): `incomplete uploads: 0`.
- **T7** Gates: `/en/storage/sample/` answers 404 in a private window, for a non-staff
  account, and on dev-ae (setting off).
- **Download expiry:** copy a Download link's target (the redirect) and open it again
  5 minutes and 1 second later: OVHcloud refuses it (`AccessDenied`, request has
  expired). The access record is there:
  `sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from integration.models import RemoteAccess; print(RemoteAccess.objects.filter(resource='stored_object').values_list('outcome', 'purpose', 'access_reason', 'at')[:5])"`.
- **Sweep:** `sudo -u mytp-dev ./venv/bin/python manage.py sweep_storage` prints
  `sweep_storage: <n> pending uploads forgotten, orphan objects <n> deleted, <n> deletions
  enqueued again, <n> scans enqueued again, <n> waiting for a scan over 6 hours, <n>
  unclaimed objects deleted`; after the merge, run `provision.sh dev` again
  for its timer.
- **Delete:** Delete an object; with the worker running, it disappears from the list and
  from `--inspect`'s bucket, and its trace is there:
  `... shell -c "from storage.models import DeletionTrace; print(DeletionTrace.objects.values_list('object_id', 'actor_type', 'deleted_at')[:5])"`.

The spike's leftover objects under `spike/` can be deleted in the OVHcloud panel.

### Scanning

> **Before this story's first deploy to a site with storage (dev):** add
> `STORAGE_CLAMD_SOCKET=/run/clamav/clamd.ctl` to its `shared/settings.env`. Without it the
> check `storage.E004` fails `migrate`, and the release is rolled back. See
> [Setup (dev)](#setup-dev), step 1.

Every upload is virus-scanned before anyone can download it (AD-9, E6; epic-platform
entry 12). Recording an upload (`/storage/complete/`) enqueues
`storage.tasks.scan_object_task(<uuid>)`; the site's **scan worker** streams
`quarantine/<uuid>` from the bucket to clamd (INSTREAM over its unix socket) and then:

| clamd answers | Result |
|---------------|--------|
| `OK` | server-side copy to `clean/<uuid>` (before any row lock), then quarantine object deleted, state `clean`: downloadable by its purpose. If the object's deletion was asked meanwhile, the deletion wins and the clean copy is deleted too |
| `<signature> FOUND` (a virus; or `Heuristics.Limits.Exceeded.*`, `Heuristics.Encrypted.*`, `Heuristics.Broken.Executable`: not fully scanned) | **rejected**: the object is deleted from the bucket, the row kept with state `rejected` (never downloadable), a `DeletionTrace` by the system |
| `INSTREAM size limit exceeded. ERROR` (the file is over `StreamMaxLength`) | rejected, the same way (`limit_exceeded`) |
| any other `... ERROR`, an unknown or garbled answer, or any answer before the end of the stream that is not a FOUND or an ERROR (decision 2026-11-08) | **undecided** (`scan_error`): stays `quarantine`, never downloadable, retried like "clamd unavailable" below, one Sentry message after the last attempt |
| (no scan) the object is under neither `quarantine/` nor `clean/` (a rerun after an interrupted rejection) | rejected, outcome `missing` |
| nothing (socket refused, timeout, closed) or an S3 error | nothing changes (stays `quarantine`); retried after 1, 2, 4, 8, 16 minutes, then one Sentry message (`Stored object scan failed after 6 attempts: <uuid> (clamd_unavailable)`, or `(scan_error)` / `(s3_error)`); the hourly sweep enqueues it again while it is still in quarantine after an hour (unless a scan of it is already waiting or running) |

A scan that runs twice (a deploy restart) has one outcome; a rerun after the copy to
`clean/` finishes the promotion without a second copy. Log lines and Sentry carry the
object's UUID and the outcome code (`clean`, `infected`, `limit_exceeded`,
`unscannable`, `scan_error`, `missing`, `clamd_unavailable`, `s3_error`) only, and the
signature name for a FOUND; never the file name, a key or a URL. When any object has
waited more than 6 hours for its scan, each hourly sweep sends one Sentry message with
their count only (`<n> stored object(s) waiting for their virus scan for more than 6
hours`): the scan worker or clamd is down. No user is notified; the profile
photo's "My details" block shows its state ("Photo being checked", or the reject message).

| What | Value |
|------|-------|
| Version | ClamAV from Debian 13's packages (1.4 LTS line, 1.4.3 at the time of writing; decision 2026-11-07, amending the architecture's "1.4.6 or later"), kept current by apt and Debian security updates. When 1.4.6 or later reaches Debian, upgrade: `apt-cache policy clamav` shows the candidate; `sudo apt-get install --only-upgrade clamav clamav-daemon clamav-freshclam` |
| Packages and units | host-wide, installed by `provision.sh` (any site's run): `clamav-daemon` (clamd) and `clamav-freshclam` (signature updates, hourly), both enabled |
| Configuration | `/etc/clamav/clamd-mytp.conf` from `deploy/clamav/clamd.conf`, read through the drop-in `/etc/systemd/system/clamav-daemon.service.d/mytp.conf`; Debian's own `/etc/clamav/clamd.conf` is left as the package wrote it (`clamdscan` and freshclam read it; same socket) |
| Limits | `StreamMaxLength` and `MaxFileSize` 1025M (just above the largest purpose limit, 1 GiB; `storage.purposes` refuses a larger one); `MaxScanSize` 2100M, because it counts an archive and what it unpacks (11.14: a 1 GiB archive needs about twice the limit); `MaxScanTime` 10 minutes; archive and recursion limits at clamd's defaults. `AlertExceedsMax`, `AlertEncrypted*`, `AlertBrokenExecutables` on: a file clamd cannot fully scan is FOUND, never OK. `AlertBrokenMedia` **off** (decision 2026-11-08): malformed images and media are scanned like any file, not rejected for being malformed |
| Socket | `/run/clamav/clamd.ctl`, mode 0660, group `clamav` (also on Debian's `clamav-daemon.socket`, drop-in `clamav-daemon.socket.d/mytp.conf`); each portal site user is in the group, and the scan worker unit has `SupplementaryGroups=clamav`. `STORAGE_CLAMD_SOCKET=/run/clamav/clamd.ctl` in `shared/settings.env` (check `storage.E004` refuses storage without it) |
| Memory | clamd holds the signatures in memory (about 1 to 1.5 GB); `ConcurrentDatabaseReload no`, so a reload does not hold a second copy (scans wait during it). freshclam also loads each new database once to test it (`TestDatabases`, on by default): about 1 GB more for a few seconds after each update. If memory gets tight, set `TestDatabases no` in `/etc/clamav/freshclam.conf` (or `sudo dpkg-reconfigure clamav-freshclam`) and restart `clamav-freshclam`. Spool for streamed files: `/var/lib/clamav/tmp` (not `/tmp`, a RAM tmpfs on Debian 13) |
| AppArmor | Debian enforces the profile `/etc/apparmor.d/usr.sbin.clamd`. Its local include `/etc/apparmor.d/local/usr.sbin.clamd` (from `deploy/clamav/apparmor-usr.sbin.clamd`) lets clamd read `clamd-mytp.conf` and use the spool; `provision.sh` reloads the profile when that file changes and AppArmor runs |
| Scan worker | `mytp-<site>-scan-worker.service` (`deploy/systemd/scan-worker.service.template`): `db_worker --backend scans --queue-name scans`, the `scans` task backend only, so a long scan never holds the main worker; `requeue_interrupted_tasks --backend scans` before each start. It follows `mytp-<site>-worker` (`PartOf`, `WantedBy`): release.sh's stop before `migrate` and restart after the switch apply to it, with no extra sudoers rule. Installed by `provision.sh` once the live release has `storage/clamd.py` (portal sites only; never admindev). Logs: `journalctl -u mytp-dev-scan-worker`. The `prunescans` job prunes its task results like `prunetasks` |

#### Setup (dev)

```bash
# 1. FIRST, before this story's first deploy, on the server as debian: the settings
#    line (with your editor). The check storage.E004 fails `migrate`, and so the
#    release, on a site that uses storage without it.
sudo -u mytp-dev "$EDITOR" /srv/mytp-dev/shared/settings.env
#   STORAGE_CLAMD_SOCKET=/run/clamav/clamd.ctl

# 2. Once the release is live (CI deploy), from an up-to-date copy of deploy/:
bash deploy/provision.sh dev dev.mytpdso.com <htpasswd-user>
# The first run installs ClamAV and downloads the signatures (a few minutes), adds
# mytp-dev to the group clamav, and installs and starts mytp-dev-scan-worker. Uploads
# recorded between the deploy and this run wait in quarantine; the sweep scans them.
```

dev-ae has no bucket yet (no `STORAGE_*`), so it needs no setting; its scan worker is
installed by its own `provision.sh dev-ae` run once its release is live, and idles. A
rollback to a release before this story leaves the scan worker failing (that release has
no `scans` backend); stop it with `sudo systemctl stop mytp-dev-scan-worker` until the
next release.

#### Checks on staging

```bash
clamdscan --version                         # ClamAV 1.4.x/<signature version>/<date>
sudo aa-status | grep clamd                 # /usr/sbin/clamd in the enforce list
systemctl status clamav-daemon clamav-freshclam --no-pager
sudo journalctl -u clamav-freshclam -n 20 --no-pager   # "daily.cld updated" / "is up-to-date"
ls -l /run/clamav/clamd.ctl                 # srw-rw---- clamav clamav
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py clamd_check
#   clamd: ClamAV 1.4.3/<n>/<date>
#   signatures: current (<date>)      (fails when they are more than 3 days old)
sudo -u mytp-dev ./venv/bin/python manage.py check   # no storage.E004
systemctl status mytp-dev-scan-worker --no-pager
```

With the sample page (`/en/storage/sample/`, Reload after each upload; record the event
log and the outcome in the story's results):

- **1 GB random file** (T1's), first: state `clean` after the scan (a minute or two),
  then Download works (T4). Then check that AppArmor refused nothing:
  `sudo journalctl -k --since -15min | grep -i denied` prints nothing (a `DENIED` line
  naming clamd means the local AppArmor file is missing a path).
- **EICAR:** save the [EICAR test string](https://www.eicar.org/download-anti-malware-testfile/)
  as `eicar.txt` and upload it: state `rejected`, no Download button, no `clean/` object
  (`storage_bucket --inspect`), a `DeletionTrace` with actor `system`;
  `journalctl -u mytp-dev-scan-worker` shows `object <uuid> rejected (infected,
  Win.Test.EICAR_HDB-1)`.
- **Above the limit:** no purpose allows more than 1 GiB, so lower the limit for the
  test: set `StreamMaxLength 10M` in `/etc/clamav/clamd-mytp.conf`,
  `sudo systemctl restart clamav-daemon`, upload a 20 MB file: `rejected`
  (`limit_exceeded`). Then run `provision.sh dev` again (it restores the file and
  restarts clamd).
- **Encrypted zip:** `zip -e -P test secret.zip eicar.txt` and upload it: `rejected`
  (`unscannable`, `Heuristics.Encrypted.Zip`).
- **clamd down:** `sudo systemctl stop clamav-daemon clamav-daemon.socket`, upload a
  small file: it stays `quarantine` and the worker log shows `undecided
  (clamd_unavailable), attempt 1 of 6`. Restart clamd
  (`sudo systemctl start clamav-daemon.socket clamav-daemon`); after the next retry (or,
  more than an hour later, after `manage.py sweep_storage` reports `1 scans enqueued
  again`), the file is `clean`. Left down for more than 6 hours, the sweep's Sentry
  message (count only) appears.

### Profile photo

The first real purpose, `profile_photo` (accounts.photo, epic-doctor-profile entry 4): a
doctor uploads one image from "My details" -> "Upload a photo" (`/en/settings/photo/`).

| What | Value |
|------|-------|
| Files | JPEG, PNG or WebP only (declared type checked by the widget and again at sign; SVG, GIF, HEIC refused), at most 5 MiB, one file per upload |
| Checks | the virus scan, then `accounts.photo.check_image` (Pillow): a real JPEG, PNG or WebP of its declared type, at most 6000 x 6000 px, fully decodable, decompression-bomb guard on. A refusal is a scan rejection with outcome `invalid_content` (`object <uuid> rejected (invalid_content)` in the scan worker's journal) |
| Unclaimed | an upload never attached (the tab closed after it) is deleted by the hourly sweep 6 hours later, as the system |
| One photo | a new upload waits as pending (the old photo or the initials stay); once clean it replaces the photo and the old one is deleted with its trace (actor: the doctor). A second pending upload replaces the first (deleted, traced) |
| Shown | header avatar, home card, settings card, "My details": one presigned inline link per page request, owner only, no access-log row (AD-9 exception); the initials if the link cannot be made |
| Delete | "Delete photo" asks for confirmation, then unlinks and deletes the photo and any pending upload (trace with a blank patient code). Account erasure deletes them too (actor: the staff member), and the purge detaches and deletes any object still owned |
| Regional | never in `client.updated`, never on the admin site; no staff view yet (owner-only downloads) |

Staging checks (dev; a test doctor, test images only):

```bash
cd /srv/mytp-dev/current
# After each upload, the scan worker's verdict (UUID and outcome only):
sudo journalctl -u mytp-dev-scan-worker -n 20 --no-pager
# The object, its state and owner, and the photo links (no name, no key):
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from storage.models import StoredObject as S; print(list(S.objects.filter(purpose='profile_photo').values_list('pk', 'state', 'owner_id', 'delete_requested_at')[:5]))"
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from accounts.models import Profile as P; print(list(P.objects.exclude(photo=None, photo_pending=None).values_list('user_id', 'photo_id', 'photo_pending_id')))"
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from storage.models import DeletionTrace as T; print(list(T.objects.values_list('object_id', 'actor_type', 'patient_code', 'deleted_at')[:5]))"
```

- **Clean upload:** a small JPEG becomes `clean`, the profile's `photo_id`, and shows in
  the header, the home card and "My details" (by eye in a browser).
- **EICAR:** the EICAR string saved as `x.jpg` (declared `image/jpeg`): `rejected
  (infected, ...)`, the initials stay, "My details" shows "The photo could not be
  accepted; try another file." once.
- **Not an image:** a text file renamed `.jpg`: `rejected (invalid_content)`, the same
  message.
- **Delete:** "Delete photo", confirm: the initials on the next page; after the worker
  ran, the object is gone and its trace has `actor_type` `user` and a blank patient code.
- **Regional:** on admindev, the doctor's client record has no photo field
  (`client.updated` payload keys unchanged).

## Account archive

Epic-ordering 9.12 (AD-19): erasing a doctor in the admin only hides the account and its
patients (patients become `erased`; fiscal entities, shipping addresses and the profile
stay; maker logins and the photo still go at once). The daily `purgeerased` job, once
`purge_after` has passed, writes one `age`-encrypted, write-once object per account to a
**second bucket in the site's region**, checks it (size, SHA-256, COMPLIANCE lock,
retain-until) and only then deletes the live rows. A failed put or check keeps every live
row of that account and is retried by the next run (Sentry error, no personal data, the
count kept is printed). The job refuses to run (non-zero exit, nothing deleted) while any
`ARCHIVE_*` setting is unset. The object key is `accounts/<user uid>.json.age`; the
object holds the account and profile, consents, fiscal entities, shipping addresses,
patients with their work orders and stages, order and invoice summaries (numbers, dates,
amounts, patient codes) and deletion traces; never maker logins or names, or images.
The superuser's report on the archive is 9.13.

Runbook per site (dev, dev-ae), the steps marked (you) are the bucket owner's:

1. (you) OVHcloud Object Storage in the site's region, a **new** container with S3 Object
   Lock enabled **at creation** (it cannot be added later), private, storage class
   Standard Infrequent Access, linked to the owner `mytp-backup-admin`. Create an S3 user
   `mytp-<site>-archive` limited to it, with `s3:PutObject`, `s3:GetObject`,
   `s3:PutObjectRetention` and `s3:GetObjectRetention` (put, get, head and the retention calls
   the lock needs); no delete, no lifecycle, no bucket-configuration rights.
2. The archive identity, made on the server as the site's user, into its own KMS-wrapped
   file (kept for 9.13); the command prints the public key as `BACKUP_AGE_RESTORE_RECIPIENT=`,
   which becomes `ARCHIVE_AGE_RECIPIENT=`. Check `age-keygen` and `age` are installed:

   ```sh
   cd /srv/mytp-dev/current && sudo -u mytp-dev sh -ec \
       "RESTORE_AGE_IDENTITY_FILE=/srv/mytp-dev/shared/archive-identity.json \
        ./venv/bin/python manage.py generate_restore_identity | sed 's/^BACKUP_AGE_RESTORE_RECIPIENT=/ARCHIVE_AGE_RECIPIENT=/' \
        >> /srv/mytp-dev/shared/settings.env"
   sudo ls -l /srv/mytp-dev/shared/archive-identity.json     # -rw------- mytp-dev
   ```

3. In `shared/settings.env` (never printed): `ARCHIVE_BUCKET`, `ARCHIVE_ACCESS_KEY`,
   `ARCHIVE_SECRET_KEY` (the site's archive user), `ARCHIVE_AGE_RECIPIENT` (step 2),
   `ARCHIVE_RETENTION_YEARS` (no default: 25 on dev and dev-ae until the lawyer answers
   for the EU) and optionally `ARCHIVE_STORAGE_CLASS` (default `STANDARD_IA`). The
   endpoint and region are the file bucket's (`STORAGE_ENDPOINT`, `STORAGE_REGION`).
4. (you) Set the bucket's lifecycle and encryption with the bucket **owner's** keys, typed
   at a prompt as for the file bucket ("CORS, lifecycle and encryption"), then read it back:

   ```sh
   cd /srv/mytp-dev/current
   read -rs OWNER_ACCESS_KEY; read -rs OWNER_SECRET_KEY     # paste each, then Enter
   sudo -u mytp-dev env ARCHIVE_ACCESS_KEY="$OWNER_ACCESS_KEY" ARCHIVE_SECRET_KEY="$OWNER_SECRET_KEY" \
       ./venv/bin/python manage.py storage_bucket --archive --apply
   sudo -u mytp-dev env ARCHIVE_ACCESS_KEY="$OWNER_ACCESS_KEY" ARCHIVE_SECRET_KEY="$OWNER_SECRET_KEY" \
       ./venv/bin/python manage.py storage_bucket --archive --inspect   # lifecycle, encryption, object lock
   unset OWNER_ACCESS_KEY OWNER_SECRET_KEY
   ```

   An Object Lock bucket is versioned, so an Expiration alone would only add a delete
   marker. `--apply` sets two rules: Expiration after ceil(`ARCHIVE_RETENTION_YEARS` x
   365.25) + 1 days with `NoncurrentVersionExpiration` of 1 day, and removal of expired
   delete markers. Each object's own lock (now + the retention) ends first; the version is
   removed the day after it becomes noncurrent, when its lock has already ended.
5. Restart `mytp-<site>-gunicorn` and the worker after editing `settings.env`.

Check on dev: erase a test doctor with one patient, run the purge job after `purge_after`
(`sudo systemctl start mytp-dev-job@purgeerased`), see one object under the account's uid
with its retain-until date; the original version cannot be deleted or overwritten with the
archive keys (a new PUT only adds a version); the doctor and the patient are gone from the portal and the live tables;
invoices still show the patient code.

## Keys (KMS)

| What | Value |
|------|-------|
| KMS domain | OVHcloud KMS, region **GRA** (`eu-west-gra`), endpoint `https://eu-west-gra.okms.ovh.net`, domain id in `KMS_OKMS_ID` |
| Staging service key | `mytp-staging`: `oct`, 256 bits, wrapKey/unwrapKey/encrypt/decrypt, `SOFTWARE`; id in `KMS_SERVICE_KEY_ID` |
| Server credential | access certificate (mTLS) for IAM identity `mytp-kms-staging`, `/srv/mytp-dev/shared/kms-client.crt` + `.key` (mode 600); expires 2027-10-12 17:07 UTC |
| IAM policy | `mytp-kms-staging-datakeys`: `serviceKey/get`, `serviceKey/dataKey/create`, `serviceKey/dataKey/decrypt` on this domain only (enough for the field key provider, story 2.12: no new action) |
| Field keys | `FIELD_KMS_KEYS`, `BLIND_INDEX_KMS_KEY`: data keys wrapped by the staging service key, in `shared/settings.env` (never in the database); key ids and wrapped values (never plain) in the reference entry, superseded ones kept 30 days |
| Backup of the credential | none (private key never leaves the server); if lost, issue a new certificate. Reference entry (no secrets) "MyTreatplan staging KMS" in the team password manager |
| Production | separate domain/key/certificate, story 1.12 (may use `HSM`) |

**Envelope encryption** (`encryption-policy.md`): the app asks the KMS for a data key
(`POST .../servicekey/<keyId>/datakey`), gets it both plain and wrapped by the service
key, encrypts with the plain one in memory and stores only the wrapped one next to the
data. To read, it sends the wrapped key to `POST .../datakey/decrypt`. The service key
never leaves the KMS. `mytp_core.kms` (the mytp-core package) is the client (standard
library only); the field key provider `accounts.crypto.KMSKeyProvider` (story 2.12; a
re-export of `mytp_core.crypto.KMSKeyProvider`, either path works) builds on it. The
wrapped field keys live in `settings.env` (`FIELD_KMS_KEYS`, `BLIND_INDEX_KMS_KEY`), not
next to the data; each is unwrapped once per process (`datakey/decrypt`) and the plain key
stays in the process's memory only: never in a log, an error, Sentry, the database, the
cache or a file.

**Disaster recovery rests on the service key** (decisions 2026-10-14). There is no
plain-key escrow. Recovering the data needs both:

- (a) **the KMS service key and its domain, which must never be deleted.** **Deleting the
  service key, or losing the KMS domain, makes all personal data and its backups
  unrecoverable**, for good: every field key is wrapped by it.
- (b) **the wrapped values** of `FIELD_KMS_KEYS` and `BLIND_INDEX_KMS_KEY`: from
  `settings.env`, or, if the server is lost, from the password manager entry "MyTreatplan
  staging KMS". That entry holds the key ids and the wrapped values (wrapped only, never a
  plain key), updated at every generation and rotation. Restoring an older dump needs the
  wrapped values that were current when it was taken, so superseded wrapped values stay in
  the entry for 30 days after a rotation.

So:

- In OVHcloud IAM, restrict key deletion (and deactivation) to named administrators: only
  their own identities get a policy with `okms:apikms:serviceKey/delete` (and
  `deactivate`) on this domain; the server's identity never does, and no shared or root
  login is used for it.
- Never delete or deactivate the service key while any data or backup might still need it
  ("Rotate the service key").

**Daily check.** `kmscheck | kmscheck | *-*-* 04:00:00 UTC` in `jobs.conf`, so it runs via
`runjob` with Sentry check-ins. `manage.py kmscheck` gets the service key, generates a
256-bit data key, unwraps it and compares the bytes; it prints the key id and state, the
result and the certificate's expiry, and never the data key, the wrapped key or the
credential. It **fails 30 days before the certificate expires** (after still doing the
round trip), so Sentry alerts devops@mytreatplan.com in time to renew.

```sh
sudo systemctl start mytp-dev-job@kmscheck          # check now
sudo journalctl -u mytp-dev-job@kmscheck -n 50      # last runs
```

### Renew the access certificate

Do it when `kmscheck` reports "client certificate expires ..., within 30 days" (or
earlier). The new certificate goes in beside the old one, so nothing breaks meanwhile:

1. On the server, a new key and CSR (`-new` names, so the live files stay untouched):

   ```sh
   sudo -u mytp-dev sh -c 'umask 077 && openssl req -new -newkey rsa:3072 -nodes \
       -subj "/CN=mytp-kms-staging" \
       -keyout /srv/mytp-dev/shared/kms-client-new.key -out /srv/mytp-dev/shared/kms-client-new.csr'
   sudo cat /srv/mytp-dev/shared/kms-client-new.csr
   ```

2. KMS domain → *Generate an access certificate* with that CSR, validity 365 days,
   identity `mytp-kms-staging` only (the IAM policy applies to the identity, so it needs
   no change). Copy it to `/srv/mytp-dev/shared/kms-client-new.crt` (`install -m 600 -o mytp-dev
   -g mytp-dev`, as in step 11.3).
3. Test the new pair without touching `settings.env` (env vars beat the file):

   ```sh
   cd /srv/mytp-dev/current
   sudo -u mytp-dev KMS_CLIENT_CERT=/srv/mytp-dev/shared/kms-client-new.crt \
       KMS_CLIENT_KEY=/srv/mytp-dev/shared/kms-client-new.key ./venv/bin/python manage.py kmscheck
   ```

4. When it prints "round trip ok" with the new expiry, swap the files in:

   ```sh
   sudo -u mytp-dev mv /srv/mytp-dev/shared/kms-client-new.crt /srv/mytp-dev/shared/kms-client.crt
   sudo -u mytp-dev mv /srv/mytp-dev/shared/kms-client-new.key /srv/mytp-dev/shared/kms-client.key
   sudo rm /srv/mytp-dev/shared/kms-client-new.csr
   sudo systemctl restart mytp-dev-gunicorn            # new KMS calls use the new certificate
   sudo systemctl start mytp-dev-job@kmscheck
   ```

5. Update the expiry in the password manager reference entry and in the table above. Then delete the old certificate in the KMS panel (*Access certificates*),
   so the old private key no longer works anywhere.

If the private key may have leaked: do the same at once, and delete the old certificate
in the panel first.

### Rotate a field key

With the KMS provider (story 2.12), e.g. yearly, or at once if a key may have leaked.
Existing data stays readable throughout. Run each command yourself on the server, from
`/srv/mytp-dev/current`:

1. **New key, first.** `sudo -u mytp-dev ./venv/bin/python manage.py generate_kms_field_key
   kms<UTC date>T<time>` prints one entry, `<key_id>:<wrapped key>` (the plain key is
   discarded). Put it **first** in `FIELD_KMS_KEYS`, keeping the current entries after it
   (comma-separated, no spaces), and add the key id and its wrapped value to the reference
   entry "MyTreatplan staging KMS". Keep the superseded wrapped values there for 30 days
   after the rotation (older dumps need them), then remove them.
2. **Restart.** `manage.py check` (no issues), `manage.py kmscheck` (every key unwrap ok),
   then `sudo systemctl restart mytp-dev-gunicorn`. New values now use the new key; old ones
   still decrypt.
3. **Re-encrypt.** `manage.py reencrypt_fields` rewrites every value with the new key and
   recomputes the blind indexes; it fails if any value is still on an older key.
4. **Remove the old key** from `FIELD_KMS_KEYS`, and restart, once no backup encrypted
   with it can still be needed (30 days of dumps).

**Blind index key** (not rotated routinely; at once if it may have leaked):
`generate_kms_field_key --blind-index` prints a new wrapped value. Replace
`BLIND_INDEX_KMS_KEY` with it, restart, then run `reencrypt_fields` right away: email and
phone lookups fail between the restart and the end of that run. Turn signups off for that
window (`PORTAL_ENABLED=False` in `settings.env` before the restart; back to `True`, and
restart, once `reencrypt_fields` reports every value on the new key). If it aborts with an
`IntegrityError` on `email_index` anyway, delete the duplicate and run it again as in
step 12, "Move to the KMS provider", step 4.

### Rotate the service key

Not supported yet by the field key provider (story 2.12): it unwraps every
`FIELD_KMS_KEYS` entry and `BLIND_INDEX_KMS_KEY` with the one service key
`KMS_SERVICE_KEY_ID`, so pointing that setting at a new key makes every existing wrapped
key fail to unwrap (the app then fails on every personal field, and `kmscheck` alerts).
Re-wrapping under a new service key needs a follow-up story (a service key id per
wrapped key, or a re-wrap command). Until then, do **not** change `KMS_SERVICE_KEY_ID`
while field keys are wrapped by the current key. The outline below is for that story.
Rotation changes which key wraps the data keys; it never re-encrypts the data itself.

1. **New key.** In the KMS domain, generate a new service key with the same settings
   (`oct`, 256, wrapKey/unwrapKey/encrypt/decrypt, `SOFTWARE`), e.g. `mytp-staging-2`. The IAM policy
   covers the whole domain, so the server can use it at once.
2. **Switch.** Point `KMS_SERVICE_KEY_ID` in `/srv/mytp-dev/shared/settings.env` at the new
   key id and `sudo systemctl restart mytp-dev-gunicorn`. New data keys are now wrapped by the
   new key; `sudo systemctl start mytp-dev-job@kmscheck` must show the new id, state active.
   Old wrapped keys still name (or are stored with) the old key id and still unwrap.
3. **Re-wrap old data keys.** For each stored wrapped data key that the old key wrapped:
   unwrap it with the old key (`datakey/decrypt` on the old key id), then wrap the same
   plaintext with the new key (`encrypt` on the new key id), and store the new wrapped
   key and the new key id in place of the old ones, in one transaction per record. The
   data encrypted with that data key is untouched. A key wrapped with `encrypt` is
   unwrapped with `decrypt` (not `datakey/decrypt`), so that story must record how each data
   key was wrapped, and the IAM policy then also needs `okms:apikms:serviceKey/encrypt`
   and `okms:apikms:serviceKey/decrypt`. That story provides this as a management command;
   until every record is done, both keys stay active.
4. **Deactivate the old key only once nothing uses it**: no stored record and no job
   refers to it any more, and every backup taken before step 3 has expired (the SBG
   dumps keep 30 days, so wait at least 30 days after step 3). Deactivate it in the
   panel, never from code. **Never delete it** while any data, including a backup,
   might still need it: a deleted key makes every data key it wrapped, and so that
   data, unreadable for good.
5. Update the table above (current key) and the password manager entry.

## Sites on the staging host

`provision.sh <site> <domain> <htpasswd-user>` sets up one site. The site name is
lowercase letters, digits and `-`, starts with a letter, does not end with `-`, at most
20 characters; anything else is refused before any change. A run for one site never
touches another site's files, units, timers or Nginx config; packages, SSH hardening, the
firewall, certificate renewal and the release command are shared by the host.

| What | Name for site `<site>` |
|------|------------------------|
| Linux user (and group) | `mytp-<site>` |
| Home | `/srv/mytp-<site>` (`releases/`, `current`, `shared/`, `incoming/`) |
| Settings | `/srv/mytp-<site>/shared/settings.env` with `SITE=<site>` |
| App service | `mytp-<site>-gunicorn.service`, socket `mytp-<site>-gunicorn.socket` on `/run/mytp-<site>-gunicorn.sock` |
| Scheduled jobs | `mytp-<site>-job@<job>.timer` → `mytp-<site>-job@<job>.service` |
| Task worker | `mytp-<site>-worker.service`; Sentry monitor `mytp-<site>-worker` |
| Nginx | `/etc/nginx/sites-available/mytp-<site>.conf`, password file `/etc/nginx/mytp-<site>.htpasswd` |
| Deploy rights | `/etc/sudoers.d/mytp-<site>-deploy` |
| Deploy | `/usr/local/bin/mytp-release <site> <sha> /srv/mytp-<site>/incoming/<sha>.tar.gz`, as `mytp-<site>` |
| Database | its own database and user on a Managed PostgreSQL service: dev and dev-ae share one service (PostgreSQL 17), admindev has its own (PostgreSQL 18); the host's client tools are version 18 and serve both ([PostgreSQL client tools](#postgresql-client-tools)) |

The app reads `SITE` (default `dev`) and derives its server paths from it
(`SITE_HOME` = `/srv/mytp-<site>`: the provisioned `jobs.conf` copy and the backup temp
folder).

**Add a site** (e.g. `dev-ae`, `admindev`; each has its own ticket): DNS record, its own
database (never another site's), then from a copy of that repo's `deploy/`:
`bash ~/deploy/provision.sh <site> <domain> <htpasswd-user>`, its `settings.env` with
`SITE=<site>` (steps 2–4 above with the site's names), its deploy key in
`/srv/mytp-<site>/.ssh/authorized_keys`, and a CI job that uploads to
`/srv/mytp-<site>/incoming/` and runs the release command for `<site>` as `mytp-<site>`.
Running `provision.sh` from another repo also installs that repo's `release.sh` as the
host's release command, so keep the repos' copies the same. `release.sh` carries
`RELEASE_TOOL_VERSION` (raise it on every change): `provision.sh` never replaces an
installed release command with a lower version; it prints a WARNING, leaves the
installed one and goes on with the other steps. Re-run it from an up-to-date copy.

Gunicorn serves the WSGI module given to `provision.sh` as `WSGI_MODULE` (default
`mytreatplan.wsgi`, the portal); the admin site passes `WSGI_MODULE=mytp_admin.wsgi` on
every run (a run without it would point admindev's unit at the portal's module).

**Extra redirect domains (production EU only).** `EXTRA_DOMAINS` (space-separated names)
makes Nginx answer those names with a single 301 to `https://<domain>`, path and query
kept, on ports 80 and 443, without the password and without reaching the app. Only the
production EU site sets it, on every run:
`EXTRA_DOMAINS="mytreatplan.es www.mytreatplan.es mytreatplan.ie www.mytreatplan.ie"`.
No staging site sets it. Each name must look like a domain, differ from `<domain>` and
appear once, or the run stops (exit 2) before any change. The site's certificate (named
after `<domain>`) covers all the names: it is requested with `-d` for each, and a
certificate that lacks one is re-issued with `--expand`. Every name must resolve to the
host first; otherwise the run prints a WARNING and requests nothing. Port 80 answers the
ACME challenge for every name; the HTTPS redirect block is installed only once the
certificate covers them all. The value is not stored on the server: a run without it
removes the redirect and says so with a WARNING.

**`/api/` allowlist (production only).** `API_PEER_IPS` (space-separated IPv4 or IPv6
addresses or CIDR ranges) limits `/api/` to the peer sites, on every run, like
`EXTRA_DOMAINS`; no staging site sets it. Unlike `EXTRA_DOMAINS`, a run without it on a
site that has an allowlist is refused (exit 2); `API_PEER_IPS=none` removes it on
purpose. See [IP allowlist on `/api/`](#ip-allowlist-on-api-production).

What the shared tooling expects from any site repo (the portal, the admin site
`mytreatplan/mytp-admin`):

- a Django project with `manage.py` and `requirements.txt` at the root (pip installs it
  from the release folder; `django-tasks-db==` in it makes `provision.sh` install the
  worker), a `locale/` folder (`compilemessages` refuses a project without one) and
  `/robots.txt` answering 200 (the release health check);
- a WSGI module exposing `application`, passed to `provision.sh` as `WSGI_MODULE`;
- `deploy/run-job.sh` and `deploy/jobs.conf` (the job units run the live release's
  `run-job.sh`, and `provision.sh` installs the timers from the `jobs.conf` beside it);
- a CI build that adds the git-ignored marker `deploy/release-ready` to the tarball last
  (the release command refuses a tarball without it, or without `manage.py`).

The admin site's repo carries only its `jobs.conf`, `run-job.sh` and
`staging.env.example`; provision `admindev` from a separate copy of the portal's merged
`deploy/` with the admin's `jobs.conf` and `staging.env.example` in it (the admin repo's
README has the commands), never from the copy used for `dev`.

**Remove a site** (e.g. a throwaway one), as `debian`. Replace `<site>` with the name; it
must never be `dev` unless dev is meant to go:

```sh
site=<site>
for f in /etc/systemd/system/mytp-$site-job@*.timer; do
    [ -e "$f" ] && sudo systemctl disable --now "$(basename "$f")"
done
sudo systemctl disable --now mytp-$site-gunicorn.socket
sudo systemctl stop mytp-$site-gunicorn.service
sudo systemctl disable --now mytp-$site-worker.service
sudo rm -f /etc/systemd/system/mytp-$site-gunicorn.socket /etc/systemd/system/mytp-$site-gunicorn.service \
    /etc/systemd/system/mytp-$site-worker.service \
    /etc/systemd/system/mytp-$site-job@.service /etc/systemd/system/mytp-$site-job@*.timer
sudo systemctl daemon-reload
sudo rm -f /etc/nginx/sites-enabled/mytp-$site.conf /etc/nginx/sites-available/mytp-$site.conf \
    /etc/nginx/mytp-$site.htpasswd
sudo nginx -t && sudo systemctl reload nginx
sudo rm -f /etc/sudoers.d/mytp-$site-deploy && sudo visudo -c
sudo userdel mytp-$site
sudo rm -rf "/srv/mytp-$site"
```

Its database (if any) and certificate (`sudo certbot delete --cert-name <domain>`) are
removed separately.

### Add dev-ae

`dev-ae` (https://dev-ae.mytpdso.com) is the portal again with `REGION=ae`, beside `dev`
on the same host (epic-platform entry 7). The `deploy-staging` job deploys every master
build to both sites, one matrix leg per site (`fail-fast: false`, concurrency group
`deploy-staging-<site>`), so a failed dev-ae deploy never stops or rolls back dev, and the
reverse. Staging only: dev-ae's field keys are wrapped by dev's EU KMS service key, and it
uses dev's PostgreSQL service and backup bucket. No UAE KMS, storage or production
settings here (epic-uae-launch).

Until steps 1–8 are done, the dev-ae leg of `deploy-staging` is red ("No deploy key" or
the release command refusing an unprovisioned site); dev deploys as before. Run every
command yourself, in your own terminal. Nothing below prints a secret; never `cat` a
`settings.env`.

1. **DNS.** An A record `dev-ae.mytpdso.com` → the host's IPv4 (done; check with
   `dig +short dev-ae.mytpdso.com`).
2. **Database** (on dev's OVHcloud Managed PostgreSQL service; never dev's database). The
   three setup steps every new site database needs:
   1. *The right service.* In the panel of the service that serves dev, add a database
      `mytp_dev_ae` and a user `mytp_dev_ae`; keep the user's password in the team
      password manager. The host and port are that service's, from the panel.
   2. *Authorized IPs.* The staging host's IPv4 is in that service's authorized IPs
      (already true for dev's service; check it in the panel).
   3. *Owners.* The panel creates the database owned by the service admin (`avnadmin`),
      and PostgreSQL 15+ then refuses `mytp_dev_ae` in schema `public`. From the server,
      as the service admin (psql asks for its password):

      ```sh
      psql "host=<db-host> port=<db-port> dbname=mytp_dev_ae user=avnadmin sslmode=require" \
          -c 'ALTER DATABASE mytp_dev_ae OWNER TO mytp_dev_ae' \
          -c 'ALTER SCHEMA public OWNER TO mytp_dev_ae'
      ```
3. **Provision**, as `debian`, from a copy of the portal's merged `deploy/` (the same copy
   as for dev; no `WSGI_MODULE`):

   ```sh
   bash ~/deploy/provision.sh dev-ae dev-ae.mytpdso.com mytp-team
   ```

   The first run asks for the basic auth password of `mytp-team` (not echoed; use the
   team password); later runs can take `< /dev/null`. It creates `mytp-dev-ae`, `/srv/mytp-dev-ae`, the
   units, timers, sudoers, Nginx site and certificate. The job timers fail ("no live
   release") until the first deploy; that is expected.
4. **Files from dev.** The database CA and the KMS access certificate and key, copied on
   the server only (the KMS key never leaves the host):

   ```sh
   sudo install -m 640 -o mytp-dev-ae -g mytp-dev-ae /srv/mytp-dev/shared/db-ca.pem /srv/mytp-dev-ae/shared/db-ca.pem
   for f in kms-client.crt kms-client.key; do
       sudo install -m 600 -o mytp-dev-ae -g mytp-dev-ae /srv/mytp-dev/shared/$f /srv/mytp-dev-ae/shared/$f
   done
   sudo ls -l /srv/mytp-dev-ae/shared/      # db-ca.pem 640, kms-client.* 600, all mytp-dev-ae
   ```

   When dev's KMS certificate is renewed ("Renew the access certificate"), copy the new
   pair here again.
5. **settings.env**, built on the server from dev's without showing any value
   (`deploy/staging.env.example` lists the dev-ae differences). Dev's lines that differ
   for dev-ae are left out, then dev-ae's are added with a new `SECRET_KEY`:

   ```sh
   sudo install -m 600 -o mytp-dev-ae -g mytp-dev-ae /dev/null /srv/mytp-dev-ae/shared/settings.env
   sudo sh -c "grep -v -E '^(SITE|REGION|SECRET_KEY|DATABASE_URL|ALLOWED_HOSTS|CSRF_TRUSTED_ORIGINS|SITE_URL|DB_SSLROOTCERT|BACKUP_PREFIX|BACKUP_AGE_RESTORE_RECIPIENT|RESTORE_TEST_DATABASE_URL|SENTRY_ENVIRONMENT|KMS_CLIENT_CERT|KMS_CLIENT_KEY|FIELD_ENCRYPTION_KEYS|BLIND_INDEX_KEY|FIELD_KEY_PROVIDER|FIELD_KMS_KEYS|BLIND_INDEX_KMS_KEY|STORAGE_[A-Z_]+|REGION_SITE_URL_[A-Z]+)=' \
       /srv/mytp-dev/shared/settings.env > /srv/mytp-dev-ae/shared/settings.env"
   sudo -u mytp-dev-ae sh -ec 'k=$(python3 -c "import secrets; print(secrets.token_urlsafe(50))")
   printf "%s\n" SITE=dev-ae REGION=ae "SECRET_KEY=$k" \
       ALLOWED_HOSTS=dev-ae.mytpdso.com CSRF_TRUSTED_ORIGINS=https://dev-ae.mytpdso.com \
       SITE_URL=https://dev-ae.mytpdso.com DB_SSLROOTCERT=/srv/mytp-dev-ae/shared/db-ca.pem \
       BACKUP_PREFIX=staging-dev-ae/ SENTRY_ENVIRONMENT=dev-ae \
       KMS_CLIENT_CERT=/srv/mytp-dev-ae/shared/kms-client.crt \
       KMS_CLIENT_KEY=/srv/mytp-dev-ae/shared/kms-client.key \
       FIELD_ENCRYPTION_KEYS= BLIND_INDEX_KEY= \
       REGION_SITE_URL_EU=https://dev.mytpdso.com \
       >> /srv/mytp-dev-ae/shared/settings.env'
   ```

   Its restore test (scratch database, restore identity) is set up as in "Per-site
   backups, restore test and monitoring", steps 5–7. Then the database URL. This asks for the host and port (from the panel) and the
   `mytp_dev_ae` password (not echoed), URL-encodes the password (a password with
   `@ : / # % &` breaks a URL typed by hand) and appends the line:

   ```sh
   sudo -u mytp-dev-ae python3 -c '
   import getpass, urllib.parse
   host = input("Database host: ").strip()
   port = input("Database port: ").strip()
   password = urllib.parse.quote(getpass.getpass("mytp_dev_ae password: "), safe="")
   with open("/srv/mytp-dev-ae/shared/settings.env", "a") as f:
       f.write(f"DATABASE_URL=postgres://mytp_dev_ae:{password}@{host}:{port}/mytp_dev_ae?sslmode=require\n")
   '
   ```

   `DB_SSLMODE=verify-full` (kept from dev's file) still applies on top of the URL's
   `sslmode=require`, with dev-ae's copy of the CA. Check the three database steps with
   psql before the first deploy (prints names only):

   ```sh
   sudo -u mytp-dev-ae sh -ec 'url=$(sed -n "s/^DATABASE_URL=//p" /srv/mytp-dev-ae/shared/settings.env)
   psql "$url" -qAt -c "SELECT current_user, current_database(),
       (SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()),
       (SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = '\''public'\'')" \
       -c "CREATE TABLE mytp_setup_check (x int)" -c "DROP TABLE mytp_setup_check"'
   # mytp_dev_ae|mytp_dev_ae|mytp_dev_ae|mytp_dev_ae
   sudo grep -c -E '^(SITE=dev-ae|REGION=ae|SECRET_KEY=.|DATABASE_URL=.)' /srv/mytp-dev-ae/shared/settings.env   # 4
   ```

   No dev value may be left over from dev's file (counts only; `REGION_SITE_URL_EU`
   points at dev on purpose, so it is left out of the counts):

   ```sh
   sudo grep -v '^REGION_SITE_URL_EU=' /srv/mytp-dev-ae/shared/settings.env | grep -c '/srv/mytp-dev/'                 # 0
   sudo grep -v '^REGION_SITE_URL_EU=' /srv/mytp-dev-ae/shared/settings.env | grep -c -E '^SITE=dev$|dev\.mytpdso\.com'  # 0
   sudo grep -v '^REGION_SITE_URL_EU=' /srv/mytp-dev-ae/shared/settings.env | grep -n -o -E '^[A-Z_]+=.*(/srv/mytp-dev/|dev\.mytpdso\.com)' | cut -d= -f1   # names only
   ```

   If a count is not 0, the last command lists the setting names (never the values);
   fix those lines with `sudo -u mytp-dev-ae nano /srv/mytp-dev-ae/shared/settings.env`
   (dev-ae's paths are under `/srv/mytp-dev-ae/`, its host is `dev-ae.mytpdso.com`).

   `password authentication failed` means the wrong service (the host) or password; a
   hang means the staging IP is not in the service's authorized IPs; `permission denied
   for schema public` means step 2.3 was skipped.
6. **Backup retention.** dev-ae's dumps go to dev's bucket under `staging-dev-ae/`, but
   the bucket's only lifecycle rule (step 10.3) expires `staging/` only, and the
   server's S3 user cannot delete. (Since epic-platform entry 13 every site has its own
   prefix and rule: "Per-site backups, restore test and monitoring", step 1, puts all of
   them.) As the bucket owner, as in step 10.3 (your own
   terminal, the admin user's keys in `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`),
   put both rules: `put-bucket-lifecycle-configuration` replaces the whole set, so the
   `staging/` rule is repeated unchanged.

   ```sh
   export AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
   aws --endpoint-url https://s3.sbg.io.cloud.ovh.net --region sbg s3api put-bucket-lifecycle-configuration \
       --bucket mytp-backups-staging --lifecycle-configuration '{"Rules": [{
         "ID": "expire-dumps-30d", "Status": "Enabled", "Filter": {"Prefix": "staging/"},
         "Expiration": {"Days": 30},
         "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 2}}, {
         "ID": "expire-dev-ae-dumps-30d", "Status": "Enabled", "Filter": {"Prefix": "staging-dev-ae/"},
         "Expiration": {"Days": 30},
         "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 2}}]}'
   aws --endpoint-url https://s3.sbg.io.cloud.ovh.net --region sbg s3api get-bucket-lifecycle-configuration \
       --bucket mytp-backups-staging      # both rules: staging/ and staging-dev-ae/, 30 days
   ```

7. **dev-ae's own field keys.** A new environment starts on the KMS provider: no plain
   keys. `generate_kms_field_key` needs the portal's code, and dev-ae has no release yet
   (the first deploy's `migrate` refuses to run without keys), so use a throwaway copy of
   dev's live release with dev-ae's `settings.env`:

   ```sh
   sudo -u mytp-dev-ae install -d -m 700 /srv/mytp-dev-ae/keygen
   sudo tar -C /srv/mytp-dev/current --exclude=./venv --exclude=./settings.env --exclude=./static_root -cf - . \
       | sudo -u mytp-dev-ae tar -C /srv/mytp-dev-ae/keygen -xf -
   sudo -u mytp-dev-ae sh -ec 'cd /srv/mytp-dev-ae/keygen
   ln -s /srv/mytp-dev-ae/shared/settings.env settings.env
   python3 -m venv venv
   ./venv/bin/pip install --quiet --disable-pip-version-check --no-cache-dir -r requirements.txt
   umask 077
   f=$(./venv/bin/python manage.py generate_kms_field_key "ae$(date -u +%Y%m%dT%H%M)")
   b=$(./venv/bin/python manage.py generate_kms_field_key --blind-index)
   printf "FIELD_KEY_PROVIDER=accounts.crypto.KMSKeyProvider\nFIELD_KMS_KEYS=%s\nBLIND_INDEX_KMS_KEY=%s\n" "$f" "$b" \
       >> /srv/mytp-dev-ae/shared/settings.env
   ./venv/bin/python manage.py check
   ./venv/bin/python manage.py kmscheck'
   sudo rm -rf /srv/mytp-dev-ae/keygen
   ```

   `kmscheck` ends with the round trip and each key's unwrap `ok`. Copy dev-ae's key ids
   and wrapped values (never a plain key) to the password manager under a "dev-ae"
   heading of the entry "MyTreatplan staging KMS" (as in step 12): they are wrapped by
   the same staging service key as dev's.
8. **Deploy key and secret.** On your machine:

   ```sh
   ssh-keygen -t ed25519 -N '' -C 'github-actions deploy-staging dev-ae' -f ./mytp_deploy_staging_dev_ae
   cat mytp_deploy_staging_dev_ae.pub | ssh debian@<instance-ip> 'sudo tee -a /srv/mytp-dev-ae/.ssh/authorized_keys >/dev/null'
   ssh -i ./mytp_deploy_staging_dev_ae -o IdentitiesOnly=yes mytp-dev-ae@<instance-ip> true
   ```

   The key belongs to `mytp-dev-ae` only (never add it to dev's `authorized_keys`, nor
   dev's key here). In GitHub, add the secret `STAGING_SSH_KEY_DEV_AE` with the contents
   of `mytp_deploy_staging_dev_ae` (repository → Settings → Secrets and variables →
   Actions; an environment secret of `staging`, beside the other three, works the same).
   `STAGING_HOST` and `STAGING_KNOWN_HOSTS` are shared with dev. Then delete the local
   private key.
9. **Turnstile.** Cloudflare dashboard → Turnstile → dev's widget → *Hostname
   management*: add `dev-ae.mytpdso.com`. dev-ae reuses the widget's keys (they came with
   dev's `settings.env` in step 5).
10. **First deploy.** Merge to `master`, or re-run the failed dev-ae leg of the last
   `deploy-staging` run (it skips if `master` has moved on; the next push deploys). When
   it is green, re-run step 3 (with `< /dev/null`) so `provision.sh` sees the live
   release and installs `mytp-dev-ae-worker`.
11. **Checks.**

    ```sh
    curl -s https://dev-ae.mytpdso.com/healthz       # ok, site: dev-ae, region: ae
    curl -s https://dev.mytpdso.com/healthz          # ok, site: dev, region: eu (unchanged)
    curl -sI https://dev-ae.mytpdso.com/             # 401 without the team password
    systemctl list-timers 'mytp-dev-ae-job@*'        # the jobs.conf timers
    systemctl is-active mytp-dev-ae-worker           # active
    cd /srv/mytp-dev-ae/current && sudo -u mytp-dev-ae ./venv/bin/python manage.py kmscheck   # ok
    ```

    Both sites run the same sha (`readlink /srv/mytp-dev/current /srv/mytp-dev-ae/current`).
    Sign up once on dev-ae, then compare user counts (counts only):

    ```sh
    for s in dev dev-ae; do
        (cd /srv/mytp-$s/current && sudo -u mytp-$s ./venv/bin/python manage.py shell -c \
            "from django.contrib.auth import get_user_model; print('$s', get_user_model().objects.count())")
    done
    ```

    Only dev-ae's count goes up by one. Sentry monitors for dev-ae's jobs
    (`mytp-dev-ae-*`) wait for the plan upgrade, like dev's and admindev's. dev-ae reports
    to its own Sentry environment, `dev-ae`, and has its own weekly restore test
    (epic-platform entry 13).

**Region site URLs (epic-regions entry 1).** The country map sends a person whose
country the other region serves to that region's site: dev sends them to dev-ae and
dev-ae to dev, not to the production domains. On sites set up before this change, add
the one line to each `settings.env` (no secret; prints nothing) and restart both sites'
gunicorn and worker (the worker reads the same `settings.env`):

```sh
sudo -u mytp-dev sh -c 'echo REGION_SITE_URL_AE=https://dev-ae.mytpdso.com >> /srv/mytp-dev/shared/settings.env'
sudo -u mytp-dev-ae sh -c 'echo REGION_SITE_URL_EU=https://dev.mytpdso.com >> /srv/mytp-dev-ae/shared/settings.env'
sudo grep -c '^REGION_SITE_URL_' /srv/mytp-dev/shared/settings.env /srv/mytp-dev-ae/shared/settings.env   # 1 each
sudo systemctl restart mytp-dev-gunicorn mytp-dev-worker mytp-dev-ae-gunicorn mytp-dev-ae-worker
```

To rotate dev-ae's deploy key, repeat step 8 and replace the old line in
`/srv/mytp-dev-ae/.ssh/authorized_keys`. To remove dev-ae, see "Remove a site" above,
then drop the `dev-ae` leg from the `deploy-staging` matrix.

## Invoice PDF (epic-payments entry 10)

The doctor downloads each invoice and credit note as a PDF (`/<lang>/invoices/`), rendered
in the request by WeasyPrint (pinned in `requirements.txt`).

- **System libraries:** WeasyPrint loads Pango at import. `provision.sh` installs
  `libpango-1.0-0 libpangoft2-1.0-0` (in `PACKAGES`) and the CI job installs the same
  through apt. A host provisioned before this story needs one re-provision (or
  `sudo apt-get install -y libpango-1.0-0 libpangoft2-1.0-0`) before the release that
  adds WeasyPrint. Without them the site still starts (the import is lazy) and only a PDF
  download fails.
- **On a Mac:** `brew install pango`, and run Python with
  `DYLD_FALLBACK_LIBRARY_PATH=/opt/homebrew/lib`.
- **Check on staging:** `sudo -u mytp-dev /srv/mytp-dev/venv/bin/python -c "import weasyprint; print(weasyprint.__version__)"`
  prints `70.0`.
- **Patient names:** the PDF shows a patient's name next to the code only when epic-ordering
  registers `invoices.patients.register`; names are never stored or logged.

## Interface with the admin site

The admin site (`admindev` on staging) and each portal site call each other on `/api/v1/`
(epic-admin-interface, AD-4; the `integration` app). Every request is signed with the
caller's own Ed25519 key (mytp-core's `mytp_core.interface`: a JWT with the issuer, the
audience, a 60-second life, a one-time id and the hash of the request) and checked
against the caller's public key, so Nginx's `/api/` block has no team password (bodies up
to 1 MB; production also limits it to the peers' addresses, see [IP allowlist on
`/api/`](#ip-allowlist-on-api-production)). A refused call is a 401 with
only a code (`missing`, `signature`, `unknown_key`, `audience`, `expired`,
`request_hash`, `replayed`); a site without a signing key answers 503 (`unavailable`).

| What | Where |
|------|-------|
| Signing key | `INTERFACE_SIGNING_KMS_KEY=<kid>:<wrapped>` in `shared/settings.env`: a KMS data key (staging service key) used as the Ed25519 seed, unwrapped once per process, never logged; checked by the daily `kmscheck` |
| Admin site's public keys | `INTERFACE_PEER_KEYS=admindev:<kid>:<public key>[,...]` |
| Admin site's address | `INTERFACE_PEERS=admindev=https://admindev.mytpdso.com` |
| Call log | table `integration_interfacecall` (time, issuer, key id, method, path, accepted, reason, status, IP), every request to `/api/`; refused ones also as a warning line in `journalctl -u mytp-dev-gunicorn`; deleted after 90 days by the daily `purgeinterfacecalls` job |

The `purgeinterfacecalls` job (04:20 UTC daily) and the `/api/` Nginx block reach a site
only when `provision.sh` runs again after the merge's deploy (see [Sites on the staging
host](#sites-on-the-staging-host)); admindev's copy of `deploy/` needs the same.

### Set up the keys (dev and admindev)

Public keys are not secret; the wrapped key stays in `settings.env` only (it is useless
without the KMS service key). Run each command yourself, in your own terminal on the
server, once the release with the `integration` app is live on dev and the one with the
`interface` app on admindev:

1. **dev: generate its signing key** straight into the settings file, and print only its
   public key:

   ```sh
   cd /srv/mytp-dev/current
   sudo -u mytp-dev sh -ec 'umask 077
   out=$(./venv/bin/python manage.py generate_interface_signing_key "sig$(date -u +%Y%m%d)")
   printf "%s\n" "$out" | grep "^INTERFACE_SIGNING_KMS_KEY=" >> /srv/mytp-dev/shared/settings.env
   printf "%s\n" "$out" | grep "^INTERFACE_PUBLIC_KEY="'
   sudo grep -c '^INTERFACE_SIGNING_KMS_KEY=.' /srv/mytp-dev/shared/settings.env   # 1
   ```

   The last line printed is `INTERFACE_PUBLIC_KEY=dev:<kid>:<public key>`. (Delete an
   empty `INTERFACE_SIGNING_KMS_KEY=` line from the file first, if it has one.)
2. **admindev: the same** (its README, "Interface with the portals"), which prints
   `INTERFACE_PUBLIC_KEY=admindev:<kid>:<public key>`; then on admindev
   `manage.py add_peer_key eu <dev's kid> <dev's public key> --site dev`.
3. **dev: add admindev's public key and address** to `shared/settings.env`, as `debian`
   with `sudoedit /srv/mytp-dev/shared/settings.env`:

   ```sh
   INTERFACE_PEERS=admindev=https://admindev.mytpdso.com
   INTERFACE_PEER_KEYS=admindev:<admindev's kid>:<admindev's public key>
   ```

   then `sudo systemctl restart mytp-dev-gunicorn` and
   `sudo -u mytp-dev ./venv/bin/python manage.py check` (no issues).
4. **Ping each way** and look at both logs:

   ```sh
   # on dev
   sudo -u mytp-dev ./venv/bin/python manage.py ping_peer admindev    # {"region": null, "site": "admindev", "time": ...}
   # on admindev
   sudo -u mytp-admindev ./venv/bin/python manage.py ping_peer dev    # {"region": "eu", "site": "dev", "time": ...}
   sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from integration.models import InterfaceCall as C; print([(c.iss, c.kid, c.accepted, c.reason, c.status) for c in C.objects.all()[:3]])"
   ```

   A failure prints one line (`ping_peer admindev: HTTP 401 (unknown_key)`, `... no
   answer: timed out`, `... No signing key ...`) and exits 1.
5. **Replay check**: a request sent twice is refused. On admindev, sign one GET of dev's
   ping and send it twice with curl within its minute (the token lives 60 seconds and
   stays in your terminal only):

   ```sh
   # on admindev
   cd /srv/mytp-admindev/current
   t=$(sudo -u mytp-admindev ./venv/bin/python manage.py shell --no-imports -c "from mytp_core import interface; print(interface.sign_request('GET', '/api/v1/ping', b'', audience='dev'))")
   curl -s -H "Authorization: MyTP-Signature $t" https://dev.mytpdso.com/api/v1/ping   # 200
   curl -s -H "Authorization: MyTP-Signature $t" https://dev.mytpdso.com/api/v1/ping   # 401 replayed
   ```

   dev's log then shows the second call refused (`reason` `replayed`) and the journal a
   `interface call refused: replayed` line.

dev-ae: the same steps with `mytp-dev-ae`, its own key (`INTERFACE_PUBLIC_KEY=dev-ae:...`)
and, on admindev, `add_peer_key ae <kid> <public key> --site dev-ae`.

### IP allowlist on `/api/` (production)

On production, Nginx lets only the peer sites' addresses reach `/api/` (epic-admin-interface
entry 10, I2): `API_PEER_IPS` given to `provision.sh` (space-separated IPv4 or IPv6
addresses or CIDR ranges) becomes one `allow` line each inside the `/api/` block, then
`deny all;`, so any other address gets a 403 before Django; the rest of the site (`/`,
`/healthz`, `/static/`, the ACME challenge) is unaffected. Each portal allows the admin
site's egress addresses; the admin site allows the portals' (its README, "Interface with
the portals"). The values are checked before any change (exit 2: `Invalid API_PEER_IPS`;
no range wider than `/8` for IPv4 or `/16` for IPv6, no duplicates, all on one line).
Not stored on the server: give it on every run, as
`EXTRA_DOMAINS`:

```sh
API_PEER_IPS="<admin IPv4> <admin IPv6>" bash ~/deploy/provision.sh <site> <domain> <htpasswd-user>
```

Without it (staging) no allowlist is rendered and the run prints `/api/ has no IP
allowlist (API_PEER_IPS not set; ...)`. A run without it on a site that has one is
refused before any change (exit 2: `API_PEER_IPS is not set, but ... limits /api/ to an
allowlist`), so a forgotten variable never opens `/api/`. To remove an installed allowlist
on purpose, give `API_PEER_IPS=none`: the run removes it with a WARNING. A site still
without its certificate (HTTP-only, no `/api/` block yet) remembers that it was given an
allowlist, so the refusal holds there too. Nginx checks the address that connects to it,
so this holds only while nothing (a CDN, a load balancer) sits in front; list the IPv6
address too when the peer reaches the site over IPv6. Check after a run: from the peer, `ping_peer` passes; from
anywhere else, `curl -s -o /dev/null -w '%{http_code}\n' https://<domain>/api/v1/ping`
prints `403` (and `/` still asks for the password, or answers, as before).

Render check without touching a site (from a checkout, any machine with bash; a scratch
directory, removed afterwards):

```sh
(set -e; d=$(mktemp -d "${TMPDIR:-/tmp}/apicheck.XXXXXX"); trap 'rm -rf "$d"' EXIT; cp -r deploy "$d/"; cd "$d"
sed -n '/^# EXTRA_DOMAINS: each name/,/^if \[\[ \$EUID -eq 0 \]\]/p' deploy/provision.sh | sed '$d' > check.sh
sed -n '/^render_nginx() {/,/^}/p' deploy/provision.sh >> check.sh
API_PEER_IPS="203.0.113.7 2001:db8::1" bash -c 'set -euo pipefail; DOMAIN=example.com SITE=prod DEPLOY_DIR=deploy WORK=. NGINX_SITE=out.conf
install_file() { cp "$1" "$2"; return 1; }; . ./check.sh; render_nginx 1'
sed -n '/location \/api\//,/^    }/p' out.conf)
```

It prints the `/api/` block with `allow 203.0.113.7;`, `allow 2001:db8::1;` and
`deny all;`; with `API_PEER_IPS="999.1.1.1"` it stops with `Invalid API_PEER_IPS`.

### Rotate the signing key

Each site signs with one key (`INTERFACE_SIGNING_KMS_KEY`, one kid) and accepts its peers'
keys by kid: the admin site keeps the portals' in `PeerKey` rows (`add_peer_key`,
`retire_peer_key`, read on every call, no restart), a portal keeps the admin site's in
`INTERFACE_PEER_KEYS` (read at start: restart Gunicorn and the worker after a change; jobs
read it at each run). A rotation first makes the peer accept the new key next to the old
one, then switches the signer, verifies, and only then drops the old key, so no call fails
during the switch. Use a kid never used before (`sig<date><time>`). Run each command
yourself, in your own terminal on the server; the wrapped key goes from the command into
a file only, never on the screen. After every edit of `settings.env`, run `manage.py
check` first and restart only when it reports no issues (a typo found then costs nothing;
found by a restart it stops the site).

Note the rotation start before step 1 (`date -u +%Y-%m-%dT%H:%M:%SZ`, e.g.
`2026-11-10T09:00:00Z`): the verify queries below count only the calls since then.

**A portal's key** (dev; dev-ae the same with `mytp-dev-ae` and region `ae`):

1. **dev: generate the new key** into a file next to `settings.env`, and print only its
   public key:

   ```sh
   cd /srv/mytp-dev/current
   sudo -u mytp-dev sh -ec 'umask 077
   out=$(./venv/bin/python manage.py generate_interface_signing_key "sig$(date -u +%Y%m%d%H%M)")
   printf "%s\n" "$out" | grep "^INTERFACE_SIGNING_KMS_KEY=" > /srv/mytp-dev/shared/signing-key.new
   printf "%s\n" "$out" | grep "^INTERFACE_PUBLIC_KEY="'
   ```

   It prints `INTERFACE_PUBLIC_KEY=dev:<new kid>:<public key>`.
2. **admindev: accept it** next to the old one:
   `sudo -u mytp-admindev ./venv/bin/python manage.py add_peer_key eu <new kid> <public key>`.
3. **dev: switch the signer** (the old line is kept in `signing-key.old` until step 5),
   check, then restart Gunicorn and the worker:

   ```sh
   sudo -u mytp-dev sh -ec 'umask 077; cd /srv/mytp-dev/shared
   grep "^INTERFACE_SIGNING_KMS_KEY=" settings.env > signing-key.old
   { grep -v "^INTERFACE_SIGNING_KMS_KEY=" settings.env; cat signing-key.new; } > settings.env.tmp
   mv settings.env.tmp settings.env; rm signing-key.new'
   sudo grep -c '^INTERFACE_SIGNING_KMS_KEY=.' /srv/mytp-dev/shared/settings.env   # 1
   sudo -u mytp-dev ./venv/bin/python manage.py check                            # no issues, then:
   sudo systemctl restart mytp-dev-gunicorn mytp-dev-worker
   ```

4. **Verify both ways**: dev's `ping_peer admindev` and admindev's `ping_peer dev` pass;
   admindev's call log since the rotation start shows dev's calls with the new kid, and
   none refused `unknown_key`:

   ```sh
   # on admindev; <rotation start> as noted, e.g. 2026-11-10T09:00:00Z
   sudo -u mytp-admindev ./venv/bin/python manage.py shell -c "from interface.models import InterfaceCall as C; since = C.objects.filter(received_at__gte='<rotation start>'); print([(c.iss, c.kid, c.accepted, c.reason) for c in since.filter(iss='dev')[:3]]); print(since.filter(accepted=False, reason='unknown_key').count())"   # new kid; 0
   ```

   Something wrong: put `signing-key.old`'s line back the same way, `check`, restart (the
   old kid is still accepted).
5. **Retire the old key**: on admindev `retire_peer_key eu <old kid>`; dev's
   `ping_peer admindev` still passes; then `sudo -u mytp-dev rm
   /srv/mytp-dev/shared/signing-key.old`.

**admindev's key** (its README, "Interface with the portals", has the admindev side).
Each portal's `INTERFACE_PEER_KEYS` goes through three states (comma-separated, no
spaces):

| When | `INTERFACE_PEER_KEYS=` line |
|------|-----------------------------|
| Before | `INTERFACE_PEER_KEYS=admindev:<old kid>:<old public key>` |
| After step 2 | `INTERFACE_PEER_KEYS=admindev:<old kid>:<old public key>,admindev:<new kid>:<new public key>` |
| After step 5 | `INTERFACE_PEER_KEYS=admindev:<new kid>:<new public key>` |

1. **admindev: generate the new key** into `/srv/mytp-admindev/shared/signing-key.new`
   as in step 1 above (with `mytp-admindev`), which prints
   `INTERFACE_PUBLIC_KEY=admindev:<new kid>:<public key>`.
2. **Each portal (dev, dev-ae): accept it**: `sudoedit /srv/mytp-dev/shared/settings.env`
   and make the line, both kids:

   ```sh
   INTERFACE_PEER_KEYS=admindev:<old kid>:<old public key>,admindev:<new kid>:<new public key>
   ```

   then `sudo -u mytp-dev ./venv/bin/python manage.py check` (no issues), and only then
   `sudo systemctl restart mytp-dev-gunicorn mytp-dev-worker`.
3. **admindev: switch the signer** as in step 3 above (with `mytp-admindev` and
   `/srv/mytp-admindev/shared`): `check` first, then restart `mytp-admindev-gunicorn
   mytp-admindev-worker`.
4. **Verify both ways**: admindev's `ping_peer dev` and `ping_peer dev-ae` pass; dev's
   `ping_peer admindev` passes; dev's call log since the rotation start shows admindev's
   calls with the new kid, none refused `unknown_key`; dev's `pull_config` prints
   `unchanged` or `applied` (the snapshot is signed with the new key):

   ```sh
   # on dev; <rotation start> as noted
   sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from integration.models import InterfaceCall as C; since = C.objects.filter(received_at__gte='<rotation start>'); print([(c.iss, c.kid, c.accepted, c.reason) for c in since.filter(iss='admindev')[:3]]); print(since.filter(accepted=False, reason='unknown_key').count())"   # new kid; 0
   ```

5. **Each portal: drop the old key**: `sudoedit` again and remove the
   `admindev:<old kid>:<old public key>` entry and its comma, leaving

   ```sh
   INTERFACE_PEER_KEYS=admindev:<new kid>:<new public key>
   ```

   then `check` (no issues), restart Gunicorn and the worker, `ping_peer admindev` from
   the portal and `ping_peer <portal>` from admindev; on admindev delete
   `signing-key.old`.

**A compromised key** (the wrapped key or the KMS service key leaked, or the server): stop
trusting it first, then rotate; calls fail in between, and that is accepted.

- A portal's key: on admindev at once `retire_peer_key <region> <kid>`. The portal's calls
  are refused (`unknown_key`) until its new key is in: outbox events stay pending and
  retry, config pulls fail (the last good snapshot stays), hub lookups fail. Then steps
  1-4 of the portal rotation (step 5's retire is done; step 4's `unknown_key` count is
  then not 0: only the calls after the switch must carry the new kid); the pending events
  go at their next attempt (at most 60 minutes later), and the `checkinterface` warnings
  may fire in between.
- admindev's key: on each portal at once remove admindev's entry from
  `INTERFACE_PEER_KEYS` (`sudoedit`; with no other entry the line becomes
  `INTERFACE_PEER_KEYS=`), `check`, then restart Gunicorn and the worker (nudges, remote
  reads and writes, and every snapshot are refused until the new key is in; the portals
  keep their applied snapshot). Then steps 1-4 of admindev's rotation, where step 2 puts
  in only the new entry:

  ```sh
  INTERFACE_PEER_KEYS=admindev:<new kid>:<new public key>
  ```

- Either way: delete `signing-key.old`, and when the KMS service key itself leaked, rotate
  it too ([Rotate the service key](#rotate-the-service-key)).

### Interface alerts

Cron monitors are off on the current Sentry plan, so each portal checks the interface
itself (epic-admin-interface entry 10, I4 and I5; `integration.alerts`): the
`checkinterface` job every 5 minutes (at :02, :07, ... UTC; `manage.py
check_interface`) sends one Sentry warning per outage per kind:

| Kind | Warns when | Message |
|------|-----------|---------|
| `outbox` | the oldest pending outbox event was recorded more than `OUTBOX_ALERT_MINUTES` (15) ago: admindev not taking events, or the dispatcher stopped | `Interface outbox not delivering for over 15 minutes: <n> event(s) pending, the oldest for <m> minutes` |
| `config` | the last good config pull is more than `CONFIG_ALERT_MINUTES` (60) old (before the first good one: the first attempt; before any attempt at all: the first check that found none): admindev not answering, or `pullconfig` stopped or never ran | `Configuration snapshot not pulled for over 60 minutes: last good pull <m> minutes ago` (or `no good pull yet, first attempt <m> minutes ago`, or `no pull tried yet, first seen <m> minutes ago`) |

Counts and ages only: never a payload, an event or aggregate id, a URL or an error code
(`show_config` and the outbox query above have the details). The warning is marked in
`integration_interfacealert` (one row per kind, `warned_at`) before it is sent; later runs
send nothing while the outage lasts; the first run that finds the kind healthy again clears
it (`interface alert cleared: <kind>` in the job's journal), so the next outage warns again.
The check only reads the outbox and the pull's state: it never sends, retries or changes
an event, never pulls, and never writes `integration_configstate` (a site with no pull
tried yet keeps the start of that outage in its own row, `since`). The outbox's warning
per event failing 24 hours and the pull's own warning after an hour of failed pulls (with
its error code) stay as they were. When the pull has already sent its warning for the
current outage (`integration_configstate.warned_at` set), the check sends no `config`
warning (`still_failing`); the other way round (the check warns first, the pull later in
the same outage), both arrive.

Thresholds: `OUTBOX_ALERT_MINUTES` and `CONFIG_ALERT_MINUTES` in `shared/settings.env`,
whole minutes of at least 1 (`manage.py check`: `integration.E008` / `E009`); jobs read
them at each run, no restart needed. The job prints one line per kind:

```sh
sudo -u mytp-dev ./venv/bin/python manage.py check_interface
# check_interface: outbox ok (0 events pending; threshold 15 minutes)
# check_interface: config ok (last good pull 2 minutes ago; threshold 60 minutes)
```

Outcomes: `ok`, `warned` (sent now), `still_failing` (already warned, here or by the
pull), `recovered` (cleared now), `not_checked` (config: no pull tried yet, for less than
the threshold). The timer reaches a site when
`provision.sh` runs again after the merge's deploy (see [Sites on the staging
host](#sites-on-the-staging-host)); disable its Sentry monitor after its first run as for
the other jobs.

Staging check (dev): set `OUTBOX_ALERT_MINUTES=2` and `CONFIG_ALERT_MINUTES=5` in dev's
`settings.env`; stop admindev, its socket too, or the next call starts it again (`sudo
systemctl stop mytp-admindev-gunicorn.socket mytp-admindev-gunicorn.service`); record an
event (sign up, or change a client in the Django admin); after the next runs Sentry shows
one `outbox` and one `config` warning for dev and no second one (`check_interface` prints
`still_failing`); start admindev again (`sudo systemctl start
mytp-admindev-gunicorn.socket mytp-admindev-gunicorn.service`); once the event is delivered
(at its next attempt; the wait doubles with each failure, so after a 10-minute stop it
may be up to 8 minutes) and a pull is good, the next run prints
`recovered` for both. Then remove the two lines from `settings.env`.

### Outbox

Events (client records, entry 8; contact messages, entry 9; the accounting feed later) go from
the portal to the admin site through an outbox (epic-admin-interface
entry 3, AD-3, AD-18, AD-19; `integration.outbox`). Code that changes something the admin
site must know calls `outbox.record(type, aggregate_id, aggregate_version, payload)` in
its own transaction: the payload is checked against the type's closed model (mytp-core
`contracts.payloads`) and the central payload checks, and the row
(`integration_outboxevent`) commits or rolls back with the caller's change.

| What | Where |
|------|-------|
| Sending | `dispatchoutbox` job every minute (`manage.py dispatch_outbox`), plus one short (10 s) task on the worker after each transaction that recorded events; one signed `POST <admin>/api/v1/events` per event, to the only `INTERFACE_PEERS` entry (or `INTERFACE_ADMIN_SITE`) |
| Order | per aggregate, the lowest pending `sequence` only (numbered by the aggregate's counter row, `integration_outboxaggregate`): a failing event holds back its aggregate's later events, never other aggregates' |
| Answers | `accepted`, `duplicate`, `stale` → `delivered`; `rejected` → `rejected` (final, listed on the admin site under "Interface events"); refused here before sending (over 256 KB, no longer valid) → `rejected` (final, `last_error` says why, not listed on the admin site, so a warning line and one Sentry warning "Outbox event rejected before sending" with the event id, type and reason, never the payload); anything else → retried. A run stops after 3 failures in a row that say the admin site is down (no answer, 5xx, 401); failures of single events don't stop it |
| Retries | for ever, after min(2^(attempts-1), 60) minutes; `attempts`, `next_attempt_at` and `last_error` (a code and a short text, never the payload) on the row; one Sentry warning per event failing 24 hours (event id, type, error code); sooner, the `checkinterface` job's one warning per outage when the oldest pending event is 15 minutes old ([Interface alerts](#interface-alerts)) |
| Retention | delivered rows deleted after 30 days by the daily `purgeoutbox` job (04:25 UTC), payload included; rejected and pending rows are kept |
| Logs | `journalctl -u mytp-dev-worker` and the job's journal: one line per event recorded, delivered, rejected or not delivered (event id, type, error code) |

A dispatcher killed mid-send leaves the row pending; the next run sends it again and the
admin site answers `duplicate` (it keeps every event id). With pending events but no
admin site or signing key configured, `dispatch_outbox` fails with one line, so the
job's Sentry monitor `mytp-<site>-dispatchoutbox` shows it; with nothing pending it needs
no configuration. The two jobs reach a site only when `provision.sh` runs again after the
merge's deploy (see [Sites on the staging host](#sites-on-the-staging-host)); keep the
Sentry monitor of `dispatchoutbox` enabled (a minute schedule: it alerts when the job
fails or stops), and disable `purgeoutbox`'s after its first run as for the other daily
jobs.

Look at the outbox (counts by state, the oldest pending; no payload):

```sh
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from django.db.models import Count; from integration.models import OutboxEvent as E; print(list(E.objects.values_list('state').annotate(Count('id')))); print(E.objects.filter(state='pending').values_list('event_id', 'type', 'attempts', 'next_attempt_at', 'last_error').first())"
```

A stopped admin site: with admindev's Gunicorn stopped, a recorded event stays pending with
`attempts` and `last_error` growing (1, 2, 4 ... minutes apart); once it is started again,
the next run delivers it.

#### Client records

The admin site keeps a copy of every doctor (client) registered here (epic-admin-interface
entry 8, AD-2, AD-15, AD-18; `accounts.client_sync`). Each client write records one event
in the outbox, in the write's own transaction, with the account's `uid` as the aggregate
and its `sync_version` (bumped under the row's lock) as the version:

| Write | Event |
|-------|-------|
| Signup completed | `client.updated` (title, names, email, mobile, country, home region, active, joined, how found; never the "Others" text) |
| A change in the Django admin (add or change) | `client.updated`; for a staff account nothing, or `client.erased` once it was a client (staff are not clients) |
| A save of the personal-data page (`/<lang>/settings/`, epic-doctor-profile entry 2) that changes a title, a name or a profile field | `client.updated`, which also carries the profile (mytp-core 0.26.0: city, time zone, profession, landline, alternative email, preferred language; blank without a profile); a consent-only save, or a staff account's, sends nothing. The consents never travel |
| Erase account (Django admin action) | `client.erased` (its `client.updated` rows still pending are deleted first): admindev deletes its copy; nothing for an account never sent |
| Password, sign-in, sessions, re-encryption | nothing |
| The purge of erased accounts | nothing sent; every outbox row of the purged accounts is deleted |

The outbox stores every payload encrypted with this site's field keys
(`integration_outboxevent.payload`, decrypted only to build the envelope it sends;
`reencrypt_fields` covers it). The payload goes in clear over the signed channel
(admindev encrypts it with its own keys) and is never logged; the outbox's lines carry
the event id, type and aggregate only.

**Re-sync.** admindev's `resync_client <uid>` sends a signed `POST /api/v1/clients/resync`
(`{"aggregate_id": "<uid>"}`, admindev only); the portal answers 202 and a worker task
emits the account's current state as its next version (`client.updated`, or
`client.erased` again for an erased account). An unknown uid (or a staff or erased
account never sent) is 404 `unknown_client`; any other body than
`{"aggregate_id": "<uuid>"}` is 400 `invalid_body`. Log lines: `integration.clients` (uid, outcome).

**Backfill** (once per site after the deploy that adds the sync, and whenever admindev's
copy must be rebuilt): every account, each in its own transaction, then the outbox
delivers them.

```sh
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py sync_clients --all       # "N client.updated, M client.erased, K skipped (not sent: staff or erased)"
sudo -u mytp-dev ./venv/bin/python manage.py sync_clients <uid> ...   # some accounts only
```

An account whose stored state the contract refuses is named (`<uid> failed: ...`, no
values) and skipped; the others are sent and the command exits non-zero at the end.

### Work-order sync (epic-clinical-ops 11.1)

After the deploy that brings mytp-core 0.43.0 (the work-order events gain the assignee, the
patient code and the doctor's client uid), send every live work order again so the admin site's
list is filled:

```sh
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py sync_work_orders --all   # "N work_order.stage_changed sent"
sudo -u mytp-dev ./venv/bin/python manage.py sync_work_orders <work order uuid> ...
```

Each work order gets its next version (no stage change, no history row) and a
`work_order.stage_changed` with its current stage. An unknown id is printed and skipped; one
whose event the contract refuses is named and makes the command exit non-zero at the end.
Only work-order ids are printed.

On admindev the copies are counted per region (its README, "Client records"); a row read
straight from its database shows ciphertext in the names, email and mobile.

**Personal data (epic-doctor-profile entry 2, mytp-core 0.26.0).** The doctor's settings
area: `/<lang>/settings/` (URL name `settings`) is the personal-data page; maker data,
change password, fiscal data and shipping addresses (`/<lang>/settings/maker/`,
`password/`, `fiscal/`, `shipping/`) show "coming soon" inside the area. The page edits
language (hidden on a one-language site), city, time zone (stored only: pages keep the
site's zone), title, profession, names, landline, alternative email and the optional
WhatsApp contact and commercial consents; country, mobile and login email are read-only
and refused by the server. Everything goes through `accounts.profile.update_personal_data`
(table `accounts_profile`, one row per doctor, city, landline and alternative email
encrypted; `reencrypt_fields` covers it). Each consent tick or untick is a new
`legal_legalchoice` row on the current document (append-only, the latest wins). The
WhatsApp contact consent is a legal document kind of its own (`whatsapp_contact`, legal
0008 publishes a provisional version 1 for the site's region; never on the signup legal
step): its final text is published in the admin as any other (see "Legal texts"). Erasing
a doctor deletes the profile and withdraws both consents, and deletes the account's
pending `client.updated` rows; rows already delivered keep their encrypted payload (now
with the landline and alternative email too, as they already held the email and mobile)
until the outbox retention purge deletes them.

Release order: mytp-core v0.26.0 tagged, the wheel vendored in both sites, admindev
deployed (it stores the six fields; an event without them leaves them blank), then this
portal. A portal deployed first would send the new fields to an admindev that drops them
until its own deploy (nothing is refused). Rolling this portal back to a release before
this one makes its events omit the six fields, which blanks them on the admin record:
after rolling forward again, re-sync the clients (`sync_clients --all` here, or
admindev's `resync_client`). After both deploys, check one doctor end to end:
save the page on dev, then read the record on admindev from the shell (its README, "Client
records": the personal-data fields of one record).

#### Contact messages

The admin site keeps a copy of every message sent through the contact form
(epic-admin-interface entry 9, AD-18; `mytp_publicsite.contact_sync`), with the message's
`uid` as the aggregate and its `sync_version` (bumped under the row's lock) as the
version:

| Write | Event |
|-------|-------|
| A contact form message stored | `contact_message.updated` (names, email, phone, country, the three yes/no answers, when sent), in the transaction that stores it; the inbox mail goes after the commit as before, and its status is not sent |
| Delete in the Django admin (one, or the bulk action) | `contact_message.deleted` for each message sent before (its `contact_message.updated` still pending is deleted first), then the row: admindev deletes its copy; nothing for a message never sent |

A failed inbox mail does not hold the copy back, and an unreachable admindev does not hold
the mail back. A message whose state the contract refuses (very unlikely: the form's
checks come first) is kept and mailed without its copy, reported to Sentry as
`Contact form error: sync (...)` without values; `sync_contact_messages` names it.

**Re-sync.** admindev's `resync_contact_message <uid>` sends a signed
`POST /api/v1/contact-messages/resync` (`{"aggregate_id": "<uid>"}`, admindev only); the
portal answers 202 and a worker task (its one argument the uid) emits the message's
current state as its next version. A uid that is no message here (never, or deleted) is
404 `unknown_contact_message`; any other body is 400 `invalid_body`. Log lines:
`integration.contact_messages` (uid, outcome).

**Backfill** (once per site after the deploy that adds the sync, and whenever admindev's
copy must be rebuilt): every message, each in its own transaction, then the outbox
delivers them.

```sh
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py sync_contact_messages --all       # "N contact_message.updated"
sudo -u mytp-dev ./venv/bin/python manage.py sync_contact_messages <uid> ...   # some messages only
# dev-ae (region ae), the same:
cd /srv/mytp-dev-ae/current
sudo -u mytp-dev-ae ./venv/bin/python manage.py sync_contact_messages --all
sudo -u mytp-dev-ae ./venv/bin/python manage.py sync_contact_messages <uid> ...
```

A message whose stored state the contract refuses is named (`<uid> failed: ...`, no
values) and skipped; the others are sent and the command exits non-zero at the end. On
admindev the copies are counted per region (its README, "Contact messages"); a row read
straight from its database shows ciphertext in the names, email, phone and country.

### Configuration snapshot

The admin site owns the configuration every region applies (epic-admin-interface entry 4,
AD-3 item 1, AD-22, interface I5; `integration.config`): the admin directory, who an
admin actor UUID is (deleted admin users stay listed, inactive), the catalogue
(epic-catalogue entry 2; see "Catalogue" below) and the country map (epic-catalogue entry
3; see "Country map" below). This portal pulls it
and keeps applying the last good one while the admin site is down. Admin users are never
created here.

| What | Where |
|------|-------|
| Pull | `pullconfig` job every 5 minutes (`manage.py pull_config`), plus a task on the worker after each signed `POST /api/v1/config/nudge` from the admin site (answered 202; nudges coalesce into one queued pull). A signed `GET <admin>/api/v1/config` to the only `INTERFACE_PEERS` entry (or `INTERFACE_ADMIN_SITE`) |
| Check | the snapshot's signature (admindev's key from `INTERFACE_PEER_KEYS`, `typ: config`, this site as the audience, the SHA-256 of the snapshot and its version) and its shape (mytp-core's `verify_snapshot`) before anything is applied |
| Apply | one transaction, the state row locked: a higher version, or the applied version when another release applied it (below), replaces the directory (`integration_admindirectoryentry`) and every registered section (`register_section_applier`: the catalogue's `catalogue_*` tables, which a snapshot without the section empties; the provider costs' `catalogue_providerproduct` and `catalogue_providercost`, emptied the same way; the country map's `regions_country` rows, which a snapshot without the section leaves as they are) and becomes the applied one (`integration_configstate`, with the release that applied it); the same version applied by this release changes nothing; an older one is refused (`stale`) |
| Refusals | the applied snapshot stays; `last_error` holds the code only: `network`, `http_<status>[_<code>]`, `bad_answer`, `bad_signature`, `audience`, `expired`, `invalid_body`, `newer_format` (the admin site needs a newer mytp-core: a warning line once per version), `stale`, `not_configured`, `signing_key` (the KMS could not unwrap the signing key), `apply_failed`; `pull_config` prints one line with the code and exits 0 (the outage warning below reports it once), except `not_configured` (no admin site, peer keys or signing key), which fails the job so its Sentry monitor shows it |
| Outage | no good pull for an hour: one Sentry warning "Configuration snapshot not pulled for an hour (<code>)" per outage, never the contents; the next good pull resets it. A pull that stopped running altogether is caught by the `checkinterface` job ([Interface alerts](#interface-alerts)) |

Look at it (names of admin users are not patient data):

```sh
sudo -u mytp-dev ./venv/bin/python manage.py show_config    # version, applied at, applied by release, last pull, last good pull, last error, the directory
sudo -u mytp-dev ./venv/bin/python manage.py pull_config    # pull_config: v<n> applied | unchanged, or pull_config: refused (<code>); ...
```

The first pull of a release that has not applied the current version applies it again,
once. A release that reads more of the snapshot (new catalogue parts, a new section)
stores them only when a snapshot is applied, so the state row records which release
applied the snapshot, next to its version (`integration_configstate.applied_release` and
`applied_release_version`). The release is the git SHA in the release's own `REVISION`
file; `RELEASE_SHA` counts only where there is no such file (unlike for Sentry's
release, where it wins: a `RELEASE_SHA` line in `shared/settings.env` is the same for
every deploy and would hide a new release). A pull of the applied version is `unchanged`
only when this same release applied it; otherwise it is applied again in full, in the
same transaction and with the same refusals. So after the deploy of a new SHA the first
pull (the `pullconfig` job, within 5 minutes, or `pull_config` by hand) prints `applied`
for the current version, the next one `unchanged`, and `show_config` shows the new
release under `applied by release`. Until that pull the stored rows stay as they were.
Two cases differ:

- The same SHA again: a redeploy of the SHA already live ends early in `release.sh`
  (health check only), and a retry of a SHA that already pulled finds its own mark: the
  pull prints `unchanged`, and nothing needs applying (the same appliers already
  stored that version).
- A rollback to an earlier release that writes the mark is another release too: its
  first pull applies the current version again, with its older appliers (what it does
  not read is left as its appliers leave it), and the newer release applies it once
  more when it is deployed again.

A release from before the mark writes the version only, so a snapshot it applies
between `migrate` and the switch, or after a failed deploy or a rollback to it, no
longer matches the mark (`show_config` prints `another release`) and the next release
that writes the mark applies it again. No migration clears the applied version any
more, and nothing is done by hand. A site without a release identity (local
development: no `REVISION` file, no `RELEASE_SHA`) behaves as one unnamed release.

The `pullconfig` timer reaches a site only when `provision.sh` runs again after the
merge's deploy (see [Sites on the staging host](#sites-on-the-staging-host)); keep its
Sentry monitor `mytp-<site>-pullconfig` enabled for a while, as `dispatchoutbox`'s, or
disable it after its first run as for the other jobs. dev-ae pulls from admindev once its
keys are set up as dev's (see [Set up the keys](#set-up-the-keys-dev-and-admindev): its
own signing key, admindev's `add_peer_key ae ... --site dev-ae`, `INTERFACE_PEERS` and
`INTERFACE_PEER_KEYS` in dev-ae's settings.env).

Staging check: edit an admin user's display name on admindev; within seconds
`show_config` on dev and dev-ae shows the new name and the next version. Stop admindev's
Gunicorn and run `pull_config` on dev: it prints `refused (network)` or `refused (http_502)`, and
`show_config` still lists the directory; start it again, and the next pull is good.

### Catalogue

What a doctor is offered and at what net price (epic-catalogue entry 2, AD-3, AD-6, AD-16;
the `catalogue` app). The Commercial Manager defines products, country groups and
subscriptions on the admin site; they arrive in the configuration snapshot's `catalogue`
section (mytp-core 0.12.0) and are applied with it, in its transaction, into
`catalogue_countrygroup`, `catalogue_product` and `catalogue_subscription` (inactive rows
too). Nothing else writes these tables: there is no form or Django admin page for them, and
a row's `save()` or `delete()` raises. A snapshot without the section (an admin site
before 0.12.0) empties them, so nothing is offered.

`catalogue.resolver.offers(country, tier)` is the only code that prices: the active group
that lists the country (else the active catch-all, "Rest of world"), its active standard
subscription of that tier (none: no offers), then the active products linked to that
subscription that are within their validity dates today, each at its net price less the
subscription's discount for the product's category, rounded half up to cents (since
epic-catalogue entry 8, "Subscriptions in full" below; a snapshot of an admin site before
it has no links and no discounts per category: every active product is then offered, at
the subscription's TPS branded discount for a `tps_branded` product, its TPS in-house
discount for a `tps_in_house` one, none for any other category). VAT, vouchers, the
billing company and checkout come with later entries; there is no portal page yet.

Products in full (epic-catalogue entry 5, mytp-core 0.20.0; user decisions 2026-11-10):

- Categories: `tps_branded`, `tps_in_house`, `initial_case_evaluation`,
  `virtuaortho_one`, `virtuaortho_digitaltwin`, `odb`, `retainers`, `spark_on_demand`,
  `subscription`, `education`, and `uncategorised` (a product the admin site has not
  given a category yet; never discounted). A product of any other category is skipped.
- Public texts per language (`Product.texts`: a name and a short description, plain text
  with line breaks): English always; Spanish when the admin site has it. Read them with
  `product.public_name` / `product.description` (the current language) or `name_in(lang)`
  / `description_in(lang)`: a missing text falls back to English, each text on its own.
- `code`: the admin site's internal code (shown by `price_catalogue`; a product is always
  read by its id). The admin site's internal notes never arrive.
- `valid_from` / `valid_to`: optional, inclusive dates in Madrid time, in every region
  (`catalogue.resolver.today`). Outside them the product is not offered for new orders.
- A deactivated product, or one outside its validity dates, stays in `catalogue_product`
  and readable by its id (`catalogue.resolver.product(id)`), for the orders that refer to
  it; it is never deleted.
- A snapshot of an admin site before entry 5 still applies: `tps` is read as
  `tps_branded`, `other` as `uncategorised`, the product's name is its English text, and
  a subscription without an in-house discount has 0. Migration 0002 does the same to the
  rows already stored.
- The first pull after the deploy stores the products the previous release skipped (the
  admin site is deployed first; a catalogue write there before this release is live
  publishes the new category codes, and the previous release skips every product of a
  category it does not know): every deploy applies the current snapshot again
  ([Configuration snapshot](#configuration-snapshot)). Migration 0002 also clears the
  applied version, the mechanism of that time; it stays as applied and is no longer
  needed.

```sh
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --country ES --tier basic
#   ES basic (Iberia): 1 offer(s)
#     subscription: BAS-IB  Basic  free             (since entry 8: its code, name and own price)
#     TPS-BR-01  TPS  tps_branded  90.00 EUR        (code, name, category, price; "-": no code)
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --country ES --tier basic --language es
#   the names in Spanish, the English one where there is none
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --country US --tier basic
#   no offers for US basic
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --product <id> --language es
#   <id>  TPS-BR-01  TPS  tps_branded  100.00 EUR
#     status: active | inactive
#     valid: 2026-01-01 to - (today in Madrid: 2026-11-10)
#     offered for new orders: yes | no
#     | the description, line by line
```

Add-ons, quantities, calls and costs (epic-catalogue entry 6, mytp-core 0.21.0; user
decisions 2026-11-10):

- Add-ons (`catalogue_addon`, from the section's `add_ons`; inactive ones too): what a
  buyer may choose next to a product. Each is a fixed net amount in one currency (Byte
  Sync +120.00 EUR, ODB DigitalTwin +320.00 EUR, Junior I and II 0.00 EUR) or a signed
  percentage of the product's net price (one arch −25 %), and lists the product
  categories it is offered on and, optionally, the product sizes.
  `catalogue.resolver.add_ons(product)` gives the active ones offered on a product: its
  category is listed, its size is listed when the add-on lists sizes (Junior: medium
  only), and a fixed amount is in the product's currency. An add-on whose amount is in
  a currency this release does not know is skipped.
- A product also has `size` (`short`, `medium`, `long`; TPS products; '' for none),
  `min_quantity` / `max_quantity` (both or neither: with them the net price is per unit
  and the product is sold in a whole quantity within the range, as Spark on Demand per
  aligner), and `calls` / `call_minutes` (the calls it grants and the minutes of each;
  epic-appointments reads them).
- `catalogue.resolver.price(product, subscription, add_ons=(), quantity=1)` is the price
  of a line, still the only code that prices: net price × quantity × (1 + percentage /
  100) for each percentage add-on × (1 − subscription discount / 100), plus the fixed
  amounts once per line, computed exactly and rounded half up to cents once, at the end
  (mytp-core's `line_price`). A 100.00 TPS in-house at a 10 % discount with one arch is
  67.50; Byte Sync makes a line 120.00 higher (the discount applies to the product
  only). It raises `QuantityRefused` for a quantity outside a per-unit product's range,
  or other than 1 on any other product, and `AddOnRefused` for an add-on that is
  inactive, not offered on the product or chosen twice. `offers` lists a per-unit
  product at the price of one unit.
- Costs: the snapshot's `provider_costs` section (mytp-core 0.19.0; ignored until this
  entry) is applied into `catalogue_providerproduct` and `catalogue_providercost`: each
  provider product's id, code, currency and dated costs, never anything of the provider
  (no name, no fiscal or payment detail: those never leave the admin site). A snapshot
  without the section empties them. A product's `cost_links` name the provider products
  it is made of, with a quantity and a "monthly" mark.
  `catalogue.resolver.cost(product, day)` gives mytp-core's `ProductCost`: `total`, the
  sum of the links that are not monthly (the provider product's cost on that date × the
  quantity); `complete`; `missing`, the codes of the linked provider products without a
  cost on that date (a gap, not sent, or another currency than the product's);
  `monthly`, the monthly links with their monthly cost, never in the sum. When
  `complete` is false, `total` is a partial sum: show it with `cost.warning`, never as
  the product's cost. A product with no link to sum (none, or only monthly ones) is
  `cost.empty`: it has no cost to show (`price_catalogue --cost` prints "no cost
  links", never 0.00). The date applies to the provider costs only: the links are those
  the admin site last sent, the ones in force now, so for a past date an ended link is
  left out and a link added today counts; a later entry that needs a true past cost
  reads the order line's own copy (AD-6). A link is named by its provider product's
  code, with its id (`CODE (<uuid>)`) when two links of the product share a code. epic-payments (the cost at order time) and epic-sales-finance (the
  margins) read it; nothing shows a cost to a doctor.
- A snapshot of an admin site before entry 6 still applies: no add-ons, no size, one per
  line, no calls, no links and no costs.
- The first pull after the deploy stores the add-ons, the new product fields and the
  provider costs of the admin site's current snapshot, whatever its version (the
  previous release applied it without them): every deploy applies the current snapshot
  again ([Configuration snapshot](#configuration-snapshot)), also when the previous
  release pulled between `migrate` and the switch or a failed deploy was retried. The
  new columns are nullable or have database defaults, so the previous release keeps
  applying snapshots while this one is being deployed.

```sh
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --country ES --tier basic
#   ES basic (Iberia): 3 offer(s)
#     subscription: BAS-IB  Basic  free
#     SPARK-1  Spark on Demand one arch  spark_on_demand  50.00 EUR  per unit, 4 to 9
#     TPS-M  TPS in-house M  tps_in_house  90.00 EUR
#         + BYTE-SYNC  Byte Sync  +120.00 EUR      (the add-ons offered on it)
#         + JUNIOR-1  Junior I  +0.00 EUR
#         + ONE-ARCH  One arch  -25.00 %
#     ...
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --product <id> --country ES --tier basic \
    --add-on ONE-ARCH --add-on BYTE-SYNC
#   ES basic (Iberia): TPS-M  TPS in-house M  tps_in_house
#     subscription: BAS-IB  Basic  free
#     net price: 100.00 EUR
#     quantity: 1
#     subscription discount: 10.00 %
#     add-on: ONE-ARCH  One arch  -25.00 %
#     add-on: BYTE-SYNC  Byte Sync  +120.00 EUR
#     line price: 187.50 EUR
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --product <spark id> --country ES --tier basic --quantity 6
#     line price: 300.00 EUR          (--quantity 3 or 10: "Refused: the quantity is from 4 to 9.")
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --product <id> --cost [--on 2026-10-31]
#     size, per unit, calls and the add-ons offered, then:
#     cost on 2026-11-10: 25.00 EUR             ("no cost links" when there is none to sum)
#   or, when a linked provider product has no cost on that date:
#     warning: Incomplete cost: no cost on this date for PRINT.
#     partial sum on 2026-11-10, not the cost: 10.00 EUR
#   and, for each monthly link:
#     monthly, not in the sum: DM x 2: 10.00 EUR a month
```

Subscriptions in full (epic-catalogue entry 8, mytp-core 0.22.0; user decisions
2026-11-11):

- A subscription is standard or manual (`Subscription.manual`). The standard one of a
  tier and country group is their default: `catalogue.resolver.subscription(country,
  tier)` returns it, never a manual one. A tier and group may have no active standard
  subscription (the admin site allows deactivating it): there are then no offers. A
  manual subscription is assigned to a doctor by an administrator (who has it comes with
  epic-subscriptions); any number may be active for a tier and group; it is read by its
  id, `resolver.subscription_by_id(id)` (or `subscription_by_code(code)`), whatever its
  state, and priced with its own products and discounts (`resolver.offers_under`,
  `resolver.price`). The admin site sends the standard ones in the section's
  `subscriptions` and the manual ones in `manual_subscriptions`; both are stored in
  `catalogue_subscription`.
- A subscription gives access to its linked products only (`Subscription.products`, the
  product ids; `resolver.linked(product, subscription)`). A product linked to no
  subscription is offered to nobody. `resolver.price` refuses a line of a product the
  subscription does not give access to (`ProductRefused`).
- A discount per product category (`Subscription.discounts`, `{"tps_branded":
  "12.00"}`; `resolver.discount_percent(product, subscription)`): a 100.00 TPS branded
  product under 12 % is 88.00; a category that is not in the map is at its net price;
  `uncategorised` is never discounted. `tps_discount_percent` and
  `tps_in_house_discount_percent` are still stored: they equal the map's `tps_branded`
  and `tps_in_house` values.
- The subscription's own price (`price_currency`, `monthly_amount`, `upfront_amount`;
  `Subscription.monthly_price`, `upfront_price` as `Money`, `free`): a monthly amount
  and an upfront amount for a year, each optional; without either the subscription is
  free. Stored and readable; charging it comes with epic-subscriptions. A subscription
  whose price is in a currency this release does not know is skipped, never stored as
  free.
- Call extras per product category (`Subscription.call_extras`,
  `{"virtuaortho_one": {"extra_calls": 1, "minutes": 35}}`; `resolver.calls(product,
  subscription)` gives `(count, minutes)`): the product's calls plus the extra calls,
  each of the subscription's length when it gives one (3 calls of 25 minutes are 4 of 35
  under Premium), else of the product's; a product that grants no calls gets none.
  Counting the calls comes with epic-appointments.
- `code` and public texts (`Subscription.texts`; `name_in(lang)`, `description_in(lang)`,
  `public_name`, `description`), as a product's: a missing text falls back to English.
  The admin site's internal notes never arrive.
- A snapshot of an admin site before entry 8 still applies: no manual subscriptions, no
  links (`products` is NULL: every active product is offered under each subscription, as
  before), no discounts map (`discounts` is NULL: the two TPS discounts apply), no code,
  texts, price or call extras.
- The first pull after the deploy stores the new parts of the admin site's current
  snapshot, whatever its version (the previous release applied it without them): every
  deploy applies the current snapshot again
  ([Configuration snapshot](#configuration-snapshot)); migration 0004 clears nothing.
  The new columns are nullable or have database defaults, so the previous release keeps
  applying snapshots while this one is being deployed.

```sh
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --country ES --tier premium
#   ES premium (Iberia): 4 offer(s)
#     subscription: PRE-IB  Premium  120.00 EUR a month, 1200.00 EUR upfront for a year   (or "free")
#     TPS-BR  TPS branded  tps_branded  88.00 EUR
#     VO-ONE  VirtuaOrtho One  virtuaortho_one  250.00 EUR
#         calls: 4 of 35 minutes                   (the product's 3 of 25, with Premium's extras)
#     ...                                          (only the products linked to the subscription)
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --subscription <id or code>
#   ORMCO-PREMIUM premium (Iberia), manual: 2 offer(s)        (a manual one: never listed for ES premium)
#     subscription: ORMCO-PREMIUM  Ormco Premium  free
#     ...
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --subscription <id or code> --product <id>
#     the line under that subscription; "Refused: the product ... is not offered under the subscription ..."
```

Included cases on subscriptions (epic-catalogue story 5.17, mytp-core 0.27.0; user
decisions 2026-11-15):

- A subscription, standard or manual, may include free cases per product category over
  its 12-month term (`Subscription.included_cases`, `{"tps_branded": 12}`; migration
  `catalogue.0009`, a nullable column). The admin site sends the map only when it has a
  number above 0; without one the column is NULL. Read it with
  `catalogue.resolver.included_cases(subscription, category)`: the number, 0 for none (no
  map, or a category not in it); `tps` reads as `tps_branded`. The owner's numbers: 12
  TPS branded cases on Advanced, 25 on Premium.
- Only the number is stored. Nothing counts, reserves or spends the cases, nothing is
  shown to a doctor and no price changes: the remaining count on the home and the
  "paid subscriptions only" rule come with epic-subscriptions 8.13.
- A snapshot of an admin site before 0.27.0 (or one where no number is set) applies as
  before and stores NULL. A portal still on 0.26.0 applies a snapshot with the field and
  ignores it, so the release order of the two sites does not matter. The first pull
  after the deploy fills the column from the admin site's current snapshot (every deploy
  applies it again; migration 0009 clears nothing).

```sh
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from catalogue import resolver; s = resolver.subscription('ES', 'advanced'); print(s.code, s.included_cases, resolver.included_cases(s, 'tps_branded'))"
#   SEED-ADV-IBERIA {'tps_branded': 12} 12
```

Billing companies and billing rules (epic-catalogue entry 9, mytp-core 0.23.0; AD-6,
AD-7, AD-16; user decisions 2026-11-11):

- The admin site's Financial Manager types the companies that bill (ES, IE, AE) and, per
  country group and product category, a rule: the company, the VAT rate, the exemption
  text shown when the rate is 0, an optional reverse-charge text, the payment gateways in
  order of preference and the currency the pair is sold in. They arrive in the snapshot's
  `catalogue` section and are stored read-only (`catalogue.BillingCompany`,
  `catalogue.BillingRule`; migration `catalogue.0005`). Rates and texts are data: nothing
  about a rate is in the code.
- `catalogue.resolver` stays the only code that decides company, VAT and gateway:
  `billing_rule(country, category)` gives the active rule of the country's group and a
  product category (its `company`, `vat_percent`, `exemption_text`,
  `reverse_charge_text`, `known_gateways`, `currency`, `available`), or None;
  `subscription_rule(subscription)` the rule of a subscription's own price (the
  `subscription` category rule of the subscription's country group, or None). ES and PT
  resolve to the rule of Iberia; IE and DE to the one of Rest of EU (the rate, with the
  reverse-charge text for entry 12); US to the one of Rest of world; AE to the UAE's
  (possibly with no gateway at all).
- Once the catalogue has any rule, `offers` and `offers_under` leave out a product whose
  country group and category have no active rule, whose rule is marked unavailable, or
  whose currency is not the rule's: an ES doctor is offered the EUR product, not its USD
  or AED clone. While the snapshot has no rule (an admin site before 0.23.0, or no rule
  typed yet) every linked product is offered, in every currency, with no billing data:
  the first rule typed on the admin site is what switches a portal to "only what has a
  rule", so type the rules of every pair that sells before (or right after) the first.
  A deactivated rule counts as a rule: with every rule deactivated nothing is offered
  (there is no way back to "offer everything"). An `uncategorised` product can have no
  rule, so it is not offered from the first rule on.
- A gateway this release does not know is skipped (`known_gateways`); a rule in a
  currency or of a category it does not know is stored and offers nothing.
- No VAT amount, no VIES decision, no cart and no invoice data here: entry 12 and
  epic-payments read the rule from the resolver.
- The region's company: when the snapshot's billing company of this region (code IE on
  the EU instances, AE on the UAE ones) has another legal name, or another company number
  or license, than the region profile's company (`regions/profiles.py`), the apply logs
  a warning (`catalogue.applier`: "config snapshot: the billing company IE differs from
  the eu region profile: ...") and `price_catalogue` starts with that warning. Nothing
  is refused. The number matches when it is the profile's registration text or is found
  in it ("815526" in "Company number 815526 (Ireland)").
- The release before this entry keeps applying the snapshots and ignores the companies
  and rules. The first pull of this release stores them (it applies the current version
  again, as every release does).

```
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --country ES --tier basic
#   each offer is followed by its billing line, the subscription's line by the rule of its own price:
#     subscription billing: ES  MyTPDSO Spain S.L.  VAT 21.00 %  gateways: redsys  EUR
#     TPS-BR  TPS branded  tps_branded  100.00 EUR
#         billing: ES  MyTPDSO Spain S.L.  VAT 0.00 %: <exemption text>  gateways: redsys, bank_transfer  EUR
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --country ES --category tps_branded
#   one rule in full: company and identifiers, VAT, texts, gateways, currency, availability;
#   or "no billing rule for ES tps_branded (Iberia)"
```

Vouchers (epic-catalogue entry 10, mytp-core 0.24.0; AD-20; user decisions 2026-11-12):

- The admin site's staff create the vouchers (the admin site's README, "Vouchers"): a
  generated code (10 characters without 0, O, 1, I, L; shown `XXXXX-XXXXX`), the type
  (`subscription` or `try_me`), one region, a fixed amount in EUR, AED or USD, the client
  UUID of one doctor or none, and the validity dates (both included, Madrid time; no end
  when empty). The admin site sends a portal only its region's, in the snapshot's
  top-level `vouchers` list; they are stored read-only (`catalogue.Voucher`; migration
  `catalogue.0006`), inactive ones too, replaced at each apply. A voucher of another
  region is skipped with a warning (`catalogue.applier`: "config snapshot: 1 voucher(s)
  of another region skipped"); a snapshot without the list (an admin site before 0.24.0,
  or a region without vouchers) empties the table. The applied log line ends with
  `vouchers: <n>`.
- `catalogue.resolver.voucher_by_code(code)` reads one as a doctor types it (with or
  without the hyphen, any case); `voucher_state(voucher, day)` says whether it is usable
  on a day (`usable`) or why not (`inactive`, `not_in_force`, `unknown_type`,
  `unknown_currency`). Nothing redeems a voucher, counts its uses or applies it to a price
  here: epic-subscriptions and entry 12 do.
- The release before this entry keeps applying the snapshots and ignores the vouchers.
  The first pull of this release stores them (it applies the current version again).

```
sudo -u mytp-dev ./venv/bin/python manage.py price_catalogue --voucher k7qm2-xh9tr [--on 2026-11-12]
#   K7QM2-XH9TR  try_me  50.00 EUR
#     doctor: any doctor                 (or the doctor's client UUID)
#     valid: 2026-11-12 to no end
#     active; on 2026-11-12: usable      (or "not usable: inactive" / "not usable: not in force")
#   or "no voucher with this code" (also for another region's code)
```

Staging check for entry 10 (after mytp-core 0.24.0, admindev, then dev and dev-ae): on
admindev, through the service, a general try-me voucher (eu, EUR), a subscription voucher
for the staging sample doctor (eu) and a try-me voucher of region ae (AED); one
deactivated then reactivated. On dev the first `pull_config` after the deploy prints
`applied`; `price_catalogue --voucher` reads the two eu vouchers (the second with the
doctor's UUID) and not the ae one; on dev-ae the ae voucher only. The portal stores no
snapshot body, and its own skip of another region's vouchers would hide an unfiltered
body from the table check, so check the log of that pull on dev too: no "config
snapshot: ... voucher(s) of another region skipped" warning, and the applied line's
count (`vouchers: <n>`) equals the number of eu vouchers on admindev (2).

```
# the pull's log lines: the pullconfig job, the worker's nudged pull, or pull_config by hand
sudo journalctl -u mytp-dev-job@pullconfig -u mytp-dev-worker --since "-15 min" | grep 'config snapshot'
#   config snapshot v<n> applied (...); vouchers: 2      and no "of another region skipped" line
```

The catalogue per region (epic-catalogue entry 16, mytp-core 0.25.0; AD-3, AD-14; user
decisions 2026-11-13):

- The admin site sends each portal only its region's country groups, billing companies
  and products, with the subscriptions and billing rules of those groups (add-ons and
  provider costs are shared). A record of another region in a body is skipped all the
  same, with what hangs from a skipped group, a rule naming a skipped company and a
  skipped product's id in a subscription's links: one warning with the counts
  (`catalogue.applier`: "config snapshot: records of another region skipped: 2 country
  groups, 1 products, ..."), never a name. A record without a region (an admin site
  before 0.25.0) is this region's, as before.
- A doctor of a country this region does not serve (another region's, or banned, in the
  country map: `regions.countries.lookup_country`) has no country group here, so no
  subscription, no billing rule and no offers (`catalogue.resolver.country_group`);
  each region's catch-all ("Rest of world" on dev, "Rest of Middle East" on dev-ae)
  covers only its own countries.
- A `billing_rules` list that is present but empty (rules exist on the admin site, none
  of them this region's) offers nothing: whether the section had the list is kept in
  `catalogue.CatalogueState` (migration `catalogue.0008`), read by
  `resolver.has_billing_rules`. An absent list still means "no rule typed yet": every
  linked product, as before.

Deploy order for entry 16: mytp-core 0.25.0, then the portals (dev and dev-ae; a 0.25.0
portal reads the 0.24.0 admin site's body as before: no region, so every record is its
own, and never an empty rules list), then the admin site, then `manage.py nudge_config
--rebuild` on admindev, then `pull_config` on dev and dev-ae straight away: until a
portal applies the filtered body it keeps the other region's rows it stored before. The
other way round (the admin site first), a portal still on 0.24.0 reads the empty rules
list sent to a region without rules of its own as "no rules" and offers every pair until
it is deployed. After a rollback and a new deploy, `catalogue.CatalogueState` holds what
the last apply of this release wrote (the release before does not write it) until the
next pull: run `pull_config` then too.

```
sudo -u mytp-dev ./venv/bin/python manage.py pull_config        # and as mytp-dev-ae on dev-ae
```

Staging check for entry 16 (after that order): on dev the first `pull_config` prints
`applied` and no "records of another region skipped" line; `price_catalogue
--country-group <UAE id>` finds nothing on dev, `--country US --tier basic` names Rest of
world, `--country SA --tier basic` says no offers, with the line "SA is not served by this
region (the country map): no country group here". On dev-ae, Rest of Middle East is
created empty (no subscription, no rule), so `--country SA --tier basic` prints only "no
offers for SA basic"; `--country SA --category tps_branded` prints "no billing rule for SA
tps_branded (Rest of Middle East)", which names the group; and `--country ES --tier basic`
says no offers, with the "not served by this region" line.

Staging check for entry 9 (after mytp-core 0.23.0, admindev, then dev): on admindev the
three companies and the rules for Iberia, Rest of EU, Rest of world and UAE on the TPS and
VirtuaOrtho categories and `subscription` (the admin site's README, "Billing"). On dev,
after the deploy the first pull prints `applied`; `price_catalogue` for ES, PT, IE, DE,
US and AE shows the expected company, VAT or text and gateways; a category without a
rule is no longer offered; an ES doctor is not offered the USD and AED clones; no
profile mismatch warning for IE.

Staging check for entry 8 (after mytp-core 0.22.0, admindev, then dev): on admindev a second
standard Advanced · Iberia is refused; link Advanced Iberia to a VirtuaOrtho product and
Advanced Rest of EU not; create a manual "Ormco Premium"; give Premium 12 % on TPS
branded, +1 call and 35 minutes on the VirtuaOrtho categories, 120 a month or 1200
upfront. On dev, after the deploy the first pull prints `applied`; `price_catalogue` for
ES and DE on Advanced shows the VirtuaOrtho product only for ES; the manual one is not
listed for ES premium and is priced by its id (`--subscription`); the call extras and the
price are shown.

Staging check for entry 6 (after mytp-core 0.21.0, admindev, then dev): on admindev create
Byte Sync, ODB DigitalTwin, one arch, Junior I and Junior II, a TPS in-house product of
size medium, the two Spark on Demand products (per aligner, 4 to 9), calls on a product
and, as the Financial Manager, links from a product to two provider products plus one
monthly link. On dev, `price_catalogue` shows Byte Sync +120 on the case products, Junior
only on the medium product, one arch only on TPS in-house, Spark on Demand priced for 4
to 9 aligners (3 and 10 refused), `--cost` the sum of the product's links with the
monthly one apart, and the incomplete warning once a provider cost is ended on admindev.

Staging check for entry 5 (after mytp-core 0.20.0, admindev, then dev): on admindev create
one product per category with English and Spanish texts and a price, one with English
only, try a second product with a taken code (refused), and deactivate one. On dev,
`price_catalogue --country ES --tier basic --language es` lists the Spanish names (the
English one for the English-only product) without the deactivated product; `--product
<its id>` still prints it, `status: inactive`. Give a product a `valid_to` of yesterday:
it leaves the offers and `--product` says `offered for new orders: no`. Set the
subscription's in-house discount to 5 % on admindev: only the `tps_in_house` product is
repriced; set it back to 0.

Staging check (after both deploys): as a Commercial Manager on admindev, create a TPS
product at 100.00 EUR and a basic Iberia subscription at 10 % (both in the audit log); on
dev, `pull_config` (or wait for the nudge), then the two commands above print 90.00 EUR
and nothing. Until the first catalogue (or staff user) change on admindev after its
deploy, the applied snapshot has no catalogue section and `price_catalogue` prints no
offers.

### Doctor subscriptions

The subscription each doctor holds (epic-subscriptions entry 1, AD-15; the
`subscriptions` app; the rule and the service in the root README, "A doctor's
subscription"): one record per doctor (`subscriptions_doctorsubscription`) and one row per
change (`subscriptions_subscriptionchange`), written only by `subscriptions.service`.
Signup gives the doctor Basic in its transaction (it never fails because of the
catalogue); staff and superusers have none. A record names its catalogue subscription by
UUID only: `pull_config` never touches it. The rows go with the user at the purge of
erased accounts. There is no Django admin page for them yet; the portal shows them on the
upgrade screen (entry 2, below). The
previous release does not know these tables: before rolling back past this release, run
`manage.py migrate subscriptions zero` (otherwise deleting a user, the purge job
included, fails on the foreign key).

**After the deploy that adds it** (and after any deploy, harmless): migration
`subscriptions.0002` gives every existing doctor Basic; a doctor the previous release
created between `migrate` and the switch has none (counts as Basic) until:

```sh
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py assign_basic --dry-run   # "assign_basic: N doctor(s) without a record (dry run: nothing written)"
sudo -u mytp-dev ./venv/bin/python manage.py assign_basic             # "assign_basic: N doctor(s) given Basic"; again: 0
```

Same on dev-ae with `mytp-dev-ae` and `/srv/mytp-dev-ae/current`.

**Manual subscriptions on the admin site** (epic-subscriptions 8.10; mytp-core 0.41.0; root README,
"Manual subscriptions on the admin site"): release mytp-core, then the admin site (it stores the
block and serves the client page), then the portals. The portal's migration `subscriptions.0012` only
widens the grant sources' choices (no data). After the portal deploy run `sync_clients --all`
("Client record sync" above) once, so every doctor's subscription block reaches admindev; until then
the client page says the region has not sent it. The daily `renew_subscriptions` job also grants
a manual subscription's next 12-month window of included cases and drops a manual one whose end
date has passed (its output ends `N manual grant(s)`).

**Read a doctor's subscription** (reads only; the email is never printed):

```sh
sudo -u mytp-dev ./venv/bin/python manage.py doctor_subscription <uid or email>
#   doctor <uid>: country ES, on <date>
#     record: basic, active, subscription -, started <date>, ends -, period -, auto-renew off, manual no, version 1, last change by doctor
#     effective: basic, subscription SEED-BASIC-IBERIA, manual no, can switch yes
sudo -u mytp-dev ./venv/bin/python manage.py doctor_subscription <uid or email> --offers
sudo -u mytp-dev ./venv/bin/python manage.py doctor_subscription <uid or email> --order --product SEED-TPSB-MEDIUM-EUR [--quantity N] [--vies valid]
```

`subscription none (offered nothing)`: the doctor's country has no group here or its
group no standard Basic (another region's country, a blank country, no snapshot yet).
`(held)`: the record's own catalogue row (`, deactivated` when the admin site
deactivated it: the doctor keeps it until its end date). A row missing from the snapshot
is an error log (`subscriptions.service`, once per record and day) and the doctor is priced
with the Basic; so is a row whose tier or kind the admin site changed under the same id.
An annual renewal paid but refused by the record is refunded automatically (the
`refund_renewal` task, after commit) and the doctor is emailed; a refund the gateway did not
answer is left `needs_attention`, reported to Sentry as an error by the refund (as
`refund_order`), for staff, who resolve it after checking the gateway's console with
`python manage.py resolve_refund <reference> --done|--failed --note TEXT
[--gateway-refund-id ID]` (`--done` records the refund the gateway already made, issues the
credit note and marks the order `refunded`; no gateway is called and no email is sent). A staff
account's
record is ignored (`record: none (staff account: any record is ignored)`).

Staging check for the sale order refund (epic-sales-finance 13.4, after mytp-core 0.50.0, admindev,
then dev and dev-ae): on dev pay a test case order by card (fake gateway) for a patient, then on
admindev open it in Sales orders as a Financial Manager and press "Cancel with refund" (reason
`cancellation`, a fresh code): the order shows `refunded`, dev has the credit note, `refund_order`
prints nothing more to do, and the patient's work order is `cancelled`. Approve a work order first
(or request retainers from the maker) and the file shows no button and says why (the portal's
`refunded` receiver never refuses: should a work order be approved after that check, or on a
`refund_order` / `resolve_refund` of such an order, the refund settles, the approved work order
stays `approved` and Sentry gets one alert naming the order by its UUID). For a bank
transfer test order the note is required. In `journalctl -u mytp-dev-gunicorn` the order appears
by its UUID only, never the note. Deploy order: mytp-core 0.50.0, admindev, then the portals.

Staging check for recording a late bank transfer (epic-sales-finance 13.2, after mytp-core 0.52.0,
admindev, then dev and dev-ae): on dev order a test case by bank transfer (with a try-me voucher if
one is at hand), then cancel the order from the admin site. Open it in Sales orders as a Financial
Manager: the file shows "Record late transfer" (and a Commercial Manager sees no button). Press it
with a fresh code: the order is `paid` with an invoice dated today, the voucher shows consumed
again, the patient's work order is live in `pending_assignment` (the cancelled one stays as
history), the doctor gets the payment receipt, and the audit log has one `reopened_paid` row for
the staff member. Take the voucher with another order first (or give the patient another case) and
the file shows no button and says why (`voucher_taken`, `patient_busy`, ...); a forged write is a
409 with the same code and nothing changes. With numbering on hold the write is a 503
`numbering_on_hold`. In `journalctl -u mytp-dev-gunicorn` the order appears by its UUID only.
Deploy order: mytp-core 0.52.0, admindev, then the portals.

Staging checks (entry 1): `assign_basic --dry-run` on dev and dev-ae reports 0;
`doctor_subscription` for dev-ae's existing doctor shows Basic; sign up one doctor on dev
with country ES, then `doctor_subscription <email>` shows Basic, `SEED-BASIC-IBERIA`,
can switch, version 1; `--offers` lists Iberia's Basic offers and `--order --product
SEED-TPSB-MEDIUM-EUR` is billed by the Spanish company; in `manage.py shell`, a doctor's
change of a manual record is refused with `ManualLocked` (inside a rolled-back
transaction); `pull_config` afterwards is `applied` or `unchanged`, the records intact.

**The upgrade screen** (entry 2; `subscriptions.views`, the rules in
`subscriptions.service.upgrade_options`): `/<lang>/upgrade/` lists the levels of the
doctor's country group in order (Basic, Advanced, Premium), each the group's active
standard subscription, listed only while the group has an active `subscription` billing
rule. A level shows its catalogue name and description, its net monthly price ("12-month
commitment") and its net price for a year upfront, each only when typed on the admin
site, and "+ VAT where applicable" (Basic: "Free"); no VAT amount. The doctor's current
level is marked; each higher level has an upgrade button, and "Not now" opens the welcome
page. Signup sends a new doctor there once, when the group sells Advanced or Premium
(otherwise, and on every login, the welcome page); any signed-in doctor can open it again.
Nothing to offer (no country group, a group selling neither paid level, or a staff
account): `/upgrade/` redirects to the welcome page. A doctor on a manual subscription
sees its name as the current level, the standard levels for information, no buttons and
"Continue". Each button leads to `/<lang>/upgrade/<level>/`, the purchase page since
entry 5 (README.md, "Buying a subscription"): 404 for a lower or unknown level; a manual
doctor, or one on a paid level, is sent back to `/upgrade/`. Both pages are signed-in
only and recorded as portal pages.

**Assign a manual subscription from the shell** (until the admin site's assignment
exists; the subscription is created on admindev first, as a manual row of the group, and
pulled): by its code, by the system actor, with an optional end date:

```sh
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "
from datetime import date
from django.contrib.auth import get_user_model
from catalogue import resolver
from subscriptions import service
user = get_user_model().objects.by_email('<email>').get()
row = resolver.subscription_by_code('<code>')  # manual and active
record = service.assign_manual(user, row, expected_version=service.record_of(user).version,
                               actor=service.SYSTEM_ACTOR,
                               ends_on=None)  # or an end date: date(2027, 12, 31)
print(record.tier, record.manual, record.version)"   # premium True <n>
```

Then `doctor_subscription <uid>` shows `manual yes, can switch no`.

Staging checks (entry 2): build the CSS (`npm run build:css`, part of the deploy) so the
wider column and the side-by-side levels show. Sign up one new doctor on dev with country
ES: signup ends on `/en/upgrade/` with Iberia's levels and their prices from the
catalogue, Basic marked current and buttons on the paid levels; a button opens the
purchase page; "Not now" opens the welcome page; logging in again lands on the welcome page
and `/en/upgrade/` still opens; `/es/upgrade/` shows the Spanish texts and "60,00 EUR"
style prices. On admindev create a manual "Ormco Premium" for Iberia and, after the pull,
assign it to that doctor (above): the screen shows "Ormco Premium" as the current level,
no buttons and "Continue", and `/en/upgrade/advanced/` redirects to `/en/upgrade/`. Keep
that doctor as the manual fixture for entries 3 and 10.

**The upgrade reminder** (entry 3; the rule in `subscriptions.service.reminder`, built on
`upgrade_options`; the `upgrade_reminder` template tag): a doctor who can upgrade on their
own (Basic or Advanced, in a group that sells a higher level) sees their level and a link
to `/<lang>/upgrade/` in the doctor header ("Basic · Upgrade", between the icons and the
avatar, also in the phone menu) on every doctor page except `/upgrade/` and
`/upgrade/<level>/`, and on the home's profile card ("Level: Basic · See upgrade
options"). The level is named as on the upgrade screen (the row's name in the page
language, else Basic/Advanced/Premium translated). Premium, a manual subscription that
counts, staff and superusers, an Advanced doctor whose group sells no Premium, and a
doctor with nothing on offer (no country group, no sellable paid level) see nothing, not
even their level. The rule runs once per request; a fault of the service is a Sentry
error (`subscriptions.templatetags.upgrade_reminder`) and the page shows no reminder. A
held row missing from the snapshot or changed under the same id is not logged by the
reminder (it would repeat on every page): the upgrade screen, offers and pricing log it.

**Included cases** (epic-subscriptions 13; README.md, "Included cases"): a doctor who buys
Advanced or Premium gets the term's included TPS branded cases, frozen from the catalogue, and
the home's profile card shows "N of M included cases left this term". **Run once after the
deploy that adds it** (doctors who bought before it have no grant until then; harmless to run
again):

```sh
cd /srv/mytp-dev/current
sudo -u mytp-dev ./venv/bin/python manage.py grant_included_cases --dry-run   # "grant_included_cases: N doctor(s) without a grant (dry run: nothing written)"
sudo -u mytp-dev ./venv/bin/python manage.py grant_included_cases             # "grant_included_cases: N doctor(s) given their included cases"; again: 0
```

Same on dev-ae with `mytp-dev-ae` and `/srv/mytp-dev-ae/current`. Staging check: buy Advanced
upfront as a Basic ES doctor; the home shows the catalogue's number left (e.g. "12 of 12
included cases left this term"); the dry run then reports 0.

**Annual renewals** (epic-subscriptions 8.6; README.md, "Renewals"): the `renewsubscriptions`
job (`jobs.conf`, daily 05:00 UTC; re-run `provision.sh` after the deploy that adds it, then
set its Sentry monitor's notifications) runs `renew_subscriptions`: the reminders 30 days
before the end of an annual term, the renewal order and the saved-card charge on the end
date (no card or a decline: a payment link by email), and the drop to Basic of a term not
renewed, the day after its end. Once per record and term: running it again the same day does
nothing more. Run it by hand (counts only):

```sh
sudo systemctl start mytp-dev-job@renewsubscriptions
sudo journalctl -u mytp-dev-job@renewsubscriptions -n 20
#   renew_subscriptions: 1 reminder(s) queued; renewals: paid 1; 0 dropped to Basic
```

A charge whose outcome is unknown (Sentry: `payment repeat charge outcome unknown: order
<uuid>`) keeps the doctor on their level and sends no email: check the charge in the
gateway's own records, then settle the order and the record by hand. A held subscription no
longer sold at renewal is a Sentry warning (`subscription renewal not sold (...): record
<uuid>`): no order, the doctor is emailed and drops to Basic after the end date.

Staging check (dev, Redsys's public test terminal): as an ES doctor with a fiscal entity, buy
Advanced upfront with the test card (a `SavedCard`); in `manage.py shell` set the record's
`ends_on` to today + 30 through `service.change(..., reason='test')` and run the job: one
reminder (date, price, card last 4, how to turn off); again: none. Set `ends_on` to today and
run the job twice: Redsys's admin module shows one charge, one invoice, the record runs to
next year and `/en/upgrade/` shows the new renewal date. Turn auto-renew off on
`/en/upgrade/`, set `ends_on` to yesterday and run it: the record is Basic. With
`fake.decline_next_charge('0190')` on a fake-gateway doctor, or an IE doctor (Revolut, no
card): the payment-link email opens the order's checkout.

**Monthly charges** (epic-subscriptions 8.7; README.md, "Monthly charges"): the same job charges
each monthly subscription's month on its due date (its own order and invoice, the saved card),
retries a failed one on days 1, 3 and 7 (a payment-link email at each failure; the record is
`past_due` meanwhile) and drops it to Basic when the day-7 retry fails; the first month after
the term renews the commitment unless auto-renew is off. No new job or schedule. Its counts
are in the same line:

```sh
#   renew_subscriptions: 0 reminder(s) queued; renewals: none; months: paid 1; 0 dropped to Basic
```

`months:` counts `paid`, `declined` (retried), `dropped` (the grace over, Basic), `unknown`
and `pending` (an order no longer payable: a fresh one next run). An unknown outcome is
settled by staff as for renewals; until then nothing more is charged for that record. A month
order that could not be made is a Sentry warning (`subscription renewal month order not made
(...): record <uuid>`).

Each month of a commitment is charged the fee of its first month (a catalogue price change
applies from the next commitment). A level no longer sold keeps being charged at that fee
until `ends_on`; it is not renewed, the record is on Basic the day after and the doctor is
emailed that the subscription has ended.

Staging check (dev, Redsys's public test terminal): as an ES doctor with a fiscal entity, buy
Advanced monthly with the test card; in `manage.py shell` move the term a month back through
`service.change(..., reason='test', started_on=<today - 1 month>, ends_on=<that + 12 months - 1
day>)` and run the job twice: Redsys's admin module shows one charge, the doctor one invoice
and the receipt. With `fake.decline_next_charge('0190')` on a fake-gateway doctor, run
`service.charge_months_due(<due>)`, then `<due + 1>`, `<due + 3>` and `<due + 7>`: a link email
each time, `past_due`, then Basic. For the renewal, run `service.charge_months_due(<due>)`
on each due date of months 2 to 12, then on `ends_on + 1 day`: the term runs another 12
months from that day, with a new grant of included cases.

### Country map

Which region serves each country, or whether it is banned (epic-regions entry 1, AD-3,
AD-14; `regions.models.Country`, read only through `regions.countries.lookup_country`:
the signup country check and its banned refusal, the region suggestion bar). Seeded by
migration `regions/0002_seed_country_map.py`; since epic-catalogue entry 3 the admin
site's Sysadmin edits it (one map for every region) and it arrives in the configuration
snapshot's `country_map` section (mytp-core 0.15.0), applied with it, in its transaction,
by `regions.applier`:

- a listed country's row gets the listed state (created when missing); a country the
  section does not list keeps its row;
- a state this release does not know is skipped (the row kept) and counted;
- a snapshot without the section (an admin site before 0.15.0, or before its first write
  after the deploy) leaves the rows as they are: the seed stays the map.

The applied log line adds `country map: <n> listed, <n> changed, <n> added, <n> skipped`
(counts only). Look at one country:

```sh
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from regions.countries import lookup_country as l; print(l('FR'))"
```

Staging check (after both deploys). One map serves every region, so each change reaches
dev and dev-ae at once (and, later, every production region): use a test country nobody
signs up from, such as AQ (Antarctica, `eu` in the seed), and set it back at the end.

1. Banned: as the Sysadmin on admindev, set AQ to banned. On dev, `pull_config` (or wait
   for the nudge); the command above (with `l('AQ')`) prints `state='banned'`, and step 1
   of signup refuses AQ with the banned message.
2. Moved: set AQ to `ae`. Run `pull_config` and the command on both sites:

   ```sh
   for s in dev dev-ae; do
       (cd /srv/mytp-$s/current && sudo -u mytp-$s ./venv/bin/python manage.py pull_config && \
        sudo -u mytp-$s ./venv/bin/python manage.py shell -c \
            "from regions.countries import lookup_country as l; print('$s', l('AQ'))")
   done
   ```

   Both print `state='ae'`: dev's answer carries dev-ae's site and signup URLs, dev-ae's
   none (its own region).
3. Set AQ back to `eu` and run the loop again: both print `state='eu'`.

### Remote reads and the access log

An admin user reads one regional record live through the admin site, which keeps nothing
of it (epic-admin-interface entry 5, AD-4, AD-17, AD-23; mytp-core 0.13.0). The admin site
signs `GET /api/v1/remote/sample-record` with the user's access as extra token claims (UUID,
role, permitted regions); this region checks them against the shared rules
(`mytp_core.access`: which roles, which scope, which fields each sees), writes and commits
an access log row, and only then builds the answer, with only the role's fields and
`Cache-Control: no-store`.

| Answer | When |
|--------|------|
| 200 `{"resource", "region", "object_id", "fields", "data"}` | granted; `fields` are the names the log row lists |
| 401 (`unknown_key`, ...) | not signed by the admin site (another portal included); in the call log only |
| 403 `forbidden` | the token's user is malformed, this region is not among the user's, the role has no rule, or the record is not assigned to a Clinical User; logged (best effort) |
| 404 `not_found` | no such record (logged), or the sample setting off |
| 503 `access_log_unavailable` | the access log row could not be written: no data leaves |

The access log is the table `integration_remoteaccess` (append-only: time, actor type and
UUID, role, signing site, IP and User-Agent (encrypted), resource, object id, the names of
the fields returned, outcome and reason). File downloads go there too (resource
`stored_object`, with the object's `purpose` and the download's `access_reason`).
Rows are deleted 5 calendar years after their time by the daily `eventlog_retention` job
(it prints `<n> access log rows deleted`). Never a field's value.

```sh
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from integration.models import RemoteAccess; print(list(RemoteAccess.objects.values_list('at', 'actor_type', 'role', 'resource', 'fields', 'outcome', 'reason')[:10]))"
```

#### The staging sample record

Until epic-ordering's patients exist, the one remote resource is a staging-only sample
record (`sample_record`, the admin's `patients` area: the Sysadmin sees every field, the
Clinical Manager all but the amount, a Clinical User the same but only when the record is
assigned to them; other roles are refused). On dev and dev-ae only (`check` refuses it
without `ROBOTS_NOINDEX`, integration.E006):

```sh
sudo -u mytp-dev sh -c 'echo "INTERFACE_SAMPLE_RECORDS=True" >> /srv/mytp-dev/shared/settings.env'
sudo systemctl restart mytp-dev-gunicorn
sudo -u mytp-dev ./venv/bin/python manage.py seed_sample_record [--assignee <admin user UUID>]
#   sample record <uuid> [assigned to <uuid>]
```

The same on dev-ae with `mytp-dev-ae`. `seed_sample_record` replaces the region's
sample record (made-up name, 120.00 EUR by default) and never prints the name. When
epic-ordering's patients arrive, remove the setting, the command and the table.

Staging checks (after both deploys, the admin site first): on admindev, a Sysadmin and
a Clinical Manager read the sample on dev and dev-ae from the Patients area's "Remote
sample record" page (the Sysadmin sees every field, the Clinical Manager no amount); a
Commercial Manager is refused with 403 (reason `role`: sales roles do not read patient
records; the admin site has no Patients area for that role, so check it with the signed
read, as the portal's tests do); each read (and each refusal) is a row in that region's
`integration_remoteaccess`; admindev's database holds nothing of the record; with the log's insert failing on dev (INSERT on
`integration_remoteaccess` revoked from a test database role, granted back afterwards),
the read answers 503.

### Remote writes

An admin user changes a regional record through the admin site (epic-admin-interface
entry 6, interface I7, AD-3, AD-15; mytp-core 0.16.0). The admin site signs
`POST /api/v1/remote/sample-record` with the user's access (as a read) and the body
`{"idempotency_key": "<uuid>", "expected_version": <n>, "object_id": "<uuid>", "changes":
{"note": "..."}}` (`object_id`, optional, is the record of the user's last read: another
record is never written, 404 instead).
This region checks the user and the fields (`mytp_core.access`: each role's writable
fields; the sample's note for the Sysadmin, the Clinical Manager and an assigned Clinical
User), answers a key it has seen from its stored answer, writes and commits the access log
row (`operation` `write`; `fields` the names the answer returns, as a read; the changed
names in `access_reason`, such as `write:note`), and only then applies the change
through `integration.sample.update_sample_record` (row lock, version check, version + 1),
storing the key and the answer in the same transaction.

| Answer | When |
|--------|------|
| 200 the record (as a read, with the new `version`) | applied; or the same user's same key and body again (the stored answer, nothing applied twice, after a granted `write` row with access reason `replay:<changed names>`; 503 if that row cannot be written) |
| 400 `invalid_body` | not a write request (closed shape; note at most 500 characters); logged refused |
| 401 (`unknown_key`, ...) | not signed by the admin site, or signed for another body; in the call log only |
| 403 `forbidden` | as a read, or a field outside the role's writable fields (reason `field`); logged refused with the names it tried to change |
| 404 `not_found` | no record, or not the record `object_id` names (a reseed meanwhile; logged), or the sample setting off |
| 409 `stale_version` + `current_version` | the record changed since the user's read; nothing applied; a refused row follows the granted one |
| 422 `idempotency_key_reused` | the same user's key with another body; nothing applied; logged refused |
| 503 `access_log_unavailable` | the log row could not be written: nothing applied |

Idempotency keys are the table `integration_remotewrite` (admin user UUID + key unique,
the request's SHA-256, the status and the answer, encrypted); the daily `purgeoutbox` job
deletes keys older than 7 days (it now prints `purge_outbox: <n> events deleted, <m>
remote write keys deleted`). A retry after that is a new write, which the version still
guards (409). `seed_sample_record` puts the new record at version 1.

```sh
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from integration.models import RemoteAccess; print(list(RemoteAccess.objects.filter(operation='write').values_list('at', 'role', 'fields', 'access_reason', 'outcome', 'reason')[:10]))"
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from integration.models import SampleRecord, RemoteWrite; print(SampleRecord.objects.values_list('version', flat=True).first(), RemoteWrite.objects.count())"
```

Staging checks (after both deploys, the admin site first): on admindev as a Clinical
Manager, change the sample note on dev and on dev-ae from the Patients area's "Remote
sample record" page; send the same request again (reload the answer page and confirm
the browser's resubmit: the same form, so the same key and body) and get the same answer
with one change (the version went up once); a write from an old version (a second
tab read before the change) shows "changed meanwhile, reload" (409); each write is a
`write` row in that region's `integration_remoteaccess` (`fields` the names returned,
`access_reason` `write:note`, or `replay:note` for the resent request); admindev's database holds no
note text (its audit rows name the resource, region, record and outcome only).

### Pending bank transfers

Staff record a bank transfer's arrival, or cancel the order, from the admin site's
"Pending bank transfers" page (epic-ordering 9.18; mytp-core 0.34.0, resource
`pending_transfer`, admin area `sales_orders`), not from a Django shell. The admin site
signs `GET /api/v1/remote/pending-transfers`; this region answers a list
(`RemoteList`) of every order that is `pending_payment` with an open `bank_transfer`
attempt, oldest first (reference, the doctor's account `uid`, billing company code,
total, pending since, last reminder, state; never patient data), after one granted
`read` row per listed order in `integration_remoteaccess` (`access_reason` `list`; an
empty list writes one row without an object id). The Sysadmin, the Financial Manager and
the two Commercial Managers (their regions only for the regional one) may list; clinical
roles are refused (403).

"Confirm payment received" and "Cancel order" POST to the same route a remote write
(as above) with the order's `object_id`, the listed `expected_version` and
`{"state": "paid"}` or `{"state": "cancelled"}`, for the Sysadmin and the Financial
Manager only (a commercial role: 403, reason `field`).
`integration.transfers.update` locks the order, refuses a changed one (409, also when it
was paid or cancelled meanwhile) and calls `payments.service.mark_transfer_paid` with the
order's own total, or `payments.service.cancel`, as `admin_actor(<staff UUID>)` (the
order's change rows name it).

```sh
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from integration.transfers import pending; print([(o.reference, o.version) for o in pending()])"
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from integration.models import RemoteAccess; print(list(RemoteAccess.objects.filter(resource='pending_transfer').values_list('at', 'operation', 'role', 'access_reason', 'outcome', 'reason')[:10]))"
sudo -u mytp-dev ./venv/bin/python manage.py shell -c "from payments.models import Order; o = Order.objects.get(reference='<reference>'); print(o.state, o.version, o.actor_type, o.actor_uuid, hasattr(o, 'invoice'))"
```

### Hub lookups

This region reads admin-owned live data from the admin site (epic-admin-interface entry
7, interface I10, AD-3 channel 4, AD-21; mytp-core 0.17.0): the specialists' free slots and
slot holds (epic-appointments 12.5, mytp-core 0.56.0) and the highest invoice numbers.
Nothing else goes over this channel (no catalogue, directory or snapshot data).
`integration.hub.post(path, body, reader)` is the same call as a signed `POST` of a small JSON
body (the slot holds); `appointments.availability` is the thin client the doctor's booking
uses (`free_slots`, `place_hold`, `release_hold`). `integration.hub.lookup(path,
reader, query=None)` signs `GET <admin site>/api/v1/hub/<name>?region=<REGION>` for the admin site
(INTERFACE_ADMIN_SITE, or the only INTERFACE_PEERS entry), waits at most
`HUB_LOOKUP_TIMEOUT` seconds (default 3) per socket operation and 10 seconds in all, reads
at most 64 KB and checks the answer against the lookup's closed contract model. Nothing
of the answer is cached or stored: each lookup asks again.

| Outcome | When |
|---------|------|
| the answer | 200 with the lookup's model, for this region |
| `unavailable (network)` | no answer (the admin site down, DNS, TLS, refused connection, or a hung admin site sending nothing) |
| `unavailable (timeout)` | no full answer within 10 seconds (also a hung KMS on this worker's first lookup, see below) |
| `unavailable (busy)` | 4 lookups of this process still running (earlier ones past the cap); no call made |
| `unavailable (http_5xx...)`, `unavailable (http_401_<code>)` | the admin site failing, or refusing this site's signature (keys) |
| `unavailable (bad_answer)` | too large, not JSON, not the lookup's model, or for another region |
| `unavailable (not_configured)`, `unavailable (signing_key)` | INTERFACE_PEERS / REGION / the signing key setting not usable here, or the KMS refusing the key |
| `unavailable (peer_url)` | the admin site's URL refused by mytp-core before the call (http:// without DEBUG; INTERFACE_PEERS is checked first, so normally `not_configured` instead) |
| `unavailable (error)` | anything unexpected (a bug, a thread that could not start); nothing else is said |
| `refused (http_403_region_mismatch)` | the admin site does not know this site as the region it named |
| `refused (http_404_not_found)` | the work order is not live in this region on the admin site, the appointment has no hold, or the call is not served (an older admin site) |
| `refused (http_409_no_specialist)` | the case has no assigned specialist on the admin site |
| `refused (http_409_slot_taken)` | `place_hold` only: another hold of the specialist overlaps (raised as `appointments.availability.SlotTaken`) |

A hung admin site (connection open, nothing sent) shows as `unavailable (network)` after
`HUB_LOOKUP_TIMEOUT` seconds (the socket timeout); `timeout` is for an answer still
coming in at 10 seconds (a slow drip). A lookup past the cap leaves its thread to end on
its own; at most 4 such threads run per process, then lookups are `busy` until one ends.
The first lookup in each gunicorn worker may unwrap this site's signing key through the
KMS inside the lookup's thread, so a hung KMS shows as `timeout` there (the next lookup
tries again).

Each call writes one line (logger `integration.hub`, in `journalctl -u
mytp-dev-gunicorn` or the command's output): `hub lookup <path>: answered` (`hub post <path>` for
a POST), or a warning `hub lookup <path>: <outcome> (<code>)`; never the answer or the query,
and no Sentry event. A POST is never retried in the background. A failed
lookup never breaks anything else: the caller shows "unavailable" for that feature only.
`check` fails (integration.E007) when `HUB_LOOKUP_TIMEOUT` is not above 0 and at most 10;
a value that is not a number at all (`HUB_LOOKUP_TIMEOUT=abc`) already fails when the
settings are imported, so every `manage.py` command and gunicorn fail to start.

```sh
sudo -u mytp-dev ./venv/bin/python manage.py hub_lookup free_slots --work-order <uuid> --minutes 30
sudo -u mytp-dev ./venv/bin/python manage.py hub_lookup place_hold --work-order <uuid> \
    --appointment <new uuid> --start 2026-12-14T09:00:00Z --minutes 30
sudo -u mytp-dev ./venv/bin/python manage.py hub_lookup release_hold --appointment <uuid>
```

It prints the answer as JSON; on a failure it prints the warning log line, then one error
line (`hub_lookup free_slots: unavailable (network)`), and exits 1. `free_slots` takes
`--after YYYY-MM-DD` and `--limit`; `invoice-series` prints the highest invoice numbers.

Staging checks of 12.5 (after both deploys, the admin site first; the case must be assigned to
a specialist with a working week on admindev, the work order's id from the case page URL): on
dev, `hub_lookup free_slots --work-order <dev case>` prints slots no earlier than 72 working
hours from now; `hub_lookup place_hold` on the first slot with a made-up appointment id prints
`pending`; the same `free_slots` on dev-ae for a case of the same specialist no longer offers
that slot, and admindev's call log has an accepted row per call with `iss` `dev` and `dev-ae`
(one admin log line per hold call, UUIDs only); `release_hold` offers it again, and so does
waiting 15 minutes. With admindev's gunicorn stopped, `hub_lookup free_slots` on dev prints
`unavailable (network)` (or `timeout`) within 10 seconds and `curl -s -o /dev/null -w
'%{http_code}' -u <htpasswd-user> https://dev.mytpdso.com/en/` still answers 200.

## Payment webhooks

The gateways' notifications (epic-payments entries 2-3) arrive at
`https://<site>/payments/webhook/<gateway>/` (Redsys: `/payments/webhook/redsys/`). A
gateway cannot send the team password, so nginx serves that location without basic auth
(`location ^~ /payments/webhook/` in `nginx/site.conf.template`, modelled on `/api/`,
bodies up to 64 KB). Django checks every signature and logs every notification, accepted
or refused (`payments.models.WebhookLog`, never the body); anything else under the path is
a 404.

A site provisioned before this location existed needs its nginx file rendered again: from
a copy of the merged `deploy/`, re-run `provision.sh` for each site (dev and dev-ae):

```sh
bash ~/deploy/provision.sh dev dev.mytpdso.com mytp-team < /dev/null
bash ~/deploy/provision.sh dev-ae dev-ae.mytpdso.com mytp-team < /dev/null
```

Checks: `curl -s -o /dev/null -w '%{http_code}' -X POST https://dev.mytpdso.com/payments/webhook/redsys/`
prints `401` (Django refused an unsigned notification; not nginx's `401` page: the
response is empty and a `bad_signature` row is logged), or `404` while Redsys is not set
up on the site; `curl -s -o /dev/null -w '%{http_code}' https://dev.mytpdso.com/en/` still
prints `401` without the password.

Redsys's settings (`REDSYS_MERCHANT_CODE`, `REDSYS_TERMINAL`, `REDSYS_SECRET_KEY`,
`REDSYS_ENVIRONMENT`) are typed in `shared/settings.env` on the server only; dev and dev-ae
use Redsys's public test terminal until the company's own test credentials arrive (the
repo README, "Payments: Redsys"). Restart the site's gunicorn and worker after a change.

Revolut (`/payments/webhook/revolut/`, the repo README "Payments: Revolut"): type
`REVOLUT_SECRET_KEY` (the sandbox key) and `REVOLUT_ENVIRONMENT=sandbox` in
`shared/settings.env`, restart gunicorn and the worker, then register the webhook over SSH from
the site's release directory with its venv:

```sh
python manage.py revolut_webhook register
```

It prints the signing secret once, in the terminal only: type it into `shared/settings.env` as
`REVOLUT_WEBHOOK_SECRET` and restart again. `revolut_webhook list` shows the registered
webhooks; `revolut_webhook delete <id>` removes one. The sandbox has its own webhooks and keys:
the production go-live repeats these steps with the production key and
`REVOLUT_ENVIRONMENT=production`.

## NGINX2Root (2026-11)

Xint's NGINX2Root (2026-11-18: CVE-2026-123007, -123633, -123634, -121810, -113425; Debian
DSA-6642-1, nginx 1.26.3-3+deb13u11 on Debian 13) chains an nginx flaw (our sites use
`http2 on`) with an unfixed Linux kernel SCTP use-after-free to reach root. `provision.sh`
(host-wide, every run) now:

- upgrades nginx and nginx-common to at least `NGINX_MIN_VERSION` (an `apt-get update`
  first; the run stops with an error when apt offers nothing newer) and then restarts nginx
  once the site is rendered and tested, whenever the running master still executes a replaced
  binary (`/proc/<pid>/exe` ends in "(deleted)"; also on a later run, and never twice);
- installs `/etc/modprobe.d/disable-sctp.conf` (`install sctp /bin/false`, `blacklist
  sctp`), so the SCTP module cannot load; nothing here uses SCTP. A loaded module is
  removed with `modprobe -r sctp` when possible (else a note: reboot).

A host that is already running (dev, dev-ae, admindev) needs one `provision.sh` run per
site from a copy of the merged `deploy/`; the module stays loaded until the next reboot
unless it was never loaded (`lsmod | grep sctp` prints nothing).

Remove the SCTP block once Debian ships a kernel with the fix and the host has been
rebooted into it (`uname -r`, then the Debian security tracker for the SCTP CVE): delete
the "Kernel: no SCTP" step and `SCTP_MODPROBE` from `provision.sh`, and
`sudo rm /etc/modprobe.d/disable-sctp.conf` on each host.

Access logs keep no query strings. Redsys's browser return
(`/<lang>/checkout/<uuid>/redsys/ok/?Ds_MerchantParameters=...`, and `/redsys/ko/`)
carries payment data (masked card number, authorisation code) in the query, and both logs
recorded the whole URL. Nginx now logs with `log_format mytp-<site>-noquery`
(`$request_method <raw path> $server_protocol`, the path taken from `$request_uri` up to the
`?`, and the referer without its query, through per-site `map`s) in every server block of
`nginx/site.conf.template`. gunicorn has no access log any more (`--access-logfile` is
gone): nginx already logs every request, with escaping, while gunicorn's path field is
percent-decoded and unescaped (a `%0A` in a URL would forge journal lines). Nginx's error log can still quote the request line of a
failed request; read it as sensitive. Lines written before the change keep their query:
rotate or delete the old logs (`/var/log/nginx/access.log*`, `journalctl -u
mytp-<site>-gunicorn`) as the retention policy allows. Re-run `provision.sh` for each site
to apply both.

## Rollback

A release built before the `deploy/release-ready` marker (epic-platform entry 10) cannot
be redeployed by re-running its old `deploy-staging` job: the release command refuses
its tarball. Go back to it as below while it is still in `releases/`, or deploy a new
commit.

On the server as `debian`:

```sh
ls -1t /srv/mytp-dev/releases/          # newest first
readlink /srv/mytp-dev/current          # the live one
sudo -u mytp-dev ln -sfn /srv/mytp-dev/releases/<previous-sha> /srv/mytp-dev/current
sudo systemctl restart mytp-dev-gunicorn mytp-dev-worker
```

This does not reverse database migrations. The next push to `master` deploys over it.
A release with mytp-core older than 0.18.0 cannot read the site-scoped lines of the
installed `jobs.conf`: re-provision the site from that commit's `deploy/` **before**
the `ln -sfn` ("Per-site backups, restore test and monitoring", last paragraph).
To re-deploy a commit, re-run its `deploy-staging` job in GitHub Actions; this does not
work for commits built before the `deploy/release-ready` marker (epic-platform entry 10),
whose tarballs the release command refuses: use the `ln -sfn` above while the release is
still in `releases/`.

## Rotate the basic auth password

```sh
sudo htpasswd -B /etc/nginx/mytp-dev.htpasswd <htpasswd-user>   # prompts, not echoed
```

Nginx reads the file on each request; no reload needed. To add a person, run the same
command with a new user name; to remove one, `sudo htpasswd -D /etc/nginx/mytp-dev.htpasswd <user>`.

## Rotate the deploy key

Make a new key (step 5), replace the line in `/srv/mytp-dev/.ssh/authorized_keys`, and
update `STAGING_SSH_KEY` (dev-ae: `/srv/mytp-dev-ae/.ssh/authorized_keys` and
`STAGING_SSH_KEY_DEV_AE`). If the server is rebuilt, also refresh `STAGING_KNOWN_HOSTS`.

## Logs

```sh
sudo journalctl -u mytp-dev-gunicorn -n 200    # app (Gunicorn) logs
sudo journalctl -u 'mytp-dev-job@*' -n 200     # scheduled jobs
sudo journalctl -u mytp-dev-worker -n 200      # background tasks (worker)
sudo tail -f /var/log/nginx/error.log
```

Out of scope here: production (story 1.12); the field encryption key provider (story
2.12); email (story 1.5).
