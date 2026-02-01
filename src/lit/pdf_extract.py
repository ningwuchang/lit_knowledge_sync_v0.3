from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

try:
    import fitz  # PyMuPDF
except Exception:  # pragma: no cover - import guard
    fitz = None


_HYPHEN_LINEBREAK = re.compile(r"(\w)-\n(\w)")
_MULTI_SPACE = re.compile(r"[ \t]+")
_MULTI_NEWLINE = re.compile(r"\n{3,}")


def _clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HYPHEN_LINEBREAK.sub(r"\1\2", text)
    text = _MULTI_SPACE.sub(" ", text)
    text = re.sub(r"[ \t]*\n[ \t]*", "\n", text)
    text = _MULTI_NEWLINE.sub("\n\n", text)
    return text.strip()


def _split_paragraphs(text: str) -> list[str]:
    if not text:
        return []
    parts = [p.strip() for p in text.split("\n\n")]
    return [p for p in parts if p]


def _chunk_text_units(
    units: list[tuple[int, str]],
    max_chars: int,
) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    if max_chars <= 0:
        max_chars = 20000

    current: list[str] = []
    length = 0
    page_start = None
    page_end = None
    chunk_index = 0

    def flush() -> None:
        nonlocal chunk_index, current, length, page_start, page_end
        if not current:
            return
        text = "\n\n".join(current).strip()
        if text:
            chunks.append(
                {
                    "index": chunk_index,
                    "page_start": page_start,
                    "page_end": page_end,
                    "text": text,
                }
            )
            chunk_index += 1
        current = []
        length = 0
        page_start = None
        page_end = None

    for page_no, unit in units:
        if not unit:
            continue
        if len(unit) > max_chars:
            for i in range(0, len(unit), max_chars):
                segment = unit[i : i + max_chars]
                if not current:
                    page_start = page_no
                page_end = page_no
                current.append(segment)
                flush()
            continue
        if length + len(unit) + (2 if current else 0) > max_chars:
            flush()
        if not current:
            page_start = page_no
        page_end = page_no
        current.append(unit)
        length += len(unit) + (2 if current else 0)

    flush()
    return chunks


def _chunk_pages(
    pages: list[dict[str, Any]],
    max_chars: int,
    strategy: str,
) -> list[dict[str, Any]]:
    strategy = (strategy or "paragraph").lower()
    units: list[tuple[int, str]] = []

    if strategy == "page":
        for page in pages:
            units.append((page["page"], page["text"]))
    else:
        for page in pages:
            for paragraph in _split_paragraphs(page["text"]):
                units.append((page["page"], paragraph))

    return _chunk_text_units(units, max_chars=max_chars)


def _extract_with_pymupdf(pdf_path: str | Path) -> list[dict[str, Any]]:
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed")
    doc = fitz.open(str(pdf_path))
    pages: list[dict[str, Any]] = []
    try:
        for idx in range(doc.page_count):
            page = doc.load_page(idx)
            text = page.get_text("text") or ""
            pages.append({"page": idx + 1, "text": text})
    finally:
        doc.close()
    return pages


def extract_pdf_text(
    pdf_path: str | Path,
    max_chars: int = 20000,
    chunk_strategy: str = "paragraph",
) -> dict[str, Any]:
    """
    Extract text from a PDF and return structured result.

    Returns:
    {
        "pages": [{"page": 1, "text": "..."}, ...],
        "full_text": "...",
        "chunks": [{"index": 0, "page_start": 1, "page_end": 2, "text": "..."}, ...],
        "error": optional error code,
        "message": optional error message,
        "exception": optional exception repr
    }
    """
    pdf_path = Path(pdf_path)
    if not pdf_path.exists():
        return {
            "pages": [],
            "full_text": "",
            "chunks": [],
            "error": "file_not_found",
            "message": f"PDF not found: {pdf_path}",
        }

    try:
        raw_pages = _extract_with_pymupdf(pdf_path)
    except Exception as exc:
        return {
            "pages": [],
            "full_text": "",
            "chunks": [],
            "error": "extract_failed",
            "message": str(exc),
            "exception": repr(exc),
        }

    pages: list[dict[str, Any]] = []
    for page in raw_pages:
        cleaned = _clean_text(page.get("text", ""))
        pages.append({"page": page.get("page"), "text": cleaned})

    full_text = "\n\n".join(p["text"] for p in pages if p["text"])
    chunks = _chunk_pages(pages, max_chars=max_chars, strategy=chunk_strategy)

    return {
        "pages": pages,
        "full_text": full_text,
        "chunks": chunks,
    }
