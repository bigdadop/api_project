"""Deterministic mock API used by the demo suites and the integration tests.

Mounted at ``/mock/api`` in the same Flask app, so the demo needs no external
service. It is stateless: writes are validated and echoed back with fixed IDs,
so every run returns exactly the same responses.

The token and password below are fake values that only this mock accepts.
"""

from __future__ import annotations

import copy
import json
import time
from typing import Any

from flask import Blueprint, Response, jsonify, request

from .config import MOCK_API_PREFIX

mock_bp = Blueprint("mock_api", __name__, url_prefix=MOCK_API_PREFIX)

MOCK_TOKEN = "mock-demo-token"
MOCK_USERNAME = "demo"
MOCK_PASSWORD = "demo-password"
CREATED_PRODUCT_ID = 101
CATEGORIES = ("electronics", "furniture", "accessories")
MAX_DELAY_MS = 3000
MAX_LARGE_KB = 8192

PRODUCTS: tuple[dict[str, Any], ...] = (
    {
        "id": 1,
        "name": "Mechanical Keyboard",
        "price": 89.99,
        "currency": "USD",
        "category": "electronics",
        "in_stock": True,
    },
    {
        "id": 2,
        "name": "Noise-Cancelling Headphones",
        "price": 199.0,
        "currency": "USD",
        "category": "electronics",
        "in_stock": True,
    },
    {"id": 3, "name": "Standing Desk", "price": 349.5, "currency": "USD", "category": "furniture", "in_stock": False},
    {"id": 4, "name": "Ergonomic Chair", "price": 259.0, "currency": "USD", "category": "furniture", "in_stock": True},
    {"id": 5, "name": "USB-C Hub", "price": 39.95, "currency": "USD", "category": "electronics", "in_stock": True},
    {"id": 6, "name": "Laptop Sleeve", "price": 24.0, "currency": "USD", "category": "accessories", "in_stock": True},
)
_EDITABLE_FIELDS = {"name", "price", "category", "in_stock"}


@mock_bp.after_request
def _mock_headers(response: Response) -> Response:
    response.headers["X-Mock-Version"] = "1.0"
    response.headers["Cache-Control"] = "no-store"
    return response


def _error(status: int, code: str, message: str, **extra: Any):
    return jsonify({"error": {"code": code, "message": message, **extra}}), status


def _find_product(product_id: int) -> dict[str, Any] | None:
    for product in PRODUCTS:
        if product["id"] == product_id:
            return copy.deepcopy(product)
    return None


def _json_body() -> tuple[Any, Any]:
    """Return ``(body, None)`` or ``(None, error_response)``."""
    raw = request.get_data(as_text=True)
    try:
        body = json.loads(raw)
    except ValueError:
        return None, _error(400, "INVALID_JSON", "Request body is not valid JSON")
    if not isinstance(body, dict):
        return None, _error(400, "INVALID_JSON", "Request body must be a JSON object")
    return body, None


def _product_field_errors(body: dict[str, Any], *, partial: bool) -> dict[str, str]:
    errors: dict[str, str] = {}
    unknown = set(body) - _EDITABLE_FIELDS
    for field in sorted(unknown):
        errors[field] = "unknown field"
    if not partial or "name" in body:
        name = body.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            errors["name"] = "must be a non-empty string of at most 100 characters"
    if not partial or "price" in body:
        price = body.get("price")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or price <= 0:
            errors["price"] = "must be a positive number"
    if "category" in body and body["category"] not in CATEGORIES:
        errors["category"] = f"must be one of {', '.join(CATEGORIES)}"
    if "in_stock" in body and not isinstance(body["in_stock"], bool):
        errors["in_stock"] = "must be true or false"
    if partial and not body:
        errors["body"] = "at least one field is required"
    return errors


# -- endpoints ---------------------------------------------------------------


@mock_bp.get("/health")
def health():
    return jsonify({"status": "ok", "service": "mock-api", "version": "1.0"})


@mock_bp.get("/products")
def list_products():
    category = request.args.get("category")
    limit_text = request.args.get("limit", "50")
    if not limit_text.isdigit() or not 1 <= int(limit_text) <= 100:
        return _error(400, "INVALID_QUERY", "limit must be an integer between 1 and 100")
    items = [copy.deepcopy(p) for p in PRODUCTS if category is None or p["category"] == category]
    in_stock = request.args.get("in_stock")
    if in_stock in ("true", "false"):
        items = [p for p in items if p["in_stock"] == (in_stock == "true")]
    total = len(items)
    items = items[: int(limit_text)]
    response = jsonify({"items": items, "count": len(items), "total": total})
    response.headers["X-Total-Count"] = str(total)
    return response


@mock_bp.get("/products/<int:product_id>")
def get_product(product_id: int):
    product = _find_product(product_id)
    if product is None:
        return _error(404, "NOT_FOUND", f"Product {product_id} not found")
    return jsonify(product)


@mock_bp.post("/products")
def create_product():
    body, error = _json_body()
    if error:
        return error
    errors = _product_field_errors(body, partial=False)
    if errors:
        return _error(422, "VALIDATION_FAILED", "Product data is invalid", fields=errors)
    product = {
        "id": CREATED_PRODUCT_ID,
        "name": body["name"].strip(),
        "price": body["price"],
        "currency": "USD",
        "category": body.get("category", "accessories"),
        "in_stock": body.get("in_stock", True),
        "created": True,
    }
    response = jsonify(product)
    response.status_code = 201
    response.headers["Location"] = f"{MOCK_API_PREFIX}/products/{CREATED_PRODUCT_ID}"
    return response


@mock_bp.route("/products/<int:product_id>", methods=["PUT", "PATCH"])
def update_product(product_id: int):
    product = _find_product(product_id)
    if product is None:
        return _error(404, "NOT_FOUND", f"Product {product_id} not found")
    body, error = _json_body()
    if error:
        return error
    errors = _product_field_errors(body, partial=request.method == "PATCH")
    if errors:
        return _error(422, "VALIDATION_FAILED", "Product data is invalid", fields=errors)
    if request.method == "PUT":
        product.update({"category": "accessories", "in_stock": True})
    product.update(body)
    product["updated"] = True
    return jsonify(product)


@mock_bp.delete("/products/<int:product_id>")
def delete_product(product_id: int):
    if _find_product(product_id) is None:
        return _error(404, "NOT_FOUND", f"Product {product_id} not found")
    return Response(status=204)


@mock_bp.get("/secure/profile")
def secure_profile():
    if request.headers.get("Authorization") != f"Bearer {MOCK_TOKEN}":
        response, status = _error(401, "UNAUTHORIZED", "Missing or invalid bearer token")
        response.headers["WWW-Authenticate"] = 'Bearer realm="mock-api"'
        return response, status
    return jsonify({"username": MOCK_USERNAME, "email": "demo@example.test", "roles": ["tester", "viewer"]})


@mock_bp.post("/auth/login")
def login():
    body, error = _json_body()
    if error:
        return error
    if not isinstance(body.get("username"), str) or not isinstance(body.get("password"), str):
        return _error(422, "VALIDATION_FAILED", "username and password are required")
    if body["username"] != MOCK_USERNAME or body["password"] != MOCK_PASSWORD:
        return _error(401, "INVALID_CREDENTIALS", "Username or password is incorrect")
    response = jsonify({"access_token": MOCK_TOKEN, "token_type": "Bearer", "expires_in": 3600})
    response.set_cookie("mock_session", "mock-session-0001", httponly=True, samesite="Strict", path=MOCK_API_PREFIX)
    return response


@mock_bp.route("/echo", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
def echo():
    """Echo the request back (including an Authorization header, to demonstrate redaction)."""
    raw = request.get_data(as_text=True)
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = None
    query = {key: values if len(values) > 1 else values[0] for key, values in request.args.lists()}
    headers = {
        name: value
        for name, value in request.headers.items()
        if name.lower() in ("authorization", "content-type", "accept") or name.lower().startswith("x-")
    }
    return jsonify(
        {
            "method": request.method,
            "path": request.path,
            "query": query,
            "headers": headers,
            "json": parsed,
            "body_text": None if parsed is not None else raw[:2000] or None,
        }
    )


@mock_bp.get("/slow")
def slow():
    delay_text = request.args.get("delay_ms", "500")
    if not delay_text.isdigit() or int(delay_text) > MAX_DELAY_MS:
        return _error(400, "INVALID_QUERY", f"delay_ms must be an integer between 0 and {MAX_DELAY_MS}")
    time.sleep(int(delay_text) / 1000)
    return jsonify({"delayed_ms": int(delay_text)})


@mock_bp.get("/status/<int:code>")
def status(code: int):
    if not 200 <= code <= 599:
        return _error(400, "INVALID_STATUS", "Status code must be between 200 and 599")
    if code in (204, 304):
        return Response(status=code)
    return jsonify({"status": code}), code


@mock_bp.get("/redirect/internal")
def redirect_internal():
    return Response(status=302, headers={"Location": f"{MOCK_API_PREFIX}/products/1"})


@mock_bp.get("/redirect/loop")
def redirect_loop():
    return Response(status=302, headers={"Location": f"{MOCK_API_PREFIX}/redirect/loop"})


@mock_bp.get("/redirect/metadata")
def redirect_metadata():
    """Simulates an open redirect pointing at a cloud metadata service."""
    return Response(status=302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})


@mock_bp.get("/large")
def large():
    kb_text = request.args.get("kb", "2048")
    if not kb_text.isdigit() or not 1 <= int(kb_text) <= MAX_LARGE_KB:
        return _error(400, "INVALID_QUERY", f"kb must be an integer between 1 and {MAX_LARGE_KB}")
    size = int(kb_text) * 1024
    if request.args.get("stream") == "true":  # no Content-Length: forces a streaming size check

        def generate():
            for _ in range(size // 1024):
                yield b"x" * 1024

        return Response(generate(), mimetype="text/plain")
    return Response(b"x" * size, mimetype="text/plain")
