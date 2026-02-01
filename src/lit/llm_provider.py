from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
import json
import re
from typing import Any, Iterable

from .llm_schema import PROMPT_VERSION, SCHEMA, validate_or_raise


_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)


class LLMProvider(ABC):
    """Abstract LLM provider."""

    @abstractmethod
    def generate(self, prompt: str) -> str:
        """Generate raw text from an LLM."""

    def call_llm(self, chunks: Iterable[str | dict[str, Any]]) -> dict[str, Any]:
        """
        Build prompt, call LLM, parse JSON, and validate against schema.
        """
        prompt = build_prompt(chunks=chunks)
        raw = self.generate(prompt)
        payload = _parse_json(raw)
        validate_or_raise(payload)
        return payload


def build_prompt(chunks: Iterable[str | dict[str, Any]]) -> str:
    """Build prompt from chunks and schema."""
    template = _load_prompt_template(PROMPT_VERSION)
    chunk_texts = []
    for idx, chunk in enumerate(chunks, start=1):
        if isinstance(chunk, dict):
            text = chunk.get("text", "")
        else:
            text = str(chunk)
        chunk_texts.append(f"[Chunk {idx}]\n{text}")
    schema_str = json.dumps(SCHEMA, ensure_ascii=True, indent=2)
    return (
        template.replace("{{schema}}", schema_str)
        .replace("{{chunks}}", "\n\n".join(chunk_texts))
    )


def _load_prompt_template(version: str) -> str:
    path = Path(__file__).resolve().parents[2] / "prompts" / f"prompt_{version}.txt"
    return path.read_text(encoding="utf-8")


def _parse_json(text: str) -> dict[str, Any]:
    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = _JSON_RE.search(text)
        if not match:
            raise ValueError("No JSON object found in LLM output")
        return json.loads(match.group(0))
