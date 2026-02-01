from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator


PROMPT_VERSION = "v1"

SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": [
        "problem",
        "methods",
        "key_findings",
        "why_it_matters",
        "limitations",
        "keywords",
        "related_concepts",
        "related_methods",
        "confidence",
    ],
    "properties": {
        "problem": {"type": "string", "minLength": 1},
        "methods": {"type": "string", "minLength": 1},
        "key_findings": {
            "type": "array",
            "minItems": 3,
            "maxItems": 5,
            "items": {"type": "string", "minLength": 1},
        },
        "why_it_matters": {"type": "string", "minLength": 1},
        "limitations": {"type": "string", "minLength": 1},
        "keywords": {
            "type": "array",
            "minItems": 3,
            "maxItems": 10,
            "items": {"type": "string", "minLength": 1},
        },
        "related_concepts": {
            "type": "array",
            "minItems": 1,
            "maxItems": 10,
            "items": {"type": "string", "minLength": 1},
        },
        "related_methods": {
            "type": "array",
            "minItems": 1,
            "maxItems": 10,
            "items": {"type": "string", "minLength": 1},
        },
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "citations": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "string", "minLength": 1},
        },
    },
}


def validate_analysis(data: dict[str, Any]) -> list[str]:
    """Validate analysis JSON against schema and return error messages."""
    validator = Draft202012Validator(SCHEMA)
    errors = []
    for error in sorted(validator.iter_errors(data), key=lambda e: e.path):
        path = ".".join(str(p) for p in error.path)
        errors.append(f"{path}: {error.message}".strip())
    return errors


def validate_or_raise(data: dict[str, Any]) -> None:
    """Validate and raise ValueError on schema errors."""
    errors = validate_analysis(data)
    if errors:
        raise ValueError("Invalid analysis JSON: " + "; ".join(errors))
