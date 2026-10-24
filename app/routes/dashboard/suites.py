"""Suite pages: list, create, edit, detail, delete."""

from __future__ import annotations

from flask import flash, redirect, render_template, request, url_for

from ...errors import AppError
from ...services import history
from ...services import test_management as service
from . import dashboard_bp, forms


@dashboard_bp.get("/suites")
def suite_list():
    suites = service.list_suites()
    last_runs = {suite.id: next(iter(history.query_runs(suite_id=suite.id, limit=1).items), None) for suite in suites}
    return render_template("suites/list.html", suites=suites, last_runs=last_runs)


@dashboard_bp.route("/suites/new", methods=["GET", "POST"])
def suite_new():
    if request.method == "POST":
        payload, errors = forms.suite_payload(request.form)
        if not errors:
            try:
                suite = service.create_suite(payload)
            except AppError as exc:
                errors = forms.map_errors(exc, forms.SUITE_FIELDS)
            else:
                flash(f"Suite '{suite.name}' created with {len(suite.links)} test case(s).", "success")
                return redirect(url_for(".suite_detail", suite_id=suite.id))
        return _render_form(payload, errors, suite=None), 422
    return _render_form({"name": "", "description": "", "environment_id": None, "test_case_ids": []}, {}, suite=None)


@dashboard_bp.get("/suites/<int:suite_id>")
def suite_detail(suite_id: int):
    suite = service.get_suite(suite_id)
    return render_template(
        "suites/detail.html",
        suite=suite,
        runs=history.query_runs(suite_id=suite_id, limit=10).items,
        environments=service.list_environments(),
    )


@dashboard_bp.route("/suites/<int:suite_id>/edit", methods=["GET", "POST"])
def suite_edit(suite_id: int):
    suite = service.get_suite(suite_id)
    if request.method == "POST":
        payload, errors = forms.suite_payload(request.form)
        if not errors:
            try:
                suite = service.update_suite(suite_id, payload)
            except AppError as exc:
                errors = forms.map_errors(exc, forms.SUITE_FIELDS)
            else:
                flash(f"Suite '{suite.name}' saved.", "success")
                return redirect(url_for(".suite_detail", suite_id=suite.id))
        return _render_form(payload, errors, suite=suite), 422
    values = {
        "name": suite.name,
        "description": suite.description or "",
        "environment_id": suite.environment_id,
        "test_case_ids": [link.test_case_id for link in suite.links],
    }
    return _render_form(values, {}, suite=suite)


@dashboard_bp.post("/suites/<int:suite_id>/delete")
def suite_delete(suite_id: int):
    name = service.get_suite(suite_id).name
    service.delete_suite(suite_id)
    flash(f"Suite '{name}' deleted. Its test cases and run history were kept.", "success")
    return redirect(url_for(".suite_list"))


def _render_form(values, errors, suite):
    selected = list(values["test_case_ids"])
    all_cases = service.list_test_cases()
    by_id = {case.id: case for case in all_cases}
    # Selected cases first, in suite order, then everything else by name.
    ordered = [by_id[case_id] for case_id in selected if case_id in by_id]
    ordered += [case for case in all_cases if case.id not in selected]
    return render_template(
        "suites/form.html",
        values=values,
        errors=errors,
        suite=suite,
        cases=ordered,
        selected=set(selected),
        environments=service.list_environments(),
    )
