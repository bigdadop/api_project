"""Run coordinator: executes test cases and records their results.

For every test case in a run:

1. re-validate the definition (limits may have changed since it was saved);
2. resolve ``{{placeholders}}`` from the environment's variables and secrets;
3. send the request through the executor, which applies the target policy,
   timeouts, redirect rules and size limits;
4. run the validators against the captured response;
5. redact secrets from everything and store a ``TestResult``.

When all tests have finished the run summary is saved and the JSON and HTML
reports are written. Runs are synchronous; the coordinator is the seam where a
background job queue could be introduced later.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import update

from ..errors import AppError, ValidationError
from ..extensions import db
from ..models import Environment, TestCase, TestResult, TestRun, TestSuite, utcnow
from .definitions import validate_test_case
from .http_executor import ExecutionError, ExecutionLimits, HttpRequestSpec, HttpResponse, RequestExecutor
from .redaction import REDACTED, Redactor
from .reports import write_reports
from .secret_store import known_secret_values, lookup_secrets
from .site_permissions import build_policy
from .substitution import SubstitutionError, VariableContext, substitute, substitute_text
from .validators import PathSyntaxError, ValidationOutcome, parse_path, run_validations

logger = logging.getLogger(__name__)

_LINE_BREAK = re.compile(r"[\r\n\x00]")


@dataclass
class CaseDefinition:
    """A test definition snapshot taken when the run starts."""

    test_case_id: int | None
    definition: dict[str, Any]

    @property
    def name(self) -> str:
        return self.definition["name"]


MAX_REPEAT = 10  # most times one ad-hoc request may be repeated (speed tests)


class RunCoordinator:
    def __init__(self, config: Mapping[str, Any], *, extra_secrets: Iterable[str] = ()) -> None:
        """``extra_secrets`` are one-time values (e.g. a token typed into Quick test) that
        must be redacted like configured secrets, wherever they appear."""
        self.config = config
        # .env allowlist + websites and local ports the user allowed in the dashboard
        self.policy = build_policy(config)
        self.executor = RequestExecutor(self.policy, ExecutionLimits.from_config(config))
        secrets = [*known_secret_values(), *(value for value in extra_secrets if value)]
        self.redactor = Redactor(secrets, config["EXTRA_REDACT_KEYS"])

    # -- public API ----------------------------------------------------------

    def run_suite(self, suite: TestSuite, environment: Environment | None, trigger: str) -> TestRun:
        cases = [CaseDefinition(case.id, case.definition()) for case in suite.test_cases]
        if not cases:
            raise ValidationError(f"Suite '{suite.name}' has no test cases to run", code="EMPTY_SUITE")
        environment = environment or suite.environment
        return self._execute("suite", suite.name, cases, environment, trigger, suite_id=suite.id)

    def run_test_case(self, case: TestCase, environment: Environment | None, trigger: str) -> TestRun:
        cases = [CaseDefinition(case.id, case.definition())]
        return self._execute("test_case", case.name, cases, environment, trigger, test_case_id=case.id)

    def run_definition(
        self, definition: dict[str, Any], environment: Environment | None, trigger: str, *, repeat: int = 1
    ) -> TestRun:
        """Run an ad-hoc (unsaved) test definition, optionally several times in a row."""
        if not 1 <= repeat <= MAX_REPEAT:
            raise ValidationError(f"Repeat must be between 1 and {MAX_REPEAT}", code="INVALID_REPEAT")
        cases = [CaseDefinition(None, definition) for _ in range(repeat)]
        return self._execute("adhoc", definition["name"], cases, environment, trigger)

    # -- orchestration -------------------------------------------------------

    def _execute(
        self,
        kind: str,
        target_name: str,
        cases: list[CaseDefinition],
        environment: Environment | None,
        trigger: str,
        *,
        suite_id: int | None = None,
        test_case_id: int | None = None,
    ) -> TestRun:
        run = TestRun(
            kind=kind,
            target_name=target_name,
            suite_id=suite_id,
            test_case_id=test_case_id,
            environment_id=environment.id if environment else None,
            environment_name=environment.name if environment else None,
            trigger=trigger,
            status="running",
            total=len(cases),
            started_at=utcnow(),
        )
        db.session.add(run)
        db.session.commit()
        logger.info(
            "Run #%s started: %s '%s' with %d test(s), environment: %s",
            run.id,
            kind.replace("_", " "),
            target_name,
            len(cases),
            run.environment_name or "none",
        )
        started = time.perf_counter()
        try:
            for position, case in enumerate(cases, start=1):
                result = self._run_case(case, environment, position)
                run.results.append(result)
                db.session.commit()  # persist progress after every test
                logger.info(
                    "Run #%s [%d/%d] %s %s -> %s: %s",
                    run.id,
                    position,
                    len(cases),
                    result.method,
                    result.url,
                    result.status.upper(),
                    result.summary,
                )
            self._finish(run, started)
        except Exception:
            logger.exception("Run #%s aborted by an internal error", run.id)
            db.session.rollback()
            run = db.session.get(TestRun, run.id)
            assert run is not None
            run.error_message = "The run stopped because of an internal error; see the server log."
            self._finish(run, started, status="error")
        try:
            write_reports(run)
        except Exception:  # the run is already saved; reports are regenerated on demand
            logger.exception("Could not write report files for run #%s", run.id)
        logger.info(
            "Run #%s finished: %s (%d passed, %d failed, %d errors) in %.0f ms",
            run.id,
            run.status.upper(),
            run.passed,
            run.failed,
            run.errors,
            run.duration_ms or 0,
        )
        return run

    def _finish(self, run: TestRun, started: float, status: str | None = None) -> None:
        results = run.results
        run.passed = sum(1 for r in results if r.status == "passed")
        run.failed = sum(1 for r in results if r.status == "failed")
        run.errors = sum(1 for r in results if r.status == "error")
        run.total = max(run.total, len(results))
        if status is None:
            status = "passed" if results and run.passed == len(results) else "failed"
        run.status = status
        run.finished_at = utcnow()
        run.duration_ms = round((time.perf_counter() - started) * 1000, 2)
        db.session.commit()

    # -- one test case -------------------------------------------------------

    def _run_case(self, case: CaseDefinition, environment: Environment | None, position: int) -> TestResult:
        redactor = self.redactor
        started = time.perf_counter()
        definition = case.definition
        result = TestResult(
            position=position,
            test_case_id=case.test_case_id,
            test_case_name=case.name,
            method=definition.get("method", "GET"),
            url=redactor.text(definition.get("url", "")),
            status="error",
            validations=[],
            request_snapshot={},
            started_at=utcnow(),
        )
        try:
            # 1. Validate the definition against the current configuration.
            definition = validate_test_case(
                definition,
                max_timeout=self.config["MAX_TIMEOUT_SECONDS"],
                default_timeout=self.config["DEFAULT_TIMEOUT_SECONDS"],
            )
            # 2. Resolve environment variables and secrets.
            spec = build_request_spec(definition, build_context(environment))
            result.url = redactor.url(_safe_full_url(spec))
            result.request_snapshot = request_snapshot(spec, redactor)
            # 3. Policy check + HTTP request (redirects, timeouts and size limits included).
            response = self.executor.execute(spec)
            result.status_code = response.status_code
            result.response_time_ms = response.elapsed_ms
            result.response_snapshot = response_snapshot(response, redactor, self.config["STORED_BODY_LIMIT"])
            # 4. Validate the captured response.
            outcomes = run_validations(definition["expected"], response)
            result.validations = [redact_outcome(outcome, redactor) for outcome in outcomes]
            failures = [check for check in result.validations if not check["passed"]]
            result.status = "failed" if failures else "passed"
            result.summary = _summary(len(outcomes), failures)
        except AppError as exc:  # invalid definition
            result.error_code = exc.code
            result.summary = redactor.text(exc.message)
        except (SubstitutionError, ExecutionError) as exc:
            result.error_code = getattr(exc, "code", "ERROR")
            result.summary = redactor.text(str(exc))
            blocked = getattr(exc, "blocked", None)
            if blocked:
                # Which site still needs the user's permission (also after a redirect).
                result.request_snapshot = {
                    **(result.request_snapshot or {}),
                    "blocked_destination": {**blocked, "url": redactor.url(blocked["url"])},
                }
        except Exception:  # one broken test must not abort the rest of the suite
            logger.exception("Unexpected error while running test '%s'", case.name)
            result.status = "error"
            result.error_code = "INTERNAL_ERROR"
            result.summary = "Unexpected internal error while running this test; see the server log"
        result.duration_ms = round((time.perf_counter() - started) * 1000, 2)
        return result


# --------------------------------------------------------------------------
# Building requests
# --------------------------------------------------------------------------


def build_context(environment: Environment | None) -> VariableContext:
    """Variables available to a run: ``base_url``, plain variables and secrets."""
    if environment is None:
        return VariableContext()
    variables = dict(environment.variables or {})
    if environment.base_url:
        variables["base_url"] = environment.base_url
    secret_refs = dict(environment.secret_refs or {})
    return VariableContext(
        variables=variables,
        secrets=lookup_secrets(secret_refs),
        secret_refs=secret_refs,
        environment_name=environment.name,
    )


def build_request_spec(definition: Mapping[str, Any], context: VariableContext) -> HttpRequestSpec:
    headers = {name: substitute_text(value, context) for name, value in definition["headers"].items()}
    for name, value in headers.items():
        if _LINE_BREAK.search(value):
            raise SubstitutionError(f"Header '{name}' contains a line break after substitution")
    return HttpRequestSpec(
        method=definition["method"],
        url=substitute_text(definition["url"], context),
        headers=headers,
        query_params=substitute(definition["query_params"], context),
        body=substitute(definition["body"], context),
        timeout_seconds=definition["timeout_seconds"],
        follow_redirects=definition["follow_redirects"],
    )


def _safe_full_url(spec: HttpRequestSpec) -> str:
    try:
        return spec.full_url()
    except ExecutionError:
        return spec.url


# --------------------------------------------------------------------------
# Safe snapshots for history and reports
# --------------------------------------------------------------------------


def request_snapshot(spec: HttpRequestSpec, redactor: Redactor) -> dict[str, Any]:
    if spec.body is None:
        body: Any = None
    elif isinstance(spec.body, str):
        body = redactor.text(spec.body)
    else:
        body = redactor.json(spec.body)
    return {
        "method": spec.method,
        "url": redactor.url(_safe_full_url(spec)),
        "headers": redactor.headers(spec.headers),
        "body": body,
        "timeout_seconds": spec.timeout_seconds,
        "follow_redirects": spec.follow_redirects,
    }


def response_snapshot(response: HttpResponse, redactor: Redactor, body_limit: int) -> dict[str, Any]:
    if response.is_json:
        body: str | None = json.dumps(redactor.json(response.json), indent=2, ensure_ascii=False)
    elif response.is_text:
        body = redactor.text(response.text)
    else:
        body = None
    truncated = body is not None and len(body) > body_limit
    return {
        "status_code": response.status_code,
        "reason": response.reason,
        "headers": [list(pair) for pair in redactor.headers(response.headers)],
        "content_type": response.content_type,
        "size_bytes": response.size_bytes,
        "body": body[:body_limit] if body is not None else None,
        "body_truncated": truncated,
        "body_is_json": response.is_json,
        "binary": not response.is_text,
        "elapsed_ms": response.elapsed_ms,
        "final_url": redactor.url(response.url),
        "redirects": [
            {"status_code": hop.status_code, "url": redactor.url(hop.url), "location": redactor.url(hop.location)}
            for hop in response.redirects
        ],
    }


def redact_outcome(outcome: ValidationOutcome, redactor: Redactor) -> dict[str, Any]:
    """Serialize a validation outcome without leaking sensitive values."""
    data = outcome.to_dict()
    data["expected"] = redactor.json(data["expected"])
    if outcome.check in ("header", "body_field") and redactor.is_sensitive_key(_last_segment(outcome)):
        if data["actual"] is not None and not isinstance(data["actual"], bool):
            data["actual"] = REDACTED
        verdict = "passed" if outcome.passed else "failed"
        label = "Header" if outcome.check == "header" else "Field"
        data["message"] = f"{label} '{outcome.target}' check {verdict} (values redacted)"
    else:
        data["actual"] = redactor.json(data["actual"])
        data["message"] = redactor.text(data["message"])
    return data


def _last_segment(outcome: ValidationOutcome) -> str:
    target = outcome.target or ""
    if outcome.check != "body_field":
        return target
    try:
        tokens = [token for token in parse_path(target) if isinstance(token, str)]
    except PathSyntaxError:
        return target
    return tokens[-1] if tokens else ""


def _summary(total_checks: int, failures: list[dict[str, Any]]) -> str:
    if not failures:
        return f"All {total_checks} check(s) passed"
    shown = "; ".join(check["message"] for check in failures[:2])
    more = f" (+{len(failures) - 2} more)" if len(failures) > 2 else ""
    return f"{len(failures)} of {total_checks} check(s) failed: {shown}{more}"


def mark_interrupted_runs() -> int:
    """Mark runs left in 'running' state by a previous process as errors."""
    result = db.session.execute(
        update(TestRun)
        .where(TestRun.status == "running")
        .values(
            status="error",
            error_message="Interrupted: the server stopped before the run finished",
            finished_at=utcnow(),
        )
    )
    db.session.commit()
    return result.rowcount or 0
