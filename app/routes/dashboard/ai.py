"""AI assistant endpoints and template helpers (the assistant itself is optional)."""

from __future__ import annotations

from flask import current_app, flash, jsonify, redirect, request, url_for

from ...errors import AppError, NotFoundError
from ...extensions import db
from ...models import TestResult
from ...services import ai_assistant
from . import dashboard_bp


@dashboard_bp.app_context_processor
def ai_template_helpers():
    """`ai` (status, for the top bar) and `ai_explanation(result_id)` in every template."""

    def ai_explanation(result_id):
        return ai_assistant.explanation_for(result_id) if current_app.config.get("AI_ENABLED") else None

    return {"ai": ai_assistant.status(current_app.config), "ai_explanation": ai_explanation}


@dashboard_bp.post("/results/<int:result_id>/explain")
def explain_result(result_id: int):
    """Explain a failed result. JSON for the page script; a redirect for a plain form submit."""
    result = db.session.get(TestResult, result_id)
    if result is None:
        raise NotFoundError(f"Result {result_id} was not found")
    wants_json = request.accept_mimetypes.best == "application/json"
    try:
        explanation = ai_assistant.explain_result(result, current_app.config)
    except AppError as exc:
        if wants_json:
            return jsonify({"error": {"code": exc.code, "message": exc.message}}), exc.status_code
        flash(exc.message, "error")
    else:
        if wants_json:
            return jsonify(explanation.to_dict())
    return redirect(url_for(".run_detail", run_id=result.run_id) + f"#result-{result.position}")
