# Polaris V2 — ODU Research Discovery

A locally hosted Django platform for Old Dominion University undergraduates to discover
faculty research and laboratories, distinguish confirmed openings from general research
profiles, and apply with a PDF resume. Faculty manage their research profile, laboratories,
and opportunities and review applicants in a private workspace. Administrators maintain
the directory and the external scraper integration.

This is a prototype, not a production student-record system. Opportunity information is
compiled from public sources and must be confirmed with the faculty member or department.

## Contents

- [Quick start](#quick-start)
- [Architecture](#architecture)
- [Django apps and migrations](#django-apps-and-migrations)
- [Python and system dependencies](#python-and-system-dependencies)
- [Environment configuration](#environment-configuration)
- [Database and local data](#database-and-local-data)
- [Running the site](#running-the-site)
- [Running tests](#running-tests)
- [Lab directory](#lab-directory)
- [Scraper integration](#scraper-integration)
- [Ollama and AI enrichment](#ollama-and-ai-enrichment)
- [Frontend development notes](#frontend-development-notes)
- [Privacy and security](#privacy-and-security)
- [Management commands](#management-commands)
- [Known limitations](#known-limitations)

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

cp .env.example .env
# Edit .env and set DJANGO_SECRET_KEY. Scraper and Ollama settings are optional.

python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

Open <http://127.0.0.1:8000/>.

On Windows, activate the virtual environment with `.venv\Scripts\activate` and use
`python manage.py ...` instead of the `.venv/bin/python` paths shown later.

The optional one-command launcher applies migrations, reports integration status, starts
the development server, and opens the site:

```bash
python main.py
python main.py --no-browser
python main.py --port 9000
```

`main.py` never starts a crawl automatically.

## Architecture

```text
accounts/          Authentication, roles, profiles, notifications
applications/      Resume uploads, application workflow, applicant review/ranking
research/          Faculty, departments, labs, opportunities, matching, AI enrichment
scraping/          External scraper bridge, source catalog, run tracking, ingestion
config/            Django settings and root URL configuration
templates/         Server-rendered Django templates
static/            Local CSS, JavaScript, and Bootstrap 5.3.3 assets
tests/             Shared test fixtures
main.py            Optional development launcher
manage.py          Django management entry point
```

Data flow:

```text
external scraper -> research_results.json -> scraping/ingest.py
                 -> departments, professors, labs, opportunities, review queue
                 -> public directory and private dashboards
```

The database is the source of truth at request time. The website does not read scraper
JSON or PDFs while serving pages.

Roles:

- **Student** — profile, Explore Research, Explore Labs, applications, notifications.
- **Faculty** — linked faculty profile, labs and affiliations, opportunities, applicant
  review, notifications.
- **Administrator** — Django admin and the scraper operations console.

Opening status is intentionally conservative:

- **Active opening** — a public source confirms an opening or explicitly invites
  applications.
- **Potential opportunity** — research is documented, but no current opening is confirmed.
- **Needs review** — evidence is incomplete or ambiguous.
- **Expired** — a previously advertised opening is no longer active.

Documented research is never presented as proof that a professor is hiring.

## Django apps and migrations

| App | Responsibility | Migrations |
|---|---|---|
| `accounts` | Custom user model with student/faculty/admin roles, profiles, notifications | 3 |
| `applications` | Private resumes, applications, status changes, applicant ranking, delivery records | 3 |
| `research` | Departments, professors, laboratories, affiliations, opportunities, links, review queue, matching, AI enrichment | 8 |
| `scraping` | Crawl sources, schedule, runs, ingestion, link health, admin console | 2 |

All migrations are committed under each app's `migrations/` directory. Apply them with:

```bash
python manage.py migrate
```

Check that model changes have migrations:

```bash
python manage.py makemigrations --check --dry-run
```

## Python and system dependencies

- Python **3.10+**. This workspace was verified with Python **3.14.6**.
- Django **5.2.x** and `pypdf` are installed from `requirements.txt`. The verified local
  versions were Django 5.2.19 and pypdf 7.1.1.
- SQLite is included with Python; no separate database server is required.
- No Node.js, package manager, CSS build, or frontend compilation step is required.
- No CDN is required at runtime. Bootstrap 5.3.3 is vendored under `static/vendor/`.
- Chrome is optional and is used only by `main.py` to open the site.
- Ollama is optional and is used only for AI explanations, summaries, classification, and
  applicant ranking. The site works without it.
- The external scraper is a **separate project** with its own dependencies (for example
  Scrapy, FastAPI, and reportlab). It is not vendored in this repository.

## Environment configuration

`config/settings.py` reads `.env` when present. Existing process environment variables
take precedence over values in the file. Start from the sanitized template:

```bash
cp .env.example .env
```

| Variable | Required | Purpose |
|---|---|---|
| `DJANGO_SECRET_KEY` | Production | Django cryptographic signing key. Generate a unique random value. |
| `DJANGO_DEBUG` | No | Defaults to `true`; set `false` outside development. |
| `DJANGO_ALLOWED_HOSTS` | Production | Comma-separated hostnames. |
| `DJANGO_SECURE_COOKIES` | No | Secure session/CSRF cookies when debug is off. |
| `DEFAULT_FROM_EMAIL` | No | Sender used by Django's email framework. |
| `PORT`, `CHROME_PATH` | No | Optional `main.py` launcher settings. |
| `SCRAPER_PATH` | Scraper only | Absolute path to the separate scraper project. |
| `SCRAPER_PYTHON` | Scraper only | Interpreter containing the scraper dependencies. |
| `SCRAPER_DEFAULT_SOURCE_URL` | No | Default source URL. |
| `SCRAPER_MAX_PAGES` | No | Page cap passed to a scraper run. |
| `SCRAPER_INTERVAL_DAYS` | No | Initial automatic-run interval. |
| `SCRAPER_MAX_RUNTIME_SECONDS` | No | Bridge runtime cap. |
| `OLLAMA_BASE_URL` | AI only | Local Ollama API base URL. |
| `OLLAMA_MODEL` | AI only | Installed model name. |
| `OLLAMA_TIMEOUT_SECONDS` | No | Short timeout for matching explanations. |
| `AI_MATCHING_ENABLED` | No | Set `false` to force deterministic matching. |
| `EMAIL_DELIVERY_MODE` | No | Prototype default is `internal`. |
| `OUTLOOK_*` | Not enabled | Reserved configuration seam for future Graph integration. |
| `FACULTY_SIGNUP_CODE` | No | Optional gate for faculty self-registration. |
| `MAX_RESUME_BYTES` | No | Resume size limit; defaults to 5 MiB. |

Never commit `.env`. Commit only `.env.example`, which contains placeholders.

## Database and local data

The default database is `db.sqlite3` in the project root. It is intentionally ignored
because it contains student accounts, applications, private notes, and operational data.

The following are also local-only and ignored:

- database backups (`backups/`, `backup_*/`, `var/backups/`, `*.sqlite3`, `*.dump`)
- uploaded resumes and application files (`protected_media/`)
- logs and run state (`logs/`, `var/`)
- generated scraper output and raw crawl data
- analysis and audit reports (`reports/`)
- virtual environments, Python caches, and OS/editor files

A fresh clone therefore starts with an **empty database**. Apply migrations and populate it
through the scraper, or obtain a separate development dataset from the maintainer. Do not
commit a database containing student data.

The local database in the original workspace is preserved on disk; creating the repository
does not modify or remove it.

## Running the site

```bash
source .venv/bin/activate
python manage.py migrate
python manage.py runserver
```

Useful URLs:

- `/` — public landing page
- `/register/` and `/login/`
- `/explore/` — faculty research directory
- `/labs/` — verified labs, groups, centers, and institutes
- `/dashboard/` — student dashboard
- `/faculty/` — faculty workspace
- `/manage/scraper/` — administrator scraper console
- `/admin/` — Django admin

Create an administrator with:

```bash
python manage.py createsuperuser
```

An optional demo dataset can be created with `python manage.py seed_demo`. It creates
fictional, clearly labeled accounts, a laboratory, and an opportunity. The command prints
development-only credentials. Do not use demo credentials in a deployed environment.

## Running tests

```bash
source .venv/bin/activate
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test -v 2
```

The suite uses a separate test database and temporary media directory; it does not modify
the local `db.sqlite3` or uploaded resumes. The current suite contains **112 Django tests**
covering authentication and role separation, registration, profiles, search and filters,
lab directory visibility, faculty affiliations, resume validation and privacy, the full
application workflow, applicant ranking, scraper ingestion, source sync, link rules, and
deadline/opportunity behavior.

## Lab directory

The lab directory is an additive layer over the existing `Laboratory` model. It preserves
the legacy professor relationship and opportunity links while adding:

- directory metadata and aliases
- entity types: laboratory, research group, center, institute
- publication, verification, and exclusion flags
- sourced descriptions and website URLs
- `LabAffiliation` records with PI/director/faculty/researcher roles

Routes:

- `/labs/` — published, verified entities with search, department, and type filters
- `/labs/<pk>/` — record detail with affiliations, evidence, and source metadata
- `/faculty/labs/` — faculty role changes, hide/restore, and pending affiliation requests

Only published and verified records appear publicly. Review-only records remain in the
database but are hidden. Manual lab edits and faculty-edited affiliations are protected
from scraper overwrites. Scraper-created labs are unpublished until reviewed.

The optional `import_labs_directory` command expects a separately supplied audited export
at `reports/labs_discovery_2026-11-30/labs.json` by default. Audit/report data is ignored
and is not part of a clean clone.

## Scraper integration

The Django project **launches an existing external scraper**; it does not vendor or replace
it. The scraper must expose:

```text
<SCRAPER_PATH>/app/backend/scan_manager.py
```

Set `SCRAPER_PATH` to that project root and `SCRAPER_PYTHON` to an interpreter with its
dependencies. If `SCRAPER_PYTHON` is blank, the runner probes common interpreters for the
required imports. The admin console displays the detected path and interpreter.

How a run works:

1. `scraping/runner.py` acquires a database/OS lock so only one run can execute.
2. Django launches `scraping/bridge.py` as a subprocess from the scraper directory.
3. The bridge imports the scraper's `ScanManager`, starts one scan, and writes progress to
   `var/scraper/run_<id>.status.json`.
4. When the scraper writes `research_results.json`, Django imports it through
   `scraping/ingest.py`.
5. The importer upserts departments, professors, labs, links, and opportunities, and queues
   ambiguous records for review.

Important ingestion behavior:

- Re-running a crawl updates matching records instead of creating duplicates.
- Missing records are not deleted just because a later crawl did not find them.
- A failed or evidence-free crawl does not downgrade a confirmed active opening.
- Empty crawl fields do not overwrite previously verified values.
- Curated lab PIs and faculty-edited affiliations are not overwritten.
- Name-only matches are queued for identity review rather than merged.

Common commands:

```bash
# Create/update the official ODU directory source list.
python manage.py sync_scraper_sources

# Run all enabled sources; this waits for completion.
python manage.py run_scraper

# Run one source.
python manage.py run_scraper --source-id 1

# Import an existing structured result.
python manage.py import_scan --path /path/to/research_results.json

# Check for due automatic runs once (suitable for cron).
python manage.py run_scheduler --once
```

Generated status files, logs, locks, and crawl output live under `var/scraper/` and are
ignored. The scraper's own source tree and outputs remain outside this repository.

## Ollama and AI enrichment

AI features use a local [Ollama](https://ollama.com/) instance. They are optional.

```bash
ollama serve
ollama pull llama3.2:latest
ollama list
```

Configuration:

```dotenv
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=llama3.2:latest
OLLAMA_TIMEOUT_SECONDS=25
AI_MATCHING_ENABLED=true
```

Uses:

- **Student matching explanations** — deterministic keyword/major/skill scoring always
  runs. Ollama may rewrite the explanation from supplied facts. If it is offline, slow,
  disabled, or returns invalid JSON, deterministic explanations remain.
- **Grounded research summaries and opportunity classification** — run explicitly with:

  ```bash
  python manage.py enrich_research --summaries --limit 10
  python manage.py enrich_research --classify --limit 10
  python manage.py enrich_research --summaries --professor-id 42 --force
  ```

  Only stored database text is sent; pages are not re-crawled. Manual/edited opportunities
  are skipped.
- **Faculty applicant ranking** — optional per-opportunity decision support. It never
  changes application status, rejects a student, or appears to students.

No cloud AI API key is required. Nothing is sent to a third-party AI service by this code.

## Frontend development notes

The frontend is server-rendered Django with progressive enhancement. There is no SPA
framework, bundler, npm dependency, or CSS build step.

Key files:

```text
templates/base.html             Global shell, navigation, messages, footer
templates/explore.html          Faculty directory and filter controls
templates/labs.html             Lab directory and filter controls
templates/lab_detail.html       Lab detail record
templates/partials/             Reusable cards and form fields
static/css/app.css              Design tokens, layout, navigation, shared components
static/css/explore.css          Faculty directory presentation
static/css/labs.css             Lab directory/detail/faculty presentation
static/js/app.js                Card navigation, live faculty search, console refresh
static/vendor/                  Local Bootstrap 5.3.3 CSS/JS
```

Conventions to preserve:

- Extend `base.html`. Use the `title`, `extra_head`, `content`, and `extra_js` blocks.
- Use `{% static %}` for assets. Do not introduce a CDN dependency without agreement.
- Use the existing CSS variables in `app.css` for color, spacing, and typography.
- The Explore faculty filters submit normally and are enhanced by JavaScript. Keep the
  form functional without JavaScript. Results are fetched from `/explore/results/` with a
  GET request and inserted into `#results`.
- Lab filters use a normal GET request to `/labs/`; no fetch endpoint is required.
- Forms use Django's `{% csrf_token %}`. Do not remove CSRF protection.
- Preserve accessible markup: skip link, labels for every input, `aria-live`/`aria-busy`
  states, keyboard support, and visible focus styles.
- Cards may use `data-href` for click navigation, but inner links, buttons, inputs, and
  labels must remain independently usable.
- Keep the distinction between active openings, research profiles, and needs-review records
  visible in any redesigned cards.
- After template or CSS changes, check both desktop and narrow viewports and test the
  no-JavaScript filter fallback.

The site is intentionally dependency-light. If you add frontend tooling, document it and
commit generated assets only when the project explicitly adopts a build step.

## Privacy and security

- `.env`, `db.sqlite3`, database backups, `protected_media/`, logs, and generated reports
  are excluded from version control.
- Resumes are validated as PDFs by extension, declared content type, size, and magic bytes.
  They are stored under random names outside the public static root with owner-only
  permissions. Downloads are authorized per user role and relationship.
- Student profiles and applications are private. Faculty queries are scoped to their linked
  professor records.
- Environment variables hold secrets; no credentials are hardcoded in settings.
- The prototype does **not** send email. Internal notifications are the source of truth.
- `OUTLOOK_*` values are reserved for a future integration and are not active.
- Do not add real student data, resumes, production database dumps, or scraped private data
  to Git.
- Before deploying: set a strong `DJANGO_SECRET_KEY`, set `DJANGO_DEBUG=false`, configure
  `DJANGO_ALLOWED_HOSTS`, use HTTPS and secure cookies, and move off SQLite.

Development-only demo passwords are hardcoded in `accounts/management/commands/seed_demo.py`
for local prototyping. They are not production credentials. Change or remove demo accounts
before any shared deployment.

## Management commands

```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py seed_demo
python manage.py sync_scraper_sources
python manage.py import_scan [--path PATH]
python manage.py run_scraper [--source-id N] [--no-wait]
python manage.py run_scheduler [--once]
python manage.py expire_opportunities
python manage.py repair_departments [--dry-run]
python manage.py enrich_research_links [--limit N]
python manage.py enrich_research [--summaries] [--classify]
python manage.py import_labs_directory [--export PATH]
python manage.py test
```

## Known limitations

- SQLite is appropriate for local development, not concurrent production traffic.
- The scraper is an external project and is not included here.
- Only public, crawlable pages are discovered; absence of a posting is not evidence that no
  opportunity exists.
- AI output can be wrong. Records retain sources and evidence for human verification.
- The directory is only as complete as the crawled sources.
- The prototype does not send email or install the scheduler as a system service.
- A fresh clone has no database or scraped records; populate it separately.
