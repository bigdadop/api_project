"""Quick test: paste a URL (or a cURL command), choose what to check, run.

Everything goes through the same code as saved tests: the form becomes a normal
test definition, ``validate_test_case`` checks it, ``RunCoordinator`` runs it as an
ad-hoc run (so it appears in Run history), and the outbound policy applies.

Website permission: a run that reaches a public site that is not allowed yet ends
with ``HOST_NOT_ALLOWED``; the page then offers "Allow and run". The answer is
stored (``site_permissions``) and never given automatically.

One-time credentials typed into the Auth section are sent for this run only, are
redacted everywhere like configured secrets, and are never saved.
"""

from __future__ import annotations

import base64
import json
import shlex
import statistics
from typing import Any
from urllib.parse import urlsplit

from flask import current_app, flash, redirect, render_template, request, url_for

from ...errors import AppError
from ...services import ai_assistant, history, site_permissions
from ...services import test_management as service
from ...services.curl_import import CurlImportError, looks_like_curl, parse_curl
from ...services.definitions import validate_test_case
from ...services.runner import MAX_REPEAT, RunCoordinator
from ...services.schema_infer import infer_schema
from ...services.target_policy import LOCAL_HOSTNAMES
from . import dashboard_bp
from .forms import GENERAL, format_lines, map_errors, parse_json, parse_lines, parse_status_rules

SECURITY_HEADERS = (
    "Strict-Transport-Security",
    "Content-Security-Policy",
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Referrer-Policy",
)
CHECK_FLAGS = (
    "check_status",
    "check_time",
    "check_contains",
    "check_not_contains",
    "check_header",
    "check_security",
    "check_json",
    "check_schema",
    "check_fields",
)
REPEAT_CHOICES = (1, 3, 5, 10)

# Each preset only fills in the checklist; the user can still change everything.
PRESETS: dict[str, dict[str, Any]] = {
    "quick": {
        "label": "Quick check",
        "hint": "Status is 2xx and the reply arrives within 1 s",
        "values": {"check_status": "on", "status": "2xx", "check_time": "on", "time_ms": "1000"},
    },
    "speed": {
        "label": "Speed",
        "hint": "Run 5 times in a row and show fastest, average and slowest",
        "values": {"check_status": "on", "status": "2xx", "check_time": "on", "time_ms": "500", "repeat": "5"},
    },
    "security": {
        "label": "Security headers",
        "hint": "HSTS, CSP, X-Content-Type-Options, X-Frame-Options, Referrer-Policy present",
        "values": {"check_status": "on", "status": "2xx", "check_security": "on"},
    },
    "json": {
        "label": "JSON API",
        "hint": "Content-Type is JSON and the body matches a JSON Schema (generate it from a response)",
        "values": {"check_status": "on", "status": "2xx", "check_json": "on", "check_schema": "on"},
    },
    "content": {
        "label": "Content",
        "hint": "The page or response contains (or does not contain) some text",
        "values": {"check_status": "on", "status": "2xx", "check_contains": "on"},
    },
    "redirect": {
        "label": "Redirect",
        "hint": "Expect a 3xx whose Location points to HTTPS (redirects are not followed)",
        "values": {
            "check_status": "on",
            "status": "3xx",
            "check_header": "on",
            "header_name": "Location",
            "header_contains": "https://",
            "follow_redirects": "",
        },
    },
    "negative": {
        "label": "Negative test",
        "hint": "Expect an error such as 404 for a missing item or 401 without a token",
        "values": {"check_status": "on", "status": "4xx"},
    },
}

FIELD_MAP = (
    ("expected.status_code", "status"),
    ("expected.response_time_ms", "time_ms"),
    ("expected.headers", "header_name"),
    ("expected.body_text", "contains_text"),
    ("expected.body_fields", "body_fields"),
    ("expected.json_schema", "json_schema"),
    ("expected", "checks"),
    ("query_params", "query_params"),
    ("headers", "headers"),
    ("body", "body"),
    ("timeout_seconds", "timeout_seconds"),
    ("url", "url"),
    ("method", "method"),
    ("name", "save_name"),
)


def default_values() -> dict[str, str]:
    return {
        "method": "GET",
        "url": "",
        "body_mode": "none",
        "auth_type": "none",
        "auth_header_name": "X-API-Key",
        "timeout_seconds": f"{current_app.config['DEFAULT_TIMEOUT_SECONDS']:g}",
        "follow_redirects": "on",
        "repeat": "1",
        "status": "2xx",
        "time_ms": "1000",
        "preset": "quick",
        **PRESETS["quick"]["values"],
    }


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------


@dashboard_bp.get("/quick-test")
def quick_test():
    values = default_values()
    values["url"] = request.args.get("url", "")[:2048]
    return _render(values)


@dashboard_bp.post("/quick-test")
def quick_test_submit():
    form = request.form
    if form.get("source") == "full":
        values = {key: form.get(key, "") for key in form if key not in ("csrf_token", "action", "source")}
    else:  # the short "Test any API" bar on the overview: defaults plus method and URL
        values = {**default_values(), "method": form.get("method", "GET"), "url": form.get("url", "")}
    action = form.get("action", "run")

    if action.startswith("preset:"):
        return _render(apply_preset(values, action.split(":", 1)[1]))
    if looks_like_curl(values.get("url", "")):
        return _import_curl(values)
    if action == "schema":
        return _schema_from_last_run(values)
    if action in ("allow", "allow-subdomains"):
        try:
            port = form.get("allow_port", type=int)
            site = site_permissions.allow_site(
                form.get("allow_host", ""), port, include_subdomains=action == "allow-subdomains"
            )
        except AppError as exc:
            return _render(values, errors={GENERAL: exc.message})
        flash(f"{site.label} is now allowed and remembered. Manage it in Settings.", "success")
    if action == "save":
        return _save(values)
    if action == "ai-draft":
        return _ai_draft(values)
    return _run(values)


# --------------------------------------------------------------------------
# Actions
# --------------------------------------------------------------------------


def apply_preset(values: dict[str, str], name: str) -> dict[str, str]:
    preset = PRESETS.get(name)
    if preset is None:
        return values
    updated = {key: value for key, value in values.items() if key not in CHECK_FLAGS}
    updated.update({"repeat": "1", "follow_redirects": "on", "preset": name})
    updated.update(preset["values"])
    return updated


def _run(values: dict[str, str]):
    payload, secrets, errors = build_payload(values)
    environment = None
    if not errors:
        try:
            environment = _environment(values)
            validate_test_case(
                payload,
                max_timeout=current_app.config["MAX_TIMEOUT_SECONDS"],
                default_timeout=current_app.config["DEFAULT_TIMEOUT_SECONDS"],
            )
        except AppError as exc:
            errors = map_errors(exc, FIELD_MAP) or {GENERAL: exc.message}
    if errors:
        return _render(values, errors=errors)
    repeat = int(values.get("repeat") or 1) if (values.get("repeat") or "1").isdigit() else 1
    coordinator = RunCoordinator(current_app.config, extra_secrets=secrets)
    try:
        run = coordinator.run_definition(payload, environment, trigger="dashboard", repeat=min(repeat, MAX_REPEAT))
    except AppError as exc:
        return _render(values, errors={GENERAL: exc.message})
    values["last_run_id"] = str(run.id)
    return _render(values, run=run)


def _save(values: dict[str, str]):
    payload, secrets, errors = build_payload(values, include_auth=False)
    payload["name"] = values.get("save_name", "").strip() or payload["name"]
    if errors:
        return _render(values, errors=errors)
    try:
        case = service.create_test_case(payload)
    except AppError as exc:
        return _render(values, errors=map_errors(exc, FIELD_MAP) or {GENERAL: exc.message})
    message = f"Saved as test case '{case.name}'."
    if secrets:
        message += (
            " The one-time credentials were not saved: put the value in .env as APITF_SECRET_..., reference it"
            " from an environment and use {{name}} in a header."
        )
    flash(message, "success")
    return redirect(url_for(".test_case_detail", case_id=case.id))


def _ai_draft(values: dict[str, str]):
    """Let the local model fill the checklist from a sentence (and the last response, if any)."""
    sample = None
    run_id = values.get("last_run_id", "")
    if run_id.isdigit():
        try:
            run = history.get_run(int(run_id))
            sample = run.results[0].response_snapshot if run.results else None
        except AppError:
            sample = None
    try:
        draft = ai_assistant.draft_checks(values.get("ai_description", ""), current_app.config, sample)
    except AppError as exc:
        return _render(values, errors={"ai_description": exc.message})
    note = draft.pop("ai_note", "")
    if not any(key in draft for key in CHECK_FLAGS):
        return _render(
            values, errors={"ai_description": "No checks found in that description; try being more specific"}
        )
    updated = {key: value for key, value in values.items() if key not in CHECK_FLAGS}
    updated.update(draft, preset="")
    message = "The AI suggested the checks below" + (f": {note}" if note else ".")
    return _render(updated, notices=[message + " Review them, then press Run - nothing has been sent yet."])


def _import_curl(values: dict[str, str]):
    try:
        imported = parse_curl(values["url"])
    except CurlImportError as exc:
        return _render(values, errors={"url": str(exc)})
    values.update(
        {
            "method": imported.method if imported.method in ("GET", "POST", "PUT", "PATCH", "DELETE") else "GET",
            "url": imported.url,
            "headers": format_lines(imported.headers, ":"),
            "query_params": format_lines(imported.query_params, "="),
        }
    )
    if imported.body is None:
        values.update(body_mode="none", body="")
    else:
        parsed, error = parse_json(imported.body)
        values.update(body_mode="text" if error else "json", body=imported.body)
    if imported.basic_user is not None:
        values.update(auth_type="basic", auth_user=imported.basic_user, auth_password=imported.basic_password or "")
    if imported.timeout_seconds:
        values["timeout_seconds"] = f"{imported.timeout_seconds:g}"
    if imported.method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        imported.warnings.append(f"Method {imported.method} is not supported; GET was selected instead")
    notices = ["Imported from cURL. Review the request below, then press Run."] + imported.warnings
    return _render(values, notices=notices)


def _schema_from_last_run(values: dict[str, str]):
    run_id = values.get("last_run_id", "")
    sample = None
    if run_id.isdigit():
        try:
            run = history.get_run(int(run_id))
        except AppError:
            run = None
        result = run.results[0] if run and run.results else None
        response = result.response_snapshot if result else None
        if response and response.get("body_is_json") and not response.get("body_truncated"):
            try:
                sample = json.loads(response["body"])
            except (TypeError, ValueError):
                sample = None
    if sample is None:
        return _render(values, errors={"json_schema": "Run the request first; a complete JSON response is needed."})
    values.update(check_schema="on", json_schema=json.dumps(infer_schema(sample), indent=2))
    return _render(values, notices=["Schema generated from the last response. Review it, then press Run."])


# --------------------------------------------------------------------------
# Form -> test definition
# --------------------------------------------------------------------------


def build_payload(values: dict[str, str], *, include_auth: bool = True) -> tuple[dict[str, Any], list[str], dict]:
    """Turn the Quick test form into a test definition, one-time secrets and field errors."""
    errors: dict[str, str] = {}
    method = (values.get("method") or "GET").upper()
    url = (values.get("url") or "").strip()
    if url and "://" not in url and not url.startswith("{{"):
        url = "https://" + url  # "google.com" means https://google.com
        values["url"] = url
    headers, error = parse_lines(values.get("headers", ""), ":")
    if error:
        errors["headers"] = error
    query, error = parse_lines(values.get("query_params", ""), "=", repeatable=True)
    if error:
        errors["query_params"] = error
    body: Any = None
    if values.get("body_mode") == "json":
        body, error = parse_json(values.get("body", ""))
        if error or not values.get("body", "").strip():
            errors["body"] = error or "Enter a JSON body or choose 'No body'"
    elif values.get("body_mode") == "text":
        body = values.get("body", "")

    secrets: list[str] = []
    auth = values.get("auth_type", "none")
    if include_auth or auth != "none":
        if auth == "bearer" and values.get("auth_token", "").strip():
            token = values["auth_token"].strip()
            secrets.append(token)
            if include_auth:
                headers["Authorization"] = f"Bearer {token}"
        elif auth == "basic" and values.get("auth_user"):
            pair = f"{values['auth_user']}:{values.get('auth_password', '')}"
            encoded = base64.b64encode(pair.encode()).decode()
            secrets += [value for value in (values.get("auth_password", ""), encoded) if value]
            if include_auth:
                headers["Authorization"] = f"Basic {encoded}"
        elif auth == "header" and values.get("auth_header_value", "").strip():
            secrets.append(values["auth_header_value"].strip())
            if include_auth:
                headers[values.get("auth_header_name", "").strip() or "X-API-Key"] = values["auth_header_value"].strip()

    expected: dict[str, Any] = {}
    on = lambda name: values.get(name) == "on"  # noqa: E731
    if on("check_status"):
        rules = parse_status_rules(values.get("status", ""))
        if rules is None:
            errors["status"] = "Enter a status such as 200, 2xx, or several like 200, 404"
        else:
            expected["status_code"] = rules[0] if len(rules) == 1 else rules
    if on("check_time"):
        try:
            expected["response_time_ms"] = float(values.get("time_ms", ""))
        except ValueError:
            errors["time_ms"] = "Enter a number of milliseconds, e.g. 1000"
    header_rules: dict[str, Any] = {}
    if on("check_security"):
        header_rules.update({name: {"exists": True} for name in SECURITY_HEADERS})
    if on("check_json"):
        header_rules["Content-Type"] = {"contains": "json"}
    if on("check_header"):
        name = values.get("header_name", "").strip()
        if not name:
            errors["header_name"] = "Enter a header name, e.g. Location"
        else:
            header_rules[name] = (
                {"contains": values.get("header_contains", "")} if values.get("header_contains") else {"exists": True}
            )
    if header_rules:
        expected["headers"] = header_rules
    body_text: dict[str, str] = {}
    if on("check_contains"):
        if not values.get("contains_text"):
            errors["contains_text"] = "Enter the text the response must contain"
        body_text["contains"] = values.get("contains_text", "")
    if on("check_not_contains"):
        if not values.get("not_contains_text"):
            errors["not_contains_text"] = "Enter the text the response must not contain"
        body_text["not_contains"] = values.get("not_contains_text", "")
    if body_text:
        expected["body_text"] = body_text
    if on("check_fields"):
        fields, error = parse_json(values.get("body_fields", ""), expect=dict, label="field checks")
        if error or not fields:
            errors["body_fields"] = error or 'Enter JSON such as {"id": 1, "price": {"gt": 0}}'
        else:
            expected["body_fields"] = fields
    if on("check_schema") and values.get("json_schema", "").strip():
        # An empty schema is skipped: "Generate from response" fills it after a first run.
        schema, error = parse_json(values.get("json_schema", ""), expect=(dict, bool), label="JSON Schema")
        if error:
            errors["json_schema"] = error
        else:
            expected["json_schema"] = schema
    if not expected and not errors:
        errors["checks"] = "Choose at least one thing to check (or pick a preset)"

    host = urlsplit(url).hostname or url
    payload = {
        "name": f"Quick test: {method} {host}{urlsplit(url).path or ''}"[:200],
        "method": method,
        "url": url,
        "headers": headers,
        "query_params": query,
        "body": body,
        "follow_redirects": values.get("follow_redirects") == "on",
        "expected": expected,
    }
    timeout = values.get("timeout_seconds", "").strip()
    if timeout:
        try:
            payload["timeout_seconds"] = float(timeout)
        except ValueError:
            errors["timeout_seconds"] = "Enter a number of seconds, e.g. 10"
    return payload, secrets, errors


def _environment(values: dict[str, str]):
    environment_id = values.get("environment_id", "")
    return service.get_environment(int(environment_id)) if environment_id.isdigit() else None


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def _render(values: dict[str, str], *, run=None, errors: dict | None = None, notices: list[str] | None = None):
    result = run.results[0] if run and run.results else None
    blocked = (result.request_snapshot or {}).get("blocked_destination") if result else None
    local_block = None
    if result and result.status == "error" and result.error_code == "BLOCKED_DESTINATION":
        host = (urlsplit(values.get("url", "")).hostname or "").lower()
        if host in LOCAL_HOSTNAMES:
            local_block = urlsplit(values.get("url", "")).port or 80
    return render_template(
        "quick_test.html",
        values=values,
        errors=errors or {},
        notices=notices or [],
        run=run,
        result=result,
        blocked=blocked,
        local_block=local_block,
        timing=_timing(run),
        presets=PRESETS,
        repeat_choices=REPEAT_CHOICES,
        security_headers=SECURITY_HEADERS,
        environments=service.list_environments(),
        recent=history.query_runs(kind="adhoc", limit=6).items,
        curl=_as_curl(result),
    ), (422 if errors else 200)


def _timing(run) -> dict[str, float] | None:
    if not run or len(run.results) < 2:
        return None
    times = sorted(r.response_time_ms for r in run.results if r.response_time_ms is not None)
    if not times:
        return None
    return {
        "count": len(times),
        "min": times[0],
        "avg": statistics.fmean(times),
        "max": times[-1],
        "passed": sum(1 for r in run.results if r.status == "passed"),
    }


def _as_curl(result) -> str | None:
    """The request as a cURL command (from the stored, already redacted snapshot)."""
    snapshot = (result.request_snapshot or {}) if result else {}
    if not snapshot.get("url"):
        return None
    parts = ["curl"]
    if snapshot.get("method", "GET") != "GET":
        parts += ["-X", snapshot["method"]]
    for name, value in (snapshot.get("headers") or {}).items():
        parts += ["-H", f"{name}: {value}"]
    body = snapshot.get("body")
    if body is not None:
        parts += ["--data-raw", body if isinstance(body, str) else json.dumps(body)]
    if snapshot.get("follow_redirects"):
        parts.append("-L")
    parts.append(snapshot["url"])
    return " ".join(shlex.quote(part) for part in parts)
