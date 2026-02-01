from __future__ import annotations

from typing import Any

from .llm_schema import PROMPT_VERSION


def _yaml_escape(value: str) -> str:
    text = value.replace('"', '\\"')
    return f'"{text}"'


def _yaml_list(values: list[str]) -> str:
    if not values:
        return "[]"
    items = ", ".join(_yaml_escape(v) for v in values)
    return f"[{items}]"


def json_to_markdown(work: dict[str, Any], analysis: dict[str, Any]) -> str:
    """
    Render analysis JSON to Markdown with Obsidian front matter.
    """
    title = work.get("title") or "Untitled"
    authors = work.get("authors") or []
    year = work.get("year")
    journal = work.get("journal")
    doi = work.get("doi")
    openalex_id = work.get("openalex_id")
    source_keyword = work.get("source_keyword")

    keywords = analysis.get("keywords") or []
    related_concepts = analysis.get("related_concepts") or []
    related_methods = analysis.get("related_methods") or []
    key_findings = analysis.get("key_findings") or []
    citations = analysis.get("citations") or []

    front_matter = [
        "---",
        f'title: {_yaml_escape(str(title))}',
        f"authors: {_yaml_list([str(a) for a in authors])}",
        f'year: {_yaml_escape(str(year))}' if year is not None else "year: null",
        f'journal: {_yaml_escape(str(journal))}' if journal else "journal: null",
        f'doi: {_yaml_escape(str(doi))}' if doi else "doi: null",
        f'openalex_id: {_yaml_escape(str(openalex_id))}' if openalex_id else "openalex_id: null",
        f'source_keyword: {_yaml_escape(str(source_keyword))}' if source_keyword else "source_keyword: null",
        f"prompt_version: {_yaml_escape(PROMPT_VERSION)}",
        f"confidence: {analysis.get('confidence', 0)}",
        f"keywords: {_yaml_list([str(k) for k in keywords])}",
        f"related_concepts: {_yaml_list([str(k) for k in related_concepts])}",
        f"related_methods: {_yaml_list([str(k) for k in related_methods])}",
        "---",
    ]

    body = [
        f"# {title}",
        "",
        "## Problem",
        analysis.get("problem", ""),
        "",
        "## Methods",
        analysis.get("methods", ""),
        "",
        "## Key Findings",
        "\n".join(f"- {item}" for item in key_findings) or "-",
        "",
        "## Why It Matters",
        analysis.get("why_it_matters", ""),
        "",
        "## Limitations",
        analysis.get("limitations", ""),
        "",
        "## Citations",
        "\n".join(f"- {c}" for c in citations) if citations else "-",
    ]

    return "\n".join(front_matter + [""] + body) + "\n"
