from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Dict, List

from .utils import normalize_value


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def get_columns(conn: sqlite3.Connection, table: str) -> List[str]:
    cur = conn.execute(f"PRAGMA table_info({table})")
    return [row["name"] for row in cur.fetchall()]


def load_works(conn: sqlite3.Connection, table: str):
    import pandas as pd

    return pd.read_sql_query(f"SELECT * FROM {table}", conn)


def update_row(conn: sqlite3.Connection, table: str, row_id: str, updates: Dict[str, Any]) -> bool:
    if not updates:
        return False
    cols = list(updates.keys())
    vals = [updates[c] for c in cols]
    set_clause = ", ".join([f"{c} = ?" for c in cols])
    sql = f"UPDATE {table} SET {set_clause} WHERE id = ?"
    conn.execute(sql, vals + [row_id])
    conn.commit()
    return True


def load_recent_dbs(store_path: Path) -> List[str]:
    if not store_path.exists():
        return []
    try:
        data = json.loads(store_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [str(item) for item in data if isinstance(item, str)]


def save_recent_dbs(store_path: Path, items: List[str]) -> None:
    store_path.parent.mkdir(parents=True, exist_ok=True)
    store_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def remember_recent_db(store_path: Path, db_path: str, limit: int = 10) -> List[str]:
    resolved = str(Path(db_path).resolve())
    items = load_recent_dbs(store_path)
    if resolved in items:
        items.remove(resolved)
    items.insert(0, resolved)
    items = items[:limit]
    save_recent_dbs(store_path, items)
    return items


def unique_path(dest: Path) -> Path:
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    i = 2
    while True:
        cand = dest.with_name(f"{stem}_{i}{suffix}")
        if not cand.exists():
            return cand
        i += 1


def attach_pdf_from_bytes(data: bytes, title: str, pdf_dir: Path, sanitize_fn) -> Path:
    safe_title = sanitize_fn(title or "untitled", max_len=150)
    dest = unique_path(pdf_dir / f"{safe_title}.pdf")
    with open(dest, "wb") as f:
        f.write(data)
    return dest


def attach_pdf_from_path(src_path: Path, title: str, pdf_dir: Path, sanitize_fn) -> Path:
    if not src_path.exists():
        raise FileNotFoundError(str(src_path))
    safe_title = sanitize_fn(title or src_path.stem, max_len=150)
    suffix = src_path.suffix if src_path.suffix else ".pdf"
    dest = unique_path(pdf_dir / f"{safe_title}{suffix}")
    shutil.move(str(src_path), dest)
    return dest


def build_md_content(row: Dict[str, Any], normalize_doi_fn, doi_to_url_fn) -> str:
    title = (row.get("title") or "Untitled").strip()
    year = row.get("year") or ""
    journal = row.get("journal") or ""
    doi = normalize_doi_fn(row.get("doi") or "")
    doi_url = doi_to_url_fn(doi)
    pdf_path = row.get("pdf_local_path") or ""
    lines = [
        f"# {title}",
        "",
        f"- Year: {year}",
        f"- Journal: {journal}",
        f"- DOI: {doi_url}" if doi_url else "- DOI:",
        f"- PDF: {pdf_path}" if pdf_path else "- PDF:",
    ]
    return "\n".join(lines).strip() + "\n"


def create_md_for_row(row: Dict[str, Any], md_dir: Path, sanitize_fn, normalize_doi_fn, doi_to_url_fn) -> Path:
    title = (row.get("title") or f"work_{row.get('id', '')}").strip()
    safe_title = sanitize_fn(title, max_len=150)
    dest = unique_path(md_dir / f"{safe_title}.md")
    content = build_md_content(row, normalize_doi_fn, doi_to_url_fn)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(content)
    return dest


def normalize_updates(updates: Dict[str, Any]) -> Dict[str, Any]:
    normalized: Dict[str, Any] = {}
    for field, value in updates.items():
        new_val = normalize_value(value)
        if field in {"interest_level"}:
            new_val = 0 if new_val is None else int(new_val)
        elif field == "year":
            try:
                new_val = int(new_val) if new_val not in (None, "") else None
            except (TypeError, ValueError):
                new_val = None
        elif isinstance(new_val, str):
            new_val = new_val.strip()
            if new_val == "":
                new_val = None
        normalized[field] = new_val
    return normalized

