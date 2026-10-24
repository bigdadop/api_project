"""Test suite endpoints."""

from __future__ import annotations

from flask import jsonify, url_for

from ...services import test_management as service
from . import api_bp, created, json_payload


@api_bp.get("/suites")
def list_suites():
    suites = service.list_suites()
    return jsonify({"items": [suite.to_dict() for suite in suites], "total": len(suites)})


@api_bp.post("/suites")
def create_suite():
    suite = service.create_suite(json_payload())
    return created(suite.to_dict(), url_for("api.get_suite", suite_id=suite.id))


@api_bp.get("/suites/<int:suite_id>")
def get_suite(suite_id: int):
    return jsonify(service.get_suite(suite_id).to_dict())


@api_bp.put("/suites/<int:suite_id>")
def update_suite(suite_id: int):
    return jsonify(service.update_suite(suite_id, json_payload()).to_dict())


@api_bp.delete("/suites/<int:suite_id>")
def delete_suite(suite_id: int):
    service.delete_suite(suite_id)
    return "", 204
