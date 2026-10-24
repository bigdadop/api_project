"""OpenAPI document."""

from __future__ import annotations

from flask import jsonify

from ...openapi import build_openapi_spec
from . import api_bp


@api_bp.get("/openapi.json")
def openapi_document():
    return jsonify(build_openapi_spec())
