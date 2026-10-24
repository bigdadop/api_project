"""Environment endpoints. Secret values are never accepted or returned - only references."""

from __future__ import annotations

from flask import jsonify, url_for

from ...services import test_management as service
from . import api_bp, created, json_payload


@api_bp.get("/environments")
def list_environments():
    environments = service.list_environments()
    return jsonify({"items": [env.to_dict() for env in environments], "total": len(environments)})


@api_bp.post("/environments")
def create_environment():
    environment = service.create_environment(json_payload())
    return created(environment.to_dict(), url_for("api.get_environment", environment_id=environment.id))


@api_bp.get("/environments/<int:environment_id>")
def get_environment(environment_id: int):
    return jsonify(service.get_environment(environment_id).to_dict())


@api_bp.put("/environments/<int:environment_id>")
def update_environment(environment_id: int):
    return jsonify(service.update_environment(environment_id, json_payload()).to_dict())


@api_bp.delete("/environments/<int:environment_id>")
def delete_environment(environment_id: int):
    service.delete_environment(environment_id)
    return "", 204
