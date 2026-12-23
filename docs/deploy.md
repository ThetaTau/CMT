Deploy
========

Canonical production host is **PythonAnywhere** (mod_wsgi), settings module
`config.settings.production`. A Docker `compose/production/` stack (Traefik +
gunicorn + Postgres) also exists but is **advisory / not the live path**.

> This runbook was rewritten to cover every deployment-relevant change through
> the July 2026 release: the new apps (`events`, `attendance`, `nominations`,
> `awards`, `contact_sync`, `email_tracking`, `jobs` moderation), their settings,
> the `configs.Config` key/value + feature-flag stores, and every fixture that
> must be loaded. Companion docs: [install.md](install.md) (local/dev),
> [update.md](update.md), [contact_sync_setup.md](contact_sync_setup.md),
> [email_tracking_setup.md](email_tracking_setup.md),
> [management_commands.md](management_commands.md). The machine-readable
> environment contract lives in [`.env.example`](../.env.example).
>
> The October 2026 Transition Reports release has its own upgrade steps in
> [§8.1](#81-upgrading-into-the-transition-reports-release-october-2026).

Contents
--------
1. [Stack & what runs where](#1-stack--what-runs-where)
2. [First-time (fresh) deployment](#2-first-time-fresh-deployment)
3. [Environment variables (complete reference)](#3-environment-variables-complete-reference)
4. [Seed data / `loaddata` (complete reference)](#4-seed-data--loaddata-complete-reference)
5. [`configs.Config` keys & feature flags (post-deploy)](#5-configsconfig-keys--feature-flags-post-deploy)
6. [Integrations to wire up (Mailjet webhook, OAuth, Open edX)](#6-integrations-to-wire-up)
7. [Scheduled tasks (PythonAnywhere daily)](#7-scheduled-tasks-pythonanywhere-daily)
8. [Updating an existing deploy](#8-updating-an-existing-deploy)
9. [Backups & tested restore](#9-backups--tested-restore)
10. [Pre-deploy checklist](#10-pre-deploy-checklist)
11. [SSL certificates](#11-ssl-certificates)

---

## 1. Stack & what runs where

- **Django 4.2.x** on **Python 3.13** (PythonAnywhere) / 3.13-slim (local Docker).
- **PostgreSQL 12** (production server version).
- **Redis** cache (`django-redis`, `IGNORE_EXCEPTIONS=True`).
- **django-allauth 65.x** (email login + Google social) with **allauth-2fa /
  django-otp** (superuser 2FA is enforced).
- **django-viewflow 1.11** powers every approval workflow (disciplinary,
  premature alumnus, OSM, volunteer nomination, award nomination, …).
- **Mailjet** for email (via **django-anymail** `TrackingMailjetBackend`), with
  native open/click tracking surfaced by the `email_tracking` app.
- **Google Cloud Storage** for user media (`django-storages`); **WhiteNoise**
  compressed-manifest for static files.
- **Rollbar** for error monitoring. A refused page (`PermissionDenied`, answered
  with a 403) is not reported and a `Http404` is a warning
  (`ROLLBAR["exception_level_filters"]` in `config/settings/base.py`).

Local apps that ship models/migrations (all in `LOCAL_APPS`): `users`,
`chapters`, `jobs`, `events`, `regions`, `scores`, `submissions`, `forms`,
`tasks`, `finances`, `ballots`, `surveys`, `announcements`, `notes`,
`objectives`, `trainings`, `configs`, `contact_sync`, `attendance`,
`nominations`, `awards`, `email_tracking`, `guides`.

---

## 2. First-time (fresh) deployment

PythonAnywhere streamlines a lot of this — see the upstream
[Deploying an existing Django project](https://help.pythonanywhere.com/pages/DeployExistingDjangoProject/)
guide.

### 2.1 Get the code & virtualenv

```bash
git clone https://github.com/VenturaFranklin/thetatauCMT.git
# On PythonAnywhere: create the virtualenv, then in the app directory run
# `setvirtualenvproject` with no arguments.
```

### 2.2 Install requirements

Always use the production layer:

```bash
pip install -r requirements/production.txt
```

### 2.3 Create the database

From <https://help.pythonanywhere.com/pages/PostgresGettingStarted/>:

```sql
CREATE DATABASE myappdb;
CREATE USER myappuser WITH PASSWORD 'EXAMPLE_PASSWORD';  -- generate a real random one
ALTER ROLE myappuser SET client_encoding TO 'utf8';
ALTER ROLE myappuser SET default_transaction_isolation TO 'read committed';
ALTER ROLE myappuser SET timezone TO 'UTC';
GRANT ALL PRIVILEGES ON DATABASE myappdb TO myappuser;
```

### 2.4 Set environment variables

Populate the virtualenv `postactivate` file **and** the WSGI file with the
variables in [§3](#3-environment-variables-complete-reference). Their canonical
locations on the live host are:

    - /home/Venturafranklin/.virtualenvs/thetatauCMT/bin/postactivate
    - files/var/www/cmt_thetatau_info_wsgi.py

Then confirm the settings module and run the deploy check:

```bash
python -c "import os; print(os.environ.get('DJANGO_SETTINGS_MODULE'))"
# MUST print: config.settings.production   (never 'staging' — staging hijacks
# all outgoing email via django-email-bandit)
python manage.py check --deploy
```

### 2.5 Add the secret / credential files

The `secrets/` directory is git-ignored; copy in:

- `secrets/GOOGLE_API_KEY` — plain-text Google Maps/Places API key (fallback if
  the `GOOGLE_API_KEY` env var is unset).
- `secrets/chaptermanagementtool-e11151065a69.json` — Google Cloud service
  account for GCS media storage + backups (path also settable via
  `GOOGLE_APPLICATION_CREDENTIALS`).

### 2.6 Migrate, seed, collect static

For a **brand-new** database you can run the all-in-one reset (it **flushes**,
so never point it at a populated DB):

```bash
python manage.py dbreset    # flush → migrate → collectstatic → createsuperuser → dbseed
```

Or run the steps individually (preferred when a DB already exists):

```bash
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py createsuperuser        # first admin (grant natoff group after)
python manage.py dbseed                 # loads the 8 core fixtures + task_dates
```

Then load the fixtures `dbseed` does **not** cover (see
[§4](#4-seed-data--loaddata-complete-reference) for why):

```bash
python manage.py loaddata national_region   # regions.Region "National" (pk 1)
python manage.py loaddata award_types        # 30 awards.AwardType rows (Awards feature)
python manage.py loaddata award_eligibility_rules  # 51 awards.EligibilityRule rows (after award_types)
python manage.py loaddata keywords           # ~1000 jobs.Keyword rows (Job Board autocomplete)
```

### 2.7 Post-deploy configuration

- Set the `configs.Config` reviewer/assignment keys and confirm feature flags —
  see [§5](#5-configsconfig-keys--feature-flags-post-deploy).
- Register the Mailjet tracking webhook and (optionally) OAuth apps — see
  [§6](#6-integrations-to-wire-up).
- In Django admin add the Google **Social Application**
  (`/admin/socialaccount/socialapp/`) and attach the correct Site.
- Configure the [scheduled tasks](#7-scheduled-tasks-pythonanywhere-daily).

---

## 3. Environment variables (complete reference)

Set these in the virtualenv `postactivate` and mirror them in the WSGI file.
Variables marked **required** have **no default** in `config.settings.production`
— a missing value fails fast at startup (by design). `.env.example` is the
authoritative template.

### 3.1 Core Django

| Variable | Required | Default | Notes |
|---|---|---|---|
| `DJANGO_SETTINGS_MODULE` | ✅ | — | Must be `config.settings.production`. |
| `DJANGO_SECRET_KEY` | ✅ | — | 50+ char random. <https://www.miniwebtool.com/django-secret-key-generator/> |
| `DJANGO_DEBUG` | — | `False` | Never `True` in prod. |
| `DJANGO_ALLOWED_HOSTS` | — | `cmt.thetatau.org,cmt.thetatau.info` | Comma-separated. |
| `DJANGO_ADMIN_URL` | ✅ | — | Unguessable admin path, e.g. `s0me-secret-admin/` (trailing slash). |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | — | `https://cmt.thetatau.org,https://cmt.thetatau.info` | **New.** Django 4.x requires scheme. |
| `DJANGO_SECURE_HSTS_SECONDS` | — | `31536000` | **New.** 1 year (preload-eligible). |
| `DJANGO_SECURE_SSL_REDIRECT` | — | `True` | |
| `DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS` | — | `True` | |
| `DJANGO_SECURE_HSTS_PRELOAD` | — | `True` | |
| `DJANGO_SECURE_CONTENT_TYPE_NOSNIFF` | — | `True` | |
| `DJANGO_ACCOUNT_ALLOW_REGISTRATION` | — | `False` | allauth open registration. |
| `DJANGO_READ_DOT_ENV_FILE` | — | `True` | Read a `.env` file (OS env still wins). |
| `WEB_CONCURRENCY` | — | `4` | Worker count. |

### 3.2 Database & cache

| Variable | Required | Default | Notes |
|---|---|---|---|
| `DATABASE_URL` | ✅ | — | `postgres://EXAMPLE_USER:EXAMPLE_PASSWORD@host:port/dbname` |
| `CONN_MAX_AGE` | — | `60` | Persistent DB connections (seconds). |
| `REDIS_URL` | — | `redis://127.0.0.1:6379` | Cache backend. |

### 3.3 Email — Mailjet / Anymail

| Variable | Required | Default | Notes |
|---|---|---|---|
| `MAILJET_API_KEY` | ✅ | — | Anymail public key. |
| `MAILJET_SECRET_KEY` | ✅ | — | Anymail private key. |
| `DJANGO_EMAIL_LIVE` | — | `True` | When true, prod uses `core.email.TrackingMailjetBackend`. |
| `ANYMAIL_WEBHOOK_SECRET` | — | `""` | **New.** `user:pass` basic-auth securing the Mailjet tracking webhook. |
| `EMAIL_TRACK_OPENS` | — | `True` | **New.** Mailjet native open tracking. |
| `EMAIL_TRACK_CLICKS` | — | `True` | **New.** Mailjet native click tracking. |
| `DJANGO_DEFAULT_FROM_EMAIL` | — | `Theta Tau … <cmt@thetatau.org>` | |
| `DJANGO_SERVER_EMAIL` | — | = default from | |
| `DJANGO_EMAIL_SUBJECT_PREFIX` | — | `[CMT]` | |

### 3.4 Captcha

| Variable | Required | Default | Notes |
|---|---|---|---|
| `RECAPTCHA_PUBLIC_KEY` | ✅ | — | |
| `RECAPTCHA_PRIVATE_KEY` | ✅ | — | |
| `HCAPTCHA_SITEKEY` | ✅ | — | |
| `HCAPTCHA_SECRET` | ✅ | — | |
| `BYPASS_CAPTCHA` | — | `False` | **New.** Disables all captchas (debug/testing only — leave `False` in prod). |

### 3.5 Google Cloud (storage + APIs)

| Variable | Required | Default | Notes |
|---|---|---|---|
| `DJANGO_GCP_STORAGE_BUCKET_NAME` | ✅ | — | GCS bucket for media. |
| `GOOGLE_APPLICATION_CREDENTIALS` | — | `secrets/chaptermanagementtool-…json` | Service-account path. |
| `GOOGLE_API_KEY` | — | `TESTING` → `secrets/GOOGLE_API_KEY` | Maps/Places for the address widget. |

### 3.6 Error monitoring

| Variable | Required | Default | Notes |
|---|---|---|---|
| `ROLLBAR_ACCESS` | — | `""` | Rollbar server access token. |

### 3.7 Contact sync (region/national officer → Google/Microsoft) — **New**

Each provider only appears in the UI when **both** its client id and secret are
set. The vCard download path always works without any of these. Full setup:
[contact_sync_setup.md](contact_sync_setup.md).

| Variable | Default | Notes |
|---|---|---|
| `CONTACT_SYNC_GOOGLE_CLIENT_ID` | `""` | Google OAuth client id (People API). |
| `CONTACT_SYNC_GOOGLE_CLIENT_SECRET` | `""` | |
| `CONTACT_SYNC_MICROSOFT_CLIENT_ID` | `""` | Microsoft/Graph OAuth client id. |
| `CONTACT_SYNC_MICROSOFT_CLIENT_SECRET` | `""` | |
| `CONTACT_SYNC_MICROSOFT_TENANT` | `common` | `common`/`organizations`/`consumers`/tenant GUID. |

### 3.8 Feature settings — **New**

| Variable | Default | Notes |
|---|---|---|
| `EVENTS_AUTO_APPROVE_NATIONAL_PUBLIC` | `True` | Auto-approve public events created by National Officers. |
| `ATTENDANCE_QUORUM_RULE` | `majority` | `majority` / `two_thirds` / a float `0<x<=1`. |
| `ATTENDANCE_GUEST_SEARCH_MIN_LENGTH` | `2` | Min chars for guest autocomplete. |
| `ATTENDANCE_GUEST_SEARCH_MAX_RESULTS` | `20` | Max guest autocomplete results. |
| `ATTENDANCE_MATCH_AUTO_ACCEPT_THRESHOLD` | `0.60` | Auto-match confidence for national-event uploads. |
| `AWARDS_SHOW_REVOKED` | `False` | Show revoked awards (separate section) on public profiles. |
| `NOMINATION_CONSENT_TOKEN_MAX_AGE_DAYS` | `30` | Expiry for tokenized nominee-consent links. |
| `NOMINATION_TRAINING_PROVIDER` | (unset) | Dotted path to a custom training-completion provider. |

### 3.9 Open edX / LMS integration

| Variable | Default | Notes |
|---|---|---|
| `LMS_ID` | `None` | LMS OAuth client id. |
| `LMS_SECRET` | `None` | LMS OAuth secret. |
| `ED_ID` | `None` | Open edX OAuth client id. |
| `ED_SECRET` | `None` | Open edX OAuth secret. |
| `ED_HOST` | `https://ed.thetatau.org` | Open edX base URL. |
| `ED_COURSES` | `course-v1:ThetaTau+TT101+intro` | Comma-separated. Only seeds the first Open edX course(s) when migration `trainings 0004` runs; afterwards courses and who gets them are managed in the admin (**Trainings > Open edX courses**). |

### 3.10 Other integrations & people

| Variable | Default | Notes |
|---|---|---|
| `MAILERLITE_API_KEY` | `""` | **New.** MailerLite subscriber activity on the member-communication page. |
| `MOOSEND_API_KEY` | `None` | Optional. |
| `METABASE_SECRET_KEY` | `None` | Optional dashboards. |
| `EXECUTIVE_DIRECTOR` | `Jim.Gaffney@thetatau.org` | `User.username` of the ED; fallback reviewer/recipient for workflows. |
| `GUARDIAN_EMAIL` | — | Admin login for the Guardian Conduct System; required by the `sync_guardian` scheduled command ([§7](#7-scheduled-tasks-pythonanywhere-daily)). |
| `GUARDIAN_PASSWORD` | — | Password for `GUARDIAN_EMAIL`. |

### 3.11 Backups (dbbackup)

| Variable | Default | Notes |
|---|---|---|
| `DBBACKUP_LOCAL` | `True` | `True` = local filesystem; `False` = GCS bucket `theta-tau-database`. |
| `DBBACKUP_STORAGE_LOCATION` | `database_backups` | Local backup directory (when `DBBACKUP_LOCAL`). |

---

## 4. Seed data / `loaddata` (complete reference)

Two management commands drive seeding:

- **`dbreset`** = `flush` → `migrate` → `collectstatic` → `createsuperuser` →
  `dbseed`. **Destructive** (`flush` wipes data) — fresh installs only.
- **`dbseed`** loads the eight core fixtures **in this order**, then generates
  the current academic year's task dates:

  | # | Command | Provides |
  |---|---|---|
  | 1 | `loaddata scoretypes` | `scores.ScoreType` catalog |
  | 2 | `loaddata tasks` | `tasks.Task` definitions |
  | 3 | `loaddata badges` | `forms.Badge` catalog |
  | 4 | `loaddata chapters` | `chapters.Chapter` roster |
  | 5 | `loaddata groups` | `users` auth Groups (natoff, officer, …) |
  | 6 | `loaddata country` | `jobs.Country` list |
  | 7 | `loaddata feature_flags` | `configs.Config` feature-flag rows |
  | 8 | `loaddata default_configs` | `configs.Config` assignment/setting rows |
  | — | `task_dates --current-year` | Materializes this year's `tasks.TaskDate` rows |

### 4.1 Fixtures NOT loaded by `dbseed` (load manually)

These are **not** in `dbseed` and are **not** applied by any migration, so a
fresh install (and the first deploy that enables the July features) must load
them explicitly:

```bash
python manage.py loaddata national_region   # regions/fixtures/national_region.json
python manage.py loaddata award_types        # awards/fixtures/award_types.json
python manage.py loaddata award_eligibility_rules  # awards/fixtures/award_eligibility_rules.json
python manage.py loaddata keywords           # jobs/fixtures/keywords.json
```

| Fixture | Rows | Why it matters | Idempotency |
|---|---|---|---|
| `national_region` | 1 | The `National` region (pk 1) that national events/officers hang off. | Fixed pk 1 → re-load overwrites pk 1 only. On an existing DB, confirm pk 1 is already "National" before loading. |
| `award_types` | 30 | The Awards catalog (`AwardType`). The Awards feature is **non-functional without it** (no award types to nominate/grant). | Fixed pks 1–30 → re-load overwrites those rows in place (safe/idempotent). |
| `award_eligibility_rules` | 51 | Baseline `EligibilityRule` rows for the 30 award types (recipient-kind guard per award, plus member-status filters). Without them every award is open to every member. Requires `award_types` first (the fixture links rules to awards **by award name**, via natural keys). | `"pk": null` + natural key `(award name, rule_type, member_status, hook_key)` → re-load updates the matching row in place instead of duplicating, and never clobbers rules natoffs added in the admin. |
| `keywords` | ~1000 | Job Board keyword autocomplete. | Fixed pks → re-load overwrites in place. |
| `necc_2026_2027` | 28 | This year's National Engineering Case Competition setup: the competition (unpublished), its key dates, both rounds, their rubrics and the files they collect ([§8.4](#84-upgrading-into-the-case-competition-release)). **Load it once**, right after the migration; afterwards the setup is edited in Django admin. | Fixed pks (competition 1) → loading it again puts this year's setup back to the fixture's values, undoing edits made in Django admin. Never re-load it once the year has started. |

> **Fixture idempotency note.** `feature_flags` uses `"pk": null` (auto id) so it
> is **not** idempotent: re-running duplicates rows. That is harmless only on a
> fresh DB. `Config.get_value` reads the newest row, so on a configured prod DB the
> reloaded rows (`on` for flags, blank for `default_configs`) override whatever an
> admin already set. `default_configs` also uses `"pk": null`. The three
> fixtures above use fixed pks and are safe to re-load. On a populated prod DB,
> never re-run `dbseed` or those two fixtures; set only the missing `Config` keys
> via the admin instead.

### 4.2 Do NOT run seed/demo commands in production

These generate throwaway sample data and are guarded by `core.seed_guard`
(they refuse to run when `DEBUG=False` unless `--force` is passed). **Never**
wire any of them into a scheduled task:
`seed_awards_demo`, `seed_rollbook_qa`, `seed_contact_sync_examples`,
`seed_dashboard_data`, `seed_pending_national_events`,
`seed_transition_reports_demo`, `seed_big_little_demo`, `seed_css_demo`,
`seed_case_competition_demo`.

The exception is `seed_transition_prompt_set` and `seed_transition_tags`: they
load real production data and are meant to be run once
([§8.1](#81-upgrading-into-the-transition-reports-release-october-2026)).

---

## 5. `configs.Config` keys & feature flags (post-deploy)

The app uses a live-editable `configs.Config` key/value store (Django admin →
**Configs**). `dbseed` seeds discoverable rows (blank value + description) from
`default_configs.json` and `feature_flags.json`; set the real values in the
admin — **no redeploy needed**.

### 5.1 Assignment / reviewer keys (`default_configs.json`)

Each accepts a **username**, an **email**, or a **national-officer role name**
(e.g. `grand regent`). Blank falls back to `CentralOffice`, then
`settings.EXECUTIVE_DIRECTOR`.

| Key | Purpose |
|---|---|
| `VolunteerReviewer` | Volunteer Nomination: initial reviewer. |
| `VettingReviewer` | Volunteer Nomination: vetting / reference check. |
| `Interviewer` | Volunteer Nomination: interview. |
| `TrainingAdministrator` | Volunteer Nomination: marks required training (CMT LMS + Vector). |
| `Confirmer` | Volunteer Nomination: confirms before appointment. |
| `AppointmentProcessor` | Volunteer Nomination: final appointment. |
| `CentralOffice` | Default reviewer/denial actor fallback. |
| `AwardApprover` | Award nomination approver. |
| `HSEducationReviewer` | Health & Safety education submission reviewer. |

### 5.2 Setting keys (`default_configs.json`)

| Key | Default | Purpose |
|---|---|---|
| `follow_up_interval_months` | `6` | Volunteer-nomination re-contact cadence (months). |
| `GraduationSurvey` | `""` | `surveys.Survey` slug sent to graduating members. |
| `PreAlumnSurvey` | `""` | `surveys.Survey` slug for premature-alumnus members. |
| `ChapterMinimum` | `""` | Minimum active-member count for chapter status calcs. |
| `GROUP_TAX_FORM` | `""` | URL of the group tax-exemption form on the chapter page. |
| `PledgeWelcome` | `""` | HTML welcome copy included in the pledge welcome email. |
| `JOBS_CREATION_EMAIL` | `""` | Recipient list notified on new job postings (whitespace/comma/semicolon separated). |
| `BIG_LITTLE_MANAGER_ROLES` | `pledge/new member educator` | Roles that may record, change and remove anyone's Big for their chapter and upload a CSV of pairings, besides the chapter officers. Comma-separated role names as they appear on officer records. Missing or blank means the New Member Educator only. |
| `CSS_MANAGERS` | `""` | Who besides Admins may add Chapter Support Specialists, assign their chapters and remove them: usernames, emails or National Officer role names, one per line or comma separated. Blank means `settings.EXECUTIVE_DIRECTOR`. |
| `CSS_HOME_CHAPTER` | `""` | Slug of the **inactive** chapter that specialist accounts who are not members belong to. Blank means `central-office`. |
| `CSS_REALTIME_EMAILS` | `""` | Which Regent emails a specialist gets on CC as sent; the rest arrive in the daily digest. Kind codes are listed in the row's description; `none` sends everything through the digest. Blank means the time-sensitive set in `docs/specs/chapter-support-specialist.md`. |
| `NATOFF_2FA_REQUIRED_FROM` | `""` | Date (`YYYY-MM-DD`) from which every National Officer must use two-factor sign-in; until then they see a banner. Blank means no requirement for National Officers. Admins and Chapter Support Specialists always need it. |
| `DASHBOARD_MIN_CHAPTER_SIZE` | `""` | Minimum chapter size in student members (actives and PNMs). Chapters below it are flagged on the Chapter Health tab of the region and national dashboards and on My Chapters. Blank means `10`. |
| `NME_SEMESTERS_AHEAD` | `""` | How many semesters after the current one a chapter may submit a New Member Education program for, so next semester's can be submitted while it is planned. `0` means none. Blank means `1`. |
| `NME_SEMESTERS_BEHIND` | `""` | How many semesters before the current one a chapter may still submit a late New Member Education program for. `0` means none. Blank means `1`. |
| `CASE_COMPETITION_MANAGERS` | `""` | Who besides Admins manages the Case Competition (status page, extensions, uploads on a chapter's behalf, judges, scores, publishing): usernames, emails or National Officer role names, one per line or comma separated. Blank means the `professional development director`; while nobody holds that role, only Admins manage. They also get the managers' email when a window closes; with nobody named, it goes to the competition contact. |
| `CASE_COMPETITION_CHAPTER_ROLES` | `""` | Chapter roles whose holders get their chapter's Case Competition emails, besides the named contacts, the five officers and the chapter's generic addresses. Comma-separated role names. Blank means `pd chair`. Grants no access. |
| `CASE_COMPETITION_CONTACT` | `""` | Who answers Case Competition questions: replies to every competition email go here, and the competition page and the emails' footer name them. A username or email of a CMT account, a National Officer role name, or any email address (such as a shared mailbox). Overrides each competition's own contact role and contact email. Blank means the competition's contact email, else the holder of its contact role (the `professional development director`), else `central.office@thetatau.org`. The competition's admin page shows who it is now ("Contact now"). Grants no access. |

### 5.3 Feature flags (`feature_flags.json`)

Live on/off toggles (`configs.Config`). Any value in
`{0,false,no,off,disabled,hide,hidden}` disables; anything else (e.g. `on`)
enables. Direct URLs are intentionally **not** blocked — flags only hide UI.

| Key | Default | Hides |
|---|---|---|
| `FEATURE_AWARDS` | `on` | Awards directory, nominations, and award cards/badges. |
| `FEATURE_JOBS` | `on` | Job Board link. |
| `FEATURE_EVENTS_CALENDAR` | `on` | Events Calendar menu item + calendar icon. |

### 5.4 Transition Reports keys

Seeded as discoverable rows by `default_configs.json` (the first four) and
`feature_flags.json` (the three `*_ENABLED` flags). All are optional: when a key is
missing, the default shown here applies.

| Key | Default | Purpose |
|---|---|---|
| `TRANSITIONS_DUE_DATE_OFFSET_DAYS` | `14` | Days before an officer's term end that their report is due. |
| `TRANSITIONS_REMINDER_OFFSETS_DAYS` | `21,14,7,1,-1,-7,-14` | Reminder offsets in days relative to the due date (positive before, negative after). The most negative one is the last reminder. |
| `TRANSITIONS_SEASONAL_REMINDER_OFFSET_DAYS` | `30` | Days before the current semester ends to send the once-per-semester reminder to everyone with an open report. |
| `TRANSITIONS_RD_ESCALATION_OFFSET_DAYS` | `-7` | Once a reminder offset at or below this is reached, the Regional Director is added to the email (the chapter Regent is added once the report is past due). |
| `TRANSITIONS_COUNCIL_ENABLED` | `on` | `off` removes Council positions (grand regent, grand scribe, and so on) from Transition Reports. |
| `TRANSITIONS_NATIONAL_OFFICER_ENABLED` | `on` | `off` removes National Officer positions from Transition Reports. |
| `TRANSITIONS_COMMITTEE_CHAIR_ENABLED` | `on` | `off` removes Committee Chair positions from Transition Reports. |

Regent, vice regent, scribe, treasurer, corresponding secretary, pledge/new member
educator and risk management chair are always required and are not controlled by
any flag. The other three types are optional reports when enabled. The flags and
the per-position override (Django admin → Transitions → **Position Overrides**:
required, optional or excluded, which beats the type flag) only stop **new**
obligations being generated. Ones already created stay, so set them before the
first `generate_transition_obligations` run
([§8.1](#81-upgrading-into-the-transition-reports-release-october-2026)).
**Start report** on the Transition Reports page creates an obligation too (the same
one the daily command would), so the flags and overrides apply to it as well.
`TRANSITIONS_SEASONAL_REMINDER_LAST_SENT_FOR` is written by the system to record the
last semester end it broadcast for; do not create, edit or delete it.

---

## 6. Integrations to wire up

### 6.1 Mailjet tracking webhook (email open/click) — **New**

The `email_tracking` app records opens/clicks from Mailjet events delivered to
Anymail at `/anymail/mailjet/tracking/`. Register the callback URL once (uses the
same `MAILJET_*` keys). Secure it by setting `ANYMAIL_WEBHOOK_SECRET` and using
the same `user:pass` in the URL.

```bash
python manage.py register_mailjet_webhook --list          # show current registration
python manage.py register_mailjet_webhook \
    --url https://EXAMPLE_USER:EXAMPLE_PASSWORD@cmt.thetatau.org/anymail/mailjet/tracking/
```

Full walk-through: [email_tracking_setup.md](email_tracking_setup.md).

### 6.2 Contact-sync OAuth apps — **New (optional)**

Only needed for the Google/Microsoft "sync officers to my contacts" buttons. Set
the `CONTACT_SYNC_*` vars ([§3.7](#37-contact-sync-regionnational-officer--googlemicrosoft--new))
and follow [contact_sync_setup.md](contact_sync_setup.md) for the OAuth consent
screen, scopes, and redirect URIs.

### 6.3 Open edX / LMS

Set the `LMS_*` / `ED_*` vars ([§3.9](#39-open-edx--lms-integration)). Enrollment
and training sync run via the `trainings` commands
([§7](#7-scheduled-tasks-pythonanywhere-daily)).

### 6.4 Google Social Application

After the first superuser exists, add the Google provider in Django admin
(`/admin/socialaccount/socialapp/`) and attach the production Site.

---

## 7. Scheduled tasks (PythonAnywhere daily)

PythonAnywhere only offers **daily** scheduled tasks, so commands that should run
weekly/monthly **self-gate internally** (day-of-week / day-of-month). Schedule
them daily and let them decide. Use `--dry-run` / `--override` for testing only —
**never** wire those flags into the live schedule. The one exception is
`set_current_status_roles -override`: that command has a built-in Tuesday gate, and the
flag is what makes it run every day.

### 7.1 Live schedule

The PythonAnywhere **Tasks** page as of 2026-11-23; update this table when a task or a
time changes. Times are **UTC**, the clock the Tasks page uses. Phoenix is the site's
time zone (`America/Phoenix`, UTC-7 all year, no daylight saving). US Eastern is UTC-5 in
winter and UTC-4 in summer; Pacific is UTC-8 and UTC-7.

Each `manage.py` task runs as
`source virtualenvwrapper.sh && workon thetatauCMT-313 && python manage.py <command>`.

| UTC | Phoenix | Command | Runs / sends | Purpose |
|---|---|---|---|---|
| 03:30 | 8:30 pm, previous day | `ballot_reminders` | per ballot: every 7 days, and on the due date | Re-sends an open ballot to whoever has not voted, widening the chapter copy list at day 14 (all officers) and day 21 (chapter roles + Regional Director). Voting closes 5pm Pacific on the due date. ⚠ At 03:30 UTC that day's ballots have already closed, so the due-date reminder is never sent ([§7.2](#72-timing-rules)). |
| 07:00 | 12:00 am | `sync_quickbooks -live` | daily | Finances sync: chapter balances and invoices from QuickBooks, paid pledge/initiation invoice steps completed, and each chapter's QuickBooks billing email set from its current officers. Without `-live` the balances and emails are only printed. |
| 07:48 | 12:48 am | `weekly_contact_sync` | pushes **Thu** | Push auto-sync-enrolled contact lists (`--weekday 3`). |
| 08:00 | 1:00 am | `./thetatauCMT/backup.sh <passphrase>` | daily | Not a `manage.py` command; runs from the home directory. Encrypted backup, restore test and Google Cloud copy ([§9](#9-backups--tested-restore)). The argument is the backup encryption passphrase; never commit it. |
| 11:00 | 4:00 am | `sync_trainings` | daily | Vector LMS and Open edX progress sync. |
| 12:00 | 5:00 am | `sync_guardian` | syncs **Tue** | Push the active member roster to the Guardian Conduct System (needs `GUARDIAN_EMAIL`/`GUARDIAN_PASSWORD`, [§3.10](#310-other-integrations--people)). |
| 12:30 | 5:30 am | `chapter_pledges_check` | sends **Mon** | Warn chapter e-board of PNMs not initiated after 6 months (chapters only, not candidate chapters) and of no new PNMs in 8 months. |
| 12:37 | 5:37 am | `region_officer_reminder_digest` | sends **Mon** | Weekly RD officer digest (`--weekday 0`). |
| 12:40 | 5:40 am | `set_current_status_roles -override` | daily | Recompute members' current status/roles, and the officer and national officer groups, as role and status dates start and end. `-override` is required (see above). ⚠ Runs after `sync_quickbooks`, `weekly_contact_sync`, `sync_guardian` and `chapter_pledges_check`, which read these fields, so they use the previous day's values ([§7.2](#72-timing-rules)). |
| 12:44 | 5:44 am | `member_update_process` | daily | Continue parked Member Update Process tasks 7 days after submission. |
| 12:45 | 5:45 am | `send_css_digests` | daily; monthly digest on the **1st** | Chapter Support Specialists' digests, one task. Every run sends the daily digest: the Regent emails that reach them only by digest, in full, plus a list of the time-sensitive ones they already got on CC (nothing to anyone with nothing new). On the 1st it also sends the monthly digest: each chapter's open items and last month's emails. Running it again sends nothing twice. If the run on the 1st is missed, run `send_css_digests --period monthly --override` by hand; nobody gets the monthly digest twice. |
| 13:15 | 6:15 am | `score_calculate_extras` | daily | Recompute the biennium's command-computed chapter scores (pledge ratio, membership, service hours, GPA, societies) and refresh the event and submission score types. |
| 13:20 | 6:20 am | `badge_pnm_notify` | daily | Email each PNM the badge information once, 4 weeks after their PNM status starts. |
| 13:21 | 6:21 am | `nomination_follow_up` | daily | Re-contact volunteer nominees per `follow_up_interval_months`. |
| 13:30 | 6:30 am | `update_shingle_contacts` | daily | Rewrite the Chapters sheet of the Shingle order form (Google Sheet) with each chapter's address, status, contact and officer emails; "Notify" also lists its Chapter Support Specialists. |
| 13:30 | 6:30 am | `officer_update_reminder_email` | daily | Chapter officer-update reminders. |
| 13:30 | 6:30 am | `job_search_notify` | daily; weekly digest **Wed** | Job Board saved-search alerts (`--frequency both` is the default; `--weekday 2`). |
| 13:45 | 6:45 am | `remind_workflow_tasks` | daily | Viewflow task reminders: at 7 and 14 days, then every day from 30 days (URGENT) until the form is done (Convention and OSM processes are cancelled at 60 days instead). ⚠ Runs after `send_css_digests`: Chapter Support Specialists get the 14 day and first URGENT email on CC, and each later daily repeat as one line under "Still overdue" in the next day's digest ([§7.2](#72-timing-rules)). |
| 15:00 | 8:00 am | `grad_anniversary_email` | sends **May 1** and **Dec 1** | Graduation-anniversary emails (respects unsubscribes). |
| 17:22 | 10:22 am | `case_competition_daily` | daily | Everything scheduled for the Case Competition, one task: reminders to chapters taking part that have not finished their entry (before a window opens, when it opens, and 3, 1 and 0 days before it closes; the final round reaches only the Regional Qualifiers), the managers' summary after a window closes, the judges' "judging is open" email and their reminders before the judging deadline, and judging assignments for entries whose extension has ended. Each email goes once; a missed day never replays old steps. `--dry-run` lists what it would send. ⚠ Runs after `send_css_digests`, and its Chapter Support Specialist copies are digest only, so they reach them a day later ([§7.2](#72-timing-rules)). |
| 17:37 | 10:37 am | `chapter_founding_day_email` | daily | Chapter founding-anniversary emails to initiated members. |
| 19:00 | 12:00 pm | `discipline_tasks` | daily | Disciplinary-process follow-ups. |
| 21:11 | 2:11 pm | `prune_acknowledgements` | daily | Prune stale guides/What's New acknowledgement rows (`--days`, default 365). |

Every `manage.py` command in this section is idempotent and safe to run daily.

### 7.2 Timing rules

- **The site's day starts at 07:00 UTC** (midnight in Phoenix). Every weekday and
  day-of-month gate, "due today" check and date cutoff reads the Phoenix date, so a task
  that runs before 07:00 UTC acts on the previous day.
- **`ballot_reminders` runs between 07:00 UTC and the 5pm Pacific close** (00:00 UTC in
  summer, 01:00 UTC in winter). Any later and that day's ballots have closed, so the
  due-date reminder never goes out.
- **`set_current_status_roles -override` runs before every task that reads members'
  current status or roles:** `sync_quickbooks`, `weekly_contact_sync`, `sync_guardian`,
  `chapter_pledges_check` and `update_shingle_contacts`, plus `monthly_chapter_officer_email`
  and `enroll_all_ed` when they run. The site's officer and national officer permissions
  come from the same fields, so shortly after 07:00 UTC is best.
- **`send_css_digests` runs after the emails it reports on.** The daily digest takes every
  Chapter Support Specialist copy made before it runs; later ones wait a day. The copies
  from `chapter_pledges_check`, `case_competition_daily` and `monthly_chapter_officer_email`
  exist only in the digest. Ballot, officer-update, workflow-escalation and disciplinary
  emails CC the specialists as they are sent (`CSS_REALTIME_EMAILS`), so for those only
  the digest line waits. The daily repeats of an URGENT workflow reminder
  (`remind_workflow_tasks`, kind `workflow_overdue`) are digest only, one line each.
- **Morning emails go out at about 12:00 to 15:00 UTC**, before the workday across the US
  (5 to 8 am Phoenix, 7 to 10 am Eastern in winter). Heavy jobs that send nothing fit
  07:00 to 12:00 UTC (midnight to 5 am Phoenix).

### 7.3 Not on the Tasks page

These commands gate themselves like the ones above but are not on the Tasks page as of
2026-11-23. Schedule one if its feature is in use.

| Command | Runs / sends | Purpose |
|---|---|---|
| `monthly_chapter_officer_email` | sends **1st** | Monthly officer email to every chapter, the Regional Directors' monthly chapter health dashboard (`RDMonthly`), and from October to April a low-roster alert (30 actives or fewer) to National Council. |
| `award_digest` | sends **1st** | Monthly award-grant digest for the previous month. |
| `generate_transition_obligations` | daily | Create/refresh Transition Report obligations from officer term ends (looks back 365 days, ahead 45 by default, derived from the [§5.4](#54-transition-reports-keys) offsets) and mark past-due ones `missed`. Officers can also press **Start report** on `/transitions/` before their report is assigned; that creates the same obligation, which this command then reuses. Schedule it before the two below. First-run steps: [§8.1](#81-upgrading-into-the-transition-reports-release-october-2026). |
| `send_transition_report_reminders` | daily | Due-date reminder ladder (`TRANSITIONS_REMINDER_OFFSETS_DAYS`) plus the once-per-semester broadcast. **Do the first-run baseline in [§8.1](#81-upgrading-into-the-transition-reports-release-october-2026) before scheduling it.** |
| `send_transition_handoff_notices` | daily | Tells a new officeholder their predecessors' reports are available (sent only when a report exists). |
| `task_dates --current-year` | daily; adds the new academic year's dates from July 1 | Ensure current academic-year task dates exist. By hand instead: `task_dates` (no flag) run before July adds the coming academic year. |
| `archive_old_task_dates` | daily; archives once a year | Retire `TaskDate` rows due before the current academic year. |
| `enroll_all_ed` | every run calls Open edX for each qualifying member | Backfill of the Open edX course rules (**Trainings > Open edX courses**) for every current member, PNM, national officer and role holder they cover. The rules already apply when a PNM form, officer or national officer is added, so this is usually run by hand after adding or changing a rule. |

---

## 8. Updating an existing deploy

```bash
# (optional) enable maintenance mode
nano maintenance_active

workon thetatauCMT
git pull origin main
pip install -r requirements/production.txt      # if requirements changed

python manage.py showmigrations | grep '\[ \]'  # review pending (additive/safe)
python manage.py migrate

# MUST print config.settings.production before collecting static -- see the
# warning below. `workon` exports it via postactivate.
python -c "import os; print(os.environ.get('DJANGO_SETTINGS_MODULE'))"
python manage.py collectstatic --noinput
python manage.py load_feature_registry          # re-sync the feature catalog (safe/idempotent, upsert by key)

# Only if new seed rows are needed this release:
#   python manage.py loaddata award_types      # e.g. new award types
#   (or set the new Config keys in the admin)

python manage.py check --deploy                 # resolve anything reported
# reload the web app (PythonAnywhere "Reload" button), then remove maintenance_active
```

> **Static files silently fail to update if the settings module is wrong.**
> `manage.py` falls back to `config.settings.local`, which uses the plain
> `StaticFilesStorage`. Production uses `CompressedManifestStaticFilesStorage`,
> which writes content-hashed filenames plus `staticfiles/staticfiles.json`, and
> `{% static %}` resolves through that manifest.
>
> Running `collectstatic` **without** `config.settings.production` copies the
> unhashed files but never rewrites the hashed copies or the manifest. Pages keep
> pointing at the previous hash, which is still on disk and is served with a
> ten-year `immutable` cache header, so the change is invisible no matter how many
> times you reload the web app or clear your browser cache.
>
> Verify after collecting, then reload the web app:
>
> ```bash
> grep -o 'project\.[a-f0-9]\{12\}\.css' staticfiles/staticfiles.json
> ```
>
> If the hash did not change when `project.css` did, collectstatic ran under the
> wrong settings. Re-run it explicitly and reload:
>
> ```bash
> python manage.py collectstatic --noinput --clear --settings=config.settings.production
> ```

> **The reload is not optional, and `--clear` makes skipping it fatal.**
> Two caches live inside the mod_wsgi process and are only rebuilt at startup:
> the staticfiles manifest (read once by the storage backend) and WhiteNoise's
> index of `STATIC_ROOT` (scanned once, because `autorefresh` is off when
> `DEBUG=False`). `collectstatic` changes nothing a visitor sees until you reload.
>
> Skip the reload after a `--clear` and the site loses all styling, because the
> old hashed file the running process is still advertising has just been deleted:
>
> | Request | Result |
> | --- | --- |
> | old hash, still emitted by the cached manifest | **500** (in WhiteNoise's index, missing on disk) |
> | new hash, present on disk | **404** (not in WhiteNoise's startup index) |
>
> The fix is only ever "reload the web app", never another `collectstatic`.
> Prefer a plain `collectstatic --noinput` for routine deploys: it writes the new
> hashed file and manifest without deleting the old one, so the window between
> collecting and reloading stays harmless. Keep `--clear` for when you actually
> need to purge accumulated hashes, and reload immediately afterwards.

> **"Missing staticfiles manifest entry for '…'" is not always a stale manifest.**
> `collectstatic` only collects what a staticfiles finder can see:
> `thetatauCMT/static/` plus the `static/` folder of each app in `INSTALLED_APPS`.
> Check the path from the error first:
>
> ```bash
> python manage.py findstatic email_signals/css/signal_change_form.min.css
> ```
>
> "No matching file found" means no `collectstatic` will ever fix it: the file is
> missing from the installed package (django-email-signals 2.0.0 shipped without
> its admin CSS/JS) or its app is not in `INSTALLED_APPS` (`tinymce`). Change the
> code that references it instead; `thetatauCMT/users/tests/test_admin_static.py`
> fails for any admin whose media points at such a file.

When upgrading **into** the July release for the first time, also run the
one-time fixtures in [§4.1](#41-fixtures-not-loaded-by-dbseed-load-manually)
(`national_region`, `award_types`, `keywords`) and set the new `Config` keys /
confirm feature flags in [§5](#5-configsconfig-keys--feature-flags-post-deploy),
then register the Mailjet webhook ([§6.1](#61-mailjet-tracking-webhook-email-openclick--new)).

### 8.1 Upgrading into the Transition Reports release (October 2026)

First production release of the `transitions` app (`main` at `f95bd44a`, the merge
of `transitions-reports`). It adds ten migrations (`transitions` 0001 to 0010, which
only create the app's own new tables), three daily commands
([§7](#7-scheduled-tasks-pythonanywhere-daily)), one static file
(`js/transitions_compose.js`), feature-catalog and role-guide entries, and seven
optional `Config` keys ([§5.4](#54-transition-reports-keys)). There are no new
required environment variables. Other work on `main` since August rides along
(migrations in `users`, `forms`, `ballots`, `tasks`, `nominations`, `awards`,
`events`, `announcements` and `guides`); `showmigrations` lists whatever is still
pending. Verified on `f95bd44a` before release: full test suite 3327 passed, 16
skipped, 0 failed; no model changes missing a migration; `check` clean.

Run the standard flow in [§8](#8-updating-an-existing-deploy) first: fresh backup
([§9](#9-backups--tested-restore)), `git pull origin main`,
`pip install -r requirements/production.txt` (the `rollbar` and `django-dbbackup`
pins changed), `migrate`, `collectstatic`, `load_feature_registry`,
`check --deploy`, then reload. Then, in this order:

**1. Check the new static file is in the manifest.**

```bash
grep -o 'transitions_compose\.[a-f0-9]\{12\}\.js' staticfiles/staticfiles.json
```

One hashed name should print. Nothing printing means `collectstatic` ran under the
wrong settings module (see the warning above).

**2. Seed the prompt set and tags (once).** Both are idempotent. Unlike the demo seeds
in [§4.2](#42-do-not-run-seeddemo-commands-in-production), they load real data and are
not guarded.

```bash
python manage.py seed_transition_prompt_set --dry-run
python manage.py seed_transition_prompt_set     # 4 templates, 44 prompts
python manage.py seed_transition_tags --dry-run
python manage.py seed_transition_tags           # regions, active chapters, 8 general tags
```

Without the prompt set, officers see "No report template is configured for this
position yet." Prompt keys are permanent once seeded, and re-running
`seed_transition_prompt_set` later overwrites prompt edits made in the admin, so run
it once and make later changes in the admin.

**3. Decide scope, before the first generate run.** The five chapter officer roles
plus pledge/new member educator and risk management chair are always required.
Council, National Officer and Committee Chair positions default to optional reports.
To launch with chapter officers only, add the three `TRANSITIONS_*_ENABLED` rows from
[§5.4](#54-transition-reports-keys) with value `off` (Django admin → Configs → Add).
Add the other four rows too if you want them editable; code defaults apply when they
are missing. **Never** re-run `dbseed`, `loaddata default_configs` or
`loaddata feature_flags` on production
([§4.1](#41-fixtures-not-loaded-by-dbseed-load-manually)).

**4. First run, before scheduling anything.**

```bash
python manage.py generate_transition_obligations --dry-run
python manage.py generate_transition_obligations
python manage.py send_transition_report_reminders --dry-run   # how many emails would go out
```

The first generate looks back 365 days, so it creates a `missed` obligation for every
tracked role whose term ended in the past year. The first reminder run then emails
each of those as past due, to the former officer, the chapter Regent, and the
region's RDs and region address. In testing, 4 obligations (2 ended terms, 2 current)
produced 4 emails. If the dry-run count is more than a handful, baseline the ended
terms first:

```python
# python manage.py shell
from django.utils import timezone
from thetatauCMT.transitions import services
from thetatauCMT.transitions.models import ReportObligation

today = timezone.now().date()
backlog = ReportObligation.objects.filter(term_end__lt=today, last_reminder_offset_sent__isnull=True)
print(backlog.count())
backlog.update(last_reminder_offset_sent=min(services.get_reminder_offsets_days()))
```

Re-run the dry-run: it should now count only current-term officers, who get one
catch-up reminder and then the normal ladder. In testing, later daily generate runs
did not undo the baseline. Use a later cutoff (for example
`term_end__lt=today - datetime.timedelta(days=30)`, with `import datetime`) if
recently ended terms should still get one catch-up email. Do not delete the backlog
rows instead: the daily generate recreates them (natural-key upsert) and they would be
unreminded again. Because the per-obligation emails are suppressed, consider a
one-time announcement to Regents and RDs; they will otherwise only find old vacancies
under "Vacant positions to close". `send_transition_handoff_notices` is harmless on
day one: it emails only when a predecessor report exists, so it just records current
role changes as handled.

**5. Schedule the three daily tasks** on the PythonAnywhere Tasks page (same
invocation style as the existing tasks), generate first and the other two a bit later:

```
python manage.py generate_transition_obligations
python manage.py send_transition_report_reminders
python manage.py send_transition_handoff_notices
```

No `--dry-run` or `--lookahead-days` in the live schedule.

**6. Smoke test.** As an admin open `/transitions/`, `/transitions/dashboard/rates/`
and `/transitions/trends/`. As a Regent check your chapter's rows under Search
reports. As an officer, press **Start report** on a position whose report is not
assigned yet (or **Compose** an open one), save a draft and upload an attachment (the
first write to GCS for this feature). Start report creates the real obligation, so use
an officer who is fine keeping it; it only sends reminders as the due date approaches.
Confirm `/features/` lists Transition Reports and Rollbar stays quiet. After the first
scheduled run, confirm a reminder in Mailjet.

**7. Rollback.** Code: `git checkout <previous sha>` and reload; the new tables are
harmless if left in place. Emails: disable the three scheduled tasks (there is no
feature flag for the whole feature). Database:
`python manage.py migrate transitions zero` only if no reports have been submitted,
otherwise restore the backup.

`buildwatson` is not needed on a first deploy: no reports exist yet and each report
indexes itself on save. If reports are ever imported, run
`python manage.py buildwatson transitions.TransitionReport`.

### 8.2 Upgrading into the Bigs and Littles release

First release of the `biglittle` app (spec: `docs/specs/big-little.md`). It adds two
migrations (`biglittle` 0001 and 0002, new tables only: the pairings, and uploaded rows
waiting for review), one Python package (`igraph==1.0.0`),
two static files (`js/biglittle.js`, `js/family_tree.js`), feature-catalog and
role-guide entries, and one optional `Config` key. No scheduled tasks, no emails, no new
environment variables.

Run the standard flow in [§8](#8-updating-an-existing-deploy). Notes:

1. `pip install -r requirements/production.txt` **is required** this time, for igraph.
   It installs from a prebuilt wheel (manylinux_2_28, needs glibc 2.28 or newer). If pip
   starts compiling it from source, stop and check the PythonAnywhere system image before
   migrating. Check: `python -c "import igraph; print(igraph.__version__)"`.
2. After `collectstatic`, confirm both scripts are in the manifest:
   `grep -oE '(biglittle|family_tree)\.[a-f0-9]{12}\.js' staticfiles/staticfiles.json`.
3. Optional: add `BIG_LITTLE_MANAGER_ROLES` in Django admin
   ([§5.2](#52-setting-keys-default_configsjson)) only if roles other than the New Member
   Educator should manage the chapter's records. The code default applies when it is
   missing. Never `loaddata default_configs` on production.
4. Smoke test. As a chapter officer: Members > Bigs & Littles shows the roster with
   Record and Upload buttons; record a Big, then remove it. Open Members > Family Tree
   (plotly.js loads from `cdn.plot.ly`, which the CSP already allows), find a member with
   the search box and try the zoom buttons. As a plain member
   of another chapter, the first chapter's tree redirects to your own. Upload a CSV with
   the names template (`little_full_name,big_full_name`) holding one misspelled name: the
   row lands on the "Review uploaded names" page, where saving the suggestion records it.
   Confirm `/features/` lists the new entries and Rollbar stays quiet.
5. Rollback: `git checkout <previous sha>` and reload; the new tables are harmless if left
   in place. `python manage.py migrate biglittle zero` drops every recorded pairing and
   every upload row waiting for review, so back up first.

### 8.3 Upgrading into the Chapter Support Specialists release

First release of the `support` app (spec: `docs/specs/chapter-support-specialist.md`). Chapter
Support Specialists (CSSs) are national staff, or members, who advise chapter leadership: in each
assigned chapter they see what its Regent sees, view only, and they get the Regent's emails. The
release also requires two-factor sign-in for CSSs and, from a date you choose, for every National
Officer. Migrations: `support` 0001 (new tables), `users` 0047 and 0048, `tasks` 0010 and
`guides` 0007 (choice lists and help text only). No new packages, static files or environment
variables.

Run the standard flow in [§8](#8-updating-an-existing-deploy), then:

1. `python manage.py load_feature_registry` (the new catalog entries and the CSS role guide).
2. Check the home chapter: production's inactive Central Office chapter must have the slug
   `central-office`, or set `CSS_HOME_CHAPTER` ([§5.2](#52-setting-keys-default_configsjson)):
   `python manage.py shell -c "from thetatauCMT.support.services import css_home_chapter; print(css_home_chapter())"`
   prints the chapter, or explains what is wrong.
3. Config rows in Django admin, all optional: `CSS_MANAGERS` (blank means the Executive
   Director), `CSS_REALTIME_EMAILS`, and `NATOFF_2FA_REQUIRED_FROM` once National Officers
   have been told the date. Until that row has a date, nothing changes for National
   Officers. Never `loaddata default_configs` on production.
4. Schedule `send_css_digests` as one daily task, in the morning
   ([§7](#7-scheduled-tasks-pythonanywhere-daily)). It sends the monthly digest itself on the 1st.
5. Add the specialists: National > Chapter Support Specialists > Add. A new account is emailed a
   link to set its password and must set up two-factor sign-in at the first sign-in. Assign each
   specialist's chapters on their page. The CMT sends nothing about assignments; send the
   official notice yourself. Copy anything useful from a chapter's old "Support Specialist" text
   (Django admin, Chapters) first: the chapter page shows it only while no specialist is
   assigned.
6. A lost phone: in Django admin open **OTP_TOTP > TOTP devices** (and **OTP_STATIC > Static
   devices** for the backup codes), filter by the person, and delete their devices. They set up
   two-factor again at their next sign-in.
7. Smoke test, signed in as a specialist (`seed_css_demo` does the same locally): you land on My
   Chapters; the bar lists only your chapters and switches between them; officer forms show
   disabled buttons and refuse a submit with the view-only message; the RMP and Edit My Info
   still save. As a National Officer, National > Chapter Support Specialists lists them. Confirm
   `/features/` shows the new entries and Rollbar stays quiet.
8. Rollback: `git checkout <previous sha>` and reload. The new tables and the CSS role rows are
   harmless to the older code, which does not know the role: specialists simply lose their
   access.

**Follow-up fix (2026-10-27): password reset said "no account was found".** The Add page saved
each new specialist's email exactly as typed, capitals included (`Angela.Seegel@...`). Sign-in
and password reset (allauth) store and look up every email in lowercase, so those accounts could
not be found. New accounts are now saved in lowercase, and migration `support` 0002 repairs the
accounts already made: the standard [§8](#8-updating-an-existing-deploy) flow's `migrate` runs
it, with nothing else to do. Afterwards, tell the specialists to use **Forgot password?** on the
sign-in page; it now finds them whatever capitals they type. The set-password links from their
first welcome emails no longer work (they expire after 3 days anyway). In the rare case an
address is already verified on another account, or the lowercase username is taken, the
migration leaves that part alone and names the account in the `migrate` output; sort it out in
Django admin (Users, and Accounts > Email addresses).

### 8.4 Upgrading into the Case Competition release

First release of the `competitions` app (spec: `docs/specs/case-competition.md`): the National
Engineering Case Competition. Chapters register and name contacts, upload their proposal, judges
score it against the rubric, managers choose the Regional Qualifiers and publish, and the final
round's winners are announced at Convention. All three planned releases ship together; nothing
happens for members until an Admin ticks "Published" on the competition. Migrations:
`competitions` 0001 to 0005 (new tables; 0002 adds the three "NECC" chapter award types when award
types already exist; 0004 and 0005 only change a choice label and a help text) and `support` 0003
(a new digest kind). No new packages or environment variables. New static files:
`js/competitions.js`, `css/competitions.css`.

Deploy by **Wednesday, December 2, 2026**: the proposal window opens Friday, December 4.

Run the standard flow in [§8](#8-updating-an-existing-deploy) (its `collectstatic` must run with
the production settings), then:

1. `python manage.py loaddata necc_2026_2027`, **once**, right after `migrate`
   ([§4.1](#41-fixtures-not-loaded-by-dbseed-load-manually)). It loads this year's competition,
   unpublished, with its key dates, both rounds, rubrics and files to collect. Never load it again
   once the year has started.
2. `python manage.py load_feature_registry` (the new Case Competition area and the Regent role
   guide step).
3. Config rows in Django admin, all optional ([§5.2](#52-setting-keys-default_configsjson)):
   `CASE_COMPETITION_MANAGERS` (blank means the Professional Development Director),
   `CASE_COMPETITION_CHAPTER_ROLES` (blank means the PD Chair) and `CASE_COMPETITION_CONTACT`
   (who gets replies; blank means the competition's contact role holder, else Central Office).
   **While nobody holds the Professional Development Director role**, name the managers in
   `CASE_COMPETITION_MANAGERS` (usernames or emails) and the person or mailbox for replies in
   `CASE_COMPETITION_CONTACT`; otherwise only Admins can manage and replies go to Central Office.
   Never `loaddata default_configs` on production.
4. Schedule `case_competition_daily` as one daily task, in the US morning
   ([§7](#7-scheduled-tasks-pythonanywhere-daily)).
5. In Django admin (Case Competition > Competitions), check this year's dates (every time is in
   Eastern), attach the announcement PDF if wanted, and check "Contact now", which shows where
   replies go today.
6. Smoke test before publishing: in Django admin, "Copy to a new year" on this year's competition
   makes an unpublished copy (nothing is emailed for an unpublished competition). Add one chapter
   to the copy under "Chapters taking part", and move the copy's Proposal window so it is open
   now. As an Admin, open the copy's status page and use "Upload on behalf" for that chapter: upload
   a PDF of about 40 MB, then replace it with a PowerPoint, **leaving the summary empty** so the
   entry stays incomplete and no receipt reaches the chapter. Open both files from the entry page
   (the replaced one is listed for managers). Large uploads must
   reach Google Cloud Storage within one request; lower the round's size limit if they struggle.
   Then delete the copy in Django admin (its entries and files go with it).
7. Add this year's chapters on the competition's page in Django admin ("Chapters taking part").
   They get no email then; the next daily run sends each one the reminder due that day.
8. Tick "Published". The competition appears in the Activity menu, on the home page of members
   whose chapter has something to do, and in the National menu for National Officers.
9. Before judging starts (the window closes December 11), add the judges: the competition page >
   Proposal > Judges. Judging opens, and each judge is emailed, the first daily run after the
   close.
10. Rollback: `git checkout <previous sha>` and reload. The new tables are harmless to the older
    code; the scheduled task must be paused, since the command no longer exists.

Publishing a round's results (the scores page) emails every chapter with an entry and records the
Regional Qualifier awards, once; announcing the winners does the same for the final round. To
change a decision afterwards, an Admin clears "Results published" on the round in Django admin;
emails and awards already sent stay sent.

### 8.5 Upgrading into the Event Photos release

Each event gets a photo page (Add or edit photos, on the event's page) and National Officers get a
review grid, National > Event Photos, to mark Best Photo candidates and hide inappropriate photos.
One migration, `events` 0015: new columns on event photos only (thumbnail, who uploaded it, the
Best Photo and inappropriate marks, who reviewed it and when). New static files
`css/event_photos.css` and `js/event_photo_review.js`. No new packages, settings, environment
variables or scheduled tasks. Behavior changes to tell officers about:

- The event Edit page, like the photo page, is now limited to the event chapter's officers,
  National Officers and the member who created the event. It was open to any signed-in member, for
  any chapter's event.
- Deleting a photo also deletes its file from cloud storage (unless an older photo shares the
  file). New photos each get their own folder: before, a new photo with the same file name as an
  older one in the same chapter (phones reuse names such as `image.jpg`) overwrote the older
  photo's file, because cloud storage overwrites same-named files.

Run the standard flow in [§8](#8-updating-an-existing-deploy) (its `collectstatic` must run with
the production settings), then:

1. `python manage.py make_event_photo_thumbnails`, once. It makes the small copy the grids show
   for every existing photo: one download and one upload per photo, so a large backlog takes a
   while. Run it in a console; it only does the missing ones, so it is safe to stop and run again.
   Photos it cannot read are listed and keep showing at full size. Until it has run, the grids
   still work, just with the full-size photos.
2. Confirm both new files are in the manifest:
   `grep -oE '(event_photos|event_photo_review)\.[a-f0-9]{12}\.(css|js)' staticfiles/staticfiles.json`.
3. Smoke test. As a chapter officer, open one of your events and use Add or edit photos: upload two
   photos at once, change one description, delete one. As a plain member who did not create the
   event, the event page has no Edit button and the photo page sends you back. As a National
   Officer, open National > Event Photos: the grid loads quickly; mark a photo Best, click a photo
   and move through them with the arrow keys, mark one inappropriate with a reason (its event page
   then hides it from members and shows the reason to the event's officers), undo it, and mark the
   page reviewed. Confirm `/features/` lists the two new entries and Rollbar stays quiet.
4. Rollback: `git checkout <previous sha>` and reload. The new columns are harmless to the older
   code, which reads the photos in their new folders fine.

### 8.6 Upgrading into the Private Uploads release

Files under the folders in `PRIVATE_MEDIA_PREFIXES` (`config/settings/base.py`: discipline,
nominations, notes, premature alumnus, resignation and transition files) are no longer readable by
anyone with the address. Pages link to them with signed URLs that work for one hour. All other
uploads stay public. No migrations, packages or environment variables.

Run the standard flow in [section 8](#8-updating-an-existing-deploy), then:

1. Reload the web app **before** the next step: the older code links to these files by their public
   address, which stops working once they are private.
2. `python manage.py secure_private_media --dry-run`, check the list, then run it without
   `--dry-run`. New uploads are private without it, but **files already uploaded stay public until
   it has run**. It is safe to re-run, and exits with an error if any file could not be changed.
3. The command changes per-file permissions, so the bucket must use fine-grained access control and
   must not grant `allUsers` read access in its own permissions. Check both on the bucket's
   Permissions tab in the Google Cloud console.
4. Smoke test. Open a disciplinary process as a National Officer and follow a file link: it opens,
   and its address contains `X-Goog-Signature`. Remove everything from the `?` on and open that in
   a private window: access is denied. (Google may serve a cached copy for up to an hour after
   step 2.)
5. Rollback: `git checkout <previous sha>` and reload. No files are lost. Links to files that are
   already private show "access denied" until this release is back.

---

## 9. Backups & tested restore

Backups run via **django-dbbackup** (`backup.sh`). A backup is only useful once a
restore has been proven, so verify a restore into a **throwaway** database (never
the live DB):

```bash
python manage.py dbbackup       # create a fresh backup
python manage.py listbackups    # list available backups
# Point DATABASE_URL at a scratch DB, then:
python manage.py dbrestore      # restore latest; sanity-check row counts / a login
```

The daily task (08:00 UTC, [§7.1](#71-live-schedule)) runs
`./thetatauCMT/backup.sh <passphrase>`, where the argument is the backup encryption
passphrase. It writes an encrypted backup to disk, restores it into the staging site's
database (the `testCMT-313` virtualenv), de-identifies that copy and backs it up, then
sends an encrypted backup to Google Cloud. A second argument of `false` skips the
restore.

Record the date of the last successful **restore test** in the deploy log.

---

## 10. Pre-deploy checklist

1. **Settings module** = `config.settings.production` in both the WSGI file and
   the virtualenv `postactivate` (never `staging`). Verify:
   `python -c "import os; print(os.environ.get('DJANGO_SETTINGS_MODULE'))"`.
2. **Env vars** present — especially the required (no-default) ones in
   [§3](#3-environment-variables-complete-reference) and any **new** vars this
   release. Run `python manage.py check --deploy` and resolve everything.
3. **Migrations** applied: `showmigrations` → `migrate` (additive/safe).
4. **Seed data**: `dbseed` for core fixtures; load the extra fixtures in
   [§4.1](#41-fixtures-not-loaded-by-dbseed-load-manually) if this is a fresh
   install or a first-time feature enablement.
5. **Config keys & feature flags** reviewed in the admin
   ([§5](#5-configsconfig-keys--feature-flags-post-deploy)).
6. **Static files**: `collectstatic --noinput`.
7. **Integrations**: Mailjet webhook registered; OAuth/Open edX configured if used.
8. **Scheduled tasks** present on the PythonAnywhere Tasks page
   ([§7](#7-scheduled-tasks-pythonanywhere-daily)); no `seed_*` command scheduled.
9. **Backups**: fresh backup taken and a **restore** tested into a scratch DB.
10. **Dependency audit**: review CI `pip-audit` output; patch high/critical.
11. **Transition Reports (October 2026 release)**: seeds run, scope flags decided,
    first-run baseline done, then the three daily tasks scheduled
    ([§8.1](#81-upgrading-into-the-transition-reports-release-october-2026)).

---

## 11. SSL certificates

**Nothing to renew by hand.** As of 2026-08-07 `cmt.thetatau.org` uses
PythonAnywhere's *Auto-renewed Let's Encrypt certificate* (Web page → **Security**
→ HTTPS certificate). PythonAnywhere issues, installs and renews it. There is no
scheduled task and no command to run. Docs:
<https://help.pythonanywhere.com/pages/HTTPSSetup>

`cmt.thetatau.info` resolves to Cloudflare, not PythonAnywhere, so its
certificate is Cloudflare's and auto-renews separately. The PythonAnywhere cert's
SAN covers `cmt.thetatau.org` only, which is correct.

Note `SECURE_HSTS_SECONDS` is 1 year with `SECURE_HSTS_PRELOAD` on
([config/settings/production.py](../config/settings/production.py)), so a lapsed
certificate is a hard outage for returning visitors, with no click-through. That
is the main reason not to go back to a hand-rolled renewal.

Check what is actually being served (works from any machine, no server access):

```bash
openssl s_client -connect cmt.thetatau.org:443 -servername cmt.thetatau.org </dev/null 2>/dev/null | openssl x509 -noout -subject -issuer -dates
```

### Retired: manual dehydrated renewal

The site previously ran a daily task doing `dehydrated --cron` plus
`pa_install_webapp_letsencrypt_ssl.py`. **Do not revive it.** It failed for
months with

```
bash: /home/<user>/.local/bin/pa_install_webapp_letsencrypt_ssl.py:
/usr/local/bin/python3.6: bad interpreter: No such file or directory
... return code was 126.
```

because the `pythonanywhere` helper package was installed with a Python that
PythonAnywhere later removed from the image. The failure was easy to miss:
dehydrated ran first and logged "Certificate will not expire ... Skipping renew!",
so the task *looked* healthy while the install step, the one that binds the cert
to the web app, never ran. Left alone it would have renewed the cert on disk and
still served an expired one.

---

### Appendix — WSGI file template

The live PythonAnywhere WSGI file sets the same variables as `postactivate`
(secrets redacted). Keep the two in sync:

```python
import os
import sys

path = "/home/Venturafranklin/thetatauCMT"
if path not in sys.path:
    sys.path.append(path)

os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings.production"
os.environ["DJANGO_SECRET_KEY"] = ""
os.environ["DJANGO_ALLOWED_HOSTS"] = "cmt.thetatau.org,cmt.thetatau.info"
os.environ["DJANGO_ADMIN_URL"] = ""
os.environ["DJANGO_CSRF_TRUSTED_ORIGINS"] = "https://cmt.thetatau.org,https://cmt.thetatau.info"
os.environ["DATABASE_URL"] = ""
os.environ["MAILJET_API_KEY"] = ""
os.environ["MAILJET_SECRET_KEY"] = ""
os.environ["ANYMAIL_WEBHOOK_SECRET"] = ""
os.environ["RECAPTCHA_PUBLIC_KEY"] = ""
os.environ["RECAPTCHA_PRIVATE_KEY"] = ""
os.environ["HCAPTCHA_SITEKEY"] = ""
os.environ["HCAPTCHA_SECRET"] = ""
os.environ["DJANGO_GCP_STORAGE_BUCKET_NAME"] = ""
os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = ""
os.environ["ROLLBAR_ACCESS"] = ""
# Optional / feature-specific (see §3): MAILERLITE_API_KEY, CONTACT_SYNC_*,
# LMS_*, ED_*, EXECUTIVE_DIRECTOR, EVENTS_AUTO_APPROVE_NATIONAL_PUBLIC,
# GUARDIAN_EMAIL, GUARDIAN_PASSWORD, etc.

from django.core.wsgi import get_wsgi_application

application = get_wsgi_application()
```

