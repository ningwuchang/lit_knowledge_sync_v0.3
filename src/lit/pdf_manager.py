from __future__ import annotations

import json
import re
import shutil
import urllib.request
from pathlib import Path
from typing import Any

from .config import load_config
from .db import SQLiteDAO


_SAFE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
_MULTI_SEP = re.compile(r"[_\s]+")
_WIN_INVALID_CHARS = r'<>:"/\\|?*'
_WIN_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _safe_token(text: str, fallback: str) -> str:
    if not text:
        return fallback
    cleaned = _SAFE_CHARS.sub("_", text.strip())
    cleaned = _MULTI_SEP.sub("_", cleaned).strip("._-")
    return cleaned or fallback


def _sanitize_title(text: str, fallback: str = "untitled", max_len: int = 150) -> str:
    value = (text or "").strip()
    value = re.sub(rf"[{re.escape(_WIN_INVALID_CHARS)}]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    value = value.rstrip(". ").strip()
    if not value:
        value = fallback
    if len(value) > max_len:
        value = value[:max_len].rstrip()
    return value


def sanitize_windows_filename(name: str, max_len: int = 150) -> str:
    value = _sanitize_title(name, "untitled", max_len=max_len)
    if value.upper() in _WIN_RESERVED_NAMES:
        value = f"{value}_file"
    return value


def copy_pdf_to_dir(
    src_path: str | Path,
    pdf_dir: str | Path,
    overwrite: bool = True,
) -> Path:
    """
    Copy a PDF into pdf_dir using a sanitized filename (from source file name).
    Returns the destination path.
    """
    src_path = Path(src_path)
    if not src_path.exists():
        raise FileNotFoundError(str(src_path))
    pdf_dir_path = Path(pdf_dir)
    pdf_dir_path.mkdir(parents=True, exist_ok=True)

    safe_name = _sanitize_title(src_path.stem, "untitled")
    suffix = src_path.suffix if src_path.suffix else ".pdf"
    dest_path = pdf_dir_path / f"{safe_name}{suffix}"

    if dest_path.exists() and overwrite:
        dest_path.unlink()

    if src_path.resolve() != dest_path.resolve():
        shutil.copy2(src_path, dest_path)

    return dest_path.resolve()


def suggest_pdf_filename(work: dict[str, Any]) -> str:
    """
    Suggest a PDF filename in the format:
    {year}_{first_author}_{short_title}.pdf
    """
    year = work.get("year")
    year_text = _safe_token(str(year) if year else "", "unknown")

    authors = work.get("authors") or []
    first_author = ""
    if isinstance(authors, list) and authors:
        first_author = str(authors[0])
    first_author = _safe_token(first_author, "unknown")

    title = work.get("title") or ""
    if not isinstance(title, str):
        title = str(title)
    short_title = " ".join(title.split()[:6])
    short_title = _safe_token(short_title, "untitled")

    return f"{year_text}_{first_author}_{short_title}.pdf"


def _load_index(pdf_dir: str | Path) -> dict[str, dict[str, str]]:
    index_path = Path(pdf_dir) / "pdf_index.json"
    if not index_path.exists():
        return {"openalex_id": {}, "doi": {}}
    data = json.loads(index_path.read_text(encoding="utf-8") or "{}")
    openalex_map = data.get("openalex_id") or {}
    doi_map = data.get("doi") or {}
    if not isinstance(openalex_map, dict):
        openalex_map = {}
    if not isinstance(doi_map, dict):
        doi_map = {}
    return {"openalex_id": openalex_map, "doi": doi_map}


def _save_index(pdf_dir: str | Path, data: dict[str, dict[str, str]]) -> None:
    index_path = Path(pdf_dir) / "pdf_index.json"
    index_path.write_text(
        json.dumps(data, ensure_ascii=True, indent=2), encoding="utf-8"
    )


def scan_pdf_dir_and_update_db(pdf_dir: str) -> dict[str, int]:
    """
    Scan pdf_dir and update works_raw based on pdf_index.json mappings.

    Returns a stats dict: {"updated": int, "skipped": int, "missing": int}
    """
    cfg = load_config()
    dao = SQLiteDAO(cfg.storage.sqlite_path)
    dao.create_tables()

    stats = {"updated": 0, "skipped": 0, "missing": 0}
    index = _load_index(pdf_dir)

    for key_type, mapping in index.items():
        for identifier, filename in mapping.items():
            pdf_path = Path(pdf_dir) / filename
            if not pdf_path.exists():
                stats["missing"] += 1
                continue
            if key_type == "openalex_id":
                work_id = dao.get_work_id_by_openalex_id(identifier)
            else:
                work_id = dao.get_work_id_by_doi(identifier)
            if not work_id:
                stats["skipped"] += 1
                continue
            dao.mark_pdf_attached(work_id, str(pdf_path.resolve()))
            stats["updated"] += 1

    return stats


def attach_pdf(
    work_id: int,
    pdf_path: str,
    pdf_dir: str | None = None,
) -> str:
    """
    Attach a local PDF to a work: rename, move into pdf_dir, update DB and index.

    Returns the new file path.
    """
    cfg = load_config()
    dao = SQLiteDAO(cfg.storage.sqlite_path)
    dao.create_tables()

    work = dao.get_work_by_id(work_id)
    if not work:
        raise ValueError(f"Work not found: {work_id}")

    pdf_dir = pdf_dir or cfg.storage.pdf_dir
    pdf_dir_path = Path(pdf_dir)
    pdf_dir_path.mkdir(parents=True, exist_ok=True)

    src_path = Path(pdf_path)
    if not src_path.exists():
        raise FileNotFoundError(str(src_path))

    filename = suggest_pdf_filename(work)
    dest_path = pdf_dir_path / filename

    suffix = 1
    while dest_path.exists():
        stem = dest_path.stem
        dest_path = pdf_dir_path / f"{stem}_{suffix}{dest_path.suffix}"
        suffix += 1

    shutil.move(str(src_path), str(dest_path))

    dao.mark_pdf_attached(work_id, str(dest_path.resolve()))

    index = _load_index(pdf_dir_path)
    openalex_id = work.get("openalex_id")
    doi = work.get("doi")
    if openalex_id:
        index["openalex_id"][str(openalex_id)] = dest_path.name
    if doi:
        index["doi"][str(doi)] = dest_path.name
    _save_index(pdf_dir_path, index)

    return str(dest_path.resolve())


def download_pdf(
    work: dict[str, Any],
    pdf_url: str,
    pdf_dir: str | None = None,
) -> str:
    """
    Download a PDF from pdf_url into pdf_dir using the work title as filename.
    Returns the local path.
    """
    cfg = load_config()
    pdf_dir = pdf_dir or cfg.storage.pdf_dir
    pdf_dir_path = Path(pdf_dir)
    pdf_dir_path.mkdir(parents=True, exist_ok=True)

    title = work.get("title") or "untitled"
    safe_title = _sanitize_title(str(title), "untitled")
    dest_path = pdf_dir_path / f"{safe_title}.pdf"

    req = urllib.request.Request(str(pdf_url), headers={"User-Agent": cfg.runtime.user_agent})
    with urllib.request.urlopen(req, timeout=cfg.runtime.http_timeout_sec) as resp:
        data = resp.read()

    if dest_path.exists():
        dest_path.unlink()
    dest_path.write_bytes(data)

    return str(dest_path.resolve())


def register_pdf_index(work: dict[str, Any], pdf_path: str | Path, pdf_dir: str | Path) -> None:
    """
    Update pdf_index.json for a work using openalex_id/doi -> filename.
    """
    pdf_dir_path = Path(pdf_dir)
    pdf_dir_path.mkdir(parents=True, exist_ok=True)
    index = _load_index(pdf_dir_path)
    openalex_id = work.get("openalex_id")
    doi = work.get("doi")
    filename = Path(pdf_path).name
    if openalex_id:
        index["openalex_id"][str(openalex_id)] = filename
    if doi:
        index["doi"][str(doi)] = filename
    _save_index(pdf_dir_path, index)
