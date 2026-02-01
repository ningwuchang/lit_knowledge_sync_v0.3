from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:
    import fitz  # PyMuPDF
except Exception:  # pragma: no cover
    fitz = None

from .llm_provider import _parse_json
from .llm_schema_meta import (
    PROMPT_VERSION as PROMPT_META_VERSION,
    SCHEMA as SCHEMA_META,
    validate_or_raise as validate_meta_or_raise,
)
from .llm_schema_meta_split import (
    PROMPT_VERSION as PROMPT_SPLIT_VERSION,
    SCHEMA as SCHEMA_SPLIT,
    validate_or_raise as validate_split_or_raise,
)
from .pdf_extract import extract_pdf_text


def _load_prompt_template(version: str) -> str:
    path = Path(__file__).resolve().parents[2] / "prompts" / f"prompt_{version}.txt"
    return path.read_text(encoding="utf-8")


def build_metadata_prompt_simple(text: str) -> str:
    template = _load_prompt_template(PROMPT_META_VERSION)
    schema_str = json.dumps(SCHEMA_META, ensure_ascii=True, indent=2)
    return template.replace("{{schema}}", schema_str).replace("{{text}}", text)


def build_metadata_prompt_split(pages_text: str, total_pages: int) -> str:
    template = _load_prompt_template(PROMPT_SPLIT_VERSION)
    schema_str = json.dumps(SCHEMA_SPLIT, ensure_ascii=True, indent=2)
    return (
        template.replace("{{schema}}", schema_str)
        .replace("{{pages}}", pages_text)
        .replace("{{total_pages}}", str(total_pages))
    )


def extract_metadata_simple(
    pdf_path: str | Path,
    provider,
    max_chars: int = 120000,
) -> list[dict[str, Any]]:
    """
    Extract metadata for a single paper PDF via LLM.
    Returns list of papers (usually one).
    """
    result = extract_pdf_text(pdf_path, max_chars=max_chars, chunk_strategy="paragraph")
    if result.get("error"):
        raise RuntimeError(result.get("message") or "PDF extract failed")

    full_text = result.get("full_text") or ""
    if not full_text:
        raise RuntimeError("No text extracted from PDF")

    prompt = build_metadata_prompt_simple(full_text[:max_chars])
    raw = provider.generate(prompt)
    payload = _parse_json(raw)
    validate_meta_or_raise(payload)
    papers = payload.get("papers") or []
    return [p for p in papers if isinstance(p, dict)]


def extract_metadata_with_pages(
    pdf_path: str | Path,
    provider,
    max_pages: int = 120,
    max_chars_per_page: int = 2000,
) -> tuple[list[dict[str, Any]], int]:
    """
    Extract metadata and page ranges from a PDF via LLM.
    Returns (papers, total_pages).
    """
    result = extract_pdf_text(pdf_path, max_chars=200000, chunk_strategy="page")
    if result.get("error"):
        raise RuntimeError(result.get("message") or "PDF extract failed")

    pages = result.get("pages") or []
    total_pages = len(pages)
    if total_pages == 0:
        raise RuntimeError("No text extracted from PDF")

    if max_pages and total_pages > max_pages:
        pages = pages[:max_pages]

    blocks = []
    for page in pages:
        page_no = page.get("page")
        text = (page.get("text") or "")[:max_chars_per_page]
        blocks.append(f"[Page {page_no}]\n{text}")

    prompt = build_metadata_prompt_split("\n\n".join(blocks), total_pages)
    raw = provider.generate(prompt)
    payload = _parse_json(raw)
    validate_split_or_raise(payload)
    papers = payload.get("papers") or []
    return [p for p in papers if isinstance(p, dict)], total_pages


def split_pdf_by_ranges(
    pdf_path: str | Path,
    papers: list[dict[str, Any]],
    output_dir: str | Path,
    sanitize_title_fn,
) -> list[dict[str, Any]]:
    """
    Split a PDF into multiple PDFs using page ranges.
    Returns list of papers with 'pdf_path' filled in.
    """
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed")

    src_path = Path(pdf_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    with fitz.open(str(src_path)) as doc:
        total_pages = doc.page_count
        output = []
        for idx, paper in enumerate(papers, start=1):
            start = int(paper.get("page_start") or 1)
            end = int(paper.get("page_end") or total_pages)
            start = max(1, min(start, total_pages))
            end = max(start, min(end, total_pages))

            title = paper.get("title") or f"paper_{idx}"
            safe_title = sanitize_title_fn(str(title), max_len=150)
            dest = out_dir / f"{safe_title}.pdf"
            if dest.exists():
                dest.unlink()

            out_doc = fitz.open()
            out_doc.insert_pdf(doc, from_page=start - 1, to_page=end - 1)
            out_doc.save(str(dest))
            out_doc.close()

            item = dict(paper)
            item["pdf_path"] = str(dest.resolve())
            output.append(item)

    return output
