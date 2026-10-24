"""Test case pages: list, create, edit, detail, delete."""

from __future__ import annotations

from flask import flash, redirect, render_template, request, url_for

from ...errors import AppError
from ...services import history
from ...services import test_management as service
from ...services.http_executor import ALLOWED_METHODS
from . import dashboard_bp, forms


@dashboard_bp.get("/test-cases")
def test_case_list():
    filters = {
        "q": request.args.get("q", "").strip(),
        "tag": request.args.get("tag", "").strip(),
        "method": request.args.get("method", "").strip().upper(),
    }
    cases = service.list_test_cases(
        search=filters["q"] or None, tag=filters["tag"] or None, method=filters["method"] or None
    )
    return render_template(
        "test_cases/list.html",
        cases=cases,
        filters=filters,
        filtered=any(filters.values()),
        tags=service.all_tags(),
        methods=ALLOWED_METHODS,
    )


@dashboard_bp.route("/test-cases/new", methods=["GET", "POST"])
def test_case_new():
    if request.method == "POST":
        payload, errors = forms.test_case_payload(request.form)
        if not errors:
            try:
                case = service.create_test_case(payload)
            except AppError as exc:
                errors = forms.map_errors(exc, forms.TEST_CASE_FIELDS)
            else:
                flash(f"Test case '{case.name}' created.", "success")
                return redirect(url_for(".test_case_detail", case_id=case.id))
        return _render_form(request.form, errors, case=None), 422
    source_id = request.args.get("copy", type=int)
    source = service.get_test_case(source_id) if source_id else None
    return _render_form(forms.test_case_values(source, copy=True), {}, case=None)


@dashboard_bp.get("/test-cases/<int:case_id>")
def test_case_detail(case_id: int):
    case = service.get_test_case(case_id)
    return render_template(
        "test_cases/detail.html",
        case=case,
        results=history.recent_results_for_case(case_id),
        environments=service.list_environments(),
    )


@dashboard_bp.route("/test-cases/<int:case_id>/edit", methods=["GET", "POST"])
def test_case_edit(case_id: int):
    case = service.get_test_case(case_id)
    if request.method == "POST":
        payload, errors = forms.test_case_payload(request.form)
        if not errors:
            try:
                case = service.update_test_case(case_id, payload)
            except AppError as exc:
                errors = forms.map_errors(exc, forms.TEST_CASE_FIELDS)
            else:
                flash(f"Test case '{case.name}' saved.", "success")
                return redirect(url_for(".test_case_detail", case_id=case.id))
        return _render_form(request.form, errors, case=case), 422
    return _render_form(forms.test_case_values(case), {}, case=case)


@dashboard_bp.post("/test-cases/<int:case_id>/delete")
def test_case_delete(case_id: int):
    name = service.get_test_case(case_id).name
    service.delete_test_case(case_id)
    flash(f"Test case '{name}' deleted. Its past results remain in the run history.", "success")
    return redirect(url_for(".test_case_list"))


def _render_form(values, errors, case):
    return render_template("test_cases/form.html", values=values, errors=errors, case=case, methods=ALLOWED_METHODS)
