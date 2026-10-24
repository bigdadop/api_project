# Demo data and API test definitions

This directory contains the **API tests executed by the framework** against the
bundled mock API. They are separate from `tests/`, which contains the pytest
suite that tests the framework itself.

`./run.sh` loads these files into SQLite on every start. Seeding is idempotent:
records are matched by name, existing ones are never duplicated or overwritten.

| File | Purpose |
|------|---------|
| `environments.json` | Environments: base URL, variables and secret references |
| `suites/01_core_workflow.json` | Positive tests for GET/POST/PUT/PATCH/DELETE, secrets, redirects, JSON Schema - designed to **pass** |
| `suites/02_negative_cases.json` | Negative tests (invalid input, 404, 401, expected 5xx) - designed to **pass** |
| `suites/03_intentional_failures.json` | Wrong expectations on purpose - designed to **fail** and show expected vs actual |
| `suites/04_safety_guardrails.json` | SSRF targets, redirect loop, oversized body - designed to be **blocked** (reported as errors) |

## Suite file format

```json
{
  "suite": {"name": "My suite", "description": "...", "environment": "Local Mock API"},
  "test_cases": [
    {
      "name": "Get a product by id",
      "method": "GET",
      "url": "{{base_url}}/products/{{product_id}}",
      "headers": {"Authorization": "Bearer {{api_token}}"},
      "query_params": {"include": "details"},
      "body": null,
      "timeout_seconds": 10,
      "follow_redirects": false,
      "tags": ["smoke"],
      "expected": {
        "status_code": 200,
        "response_time_ms": 1000,
        "headers": {"Content-Type": {"contains": "json"}},
        "body_fields": {"id": 1, "price": {"gt": 0}},
        "json_schema": {"type": "object", "required": ["id"]}
      }
    }
  ]
}
```

Import your own file with `python -m flask --app app import-suite path/to/suite.json`
(inside the Conda environment), or create tests through the dashboard or REST API.

`"base_url": "${MOCK_API_BASE_URL}"` in `environments.json` is replaced at seed time
with the mock API URL for the configured port (`APITF_PORT`).
