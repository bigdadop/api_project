"""Test case endpoints."""

from __future__ import annotations

from flask import jsonify, request, url_for

from ...services import test_management as service
from . import api_bp, created, json_payload


@api_bp.get("/test-cases")
def list_test_cases():
    cases = service.list_test_cases(
        search=request.args.get("q"), tag=request.args.get("tag"), method=request.args.get("method")
    )
    return jsonify({"items": [case.to_dict() for case in cases], "total": len(cases)})


@api_bp.post("/test-cases")
def create_test_case():
    case = service.create_test_case(json_payload())
    return created(case.to_dict(), url_for("api.get_test_case", case_id=case.id))


@api_bp.get("/test-cases/<int:case_id>")
def get_test_case(case_id: int):
    return jsonify(service.get_test_case(case_id).to_dict())


@api_bp.put("/test-cases/<int:case_id>")
def update_test_case(case_id: int):
    return jsonify(service.update_test_case(case_id, json_payload()).to_dict())


@api_bp.delete("/test-cases/<int:case_id>")
def delete_test_case(case_id: int):
    service.delete_test_case(case_id)
    return "", 204
