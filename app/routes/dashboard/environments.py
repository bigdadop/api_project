"""Environment pages: list, create, edit, delete."""

from __future__ import annotations

from flask import flash, redirect, render_template, request, url_for

from ...errors import AppError
from ...services import test_management as service
from ...services.secret_store import secret_status
from . import dashboard_bp, forms


@dashboard_bp.get("/environments")
def environment_list():
    environments = service.list_environments()
    statuses = {env.id: secret_status(env.secret_refs or {}) for env in environments}
    return render_template("environments/list.html", environments=environments, statuses=statuses)


@dashboard_bp.route("/environments/new", methods=["GET", "POST"])
def environment_new():
    if request.method == "POST":
        payload, errors = forms.environment_payload(request.form)
        if not errors:
            try:
                environment = service.create_environment(payload)
            except AppError as exc:
                errors = forms.map_errors(exc, forms.ENVIRONMENT_FIELDS)
            else:
                flash(f"Environment '{environment.name}' created.", "success")
                return redirect(url_for(".environment_list"))
        return render_template("environments/form.html", values=request.form, errors=errors, environment=None), 422
    return render_template("environments/form.html", values=forms.environment_values(None), errors={}, environment=None)


@dashboard_bp.route("/environments/<int:environment_id>/edit", methods=["GET", "POST"])
def environment_edit(environment_id: int):
    environment = service.get_environment(environment_id)
    if request.method == "POST":
        payload, errors = forms.environment_payload(request.form)
        if not errors:
            try:
                environment = service.update_environment(environment_id, payload)
            except AppError as exc:
                errors = forms.map_errors(exc, forms.ENVIRONMENT_FIELDS)
            else:
                flash(f"Environment '{environment.name}' saved.", "success")
                return redirect(url_for(".environment_list"))
        return render_template(
            "environments/form.html", values=request.form, errors=errors, environment=environment
        ), 422
    return render_template(
        "environments/form.html", values=forms.environment_values(environment), errors={}, environment=environment
    )


@dashboard_bp.post("/environments/<int:environment_id>/delete")
def environment_delete(environment_id: int):
    name = service.get_environment(environment_id).name
    service.delete_environment(environment_id)
    flash(f"Environment '{name}' deleted.", "success")
    return redirect(url_for(".environment_list"))
