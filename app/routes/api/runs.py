"""Run endpoints: execute a suite, a saved test case or an ad-hoc definition."""

from __future__ import annotations

from flask import current_app, jsonify, request, url_for

from ...errors import AppError, NotFoundError, ValidationError
from ...models import RUN_KINDS, RUN_STATUSES
from ...services import history
from ...services import test_management as service
from ...services.definitions import validate_run_request
from ...services.runner import RunCoordinator
from . import api_bp, int_arg, json_payload


@api_bp.post("/runs")
def create_run():
    config = current_app.config
    data = validate_run_request(
        json_payload(),
        max_timeout=config["MAX_TIMEOUT_SECONDS"],
        default_timeout=config["DEFAULT_TIMEOUT_SECONDS"],
    )
    try:
        environment = service.get_environment(data["environment_id"]) if data["environment_id"] else None
        suite = service.get_suite(data["suite_id"]) if data["suite_id"] else None
        case = service.get_test_case(data["test_case_id"]) if data["test_case_id"] else None
    except NotFoundError as exc:  # the URL exists; the referenced record does not
        raise ValidationError(exc.message, code="INVALID_RUN_REQUEST") from None

    coordinator = RunCoordinator(config)
    if suite is not None:
        run = coordinator.run_suite(suite, environment, trigger="api")
    elif case is not None:
        run = coordinator.run_test_case(case, environment, trigger="api")
    else:
        run = coordinator.run_definition(data["test_case"], environment, trigger="api")
    return jsonify(run.to_dict()), 201, {"Location": url_for("api.get_run", run_id=run.id)}


@api_bp.get("/runs")
def list_runs():
    status = request.args.get("status") or None
    kind = request.args.get("kind") or None
    if status and status not in RUN_STATUSES:
        raise AppError(f"status must be one of {', '.join(RUN_STATUSES)}", code="INVALID_QUERY")
    if kind and kind not in RUN_KINDS:
        raise AppError(f"kind must be one of {', '.join(RUN_KINDS)}", code="INVALID_QUERY")
    page = history.query_runs(
        status=status,
        kind=kind,
        suite_id=int_arg("suite_id", 0, 0, 2**31) or None,
        limit=int_arg("limit", 20, 1, 100),
        offset=int_arg("offset", 0, 0, 2**31),
    )
    return jsonify(
        {
            "items": [run.summary_dict() for run in page.items],
            "total": page.total,
            "limit": page.limit,
            "offset": page.offset,
        }
    )


@api_bp.get("/runs/<int:run_id>")
def get_run(run_id: int):
    return jsonify(history.get_run(run_id).to_dict())
