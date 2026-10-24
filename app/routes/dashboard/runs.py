"""Run tests, run history, run details and reports pages."""

from __future__ import annotations

from flask import current_app, flash, redirect, render_template, request, url_for

from ...errors import AppError
from ...models import RUN_KINDS, RUN_STATUSES
from ...services import history
from ...services import test_management as service
from ...services.runner import RunCoordinator
from . import dashboard_bp

PER_PAGE = 15


@dashboard_bp.get("/run")
def run_page():
    environments = service.list_environments()
    return render_template(
        "runs/new.html",
        test_cases=service.list_test_cases(),
        suites=service.list_suites(),
        environments=environments,
        selected_case=request.args.get("test_case_id", type=int),
        selected_suite=request.args.get("suite_id", type=int),
        selected_environment=request.args.get("environment_id", type=int)
        or (environments[0].id if environments else None),
    )


@dashboard_bp.post("/run")
def start_run():
    target = request.form.get("target")
    environment_id = request.form.get("environment_id", type=int)
    try:
        environment = service.get_environment(environment_id) if environment_id else None
        coordinator = RunCoordinator(current_app.config)
        if target == "suite":
            suite_id = request.form.get("suite_id", type=int)
            if not suite_id:
                raise AppError("Choose a suite to run")
            run = coordinator.run_suite(service.get_suite(suite_id), environment, trigger="dashboard")
        elif target == "test_case":
            case_id = request.form.get("test_case_id", type=int)
            if not case_id:
                raise AppError("Choose a test case to run")
            run = coordinator.run_test_case(service.get_test_case(case_id), environment, trigger="dashboard")
        else:
            raise AppError("Unknown run target")
    except AppError as exc:
        flash(exc.message, "error")
        # Back to the run page with the same selection (never to the Referer header).
        return redirect(
            url_for(
                ".run_page",
                suite_id=request.form.get("suite_id", type=int),
                test_case_id=request.form.get("test_case_id", type=int),
                environment_id=environment_id,
            )
        )
    category = {"passed": "success", "failed": "warning"}.get(run.status, "error")
    flash(
        f"Run #{run.id} finished: {run.passed} passed, {run.failed} failed, {run.errors} error(s).",
        category,
    )
    return redirect(url_for(".run_detail", run_id=run.id))


@dashboard_bp.get("/runs")
def run_history():
    filters = {
        "status": request.args.get("status") if request.args.get("status") in RUN_STATUSES else "",
        "kind": request.args.get("kind") if request.args.get("kind") in RUN_KINDS else "",
        "suite_id": request.args.get("suite_id", type=int),
    }
    page_number = max(1, request.args.get("page", 1, type=int))
    page = history.query_runs(
        status=filters["status"] or None,
        kind=filters["kind"] or None,
        suite_id=filters["suite_id"],
        limit=PER_PAGE,
        offset=(page_number - 1) * PER_PAGE,
    )
    return render_template(
        "runs/list.html",
        page=page,
        filters=filters,
        filtered=any(filters.values()),
        suites=service.list_suites(),
        statuses=RUN_STATUSES,
        kinds=RUN_KINDS,
    )


@dashboard_bp.get("/runs/<int:run_id>")
def run_detail(run_id: int):
    return render_template("runs/detail.html", run=history.get_run(run_id))


@dashboard_bp.get("/reports")
def reports_page():
    page_number = max(1, request.args.get("page", 1, type=int))
    page = history.query_runs(limit=PER_PAGE, offset=(page_number - 1) * PER_PAGE)
    return render_template("reports/list.html", page=page, reports_dir=current_app.config["REPORTS_DIR"])
