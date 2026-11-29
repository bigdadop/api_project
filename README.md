# Automated API Testing Framework

[![CI](https://github.com/bigdadop/api_project/actions/workflows/ci.yml/badge.svg)](https://github.com/bigdadop/api_project/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![Flask 3.1](https://img.shields.io/badge/flask-3.1-000000?logo=flask&logoColor=white)
![SQLite + SQLAlchemy](https://img.shields.io/badge/SQLite-SQLAlchemy%202.0-003B57?logo=sqlite&logoColor=white)
![OpenAPI 3.1](https://img.shields.io/badge/OpenAPI-3.1-6BA539?logo=openapiinitiative&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-optional-2496ED?logo=docker&logoColor=white)

A Flask-based tool for defining HTTP API tests, running them against APIs you are
authorized to test, and understanding the results. Tests are stored as data in SQLite and
can be run from a local web dashboard, a versioned REST API or the command line. Every run
keeps the expected and actual value of every check and produces a JSON and an HTML report.
A built-in mock API lets the complete demo run offline.

Because the framework sends requests to user-supplied URLs, the request executor is treated
as security-sensitive: destinations go through an allowlist and SSRF checks (including every
redirect hop and the actually connected IP address), and secrets are redacted from everything
that is logged, stored or reported.

![Dashboard overview with trend charts](docs/screenshots/overview.png)

## Contents

- [Project overview](#project-overview)
- [Key features](#key-features)
- [Technology stack](#technology-stack)
- [Architecture and workflow](#architecture-and-workflow)
- [Project structure](#project-structure)
- [Getting started](#getting-started) (prerequisites, Conda setup, installation)
- [Configuration](#configuration)
- [Running the application](#running-the-application)
- [REST API](#rest-api)
- [API documentation (OpenAPI and Swagger UI)](#api-documentation-openapi-and-swagger-ui)
- [Using the dashboard](#using-the-dashboard)
- [Test definition reference](#test-definition-reference)
- [Running the automated tests](#running-the-automated-tests)
- [Database and sample data](#database-and-sample-data)
- [Docker setup](#docker-setup)
- [Security model](#security-model)
- [Troubleshooting](#troubleshooting)
- [Design decisions and trade-offs](#design-decisions-and-trade-offs)
- [Limitations and known issues](#limitations-and-known-issues)
- [Future improvements](#future-improvements)
- [License](#license)

---

## Project overview

APIs change constantly, and checking them by hand (curl, a browser, an ad-hoc Postman click)
is slow, inconsistent and easy to skip. This project stores API tests as data (a request plus
the expectations its response must meet), runs them on demand and keeps a history of every
run with the expected and actual value of every check.

**Objectives**

- Describe an API test once: method, URL, headers, query parameters, body and the expected
  status code, response time, headers, JSON fields and JSON Schema.
- Run single tests or ordered suites against different environments (for example a local
  mock and a staging server) without editing the tests.
- Show clearly *why* a test failed: every check with its expected and actual value.
- Keep a history of all runs and produce reports for people (HTML) and for scripts and CI (JSON).
- Be safe by default: restrict where requests may go and never leak secrets into logs,
  history or reports.
- Start with one command, without Node.js, Redis, PostgreSQL, a cloud account or an API key.

## Key features

Everything listed here is implemented and covered by the automated tests or by running the
application.

- **Test cases** with method (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`), URL, headers, query
  parameters, body (JSON or raw text), timeout and redirect policy.
- **Expectations**: status code (one or a list), maximum response time, response headers,
  JSON body fields (by path, exact value or matcher) and JSON Schema (draft 2020-12). A test
  passes only if every configured check passes. Positive and negative tests are just
  different expectations (for example "expect 422 with `error.code` = `VALIDATION_FAILED`").
- **Environments** with a base URL, plain variables and *references* to secrets;
  `{{placeholders}}` in URLs, headers, query parameters and bodies are filled in at run time.
- **Suites**: ordered, reusable groups of test cases with an optional default environment.
- **Runs**: run a suite, a saved test case or an ad-hoc definition. Per-test results include
  the status code, timings, every validation (expected vs actual) and sanitized
  request/response snapshots, stored in SQLite.
- **Reports**: a machine-readable JSON report and a self-contained HTML report for every run.
- **REST API** under `/api/v1` with a consistent error format, documented with OpenAPI 3.1
  and a locally served Swagger UI.
- **Dashboard** (Flask + Jinja, local CSS/JS, no Node.js): an overview with trend charts,
  Quick test, test cases, suites, environments, run tests, run history, run details,
  reports and settings; light and dark themes; works on phones.
- **Optional AI assistant** (off by default): a free local model (Qwen3.5-4B via Ollama,
  on the GPU when available) explains failed tests and turns a plain-English description
  into Quick test checks. Only already-redacted data is sent; answers are shown as text
  and never run or save anything.
- **Trends and insights**: pass rate, results and response time (average and 95th
  percentile) per run, slowest endpoints and flaky tests over the last 10, 30 or 90 runs,
  with the change against the runs before. Every chart can also be read as a table.
- **Deterministic mock API** under `/mock/api` and four demo suites that pass, fail or get
  blocked on purpose.
- **Security controls**: outbound allowlist and SSRF protection, time/size/redirect limits,
  secret redaction, CSRF protection, Host-header allowlist, strict Content-Security-Policy,
  loopback-only binding by default.
- **One-command workflow**: `./run.sh` creates the Conda environment when needed, prepares
  the database and demo data, and starts the server.
- **Optional Docker setup**: `docker compose up --build` runs the same app, built from the
  same `environment.yml`, on Linux, Windows and macOS without installing Conda.
- **CI**: a GitHub Actions workflow lints, tests and runs the demo with Conda and with Docker.

## Technology stack

| Area | Technology |
|------|------------|
| Language | Python 3.12 |
| Web framework | Flask 3.1 (application factory, blueprints, Flask CLI) |
| Web server | Waitress 3.0 |
| Database | SQLite, accessed with SQLAlchemy 2.0 through Flask-SQLAlchemy 3.1 |
| Dashboard | Jinja2 templates, plain CSS and JavaScript (no build step); Chart.js 4.6.1 (vendored) for charts |
| Outgoing HTTP requests | requests 2.34 / urllib3 2 with a custom guarded transport adapter |
| Response validation | jsonschema 4.26 (JSON Schema draft 2020-12) |
| API documentation | OpenAPI 3.1 document + Swagger UI 5.33.1 (vendored, served locally) |
| Configuration | `.env` file loaded with python-dotenv |
| AI assistant (optional) | Ollama 0.31.2+ serving Qwen3.5-4B (Apache-2.0) locally; called with `requests` |
| Tests and code quality | pytest 9.1, ruff 0.16 |
| Environment management | Conda (`environment.yml`); micromamba inside the Docker image |
| Containers | Docker and Docker Compose (optional) |
| Continuous integration | GitHub Actions |

## Architecture and workflow

```
  Browser (dashboard)                  Scripts / CI (REST API, ./run.sh run-suite)
          |                                          |
+---------v--------------- Flask app, 127.0.0.1:5050 -v-------------------------+
|  routes/dashboard  (Jinja, forms, CSRF)     routes/api  (/api/v1, JSON)        |
|                \____________________________/                                 |
|                      services/  (business logic)                              |
|      test_management  .  definitions (validation)  .  runner (coordinator)    |
|                               |                                               |
|   substitution --> target_policy --> http_executor ----------> target API     |
|                                          |      <--- response   (allowlisted  |
|                                      validators                  host or the  |
|                                          |                       /mock/api)   |
|                    redaction --> SQLite (models/)  +  reports/ (JSON, HTML)   |
+-------------------------------------------------------------------------------+
```

- **Routes** translate HTTP to service calls and back; **services** hold the logic;
  **models** are SQLAlchemy tables. The dashboard converts forms into the same payloads the
  API accepts and calls the same services, so validation rules are identical.
- **The executor only captures** (status, headers, body, timing, redirect chain) and **the
  validators only judge**: they are pure functions over the captured response.

What happens when a test case runs (`app/services/runner.py`):

1. Validate the definition again (`definitions.py`; limits may have changed since it was saved).
2. Resolve environment variables and secrets (`substitution.py`, `secret_store.py`).
3. Check the target URL against the security policy (`target_policy.py`).
4. Build the HTTP request (final URL with query parameters, encoded body).
5. Send it (`http_executor.py`, `requests` with a guarded transport adapter), applying the
   total deadline, size limit and redirect rules, and re-checking every redirect hop.
6. Capture a safe copy of the response (redacted; bodies stored up to 64 KB).
7. Run the validators (`validators.py`): one pass/fail outcome per check, with expected and
   actual values.
8. Mark the test `passed` only if every check passed; otherwise `failed`, or `error` when no
   usable response was received (blocked, timeout, refused, too large, missing variable).
9. Save the result after every test, then the run summary.
10. Write `reports/run-<id>.json` and `reports/run-<id>.html` (atomic writes).

## Project structure

```
api_project/
├── app/                        Flask application
│   ├── __init__.py             create_app() application factory
│   ├── config.py               APITF_* settings read from the environment / .env
│   ├── cli.py                  Flask CLI commands: init-db, seed-demo, reset-db, import-suite,
│   │                           serve, run-suite, demo
│   ├── mock_api.py             deterministic mock API served under /mock/api
│   ├── openapi.py              OpenAPI 3.1 document (built from schemas.py)
│   ├── schemas.py              JSON Schemas that validate API requests (and feed the docs)
│   ├── errors.py               one JSON error format for the whole API
│   ├── web_security.py         CSRF tokens and security headers
│   ├── extensions.py           SQLAlchemy setup (SQLite foreign keys and WAL mode)
│   ├── logging_config.py       logging with secret redaction
│   ├── models/                 SQLAlchemy models: environments, test cases, suites, runs, results,
│   │                           allowed sites and local ports, AI explanations
│   ├── routes/api/             REST endpoints under /api/v1
│   ├── routes/dashboard/       dashboard pages and form handling
│   ├── services/               runner, http_executor, target_policy, validators, redaction,
│   │                           substitution, secret_store, definitions, test_management,
│   │                           reports, history, seed, site_permissions (allowed sites and
│   │                           local ports), insights (trends), curl_import, schema_infer,
│   │                           ai_assistant (optional local AI)
│   ├── templates/              Jinja templates for the dashboard and the HTML report
│   └── static/                 CSS, JavaScript (app, theme, charts), icon, vendored Swagger UI
│                               (Apache-2.0) and Chart.js (MIT)
├── tests/
│   ├── unit/                   unit tests of the framework (pytest)
│   └── integration/            API, dashboard, CLI, executor and end-to-end tests (pytest)
├── test_data/                  demo environments and suites: the API tests run BY the framework
├── docs/screenshots/           screenshots used in this README
├── docker/entrypoint.sh        container commands (start, test, lint, demo, ...)
├── .github/workflows/ci.yml    GitHub Actions: lint, tests and demo with Conda and with Docker
├── reports/                    generated JSON/HTML reports (created at run time, git-ignored)
├── run.sh                      one-command launcher (uses Conda)
├── environment.yml             Conda environment: the single dependency list
├── Dockerfile                  container image (optional Docker setup)
├── compose.yaml                Docker Compose service, port and volume (optional)
├── .env.example                configuration template, copied to .env on first start
└── pyproject.toml              pytest and ruff configuration
```

The SQLite database is created at run time in `instance/` (git-ignored).

## Getting started

### Prerequisites

| To run the app with... | You need | Works on |
|------------------------|----------|----------|
| Conda and `./run.sh` (option 1) | Git, [Conda](https://github.com/conda-forge/miniforge#install) (Miniforge recommended) and bash | Linux (tested); Windows with Git Bash (tested in CI on a Windows virtual machine); macOS should work but has not been tested |
| Docker (option 2) | Git and Docker with Compose v2.24 or newer ([Docker Desktop](https://docs.docker.com/desktop/) on Windows and macOS) | Linux (tested); Windows and macOS through Docker Desktop (not yet tested on a real machine) |

Internet access is needed once, to download the packages on the first start. Neither option
needs Node.js, Redis, PostgreSQL, a cloud account or an API key.

### Installation

```bash
git clone https://github.com/bigdadop/api_project.git
cd api_project
```

### Option 1: Conda and run.sh

```bash
./run.sh
```

Then open **http://127.0.0.1:5050/**. Press `Ctrl+C` to stop the server.

On the first start `./run.sh`:

1. Finds Conda. If Conda is missing it prints installation instructions and stops; it never
   falls back to system Python or a virtualenv.
2. Creates the Conda environment `api-testing-framework` from `environment.yml`. This
   downloads packages and **needs internet access once**. Later starts reuse the environment
   and only update it when `environment.yml` changes.
3. Copies `.env.example` to `.env` (git-ignored). It contains two **fake** credentials that
   only the bundled mock API accepts, so the authentication demo works out of the box.
4. Creates the SQLite database and loads the demo data (safe to repeat; nothing is duplicated).
5. Starts the server on `127.0.0.1:5050`.

You never need to activate Conda yourself: `run.sh` activates the environment for its own
process only.

**Setting up the Conda environment by hand (optional).** If you prefer to manage Conda
yourself, these commands do the same as `./run.sh`:

```bash
conda env create -f environment.yml
conda activate api-testing-framework
cp .env.example .env
python -m flask --app app init-db       # create the tables
python -m flask --app app seed-demo     # load the demo data
python -m flask --app app serve         # start the server on 127.0.0.1:5050
```

After `environment.yml` changes, update the environment with
`conda env update -n api-testing-framework -f environment.yml --prune` (or `./run.sh update-env`).

### Option 2: Docker

```bash
docker compose up --build
```

Then open **http://127.0.0.1:5050/** and press `Ctrl+C` to stop. The same commands work in
bash, PowerShell and Command Prompt. See [Docker setup](#docker-setup) for all commands.

## Configuration

All settings are optional `APITF_*` variables in `.env`, which is created from `.env.example`
on the first start and is **git-ignored** (never commit it). Restart the app after changing it.

| Variable | Default | Purpose |
|----------|---------|---------|
| `APITF_HOST`, `APITF_PORT` | `127.0.0.1`, `5050` | Bind address and port |
| `APITF_ALLOW_NON_LOCAL_BIND` | `false` | Required to bind to a non-loopback address |
| `APITF_ALLOWED_TARGET_HOSTS` | empty | Comma-separated hosts you may test: `api.example.com`, `*.staging.example.com`, `api.example.com:8443` |
| `APITF_MOCK_API_ENABLED` | `true` | Mount the mock API and its narrow policy exception |
| `APITF_DEFAULT_TIMEOUT_SECONDS` / `APITF_MAX_TIMEOUT_SECONDS` | `10` / `30` | Per-test timeout default and cap |
| `APITF_MAX_RESPONSE_BYTES` | `1048576` | Largest response body accepted |
| `APITF_MAX_REDIRECTS` | `5` | Most redirects followed |
| `APITF_REDACT_KEYS` | empty | Extra field/header names to redact |
| `APITF_SECRET_*` | - | Secret values referenced by environments |
| `APITF_SECRET_KEY` | random per start | Signs the dashboard session (CSRF token) |
| `APITF_TRUSTED_HOSTS` | `127.0.0.1,localhost` | Accepted `Host` headers |
| `APITF_DATABASE_URL`, `APITF_REPORTS_DIR` | `instance/apitf.sqlite3`, `reports/` | Storage locations |
| `APITF_LOG_LEVEL` | `INFO` | Logging level |
| `APITF_AI_ENABLED` | `false` | Turn on the optional AI assistant |
| `APITF_AI_BASE_URL`, `APITF_AI_MODEL` | `http://127.0.0.1:11434`, `qwen3.5:4b` | Where Ollama listens and which model to use |
| `APITF_AI_TIMEOUT_SECONDS` | `120` | Longest wait for one AI answer |

**Testing a real API.** No website is allowed by default, so only the bundled mock API can
be reached at first. There are two ways to allow an API you are authorized to test:

- **In the dashboard (no restart):** run it from *Quick test*. The first run against a new
  site stops and asks *"Allow api.example.com?"*; the answer is remembered (database table
  `allowed_sites`) and listed under *Settings*, where it can be removed. Nothing is ever
  allowed automatically.
- **In `.env`** (for scripts and CI), then restart:

```bash
# .env
APITF_ALLOWED_TARGET_HOSTS=api.example.com
```

**Testing an API on this computer** (for example `localhost:3000`). Local addresses are
blocked by default. Under *Settings → Local APIs*, allow the exact port: `localhost`,
`127.0.0.1` and `[::1]` become reachable on that port only. The framework's own port can
never be added, the rest of your network stays blocked, and a public website can never
redirect a test into a local API.

Private, link-local and cloud metadata addresses stay blocked whatever is allowed (see
[Security model](#security-model)).

**Secrets.** Never put tokens or passwords into test definitions. Put the value in `.env` as
`APITF_SECRET_<NAME>=...` and reference the variable *name* in an environment, for example
`"secret_refs": {"api_token": "APITF_SECRET_STAGING_TOKEN"}`. Tests then use `{{api_token}}`.
The database only stores the variable name, and the value is redacted from history, reports
and logs. Only `APITF_SECRET_*` variables can be referenced.

## Running the application

| Command | What it does |
|---------|--------------|
| `./run.sh` or `./run.sh start` | Sync the Conda env if needed, create `.env`, initialize the database, seed demo data (idempotent), start the server on `127.0.0.1:5050` |
| `./run.sh test [pytest args]` | Run the automated test suite, e.g. `./run.sh test -k policy` |
| `./run.sh lint [ruff args]` | Ruff lint rules, then the formatting check |
| `./run.sh demo` | Run the four demo suites (using the running server, or a temporary one) and check each behaves as designed |
| `./run.sh run-suite "Suite name"` | Run one suite by name or id; exit code `1` unless every test passes (CI-friendly) |
| `./run.sh setup` | Environment, database and demo data, without starting the server |
| `./run.sh reset` | Delete all data and reports, then restore the demo data (asks first; `--yes` skips) |
| `./run.sh update-env` | Force `conda env update --prune` from `environment.yml` |
| `./run.sh help` | Show the help text |

Under the hood these are Flask CLI commands (`python -m flask --app app <command>`):
`init-db`, `seed-demo`, `reset-db`, `import-suite <file>`, `serve`, `run-suite`, `demo`.

Once the server runs:

| Page | Address |
|------|---------|
| Dashboard | http://127.0.0.1:5050/ |
| API documentation (Swagger UI) | http://127.0.0.1:5050/api/docs |
| Health check | http://127.0.0.1:5050/api/v1/health |
| Bundled mock API | http://127.0.0.1:5050/mock/api |

**Quick demo.** Start the app, then press **Run** next to each suite under *Quick run* on the
overview page, or run `./run.sh demo` in a second terminal:

```
  Suite                          Status   Pass Fail  Err     Time   Designed to
  Mock API - Core workflow       PASSED     11    0    0    69 ms   all pass     as designed
  Mock API - Negative cases      PASSED      8    0    0    41 ms   all pass     as designed
  Demo - Intentional failures    FAILED      0    4    0   333 ms   all fail     as designed
  Demo - Safety guardrails       FAILED      0    0    7    39 ms   all blocked  as designed

Demo finished: every suite behaved as designed.
```

(Output shortened; durations vary from machine to machine.)

## REST API

Base URL `http://127.0.0.1:5050/api/v1`. All request bodies must be JSON
(`Content-Type: application/json`).

| Method and path | Purpose |
|-----------------|---------|
| `GET /health` | Service and database health |
| `GET /openapi.json` | The OpenAPI 3.1 document |
| `GET, POST /test-cases` | List (filters `q`, `tag`, `method`) or create |
| `GET, PUT, DELETE /test-cases/{id}` | Read, replace, delete |
| `GET, POST /suites` | List or create (ordered `test_case_ids`) |
| `GET, PUT, DELETE /suites/{id}` | Read, replace, delete |
| `GET, POST /environments` | List or create (secret values are never accepted or returned) |
| `GET, PUT, DELETE /environments/{id}` | Read, replace, delete |
| `POST /runs` | Run `suite_id`, `test_case_id` or an inline `test_case` (synchronous) |
| `GET /runs`, `GET /runs/{id}` | History (filters `status`, `kind`, `suite_id`, `limit`, `offset`) and full run details |
| `GET /reports/{id}.json`, `GET /reports/{id}.html` | Reports (`?download=1` to download) |

### Examples

The responses below were recorded from a running instance with the demo data loaded. Long
responses are shortened with `...`.

**Health check**

```bash
API=http://127.0.0.1:5050/api/v1
curl -s $API/health
```

```json
{"status":"ok","service":"api-testing-framework","version":"2.0.0","database":"ok","mock_api_enabled":true,"time":"2026-10-24T18:06:44.186Z"}
```

**Run a demo suite.** Suite `1` is "Mock API - Core workflow" in the demo data. The run is
synchronous: the response arrives when every test has finished, with status `201` and a
`Location` header such as `/api/v1/runs/6`.

```bash
curl -s -X POST $API/runs -H 'Content-Type: application/json' -d '{"suite_id": 1}'
```

```json
{
  "id": 6,
  "kind": "suite",
  "target_name": "Mock API - Core workflow",
  "environment_name": "Local Mock API",
  "trigger": "api",
  "status": "passed",
  "total": 11,
  "passed": 11,
  "failed": 0,
  "errors": 0,
  "pass_rate": 100.0,
  ...
  "results": [ ...one entry per test case... ]
}
```

**Run an ad-hoc definition** (not saved as a test case) against the "Local Mock API"
environment (id `1` in the demo data):

```bash
curl -s -X POST $API/runs -H 'Content-Type: application/json' -d '{
  "environment_id": 1,
  "test_case": {"method": "GET", "url": "{{base_url}}/health", "expected": {"status_code": 200}}
}'
```

Each entry in `results` shows every check with its expected and actual value:

```json
{
  "test_case_name": "Ad-hoc request",
  "method": "GET",
  "url": "http://127.0.0.1:5050/mock/api/health",
  "status": "passed",
  "status_code": 200,
  "summary": "All 1 check(s) passed",
  "validations": [
    {"check": "status_code", "target": null, "passed": true, "expected": 200, "actual": 200, "message": "Status code is 200"}
  ]
}
```

**Create an environment and a test case** for an API you are authorized to test. The secret
is the *name* of a variable in `.env`, never its value:

```bash
curl -s -X POST $API/environments -H 'Content-Type: application/json' -d '{
  "name": "Staging",
  "base_url": "https://staging.example.com/api",
  "variables": {"product_id": "1"},
  "secret_refs": {"api_token": "APITF_SECRET_STAGING_TOKEN"}
}'

curl -s -X POST $API/test-cases -H 'Content-Type: application/json' -d '{
  "name": "Product 1 exists",
  "method": "GET",
  "url": "{{base_url}}/products/{{product_id}}",
  "headers": {"Authorization": "Bearer {{api_token}}"},
  "expected": {"status_code": 200, "body_fields": {"id": 1}}
}'
```

Both return `201 Created` with the stored record. The environment response reports only
*whether* each secret is configured:

```json
{"id": 3, "name": "Staging", "description": "", "base_url": "https://staging.example.com/api", "variables": {"product_id": "1"}, "secret_refs": {"api_token": "APITF_SECRET_STAGING_TOKEN"}, "secrets_configured": {"api_token": false}, ...}
```

**History and reports**

```bash
curl -s "$API/runs?status=failed&limit=5"                 # the five most recent failed runs
curl -s $API/reports/1.json                                # JSON report of run 1
curl -s -o run-1.html "$API/reports/1.html?download=1"     # save the HTML report
```

The JSON report contains `report_format`, `report_version`, `generated_at`, `generator`,
`run`, `summary` and `results`.

### Errors

Every error uses one shape and an appropriate status code. Example: creating a test case
with `"url": "ftp://example.com"` returns `422`:

```json
{
  "error": {
    "code": "INVALID_TEST_CASE",
    "message": "Invalid test case: url: URL must start with http:// or https:// or with a variable such as {{base_url}}",
    "details": [
      {"field": "url", "message": "URL must start with http:// or https:// or with a variable such as {{base_url}}"}
    ]
  }
}
```

`400` malformed JSON or query parameters · `404` unknown resource · `405` wrong method ·
`409` duplicate name · `413` body over 1 MiB · `415` not `application/json` ·
`422` validation failed · `500` unexpected error (details only in the server log).

## API documentation (OpenAPI and Swagger UI)

- **Interactive docs:** http://127.0.0.1:5050/api/docs (also linked as *API docs* in the
  dashboard). Swagger UI is served from the app itself, so it works offline. *Try it out*
  sends real requests to your local server.
- **OpenAPI document:** http://127.0.0.1:5050/api/v1/openapi.json (OpenAPI 3.1.0). Its
  request schemas are imported from `app/schemas.py`, the same schemas that validate incoming
  requests, so the documentation cannot drift from the implementation. A test checks that
  every API route is documented.

![API documentation](docs/screenshots/api-docs.png)

## Using the dashboard

Open http://127.0.0.1:5050/. The **Overview** page starts with a *Test any API* bar, then
shows the trends of the last 10, 30 or 90 runs (of all runs or of one suite):

- **Headline numbers** with a small trend line and the change against the runs before:
  pass rate (share of tests that passed), number of runs, average response time and flaky
  tests. A change is shown with an arrow and words, not only colour.
- **Charts**: pass rate per run, results per run (passed / failed / errors), response time
  per run (average and 95th percentile: the time 95% of requests beat) and the slowest
  endpoints. Hover a point for details; *View as table* shows the same numbers as text.
- **Flaky tests**: saved tests whose last 10 results switch between pass and fail at least
  twice - a hint to look closer, not a verdict.

Below are recent runs, one-click *Quick run* buttons for every suite, the outbound request
policy and any missing secrets. The run details page adds a response time per test chart,
and a test case page shows the trend of its recent results. The top bar switches between Light, Dark and
System themes; on desktop the sidebar collapses to icons, on phones it opens as a menu.

**Quick test: paste and run.** *Quick test* (first in the menu, or the bar on the overview)
is the fastest way to check any API:

1. Paste a URL (`https://www.google.com`) or a whole cURL command (for example from the
   browser's *Copy as cURL*). A cURL command is imported into the form for review first;
   nothing is sent until you press **Run** again.
2. Choose what to test with a preset - *Quick check* (2xx within 1 s), *Speed* (5 runs with
   fastest, average and slowest), *Security headers*, *JSON API*, *Content* (the page
   contains some text), *Redirect* or *Negative test* - and adjust the checks.
3. Press **Run** (or Enter; Ctrl+Enter from anywhere in the form). A site that tests have
   not called before asks once for permission; see [Configuration](#configuration).
4. The result appears on the same page: every check with expected and actual values, the
   sanitized request and response, the redirect chain and the final URL, and **Copy as
   cURL**. *Generate from last response* turns a JSON response into a JSON Schema check, and
   **Save as test case** keeps the check (one-time credentials are never saved).

![Quick test: paste a URL, choose what to check, run](docs/screenshots/quick-test.png)

Redirects are followed by default here, and every new website in a redirect asks for
permission again. Credentials typed into *Auth* are used for one run only and are redacted
like configured secrets. Quick tests are ad-hoc runs, so they also appear in *Run history*.

**AI assistant (optional).** With the assistant turned on, a free model runs on your own
computer; nothing goes to the internet and there is no API key or cost.

- **✦ Explain this failure** on every failed or errored result (run details and Quick test):
  the likely cause, how to fix it and what to check next. Each result is explained once and
  the answer is kept.
- **✦ Describe in English** in Quick test: "returns 200 within half a second and mentions
  Google" fills in the checklist (also using the last response, if you ran one). You review
  the checks; nothing runs until you press **Run**.
- The top bar shows *AI: GPU / CPU / ready / offline*; *Settings → AI assistant* shows the
  details and what is missing.

Setup (once): install [Ollama](https://ollama.com) 0.31.2 or newer, run
`ollama pull qwen3.5:4b` (3.3 GB), set `APITF_AI_ENABLED=true` in `.env` and restart. With
an NVIDIA GPU and its driver installed, Ollama uses the GPU automatically; otherwise it runs
on the CPU (slower). The Docker setup does not include Ollama; use `./run.sh` for the AI.

Measured on the development laptop (Ryzen 5 6600H, RTX 3050 6 GB, Qwen3.5-4B fully on the
GPU, about 4 of 6 GB used): 20 of 20 failed or blocked demo results got a complete
explanation (median 3.4 s, first answer after loading about 4-10 s), and 10 of 10 test
descriptions produced checks (median 2.8 s). The evaluation also found mistakes that are now
handled: invented matcher names (`eq`) are mapped to the real ones or dropped, header
requirements are kept out of body checks, and blocked requests are explained as stopped by
the testing tool rather than by the API. The answers are suggestions: check them against the
data shown next to them.

**1. (Optional) Add an environment.** *Environments → New environment*: enter a name, a base
URL, variables (one `name=value` per line) and secret references (one
`name=APITF_SECRET_...` per line). The demo already includes "Local Mock API". A remote host
must be allowed (once, from Quick test or Settings, or in `APITF_ALLOWED_TARGET_HOSTS`)
before tests can reach it.

**2. Create a test case.** *Test cases → New test case*:

- **Request**: name, method, URL (for example `{{base_url}}/products/{{product_id}}`),
  headers (`Name: value` per line), query parameters (`name=value` per line), body
  (*No body*, *JSON* or *Raw text*), timeout, whether to follow redirects, and tags.
- **Expectations**: status code (for example `200`, a range like `2xx`, or several like `200, 201`), maximum
  response time in milliseconds, and optional JSON for response headers, body fields and a
  JSON Schema. JSON fields are checked while you type, and the *Reference* panel lists the
  placeholders, path syntax and matchers.

![Creating a test case](docs/screenshots/test-case-form.png)

**3. Group tests into a suite.** *Suites → New suite*: tick the test cases to include, use
the arrows to set their order, and choose a default environment.

**4. Run.** Open *Run tests*, then choose a suite or a single test case and an environment.
You can also use **Run suite** on a suite page, **Run now** on a test case page, or *Quick
run* on the overview. Runs are synchronous: the results page opens when the last test has
finished.

**5. Review the results.** The run details page shows the totals, every test with its status
and every check with expected and actual values, plus the sanitized request and response.
Use **HTML report** or **JSON report** to open the reports and **Run again** to repeat the
run. *Run history* filters runs by status, type and suite; the *Reports* page lists the
reports of every run and offers them as downloads.

![Run details: every check with expected and actual values, and an AI explanation](docs/screenshots/run-details.png)

| Page | Address | Purpose |
|------|---------|---------|
| Quick test | `/quick-test` | Paste a URL or cURL, pick checks or a preset, run, allow new sites once, save as a test case |
| Overview | `/` | *Test any API* bar, counts, recent runs, one-click suite runs, outbound policy summary, missing secrets |
| Test cases | `/test-cases` | Search and filter by method/tag; create, edit, duplicate, delete; run a single test |
| Create/edit test case | `/test-cases/new`, `/test-cases/<id>/edit` | Request, expectations and inline reference; live JSON validation |
| Suites | `/suites`, `/suites/<id>` | Ordered test selection, default environment, last result, run |
| Environments | `/environments` | Base URL, variables, secret references with configured/missing status |
| Run tests | `/run` | Choose a suite or test case and an environment |
| Run history / details | `/runs`, `/runs/<id>` | Filter by status, type and suite; every check, request and response |
| Reports | `/reports` | Open or download JSON and HTML reports |
| API docs | `/api/docs` | Swagger UI for the REST API (served locally) |
| Settings | `/settings` | Allowed websites (add, remove) and opt-in local API ports |

The core pages and forms work without JavaScript; the scripts add conveniences such as
confirmations, loading states, live JSON validation, suite reordering, the theme switch, the
phone menu and toast messages. All CSS and
JavaScript are served locally.

## Test definition reference

A test case as JSON (the format used by the REST API and by suite files):

```json
{
  "name": "Get a product by id",
  "method": "GET",
  "url": "{{base_url}}/products/{{product_id}}",
  "headers": {"Accept": "application/json"},
  "query_params": {},
  "body": null,
  "timeout_seconds": 10,
  "follow_redirects": false,
  "tags": ["smoke"],
  "expected": {
    "status_code": 200,
    "response_time_ms": 1000,
    "headers": {"Content-Type": {"contains": "application/json"}},
    "body_fields": {"id": 1, "name": "Mechanical Keyboard", "price": {"type": "number", "gt": 0}},
    "body_text": {"contains": "Keyboard", "not_contains": "error"},
    "json_schema": {"type": "object", "required": ["id", "name", "price"]}
  }
}
```

- **Body**: any JSON value is sent as `application/json`; a string is sent as raw text
  (useful for deliberately malformed payloads); `null` sends no body.
- **Placeholders**: `{{name}}` resolves to `base_url`, an environment variable or a secret.
  Substitution is one literal pass: no expressions are evaluated and replaced values are
  never expanded again. Unknown variables fail the test before any request is sent.
- **Status code**: an exact code (`404`), a class (`"2xx"` = any 200-299) or a list mixing
  both (`[200, "3xx"]`).
- **Body text** (`body_text`) searches the response body as text, so it also works for HTML
  pages and plain text: `contains` and `not_contains` (case-sensitive, whole body) and
  `matches` (a regular expression searched in the first 10,000 characters). Each rule is
  reported as its own check.
- **Body field paths**: `id`, `data.user.name`, `items[0].price`, `items[-1]`, `$.id`.
- **Matchers** (all operators in one object must pass): `equals`, `not_equals`, `exists`,
  `type`, `contains`, `matches` (regex), `gt`, `gte`, `lt`, `lte`, `length`, `one_of`. A plain
  value means exact equality with JSON semantics (`1 == 1.0`, `true != 1`). To compare against
  an object that looks like a matcher, wrap it in `{"equals": {...}}`.
- **Response time** is measured from sending the request until the full body has been
  received, including followed redirects.

Suites can also be written as JSON files (format in [`test_data/README.md`](test_data/README.md))
and imported with `python -m flask --app app import-suite path/to/suite.json` inside the
Conda environment.

## Running the automated tests

```bash
./run.sh test                          # pytest: 476 tests (271 unit, 205 integration)
./run.sh lint                          # ruff check + ruff format --check
./run.sh demo                          # end-to-end check of the four demo suites
docker compose run --rm app test       # the same tests inside the Docker image
```

On 29 November 2026 (version 2.0.0) all 469 tests passed in about 36 seconds (Ubuntu 24.04,
Conda) and in GitHub Actions with Conda and inside the Docker image, and the lint and format
checks passed. No internet access, GPU or AI model is needed: the AI tests use a fake Ollama
server. The dashboard was also checked in Chrome (layout, Quick test, charts and the AI
screens; see the pull request for v2.0.0).

- **Unit tests** (`tests/unit/`): request validation, URL security policy, environment
  substitution, validators (status, time, headers, JSON body fields, JSON Schema, matchers),
  redaction, report generation and configuration.
- **Integration tests** (`tests/integration/`): the REST API (CRUD, errors, runs, reports,
  OpenAPI coverage of every route), database persistence, the dashboard (forms, CSRF,
  running suites), the CLI (including CLI vs REST consistency), the executor against a real
  local HTTP server (redirects, limits, timeouts, a simulated DNS-rebinding attack), and
  complete demo runs with redaction checked in the database, API, dashboard and both report
  files.
- The tests are deterministic: they use temporary SQLite files and an ephemeral local port
  for the mock API, ignore any `APITF_*` settings from your shell, and never use the public
  internet.
- `tests/` contains the tests *of* the framework; `test_data/` contains the API tests run
  *by* the framework.
- **CI** (`.github/workflows/ci.yml`) runs on every push and pull request with three jobs:
  `test` runs `./run.sh lint`, `./run.sh test` and `./run.sh demo` with Miniforge on Ubuntu;
  `windows` runs the same three commands on Windows (Conda and Git Bash); `docker` builds the
  image on Ubuntu, runs the tests and the demo in containers and checks that the started app
  reports healthy.

## Database and sample data

- **Where the data lives.** With `./run.sh` the database is the SQLite file
  `instance/apitf.sqlite3` and reports go to `reports/`. Both are created automatically and
  are git-ignored. With Docker they live in the Docker volume `api-testing-framework_data`
  instead (see [Docker setup](#docker-setup)).
- **Tables.** `environments`, `test_cases`, `test_suites`, `suite_test_cases` (ordered link),
  `test_runs` and `test_results`. Runs and results copy names, methods and URLs, so history
  stays readable when definitions are renamed or deleted (foreign keys are set to `NULL`).
  SQLite runs with foreign keys enabled and WAL journaling. Tables are created with
  SQLAlchemy's `create_all()`; there are no migrations.
- **Demo data.** Every start loads the files in [`test_data/`](test_data/README.md): two
  environments ("Local Mock API" and an example "Staging" environment that is intentionally
  not allowlisted), 30 test cases and 4 suites. Records are matched by name, so seeding never
  duplicates data or overwrites your edits.

| Demo suite | Tests | Designed to | What it shows |
|------------|------:|-------------|---------------|
| Mock API - Core workflow | 11 | pass | GET/POST/PUT/PATCH/DELETE, query parameters, headers, bearer token and password from secrets, redirects, JSON Schema |
| Mock API - Negative cases | 8 | pass | 404, 422 validation errors, malformed JSON, 401 without token or with a wrong password, invalid query, expected 503 |
| Demo - Intentional failures | 4 | fail | Wrong status, response-time limit, JSON Schema violation, wrong body field and header values |
| Demo - Safety guardrails | 7 | be blocked | Redirect to `169.254.169.254`, loopback and private addresses, non-allowlisted host, path traversal out of the mock API, redirect loop, oversized response |

Useful commands:

| Task | Command |
|------|---------|
| Load missing demo data again | `./run.sh setup` |
| Import your own suite file | `python -m flask --app app import-suite path/to/suite.json` (inside the Conda environment) |
| Delete everything and restore the demo data | `./run.sh reset` (asks first) |
| Back up your data | Stop the app, then copy `instance/apitf.sqlite3` |

## Docker setup

Docker is an **optional** second way to run the project, useful when you cannot or do not
want to install Conda, for example on Windows. Two terms first:

- An **image** is a packaged, read-only copy of everything the app needs: a small Linux
  system, Python, the dependencies and the code. The `Dockerfile` describes how to build it.
- A **container** is a running instance of an image: an isolated process with its own files
  and network. `compose.yaml` describes how to run it (ports, storage, settings).

**You need** Docker Engine with the Compose plugin (v2.24 or newer) on Linux, or
[Docker Desktop](https://docs.docker.com/desktop/) on Windows and macOS. On Windows, Docker
Desktop must use the WSL 2 backend and Linux containers (both are the defaults). You do not
need Conda, bash or Python on your computer.

```bash
docker compose up --build
```

Open **http://127.0.0.1:5050/** and press `Ctrl+C` to stop. The first build downloads the
packages (internet access is needed once) and took about a minute on the test machine; later
starts take a few seconds. The log line `Serving on http://0.0.0.0:5050` is the address
*inside* the container; open the `127.0.0.1` address from the banner above it.

| Docker command | `run.sh` equivalent | What it does |
|----------------|---------------------|--------------|
| `docker compose up --build` | `./run.sh` | Build the image if needed, prepare the database and demo data, start the server |
| `docker compose up --build -d` | - | The same, in the background (`docker compose logs` shows the output) |
| `docker compose down` | `Ctrl+C` | Stop and remove the container; the data is kept |
| `docker compose run --rm app test` | `./run.sh test` | Run the automated tests, e.g. `docker compose run --rm app test -k policy` |
| `docker compose run --rm app lint` | `./run.sh lint` | Ruff lint rules, then the formatting check |
| `docker compose run --rm app demo` | `./run.sh demo` | Run the four demo suites and check each behaves as designed |
| `docker compose run --rm app run-suite "Mock API - Core workflow"` | `./run.sh run-suite ...` | Run one suite; exit code `1` unless every test passes |
| `docker compose run --rm app reset` | `./run.sh reset` | Delete all data and reports, then restore the demo data (`--yes` skips the question) |
| `docker compose build` | `./run.sh update-env` | Rebuild the image after changing code or `environment.yml` |
| `docker compose down --volumes` | - | Stop and **delete all Docker data** (database and reports) |
| `docker compose run --rm app help` | `./run.sh help` | List the container commands |

`docker compose run --rm app <command>` starts a short-lived extra container and removes it
afterwards (`--rm`). It shares the database with the server, so its runs appear in the
dashboard. The image contains a copy of the code: after changing code, add `--build` (for
example `docker compose run --rm --build app test`).

**Where the data lives.** The SQLite database and the reports are stored in a Docker
*volume* (a storage area managed by Docker) named `api-testing-framework_data` and mounted at
`/data` in the container. It survives restarts, `docker compose down` and rebuilds; only
`docker compose down --volumes` deletes it. It is separate from `instance/` and `reports/`,
so the Conda and Docker setups each keep their own data. To copy all reports to your computer
while the app runs: `docker compose cp app:/data/reports ./docker-reports`.

**Settings.** Compose passes `.env.example` (the defaults, including the two fake demo
credentials) to the container, then your own `.env` if it exists (the same file `./run.sh`
uses). To change the port, set `APITF_PORT=5051` in `.env`: Compose publishes that port on
your computer too. A few values are fixed inside the container and override `.env`:
`APITF_HOST=0.0.0.0`, `APITF_ALLOW_NON_LOCAL_BIND=true` and the storage paths under `/data`.

**How the container is built and protected** (`Dockerfile`, `compose.yaml`,
`docker/entrypoint.sh`):

- **Same packages as the Conda setup.** The image starts from `mambaorg/micromamba` (a small
  Debian image with micromamba, a fast Conda-compatible installer) and installs
  `environment.yml`, so there is still a single dependency list.
- **Reachable only from your computer.** Inside the container the app listens on `0.0.0.0`
  (all of the container's network interfaces); otherwise Docker could not forward traffic to
  it. Compose publishes the port on the host's `127.0.0.1` only, so, as with `./run.sh`,
  other machines on your network cannot reach the app.
- **Least privilege.** The app runs as an unprivileged user (uid 57439). Its code and
  packages are read-only; it can write only to `/data` and a temporary `/tmp`. All Linux
  capabilities are dropped and it cannot gain new privileges.
- **Clean shutdown.** Docker stops the container with `SIGINT` (the Ctrl+C signal), so the
  server shuts down in under a second instead of being killed after a 10-second timeout.
- **Health check.** Docker calls `/api/v1/health` every 10 seconds; `docker compose ps` shows
  `healthy` and `docker compose up --wait` waits for it.
- **Windows line endings.** Git on Windows can convert files to CRLF line endings, which
  breaks shell scripts in Linux containers with the confusing error
  `exec /app/docker/entrypoint.sh: no such file or directory`. `.gitattributes` keeps `*.sh`
  files LF, and the Dockerfile converts the entrypoint again in case a copy arrived without Git.
- **A volume instead of a project folder.** SQLite needs reliable file locking. A Windows
  folder shared into a Linux container is slow and handles locking and permissions
  differently; a Docker volume behaves the same on every operating system.

**Status.** On 24 October 2026 the image was rebuilt from scratch on Ubuntu 24.04 with Docker
Engine 29.7 and Compose v5.4; the tests and lint checks passed inside the container, the app
started and reported `healthy`, the health check answered from the host, and the demo behaved
as designed. Earlier checks on the same machine also covered `run-suite` exit codes, restart
with persistent data, a port change through `.env`, and a simulated Windows checkout (CRLF line
endings in every file, no executable bit, a `.env` saved with a BOM and CRLF). For ARM64
machines (Windows on ARM, Apple Silicon) `environment.yml` was resolved for `linux-aarch64`,
but no ARM64 image was built. **The Docker setup has not yet been run on a real Windows or
macOS machine** (the Conda setup is tested on Windows in CI).

## Security model

This is a **local, single-user tool**, not a hosted service. The controls below make it safe
to use on your own machine; they are not a complete production security boundary.

**Outbound requests (SSRF protection)**: `app/services/target_policy.py`, `http_executor.py`

- Only `http`/`https`; URLs with credentials (`user:pass@`), whitespace or backslashes are rejected.
- The host must be allowed: listed in `APITF_ALLOWED_TARGET_HOSTS` or allowed by the user in
  the dashboard (an entry without a port allows only 80/443). Both lists are empty by default.
  A run against a site that is not allowed yet fails with `HOST_NOT_ALLOWED` and reports the
  site (`request.blocked_destination`), so the dashboard can ask; it never allows a site by itself.
- Loopback, private, link-local, shared (CGNAT), multicast, reserved and unspecified
  addresses, cloud metadata addresses (`169.254.169.254`, `fd00:ec2::254`,
  `100.100.100.200`, ...) and metadata hostnames are **always** blocked, including IPv4
  addresses embedded in IPv6 (mapped, 6to4, Teredo, NAT64). The allowlist cannot re-enable them.
- Every address a hostname resolves to must be public, and **the IP of the actual socket is
  checked again after connecting and before any byte is sent**, which defeats DNS rebinding
  between the check and the connection.
- Two narrow local exceptions: the bundled mock API (plain HTTP to exactly
  `127.0.0.1:<APITF_PORT>` with a path under `/mock/api/`; dot segments and encoded slashes
  are rejected, so it cannot reach the framework's own API), and opt-in local ports
  (`localhost`, `127.0.0.1`, `[::1]` on a port allowed under *Settings*; never the
  framework's own port). A request that starts on a public site is never allowed to redirect
  into a local port - checked before each hop and again at connect time.
- Redirects are not followed unless a test enables it; at most 5 are followed, every hop is
  checked again, standard 301/302/303/307/308 semantics apply, and credentials
  (Authorization, Cookie, API keys) are dropped when a redirect changes origin.
- A total deadline covers connect, redirects and body download (default 10 s, max 30 s);
  bodies are streamed and cut off above 1 MiB; there are no automatic retries (a POST is
  never sent twice).
- Proxy variables and `.netrc` are ignored; remote `$ref`s in JSON Schemas are never fetched.

**AI assistant**: `app/services/ai_assistant.py` (optional, off by default)

- The model address comes only from `APITF_AI_BASE_URL` (operator configuration), never from
  a test; proxies are ignored. It is a separate client, not the test executor.
- Only data already stored in the redacted history is sent; one-time Quick test credentials
  are added to the redactor for that run, so they never reach the model either.
- Answers are forced into a small JSON shape (Ollama structured output), cut to a maximum
  length, rendered as escaped text and inserted in the page with `textContent`. Response
  bodies are marked as data in the prompt (prompt-injection hygiene), and the model cannot
  trigger actions: drafted checks are validated and only fill the form.
- One AI request at a time, with a timeout; the app works unchanged when the model is off or
  unreachable.

**Secrets and output safety**: `app/services/redaction.py`, `secret_store.py`

- Secret values live only in the process environment (`.env`, git-ignored) as
  `APITF_SECRET_*`; the database stores only the variable name; the API never returns values.
- Values under sensitive keys (Authorization, Cookie, Set-Cookie, password, token, API key,
  secret, session ...) and every configured secret value (also URL-encoded and
  JSON-escaped), plus `Bearer`/`Basic` credentials in free text, are replaced with
  `[REDACTED]` in stored results, API responses, dashboard pages, JSON/HTML reports and log
  lines (a logging filter).
- Stored response bodies are redacted and truncated to 64 KB; binary bodies are not stored.

**The web app itself**: `app/web_security.py`, `app/config.py`, `app/cli.py`

- Binds to `127.0.0.1`; `serve` refuses non-loopback addresses unless
  `APITF_ALLOW_NON_LOCAL_BIND=true`.
- `Host` header allowlist (Flask `TRUSTED_HOSTS`) against DNS rebinding of the local app.
- CSRF tokens on all dashboard forms (session cookie: `HttpOnly`, `SameSite=Strict`).
- The JSON API only accepts `application/json`, which a cross-site page cannot send without
  a CORS preflight that this app never approves.
- Strict Content-Security-Policy (no inline scripts or styles, no third-party origins),
  `X-Frame-Options: DENY`, `nosniff`, `no-referrer`; HTML reports contain no scripts and are
  served with `default-src 'none'`; request bodies are limited to 1 MiB.

**Before exposing it to a network you would additionally need:** authentication and per-user
authorization; HTTPS (for example behind a reverse proxy); a persistent secret key and secure
cookies; per-user/tenant allowlists, rate limits and quotas; running test execution in an
isolated network with egress firewall rules as an independent control; a real secrets
manager with rotation; a job queue with resource limits; audit logging, monitoring and
alerting; dependency scanning and a security review.

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `Conda was not found` | Install [Miniforge](https://github.com/conda-forge/miniforge#install), open a new terminal so `conda` is on your `PATH`, and run `./run.sh` again. Or use Docker. |
| `Could not create the Conda environment` | The first start downloads packages: check your internet connection (and proxy settings) and try again. |
| `Permission denied` when running `./run.sh` | Run `chmod +x run.sh` once, or start it with `bash run.sh`. |
| `Port 5050 on 127.0.0.1 is already in use` | The app is probably already running in another terminal or in Docker. Stop it, or set `APITF_PORT=5051` in `.env`. |
| "Bad request" when opening the dashboard through `http://0.0.0.0:5050`, a network IP or another host name | Open http://127.0.0.1:5050/ or http://localhost:5050/. Other `Host` names are rejected on purpose with `400 Bad Request` (DNS-rebinding protection, `APITF_TRUSTED_HOSTS`). |
| A test is reported as `error` with "Host '...' is not in the target allowlist" | Run it from *Quick test* and choose *Allow*, add it under *Settings*, or add it to `APITF_ALLOWED_TARGET_HOSTS` in `.env` and restart (only for APIs you are authorized to test). |
| An API on `localhost` is blocked | Allow its port under *Settings → Local APIs*. Other local ports, your network and the framework's own port stay blocked by design. |
| A test is blocked as a loopback, private or cloud metadata address | This is by design: such destinations are always blocked. Only the bundled mock API is allowed on the local machine. |
| `Secret '...' is not configured` | Set the referenced `APITF_SECRET_*` variable in `.env` and restart the app. |
| "The form has expired or is invalid (CSRF check failed)" | Reload the page. This happens after a restart because the session key is random per start unless `APITF_SECRET_KEY` is set. |
| Demo suites or demo data are missing | `./run.sh setup` loads missing demo records again; `./run.sh reset` restores the original demo data and **deletes everything else** (it asks first). |

**Docker**

| Problem | Fix |
|---------|-----|
| `Cannot connect to the Docker daemon` / `error during connect` | Start Docker Desktop (or the Docker service on Linux) and wait until it is running. |
| `port is already allocated` or `ports are not available` | Another program uses port 5050 (for example `./run.sh`), or Windows has reserved it. Set `APITF_PORT=5051` in `.env` and start again. |
| `no configuration file provided: not found` | Run the command in the project folder, the one that contains `compose.yaml`. |
| Code changes do not show up | Rebuild the image: `docker compose up --build`. |
| Git Bash on Windows rewrites `/data/...` paths | Use PowerShell or Command Prompt, or prefix the command with `MSYS_NO_PATHCONV=1`. |

## Design decisions and trade-offs

| Choice | Why | Cost |
|--------|-----|------|
| Flask + server-rendered Jinja | Small, explicit, no build step; works without JavaScript | Less interactive than a single-page app |
| SQLite + SQLAlchemy | Zero setup; the ORM keeps queries parameterized and portable | Limited concurrent writes; not multi-user |
| Synchronous runs | No Redis/Celery needed for a local tool | Long suites block one request; no live progress |
| Executor separate from validators | Pure, unit-testable checks; new checks never touch network code | The captured response is held in memory (bounded by 1 MiB) |
| Strict outbound policy, permission once per site | Safe by default, yet no `.env` edit to test a new API | One click per new website; local APIs need their port allowed; the LAN cannot be targeted |
| Unique names | Readable reports, idempotent seeding by name | Names must be distinct |
| Independent tests (no chaining) | Every test is repeatable on its own | A login token cannot be passed to the next test |
| Mock API in the same process | One command, one port | The mock shares the app's server threads |
| Docker image built with micromamba from `environment.yml` | One dependency list for Conda and Docker | A larger image (about 550 MB on disk) than a pip-based `python:slim` image would be |
| Docker data in a named volume | Same behaviour and SQLite locking on Linux, Windows and macOS | The database is not a plain file in the project folder (copy it out with `docker compose cp`) |

A few of these decisions in more detail:

- **Executor vs validators.** The executor performs I/O and captures a library-independent
  `HttpResponse`; validators are pure functions over that object. They are trivial to unit
  test, and adding a check never touches network or security code.
- **Defense in depth for SSRF.** Scheme and credential checks, a host allowlist, rejection of
  every non-public address (also after DNS resolution), re-validation of every redirect hop
  and a connect-time check of the real socket's IP address. Limits on time, size and
  redirects bound the damage of a slow or huge response.
- **Safe substitution.** One regular-expression pass replaces `{{name}}` with `base_url`, a
  variable or a secret. Nothing is evaluated, replaced text is never re-scanned, unknown
  names fail fast, and every secret used is known to the redactor.
- **Reports from the database.** When a run finishes, `reports.py` builds the JSON document
  from the database (the source of truth) and renders a self-contained HTML page with Jinja
  (autoescaped, inline CSS, no scripts). Both are written atomically and regenerated on
  demand if a file is missing.
- **A seam for scaling.** `RunCoordinator` is the single entry point for runs, so a later
  version could enqueue a job, return `202 Accepted` with the run id, and let background
  workers call the same coordinator.
- **`0.0.0.0` inside Docker is not a risk here.** Inside a container, `0.0.0.0` means "every
  network interface of the container", which Docker needs in order to forward traffic.
  Compose publishes the port on the host's `127.0.0.1` only, so the app is as private as with
  `./run.sh`.

## Limitations and known issues

- No user accounts or authorization; intended for one person on one machine.
- Runs are synchronous; a suite's duration is bounded only by the per-test timeouts.
- No values can be passed between tests (for example extracting a token from a login response).
- No database migrations: tables are created with `create_all()`; model changes need
  `./run.sh reset` or a migration tool.
- The connect-time IP check runs after the TCP handshake, so a DNS-rebinding attempt can open
  (but never send data over) a connection to a blocked address.
- Redaction is best-effort: unknown secrets that are neither configured as `APITF_SECRET_*`
  nor stored under a sensitive key cannot be recognized; secrets shorter than 4 characters
  are only redacted on exact matches.
- `matches` uses Python regular expressions on at most 10,000 characters without a timeout;
  a pathological pattern written by the operator can be slow.
- TLS uses the default CA bundle; custom CA bundles and client certificates are not supported.
- Tested on Ubuntu 24.04 with Conda 26.7 and with Docker Engine 29.7, and on Windows in CI:
  every push runs `./run.sh lint`, `test` and `demo` with Conda and Git Bash on a GitHub
  Actions Windows virtual machine (all pass). That first Windows run found a real difference
  - Windows words connection errors differently - which is now handled. Not yet tried: a
  Windows PC with Docker Desktop, and macOS (`run.sh` uses `shasum` when `sha256sum` is
  missing, so it should work).

Design assumptions:

- Python 3.12 from conda-forge (`nodefaults`), so no Anaconda channel terms apply.
- Default port 5050 (5000 is often taken by macOS AirPlay); the mock API is served by the
  same app under `/mock/api`.
- Redirects are not followed unless a test asks for it, so responses are asserted exactly.
- Requests that never get a usable response are reported as `error`, separately from
  `failed` checks; runs are `passed` only when every test passed.
- Test case, suite and environment names are unique (case-insensitive).
- Swagger UI 5 is vendored under `app/static/vendor/` (Apache-2.0, license and notice files
  included) so the documentation works offline.
- Chart.js 4.6.1 is vendored under `app/static/vendor/chartjs/` (MIT, license included,
  checksum verified against npm) and loaded only on pages with charts. It injects no CSS
  and uses no `eval`, so it works under the strict Content-Security-Policy. Chart colours
  come from the theme; the status and line colours were checked for colour-blind
  separation, and statuses always carry a text label too.

## Future improvements

- Pass values between tests (for example a login token) and import tests from OpenAPI or
  Postman collections.
- A background job queue with live progress, scheduled runs, and parallel execution with
  per-host concurrency limits.
- User accounts and roles; Alembic migrations and PostgreSQL for teams.
- Support for custom CA bundles.

## License

This project is released under the [MIT License](LICENSE).

Third-party components keep their own licenses: Swagger UI (Apache-2.0) and Chart.js (MIT)
are vendored under `app/static/vendor/` with their license files. The optional AI model
(Qwen3.5-4B, Apache-2.0) and Ollama (MIT) are not part of this repository; they are
downloaded separately by whoever enables the AI assistant.
