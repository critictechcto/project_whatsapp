# Deploying UpChatz to DigitalOcean App Platform

This guide sets up the product at **`https://app.upchatz.com`**: the API, webhooks, WebSockets and dashboard. The marketing site stays on GitHub Pages at `upchatz.com`. For the choice of platform and the cost breakdown, see [digitalocean.md](digitalocean.md) (Option B). Once it runs, connect Meta with [meta.md](meta.md).

The spec is [`.do/app.yaml`](../../.do/app.yaml). It describes one app in region `blr`:

| Component | Type | Runs | Size |
|---|---|---|---|
| `api` | Web service | `daphne` (Django ASGI) on port 8080 | `apps-s-1vcpu-1gb` |
| `worker` | Worker | `celery -A config worker --concurrency 2` | `apps-s-1vcpu-1gb` |
| `scheduler` | Worker | `celery -A config beat`, **always exactly 1 instance** | `apps-s-1vcpu-0.5gb` |
| `migrate` | Pre-deploy job | `python manage.py migrate --noinput` | `apps-s-1vcpu-0.5gb` |
| `dashboard` | Static site | `npm ci && npm run build` in `frontend/` (live API mode) | free |

Requests on `app.upchatz.com` are routed by path:
- `/api`, `/webhooks`, `/ws`, `/admin`, `/static`, `/pay`, `/healthz` and `/readyz` go to `api`.
- Everything else goes to `dashboard`, which serves `shell.html` (the page without the prerendered landing markup) for deep links like `/app/login`.

The dashboard calls the API on its own origin, so there are no CORS or cross-site cookie problems.

The backend is built by the Python buildpack from `backend/uv.lock` (`uv sync --locked`, without the `dev` group), using the Python version in `backend/.python-version`. Keep `uv.lock` committed and in sync (`uv lock`); CI (`deploy-config.yml`) runs `uv lock --check`. Never add a `requirements.txt`: the buildpack refuses to build when it finds more than one package manager file.

---

## 1. Create the data services (BLR1)

Create all three in **Bangalore (BLR1)**, in the same VPC as the app.

1. **Managed PostgreSQL**
   - Engine and size: PostgreSQL 17, 1 GiB, single node. Name the cluster `upchatz-pg`.
   - *Users & Databases:* add the database `upchatz` and the user `upchatz`.
   - *Connection Pools:* add the pool `upchatz-pool` with database `upchatz`, user `upchatz`, mode **Transaction** and size 20.
   - The app connects through this pool (`${db.upchatz-pool.DATABASE_URL}`), which is why the spec sets `DATABASE_DISABLE_SERVER_SIDE_CURSORS=true` and `DATABASE_CONN_MAX_AGE=0`.
2. **Managed Valkey**
   - Size: 1 GiB. Name the cluster `upchatz-valkey`.
   - It only accepts TLS (`rediss://`).
3. **Spaces bucket**
   - Create a bucket (for example `upchatz-media`) in BLR1 and enable the CDN.
   - Under *API → Spaces Keys*, create an access key limited to this bucket.

If you use other names, change `cluster_name`, `db_name`, `db_user` and the pool name in `.do/app.yaml` to match before you import it.

## 2. Create the app from the spec

Use either option:
- **Control panel:** Apps → Create App → pick the GitHub repo `critictechcto/project_whatsapp`, branch `main`. Then *Edit App Spec* and paste `.do/app.yaml`.
- **CLI:**
  ```bash
  doctl auth init
  doctl apps create --spec .do/app.yaml
  ```

Before either option works, authorise the DigitalOcean GitHub app for the repo.

The first deployment will fail until the secrets are filled in. That is expected.

**Trusted sources:** attaching the databases in the spec should add the app as a trusted source. Check this under each cluster's *Settings → Trusted sources*, and add the app if it is missing.

## 3. Fill in the secrets

Go to App → *Settings* → *App-Level Environment Variables* and replace every `CHANGE_ME`. Keep the variables marked **Encrypt** (type `SECRET`) encrypted.

> **Never paste secrets into chat, issues, commits or `.do/app.yaml`.** Generate them on your own machine and paste them straight into the control panel.

Generate the keys on your machine, from `backend/`:

```bash
# DJANGO_SECRET_KEY
uv run python -c "from django.core.management.utils import get_random_secret_key as k; print(k())"
# TOKEN_ENCRYPTION_KEYS (one Fernet key; to rotate, prepend a new key and keep the old ones)
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# META_WEBHOOK_VERIFY_TOKEN
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
# DJANGO_ADMIN_PATH
uv run python -c "import secrets; print('admin/' + secrets.token_hex(16) + '/')"
```

Store `TOKEN_ENCRYPTION_KEYS` in your password manager too. If you lose it, every stored Meta token becomes unreadable.

If the app already runs, add a variable that is new in `.do/app.yaml` by hand on the same page. App Platform does not re-read the file on push.

The other variables:

| Variables | Where the values come from |
|---|---|
| `DJANGO_ADMIN_PATH` | Generated above. Tick **Encrypt**. Until it is set there is no Django admin, see "The Django admin" below |
| `HEARTBEAT_URL` | Optional. The secret `https://` heartbeat URL of an uptime monitor. Tick **Encrypt**. See "Monitoring" below |
| `API_DOCS_ENABLED` | Optional, normally left out. `true` serves `/api/docs/` and `/api/schema/`, which are off in production |
| `SENTRY_TRACES_SAMPLE_RATE` | Optional, normally left out. Share of requests and tasks to trace, from `0` to `1`. Anything else counts as `0` and logs a warning |
| `AWS_STORAGE_BUCKET_NAME`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | The Spaces bucket and key from step 1 |
| `PUBLIC_MEDIA_BASE_URL` | The bucket's CDN URL, for example `https://upchatz-media.blr1.cdn.digitaloceanspaces.com` |
| `META_APP_ID`, `META_APP_SECRET` | Meta App Dashboard → App settings → Basic |
| `META_EMBEDDED_SIGNUP_CONFIG_ID` | Facebook Login for Business → Configurations |
| `PLATFORM_WA_*` | UpChatz's own alerts number (WABA ID, phone number ID, display number, system-user token). Leave these empty to turn seller alerts off. |
| `RAZORPAY_ENV` | `test` (the spec's value) or `live`. It picks which key pair below is used; a key from the other mode stops the app from starting |
| `RAZORPAY_TEST_API_KEY_ID`, `RAZORPAY_TEST_API_KEY_SECRET`, `RAZORPAY_API_KEY_ID`, `RAZORPAY_API_KEY_SECRET` | Razorpay Dashboard → Account & Settings → API Keys: the `rzp_test_…` pair in test mode and the `rzp_live_…` pair in live mode. To go live, set `RAZORPAY_ENV=live` and switch the webhook secret and plan ids to the live-mode ones. Plan billing runs on Razorpay (`BILLING_PROVIDER=razorpay`, the spec's value) |
| `RAZORPAY_WEBHOOK_SECRET` | A long random string you choose; enter the same value on the Razorpay webhook (step 5) |
| `RAZORPAY_PLAN_IDS` | Optional fallback. Plan ids are normally pasted in Django admin (step 5); this JSON is used only for plans without ids there |
| `TEST_CASHFREE_API_APP_ID`, `TEST_CASHFREE_API_SECRET`, `CASHFREE_API_APP_ID`, `CASHFREE_API_SECRET` | Optional. Cashfree is dormant; these matter only if `BILLING_PROVIDER` is set back to `cashfree` |
| `BILLING_SELLER_*` | UpChatz's legal name, GSTIN, state code and address, as printed on invoices |
| `RESEND_API_KEY` | Resend → API Keys, **Sending access** limited to `upchatz.com` (verify the domain first: DKIM `resend._domainkey` plus the `send` MX/TXT records, and a `_dmarc` TXT, in DigitalOcean DNS). `DEFAULT_FROM_EMAIL` and `EMAIL_REPLY_TO` are set in the spec. Without a key the API falls back to SMTP with `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` |
| `EMAIL_VERIFICATION_REQUIRED_FROM` | Leave empty at first. A date such as `2027-01-15`, set only after a real verification email has arrived. See "Requiring a confirmed email" below |
| `SENTRY_DSN` | Optional. The DSN of any error tracker that accepts the Sentry SDK (Better Stack, Sentry). Empty turns error reporting off. An invalid DSN also leaves it off and logs a warning at start: `SENTRY_DSN is set but error reporting could not start` |

**What error reports contain:** `backend/common/error_reporting.py` rebuilds every report before it leaves.

- Sent: exception type, stack trace with file, line and source lines, HTTP method and URL path, route, task name, workspace id, error codes, SQLSTATE and constraint names, and breadcrumbs reduced to what happened (`INSERT contacts_contact`, `POST https://graph.facebook.com/v24.0/[id]/messages`).
- Never sent: request bodies, query strings, cookies, `Authorization`, local variables, task arguments, and tokens in URL paths. Exception messages and log values are replaced with a placeholder unless the text is a fixed string in our code. To see the original message, open the runtime logs at the same time.

### The Django admin

Production serves the Django admin only on a private path:

- With `DJANGO_ADMIN_PATH` unset, empty or `admin/`, there is no admin at all. The app still starts, and the `api` log says `The Django admin is off`. The same happens when the value isn't a plain path or overlaps another route.
- Keep the form `admin/<random part>/`. The app's routing sends `/admin` to the `api` component; a path that starts with anything else (except `/api`, `/webhooks` or `/pay`) would open the dashboard instead.
- The admin is then at `https://app.upchatz.com/admin/<random part>/`. Plain `/admin/` returns 404. Save the full address in your password manager, and don't share it. If it leaks, set a new value.
- **Razorpay plan ids are set in the Django admin (step 5), so set `DJANGO_ADMIN_PATH` before you need to change prices.** Plans already saved keep working without the admin.

The login locks an account for 15 minutes after 5 failed attempts. The lock ends by itself. A browser that has logged in before is counted separately, so failures from elsewhere don't lock you out there. If someone keeps your account locked while you are on a new browser, they know the private path: set a new one.

### Requiring a confirmed email

`EMAIL_VERIFICATION_REQUIRED_FROM` makes new accounts confirm their email before they connect a WhatsApp number, send, schedule or resume a campaign, change a scheduled campaign, or invite someone. Everything else stays open, and campaigns that are already scheduled or running keep sending. While it is empty or missing, the rule is off.

**Turn it on only when email works:**

1. Set up Resend (`RESEND_API_KEY` above). Register a new account at `https://app.upchatz.com/app/register` with a real address, and check that the confirmation email arrives and its link works. Until then, leave the variable empty: people who can't get the email would be stuck.
2. In the control panel, open the app's *Settings* → *App-Level Environment Variables* → *Edit* and add `EMAIL_VERIFICATION_REQUIRED_FROM` with today's or a later date. App Platform does not re-read `.do/app.yaml` on push.
3. After the deploy, the `api` log says `Email verification is required for accounts created from 2027-01-15 00:00:00+05:30.` with your date.

**The value** is an ISO date (`2027-01-15`, from midnight) or datetime (`2027-01-15T18:00`). It is read as India time unless it has an offset (`2027-01-15T12:30:00Z`). Anything else keeps the rule off, the app still starts, and the `api` log says `Email verification is not enforced: EMAIL_VERIFICATION_REQUIRED_FROM is not an ISO date or datetime`.

**It applies to accounts created at or after that moment.** Older accounts are never blocked. A past date therefore also blocks existing accounts created since that date that haven't confirmed their email.

**If email breaks later,** empty the value and save. After the deploy nobody is blocked. When email works again, set the same date again; with a later date, accounts created before it are never asked.

### Monitoring

**Heartbeat.** Every 5 minutes `scheduler` queues a small task and `worker` requests `HEARTBEAT_URL`. If either one stops, the pings stop and the monitor alerts you. With Better Stack: *Uptime → Heartbeats → Create heartbeat*, period 5 minutes, grace period 10 minutes, then copy its URL into `HEARTBEAT_URL`. Treat the URL as a secret. Any monitor that takes a plain GET to an `https://` URL works. If a ping fails, the `worker` log says `The heartbeat could not be sent` or `was not accepted`.

**Alerts.** The spec has alerts for `api`, `worker` and `scheduler`. For an app that already runs, create them in the control panel: App → *Settings* → *Alert Policies* → *Edit* → *Create Alert Policy*, then choose the metric, the limit, the duration, your email address and the three components.

| Metric | Above | Duration |
|---|---|---|
| CPU | 80% | 10 minutes |
| Memory | 85% | 10 minutes |
| Restart count | 2 | 30 minutes |

**Worker watchdog.** `worker` restarts itself when it stops taking work. A thread in the worker (`backend/common/celery_watchdog.py`) asks Valkey every 30 seconds, over its own connection, how many tasks are waiting. If tasks have waited for 4 minutes, the worker received none of them and not every pool process is running a task inside its time limit, the watchdog writes `Celery worker watchdog: no message received for ...` plus the stack of every thread to the `worker` log. It then kills the pool processes and exits with code 70, and App Platform starts a new container. The tasks it held come back after `visibility_timeout` (1 hour). It never restarts the worker while Valkey doesn't answer (the log says `the broker does not answer`), when its own check fails for another reason (logged as an error, with the error type only), while the queue is empty (including when `scheduler` is down) or during the first 2 minutes. With the 5-minute heartbeat, a stuck worker is replaced within about 10 minutes. A restart also counts toward the *Restart count* alert. Settings, all optional (the defaults need nothing in the spec):

| Variable | Default | Meaning |
|---|---|---|
| `WORKER_WATCHDOG_ENABLED` | `true` | `false` turns it off |
| `WORKER_WATCHDOG_STALL_SECONDS` | `240` | How long tasks may wait with nothing received |
| `WORKER_WATCHDOG_CHECK_SECONDS` | `30` | Time between checks |
| `WORKER_WATCHDOG_STARTUP_GRACE_SECONDS` | `120` | No checks after the worker starts |
| `WORKER_WATCHDOG_PROBE_TIMEOUT_SECONDS` | `5` | Connect and read timeout of each check |

The broker connections also have socket timeouts and TCP keepalive (`CELERY_BROKER_TRANSPORT_OPTIONS` in `config/settings/base.py`), so a connection whose network path died fails within about 90 seconds and Celery reconnects.

**Scheduler recovery.** `scheduler` runs `backend/common/beat_scheduler.py`, django-celery-beat's scheduler with a few changes. When the database is unavailable (checking for schedule changes, reloading the schedule or saving run times fails), it keeps the schedule it has and keeps sending tasks, logs `Celery beat: the database is unavailable (...)` and leaves the database alone for 5 seconds, doubling up to 1 minute, before it tries again. When loading fails at startup, it retries for 2 minutes (`BEAT_STARTUP_DB_RETRY_SECONDS`, shortened if needed to end before the watchdog's startup limit) and then exits with code 75. Each task's run time is saved right after it is sent (`CELERY_BEAT_SYNC_EVERY = 1`). A run time that can't be saved is kept and saved once the database is back, so the task isn't sent again after a reload. If run times stay unsaved for more than 10 minutes, the log shows an error. Every process also gives up on one database connection attempt after 10 seconds (`DATABASE_CONNECT_TIMEOUT`, or `connect_timeout` in `DATABASE_URL`). That timeout doesn't cover looking up the database's host name, so there is also a watchdog. django-celery-beat and Celery themselves still log the full text of some errors, for example when an entry can't be added or a task can't be sent to Valkey.

**Scheduler watchdog.** A thread in `scheduler` (`backend/common/beat_watchdog.py`) uses no database or network. It checks every 15 seconds when the scheduler last finished a pass of its loop, which normally happens at least every 5 seconds. After 4 minutes without one, or when the first pass hasn't finished 5 minutes after the process started, it writes `Celery beat watchdog: ...` plus the stack of every thread to the `scheduler` log and exits with code 71, and App Platform starts a new container. After such a restart at most the last task sent can be sent once more, or, if the database was unavailable, each task sent while its run time couldn't be saved. It can't catch a container that hangs before Python imports `config.celery`. Once beat has started, its log says `Beat watchdog running: restart after 240s without a completed tick (first tick within 300s).`; a warning `Beat watchdog enabled but not running (...)` means it isn't protected. Settings, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `BEAT_WATCHDOG_ENABLED` | `true` | `false` turns it off |
| `BEAT_WATCHDOG_STALL_SECONDS` | `240` | How long the scheduler may go without finishing a pass |
| `BEAT_WATCHDOG_STARTUP_SECONDS` | `300` | How long after start the first pass may take |
| `BEAT_WATCHDOG_CHECK_SECONDS` | `15` | Time between checks |
| `BEAT_STARTUP_DB_RETRY_SECONDS` | `120` | How long startup retries loading the schedule; keep it below `BEAT_WATCHDOG_STARTUP_SECONDS` |

**Late, repeated and duplicate scheduled tasks.** After a stall or a restart, beat sends each overdue task once (not once per missed slot), one after another. A daily task whose hour passed more than 2 hours ago waits for the next day, and then runs once up to 2 hours early and again at its hour (django-celery-beat only loads daily tasks within 2 hours of their hour). Each task was checked for three cases: running late, running twice in a row (a restart), and running twice at the same time (two `scheduler` instances for a while, for example while App Platform replaces a container; both send every task on their own). None of them sends the same WhatsApp message, email or refund twice; the last column names what prevents it.

| Task | Late | Twice in a row | Two schedulers at once | Why |
|---|---|---|---|---|
| `common.send_heartbeat` | ok | ok | ok (two pings) | One request; dropped if it waits more than 4 minutes |
| `automations.resume_flow_waits` | late follow-ups | ok | ok | Sessions locked and re-checked; one send key per wait |
| `automations.expire_flow_sessions` | ok | ok | ok | Locked bulk update; sends nothing |
| `billing.expire_trials`, `billing.expire_prepaid` | access lasts until it runs | ok | ok | One conditional update |
| `billing.send_renewal_reminders`, `billing.send_trial_emails` | emails sent late | ok | ok | Each email claimed on its row before it is queued; send keys |
| `billing.reconcile_autopay_checkouts`, `billing.end_cancelled_autopay` | ok | ok | ok | Row locks and refund ids; at worst extra Razorpay lookups |
| `campaigns.start_due` | starts however late | ok | ok | Campaign locked and checked as scheduled; one message per contact |
| `catalog.poll_sync_status` | ok | ok | ok (extra reads) | Reads only |
| `developer_api.prune_requests`, `webhooks.purge_old_events` | ok | ok | ok | Deletes by date |
| `inbox.fail_stuck_messages` | ok | ok | ok | Conditional update; never resends |
| `message_templates.sync_all` | ok | ok | mostly (extra reads; fixes itself within the hour) | Unique constraints |
| `message_templates.sweep_unused_samples` | ok | ok | ok | Locked and re-checked |
| `offers.expire_claims` | ok | ok | ok | One conditional update |
| `orders.expire_checkouts` | buyer told late | ok | ok (extra link cancels) | Order locked and re-checked; one message key |
| `orders.send_payment_reminders`, `orders.send_booking_reminders` | ok | ok | ok | Order locked; reminder marked sent in the same transaction |
| `payments.poll_open_links` | ok | ok | ok | Links claimed with skip-locked |
| `webhooks.requeue_stuck_events` | replies late | ok | ok | Events claimed before processing |
| `whatsapp.refresh_all_phone_numbers` | ok | ok | ok (extra reads) | Saves only synced fields |
| `celery.backend_cleanup` | ok | ok | ok | Does nothing here (no result backend) |

### Updating the spec

App Platform does not read `.do/app.yaml` on push. It keeps its own copy. To change the spec:

```bash
doctl apps spec get <app-id> > live.yaml   # secrets come back as encrypted EV[...] values
# edit live.yaml, then
doctl apps update <app-id> --spec live.yaml
```

Never run `doctl apps update --spec .do/app.yaml` against the live app, because it would overwrite the real secrets with `CHANGE_ME`. Copy structural changes into the repo file as well, and delete `live.yaml` afterwards.

## 4. DNS for `app.upchatz.com`

1. In the app, open *Settings → Domains*. `app.upchatz.com` is already listed from the spec, and the panel shows a CNAME target like `upchatz-xxxxx.ondigitalocean.app`.
2. At the DNS host for `upchatz.com`, add `CNAME app → <that target>`. Leave the apex and `www` records for GitHub Pages as they are.
3. Wait for the domain to show *Active*. App Platform issues the TLS certificate itself.

Before DNS is live, the default `*.ondigitalocean.app` URL returns 400, because `DJANGO_ALLOWED_HOSTS` only lists `app.upchatz.com`. To test on that URL anyway, temporarily add its host to `DJANGO_ALLOWED_HOSTS`, and its origin to the `CSRF`, `CORS` and `WS` origin lists. Remove them afterwards.

## 5. Meta, Razorpay and Cashfree settings

**Meta App Dashboard → WhatsApp → Configuration**
- Callback URL: `https://app.upchatz.com/webhooks/meta/`
- Verify token: the value of `META_WEBHOOK_VERIFY_TOKEN`
- Subscribe to these webhook fields:
  - `messages`
  - `message_template_status_update`
  - `message_template_quality_update`
  - `template_category_update`
  - `phone_number_quality_update`
  - `account_update`

**Embedded Signup (Facebook Login for Business)**
- Add `https://app.upchatz.com` to *Allowed Domains for the JavaScript SDK* and to *Valid OAuth Redirect URIs*.
- Add `upchatz.com` to *App Domains* under App settings → Basic.

**Razorpay (UpChatz plans: auto-pay and pay once)**
- `BILLING_PROVIDER=razorpay` sends new checkouts to Razorpay. On the Plans page the owner chooses **Auto-pay** (a Razorpay subscription: UPI AutoPay or card mandate, charged each month or year) or **Pay once** (a Razorpay order for one month or year; nothing is charged automatically, and owners get a renewal email 7 days and 1 day before the plan ends).
- Webhook (Razorpay Dashboard → Account & Settings → Webhooks): URL `https://app.upchatz.com/webhooks/razorpay/`, secret = `RAZORPAY_WEBHOOK_SECRET`, events `order.paid`, `payment.failed`, `subscription.authenticated`, `subscription.activated`, `subscription.charged`, `subscription.pending`, `subscription.halted`, `subscription.cancelled`, `subscription.completed`. The dashboard also verifies each payment with Razorpay itself, so a missed webhook doesn't lose a payment.
- Payment capture (Account & Settings → Payment capture): **automatic**, so pay-once orders become paid without a manual capture.
- Plans (Subscriptions → Plans): Razorpay plans are the only source of UpChatz prices. Create one plan per UpChatz plan and interval (monthly, and yearly for annual, in INR, GST-inclusive if GST is on), then paste the ids in Django admin (`https://app.upchatz.com/<DJANGO_ADMIN_PATH>` → Billing → Plans; it is off until `DJANGO_ADMIN_PATH` is set, see step 3; create a staff user with `python manage.py createsuperuser` in the `api` console). The website, dashboard, Pay once and Auto-pay all use these prices, and a plan without an id can't be bought. A Razorpay plan can't be edited, so a price change means a new plan and pasting its id; existing auto-pay subscribers stay on their old plan. Some Razorpay accounts must ask Razorpay to enable Subscriptions first. UPI AutoPay has a per-debit cap set by NPCI, so large annual plans may need a card mandate.
- Test mode and live mode have separate keys, plans and webhooks: repeat these steps in live mode when going live.

**Cashfree (dormant)**
- Cashfree is not used while `BILLING_PROVIDER=razorpay`. To switch back, set `BILLING_PROVIDER=cashfree` with its keys and add `https://app.upchatz.com/webhooks/cashfree/billing/` in the Cashfree Merchant Dashboard (Developers → Webhooks); see `docs/contracts/billing-cashfree.md`.

Sellers' own payment webhooks are shown to them in the dashboard. Those URLs are built from `PUBLIC_API_BASE_URL`.

### Creating a promo code

A promo code takes a percentage off the **first month** for a business that has never paid UpChatz and chooses **Pay once** for one month. The following months cost the full price. Each business can use one code, once. Codes don't work with Auto-pay or yearly plans. You need the Django admin (step 3).

1. Open the admin → **Billing** → **Promo codes** → **Add promo code**. ("Offer codes" under Offers is something else: the codes sellers give their own buyers.)
2. Fill in **Code** (what customers type) and **Percent off** (a whole number, without a percent sign). Under **Plans**, tick the plans it works for, or tick none for every plan on sale.
3. Optional: **Starts** and **Ends** (India time), **Limit on uses** and a **Private note**. Leave **On** ticked.
4. Click **Save**. The page stays open and shows under **What customers pay** the full price, the discount and the first month for each plan. Check them before you share the code. If a price is wrong or missing, fix the plan first (step 5, Plans).

To stop a code, open it and click **Turn this code off**, or tick several in the list and run **Turn off selected promo codes**. A customer who is already on the payment screen can still finish paying, and they get the plan they paid for.

Once a customer has used a code, or started paying with it, its name and percentage are locked and it can't be deleted. Create a new code and turn the old one off instead.

**Uses** on the code's page and **Billing** → **Promo code uses** show who used it, and how much they paid. A use counts when the payment is confirmed. While a customer is paying, their use is reserved for 30 minutes, so a code with a limit can refuse customers shortly before the list shows it as used up.

## 6. First-deploy checklist

1. **Build logs:** requirements install, `collectstatic` runs in the `api` build, and `npm run build` succeeds for `dashboard`.
2. **`migrate` job log** (Activity → the deployment → `migrate`): the migrations are applied with no errors. If the job fails, the deployment stops and the previous version keeps running. Some indexes are built with `CREATE INDEX CONCURRENTLY` (for example `inbox.0007`); if such a build fails part-way, it leaves an invalid index behind, so in the `api` console run `python manage.py dbshell` and `DROP INDEX CONCURRENTLY IF EXISTS inbox_msg_tmpl_sent_idx;`, then deploy (or run `migrate`) again.
3. `curl https://app.upchatz.com/healthz/` returns `{"status": "ok"}`.
4. `curl https://app.upchatz.com/readyz/` returns `{"status": "ok"}`. A 503 means the database is not reachable; check the trusted sources and the pool.
5. **Create the first admin.** Open App → *Console* → component `api` and run:
   ```bash
   python manage.py createsuperuser
   ```
   Then log in at `https://app.upchatz.com/<DJANGO_ADMIN_PATH>` (step 3).
6. **Sync the alerts templates** if `PLATFORM_WA_*` is set, in the same console:
   ```bash
   python manage.py sync_platform_templates
   ```
7. **Dashboard:** open `https://app.upchatz.com/app/register`, create an account, and log in. The inbox should show as connected, meaning the WebSocket to `wss://app.upchatz.com/ws/v1/` opened.
8. **Worker and scheduler logs:** the worker shows `celery@... ready` and beat shows `DatabaseScheduler` starting.
9. **Meta webhook:** verifying the callback in the Meta dashboard succeeds, and a test message shows up in the inbox.

## 7. Deploying safely

The spec sets `deploy_on_push: true`, so every push to `main` deploys, even when CI is red. A safer setup is to deploy only after CI passes:

1. Set `deploy_on_push: false` on every component (in the live spec, as described in step 3).
2. Create a DigitalOcean API token with write access to apps.
3. Add it to GitHub as the secret `DIGITALOCEAN_ACCESS_TOKEN`, and the app ID as the variable `DO_APP_ID`.
4. Add a workflow like this:

```yaml
on:
  workflow_run:
    workflows: [Backend CI]
    types: [completed]
    branches: [main]
jobs:
  deploy:
    if: github.event.workflow_run.conclusion == 'success'
    runs-on: ubuntu-latest
    steps:
      - uses: digitalocean/action-doctl@v2
        with:
          token: ${{ secrets.DIGITALOCEAN_ACCESS_TOKEN }}
      - run: doctl apps create-deployment ${{ vars.DO_APP_ID }} --wait
```

Backend CI only runs when `backend/**` changes. Add a `workflow_dispatch` trigger, or a similar gate on the frontend checks, if dashboard-only changes should deploy too.

## 8. Rollback

- **Code:** App → *Activity* → pick an earlier successful deployment → **Rollback**.
- **Migrations are not reversed by a rollback.** Keep migrations backwards compatible: add columns before the code that uses them, and remove them one release later.
- **Bad data:** Managed PostgreSQL → *Backups* → restore to a point in time. This restores into a new cluster. Point `DATABASE_URL` at it, or swap the clusters.

## 9. Troubleshooting

| Symptom | Likely cause |
|---|---|
| Build fails in `collectstatic` with `ImproperlyConfigured` | The buildpack's own collectstatic ran with `config.settings.prod`. Check that the app-level `DISABLE_COLLECTSTATIC=1` (BUILD_TIME) is set and the `api` build command still uses `config.settings.build`. |
| Health check fails, logs show `DisallowedHost` | The request's host is not in `DJANGO_ALLOWED_HOSTS` |
| WebSocket closes straight away | `WS_ALLOWED_ORIGINS` must be `https://app.upchatz.com` |
| Worker cannot connect to the broker | Valkey needs `rediss://` with TLS options; check `REDIS_URL` and `CELERY_BROKER_URL` |
| The Django admin returns 404 | `DJANGO_ADMIN_PATH` is unset or not usable: look for `The Django admin is off` in the `api` log |
| The Django admin address opens the dashboard | `DJANGO_ADMIN_PATH` doesn't start with `admin/`, so the routing sends it to `dashboard` |
| People can't connect a number, send campaigns or invite, and the confirmation email never arrives | Email is broken while `EMAIL_VERIFICATION_REQUIRED_FROM` is set: empty it (step 3), then fix email |
| Scheduled campaigns fire twice | `scheduler` has more than 1 instance; set it back to 1 |
| `worker` restarts with exit code 70 | The watchdog found tasks waiting that the worker no longer took. The thread stacks in the `worker` log show where it was stuck. Restarts every few minutes mean the new worker gets stuck too: check Valkey and the log before the first restart |
| `scheduler` restarts with exit code 71 | Its loop stopped: the thread stacks in the `scheduler` log show the call it was stuck in (often a database or Valkey connection) |
| `scheduler` restarts with exit code 75 | It couldn't load the schedule from the database for 2 minutes at startup: check the database and the `scheduler` log |

## Cost

About **$64/month before GST** (≈ ₹5,650) for this layout. The breakdown and GST notes are in [digitalocean.md](digitalocean.md#option-b-app-platform--managed-data-recommended-for-launch).
