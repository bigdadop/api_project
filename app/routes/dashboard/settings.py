"""Settings page: allowed websites and opt-in local ports."""

from __future__ import annotations

from flask import current_app, flash, redirect, render_template, request, url_for

from ...errors import AppError
from ...services import ai_assistant
from ...services import site_permissions as permissions
from . import dashboard_bp


@dashboard_bp.get("/settings")
def settings_page():
    config = current_app.config
    return render_template(
        "settings.html",
        sites=permissions.list_sites(),
        env_hosts=config["ALLOWED_TARGET_HOSTS"],
        local_ports=permissions.list_local_ports(),
        own_port=config["PORT"],
        # Pre-filled by the "Allow it in Settings" link on a blocked result.
        prefill_host=request.args.get("host", "")[:253],
        prefill_port=request.args.get("port", type=int),
        ai_detail=ai_assistant.status(config, fresh=True),
        ai_base_url=config["AI_BASE_URL"],
    )


@dashboard_bp.post("/settings/sites")
def allow_site():
    try:
        port_text = request.form.get("port", "").strip()
        site = permissions.allow_site(
            request.form.get("host", ""),
            int(port_text) if port_text.isdigit() else None,
            include_subdomains=request.form.get("include_subdomains") == "1",
        )
        flash(f"Tests may now call {site.label}.", "success")
    except AppError as exc:
        flash(exc.message, "error")
    return redirect(url_for(".settings_page") + "#sites")


@dashboard_bp.post("/settings/sites/<int:site_id>/delete")
def remove_site(site_id: int):
    try:
        site = permissions.remove_site(site_id)
        flash(f"Removed {site.label}. Tests will ask again before calling it.", "success")
    except AppError as exc:
        flash(exc.message, "error")
    return redirect(url_for(".settings_page") + "#sites")


@dashboard_bp.post("/settings/local-ports")
def allow_local_port():
    try:
        entry = permissions.allow_local_port(request.form.get("port", ""), int(current_app.config["PORT"]))
        flash(f"Tests may now call local APIs on port {entry.port} (localhost, 127.0.0.1, ::1).", "success")
    except AppError as exc:
        flash(exc.message, "error")
    return redirect(url_for(".settings_page") + "#local-apis")


@dashboard_bp.post("/settings/local-ports/<int:entry_id>/delete")
def remove_local_port(entry_id: int):
    try:
        entry = permissions.remove_local_port(entry_id)
        flash(f"Local port {entry.port} is blocked again.", "success")
    except AppError as exc:
        flash(exc.message, "error")
    return redirect(url_for(".settings_page") + "#local-apis")
