"""Build a JSON Schema (draft 2020-12) from a sample JSON response.

The schema describes the *shape* of the sample, not its values: types, object
keys (all keys seen are required) and array items. For arrays, object items are
merged: a key is required only if every item has it. Mixed types become an
``anyOf``. It is a starting point the user reviews before saving - plain rules,
no AI involved.
"""

from __future__ import annotations

from typing import Any

MAX_DEPTH = 12
MAX_PROPERTIES = 200


def infer_schema(sample: Any) -> dict[str, Any]:
    return _infer(sample, 0)


def _infer(value: Any, depth: int) -> dict[str, Any]:
    if depth >= MAX_DEPTH:
        return {}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if value is None:
        return {"type": "null"}
    if isinstance(value, dict):
        keys = list(value)[:MAX_PROPERTIES]
        return {
            "type": "object",
            "properties": {key: _infer(value[key], depth + 1) for key in keys},
            "required": keys,
        }
    if isinstance(value, list):
        if not value:
            return {"type": "array"}
        return {"type": "array", "items": _merge([_infer(item, depth + 1) for item in value])}
    return {}


def _merge(schemas: list[dict[str, Any]]) -> dict[str, Any]:
    """One schema that accepts every item of an array."""
    by_type: dict[str, list[dict[str, Any]]] = {}
    for schema in schemas:
        by_type.setdefault(schema.get("type", "any"), []).append(schema)
    merged = [_merge_same_type(group) for group in by_type.values()]
    # An integer array that also holds floats is simply a number array.
    types = {schema.get("type") for schema in merged}
    if types == {"integer", "number"}:
        return {"type": "number"}
    return merged[0] if len(merged) == 1 else {"anyOf": merged}


def _merge_same_type(group: list[dict[str, Any]]) -> dict[str, Any]:
    first = group[0]
    if first.get("type") == "object":
        properties: dict[str, list[dict[str, Any]]] = {}
        required = set(first.get("required", []))
        for schema in group:
            for key, sub in schema.get("properties", {}).items():
                properties.setdefault(key, []).append(sub)
            required &= set(schema.get("required", []))
        return {
            "type": "object",
            "properties": {key: _merge(subs) for key, subs in properties.items()},
            "required": [key for key in properties if key in required],
        }
    if first.get("type") == "array":
        items = [schema["items"] for schema in group if "items" in schema]
        return {"type": "array", "items": _merge(items)} if items else {"type": "array"}
    return first
