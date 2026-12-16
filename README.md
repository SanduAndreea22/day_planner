# Emotional Planner

A Django web app for organizing your day around **emotional wellbeing and gentle reflection**, not toxic productivity. Log how a day felt, close it with a small ritual, and see the pattern over time — without streak-shaming or guilt if you miss a day.

**Live demo:** https://day-planner-e2sv.onrender.com
*(hosted on Render's free tier — the first request after inactivity can take 30-50s to wake up)*

---

## What this project demonstrates

Underneath the calm interface is a production-shaped app: a test suite and migration check running in CI on every push, a collectstatic test that guards the deploy, and an error-monitoring hook ready to switch on with one environment variable.

- **No scores, no streaks.** The week and month pages only show what was recorded (days, moods, journal entries, finished time blocks), never a grade or a ranking.
- **Check-in without leaving the page.** The Home page saves a mood or a journal entry in place; the five emotions map onto the stored five-step mood scale, so calendar and charts keep working.
- **A no-account demo** (`/demo/`) that reads the saved quotes and stores nothing.

## Features

**Daily planning**
- Home: a daily check-in (five emotions), a reflection prompt, and a quiet look at recent days
- "My day": mood, day color, a journal entry, and time-blocked tasks for any day in range
- Evening reflection: a short close-of-day prompt (what drained you / one small thing that went well). Closing locks the day, and a closing quote matched to the mood is saved with it

**Looking back**
- Calendar (mood icon and day color per day) and a monthly overview with mood counts
- Mood chart and time-blocks chart (Chart.js, served locally), with the same data as a plain list underneath and a text fallback if the chart can't load
- "Your week": days logged, time blocks finished, moods logged
- Search past days by journal text (matches highlighted, paginated) or filter by mood

**Account & data**
- Email + password authentication, no email confirmation required (keeps it reliable on free hosting)
- Export all your data as CSV (days, time blocks, reflections)
- Delete your account and everything in it, permanently, with a password confirmation
- In-app feedback form

## Tech stack

- **Backend:** Django 5.2
- **Database:** PostgreSQL (production), SQLite (local dev)
- **Charts:** Chart.js 4 (vendored in `planner/static/planner/vendor/`, MIT license header kept)
- **Error monitoring:** Sentry — a no-op until `SENTRY_DSN` is set
- **Static files:** WhiteNoise
- **Testing/CI:** pytest (`requirements-dev.txt`), GitHub Actions runs `check`, `makemigrations --check` and the suite on Python 3.11 and 3.13
- **Hosting:** Render

## Architecture

Two apps: `core` (project settings) and `planner` (everything else — models, views, templates, tests). Key models:

| Model | Purpose |
|---|---|
| `Day` | One row per user per date (`unique_together`) — mood, color, notes, closed state |
| `TimeBlock` | Scheduled tasks within a day, with completion state |
| `EveningReflection` | The end-of-day ritual prompt, one-to-one with a closed `Day` |
| `UserProfile` | Nickname and a short bio (the table still has two unused reminder columns, see notes) |
| `Quote` | Mood-tagged quotes shown when a day is closed |
| `Feedback` | In-app feedback messages |

## Before migrating in production

The migration history includes several destructive changes (field renames,
`RemoveField`, a `delete_habit`) from early iteration on the schema — normal
during development, but a reminder that any future `RemoveField`/`RunPython`
migration should be backed up for first. Before running `python manage.py
migrate` against the production database (Neon Postgres, via `DATABASE_URL`):

1. Take a backup — either a Neon branch/snapshot of the database (fast,
   built into the Neon dashboard) or `pg_dump "$DATABASE_URL" > backup.sql`.
2. Run the migration against a copy first if it's destructive (drops or
   renames a column with existing data), not directly on production.
3. Keep the backup until you've confirmed the app works correctly after the
   migration.

## Subscriptions (built, switched off)

Accounts get a free trial (30 days, `TRIAL_DAYS`) when they register. After it ends, the journal pauses until the user subscribes. The paywall is behind a master switch that is **off by default**: while `BILLING_ENFORCED` is off nobody is ever blocked and pages behave exactly as before.

- **Never locked, even after the trial:** the subscription page, export of the user's data, profile (account administration), account deletion, feedback, login/logout and the public pages. Data is never deleted when a trial ends.
- **Existing accounts** get no trial while the switch is off. At the official launch, run once on the server:
  `python manage.py launch_subscriptions --dry-run` (shows the account ids and the end date, changes nothing), then `python manage.py launch_subscriptions` and type `yes` when asked (or add `--yes` in a script; without a terminal it refuses). `--days` must be 1–365. Output never shows email addresses. The 30 days count from the moment it runs. If the switch is turned on first, an account without a record starts its trial at its next request.
- **Order for going live:** deploy with the switch off → run `launch_subscriptions` → check everything → turn `BILLING_ENFORCED=true` on only once payments work, so a user whose trial ended can actually subscribe.
- **Switches** (`BILLING_ENFORCED`, `BILLING_CHECKOUT_ENABLED`) take true/false, 1/0, yes/no, on/off in any letter case. A typo (for example `tru`) stops the app at startup with an explanation instead of silently leaving the paywall off. `BILLING_CHECKOUT_ENABLED` is checked at startup too: it requires a `checkout` page, which does not exist yet, so keep it off.
- The logic lives in `planner/billing.py` and `planner/middleware.py`; the model is `Subscription`.

## Payments (Stripe)

Built, switched off (`BILLING_CHECKOUT_ENABLED` and `BILLING_ENFORCED` both default to off).

- **Subscribe** (`POST /subscription/checkout/`) sends the user to Stripe Checkout. Our server never sees card data and **grants nothing** at that point.
- **Access follows signed webhooks only** (`POST /stripe/webhook/`, signature verified with `STRIPE_WEBHOOK_SECRET`; anything unsigned is rejected). `customer.subscription.created/updated/deleted` set the state; `checkout.session.completed` only links the Stripe customer; invoice events are recorded. The page Stripe sends people back to (`?checkout=success`) changes wording only.
- **Idempotent and order-proof:** every Stripe event id is stored once (`BillingEvent`); a repeat is skipped. Each event is applied as "the state is now this", and an event older than the last one applied for the same subscription is ignored.
- **Manage** (`POST /subscription/portal/`) opens Stripe's billing portal: update the card, cancel (access lasts until the paid period ends), renew.
- **Deleting an account** first cancels its Stripe plan; if Stripe cannot be reached the account is kept and the user is asked to try again.
- **Starting up refuses an unworkable setup:** `BILLING_CHECKOUT_ENABLED` needs all three Stripe settings, and `BILLING_ENFORCED` needs checkout enabled (otherwise people whose trial ended could not pay). These are system checks, so `migrate` (run on every deploy) stops with a clear message.
- **Going live** (not done yet): create the Price and the webhook endpoint in Stripe (test mode first), set the three variables on the host, deploy, try a test-card purchase, a failed card, a cancel and a renewal, then enable checkout, then `launch_subscriptions`, then enforcement.

## Tests on PostgreSQL

The suite runs on SQLite by default. Production uses PostgreSQL, so CI also runs everything on PostgreSQL 16 (job `postgres`), including tests that only make sense there: the database `CHECK` constraint, the partial unique index, simultaneous trial creation and migration 0022 on a database that already holds data. To run them locally against a throwaway PostgreSQL (never the real database; the settings file refuses any non-local host):

```bash
TEST_PG_PORT=5432 pytest --ds=core.settings_test_postgres
```

`core/settings_test_postgres.py` only swaps the database; the production SSL/HTTPS settings are untouched.

## Dependencies

- `requirements.txt` — what runs in production (this is what the host and the Docker image install).
- `requirements-dev.txt` — adds the test tools (`pytest`, `pytest-django`, `coverage`) on top.

## Running locally

```bash
git clone https://github.com/SanduAndreea22/day_planner.git
cd day_planner
python -m venv venv
venv\Scripts\activate        # or: source venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env         # fill in your own values
python manage.py migrate
python manage.py runserver
```

Sentry is optional for local dev and stays off without `SENTRY_DSN`. The app does not send any email.

Run the test suite with:

```bash
pytest
```

## 👩‍💻 Author

**Andreea Sandu**
LinkedIn: [linkedin.com/in/andreealuizasandu](https://linkedin.com/in/andreealuizasandu)

*Made with calm & a lot of debugging.*
