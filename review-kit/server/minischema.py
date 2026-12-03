"""A small JSON Schema subset validator, so the review service has no third-party dependency.

Supported keywords: type (string or list), required, properties, additionalProperties (bool or schema), items,
minItems, maxItems, enum, minLength, maxLength, pattern, minimum, maximum, anyOf, $ref to "#/definitions/<name>".
That covers schema/*.json; anything else in a schema is ignored, so keep the schemas to these keywords.
"""
from __future__ import annotations

import re
from typing import Any

_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,), "array": (list,), "string": (str,), "boolean": (bool,), "null": (type(None),),
    "integer": (int,), "number": (int, float),
}


class SchemaError(ValueError):
    """The instance does not match the schema; the message names the path."""


def _is_type(value: Any, name: str) -> bool:
    if name in ("integer", "number") and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES[name])


def validate(value: Any, schema: dict, root: dict | None = None, path: str = "$") -> None:
    """Raise SchemaError when value does not match schema."""
    root = root if root is not None else schema
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        return validate(value, root["definitions"][name], root, path)
    if "anyOf" in schema:
        errors = []
        for option in schema["anyOf"]:
            try:
                validate(value, option, root, path)
                return None
            except SchemaError as e:
                errors.append(str(e))
        raise SchemaError(f"{path}: matches none of the allowed forms ({'; '.join(errors)[:300]})")
    kinds = schema.get("type")
    if kinds is not None:
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not any(_is_type(value, k) for k in kinds):
            raise SchemaError(f"{path}: expected {'/'.join(kinds)}")
    if "enum" in schema and value not in schema["enum"]:
        raise SchemaError(f"{path}: must be one of {schema['enum']}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", 10**9):
            raise SchemaError(f"{path}: length out of range")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            raise SchemaError(f"{path}: does not match {schema['pattern']}")
    if _is_type(value, "number") and not schema.get("minimum", float("-inf")) <= value <= schema.get("maximum", float("inf")):
        raise SchemaError(f"{path}: out of range")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", 10**9):
            lo, hi = schema.get("minItems", 0), schema.get("maxItems")
            raise SchemaError(f"{path}: {len(value)} items; allowed {lo}" + (f" to {hi}" if hi is not None else " or more"))
        if "items" in schema:
            for i, item in enumerate(value):
                validate(item, schema["items"], root, f"{path}[{i}]")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                raise SchemaError(f"{path}: missing '{key}'")
        props = schema.get("properties", {})
        extra = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in props:
                validate(item, props[key], root, f"{path}.{key}")
            elif extra is False:
                raise SchemaError(f"{path}: unexpected '{key}'")
            elif isinstance(extra, dict):
                validate(item, extra, root, f"{path}.{key}")
    return None
