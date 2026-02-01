from __future__ import annotations

from typing import Any

from jsonschema import Draft202012Validator


PROMPT_VERSION = "meta_split_v1"

SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "type": "object",
    "additionalProperties": False,
    "required": ["papers"],
    "properties": {
        "papers": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "title",
                    "authors",
                    "year",
                    "journal",
                    "doi",
                    "page_start",
                    "page_end",
                ],
                "properties": {
                    "title": {"type": ["string", "null"]},
                    "authors": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "year": {"type": ["integer", "null"]},
                    "journal": {"type": ["string", "null"]},
                    "doi": {"type": ["string", "null"]},
                    "page_start": {"type": "integer", "minimum": 1},
                    "page_end": {"type": "integer", "minimum": 1},
                },
            },
        }
    },
}


def validate_analysis(data: dict[str, Any]) -> list[str]:
    validator = Draft202012Validator(SCHEMA)
    errors = []
    for error in sorted(validator.iter_errors(data), key=lambda e: e.path):
        path = ".".join(str(p) for p in error.path)
        errors.append(f"{path}: {error.message}".strip())
    return errors


def validate_or_raise(data: dict[str, Any]) -> None:
    errors = validate_analysis(data)
    if errors:
        raise ValueError("Invalid metadata JSON: " + "; ".join(errors))
