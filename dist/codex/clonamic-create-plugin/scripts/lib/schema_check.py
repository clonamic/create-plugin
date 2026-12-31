"""Minimal, dependency-free JSON Schema validator for Python 3.12+ standard library."""

from __future__ import annotations

import functools
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SchemaViolation:
    path: str
    message: str


@functools.lru_cache(maxsize=256)
def _compile_pattern(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


@functools.lru_cache(maxsize=64)
def _load_schema_cached(resolved_path: str, mtime_ns: int) -> dict[str, Any]:
    return json.loads(Path(resolved_path).read_text(encoding="utf-8"))


def _is_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if expected == "null":
        return value is None
    return True


def _validate(value: Any, schema: dict[str, Any], path: str, out: list[SchemaViolation]) -> None:
    if "const" in schema and value != schema["const"]:
        out.append(SchemaViolation(path, f"expected constant {schema['const']!r}, got {value!r}"))
        return

    if "enum" in schema and value not in schema["enum"]:
        out.append(SchemaViolation(path, f"value {value!r} not in allowed enum {schema['enum']!r}"))
        return

    if "anyOf" in schema:
        branches = []
        for sub in schema["anyOf"]:
            sub_out: list[SchemaViolation] = []
            _validate(value, sub, path, sub_out)
            if not sub_out:
                branches = []
                break
            branches.append(sub_out)
        if branches:
            out.append(SchemaViolation(path, "value did not satisfy anyOf schema branches"))
            return

    if "oneOf" in schema:
        passed = 0
        for sub in schema["oneOf"]:
            sub_out = []
            _validate(value, sub, path, sub_out)
            if not sub_out:
                passed += 1
        if passed != 1:
            out.append(SchemaViolation(path, f"value matched {passed} oneOf branches (expected 1)"))
            return

    if "type" in schema:
        expected = schema["type"]
        allowed = [expected] if isinstance(expected, str) else list(expected)
        if not any(_is_type(value, t) for t in allowed):
            out.append(SchemaViolation(path, f"expected type {'|'.join(allowed)}, got {type(value).__name__}"))
            return

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            out.append(SchemaViolation(path, f"string length {len(value)} < minLength {schema['minLength']}"))
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            out.append(SchemaViolation(path, f"string length {len(value)} > maxLength {schema['maxLength']}"))
        if "pattern" in schema and _compile_pattern(schema["pattern"]).search(value) is None:
            out.append(SchemaViolation(path, f"string {value!r} does not match pattern {schema['pattern']!r}"))

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(value):
            out.append(SchemaViolation(path, f"non-finite number {value!r} is not valid JSON"))
            return
        if "minimum" in schema and value < schema["minimum"]:
            out.append(SchemaViolation(path, f"value {value} < minimum {schema['minimum']}"))
        if "maximum" in schema and value > schema["maximum"]:
            out.append(SchemaViolation(path, f"value {value} > maximum {schema['maximum']}"))
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            out.append(SchemaViolation(path, f"value {value} <= exclusiveMinimum {schema['exclusiveMinimum']}"))
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            out.append(SchemaViolation(path, f"value {value} >= exclusiveMaximum {schema['exclusiveMaximum']}"))

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            out.append(SchemaViolation(path, f"array length {len(value)} < minItems {schema['minItems']}"))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            out.append(SchemaViolation(path, f"array length {len(value)} > maxItems {schema['maxItems']}"))
        if schema.get("uniqueItems"):
            seen: set[str] = set()
            for idx, item in enumerate(value):
                key = json.dumps(item, sort_keys=True, ensure_ascii=False)
                if key in seen:
                    out.append(SchemaViolation(f"{path}[{idx}]", "duplicate item violates uniqueItems"))
                else:
                    seen.add(key)
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for idx, item in enumerate(value):
                _validate(item, item_schema, f"{path}[{idx}]", out)

    if isinstance(value, dict):
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            out.append(SchemaViolation(path, f"object has {len(value)} properties < minProperties {schema['minProperties']}"))
        if "maxProperties" in schema and len(value) > schema["maxProperties"]:
            out.append(SchemaViolation(path, f"object has {len(value)} properties > maxProperties {schema['maxProperties']}"))
        required = schema.get("required", [])
        for key in required:
            if key not in value:
                out.append(SchemaViolation(f"{path}.{key}", f"missing required property {key!r}"))

        props = schema.get("properties", {})
        addl = schema.get("additionalProperties", True)
        for key, val in value.items():
            child_path = f"{path}.{key}"
            if key in props:
                _validate(val, props[key], child_path, out)
            elif addl is False:
                out.append(SchemaViolation(child_path, f"additional property {key!r} is not allowed"))
            elif isinstance(addl, dict):
                _validate(val, addl, child_path, out)


def validate_data(data: Any, schema: dict[str, Any]) -> list[SchemaViolation]:
    """Validate JSON-compatible data against a subset of Draft 2020-12 JSON Schema."""
    violations: list[SchemaViolation] = []
    _validate(data, schema, "$", violations)
    return violations


def load_schema(schema_path: Path) -> dict[str, Any]:
    resolved = schema_path.resolve()
    return _load_schema_cached(str(resolved), resolved.stat().st_mtime_ns)
