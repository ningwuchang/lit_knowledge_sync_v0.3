from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import sqlite3
from typing import Any, Iterable, Mapping, Sequence


WORKS_RAW_COLUMNS = [
    "id",
    "title",
    "authors",
    "affiliations",
    "corresponding_author",
    "keywords",
    "type",
    "year",
    "journal",
    "doi",
    "openalex_id",
    "pdf_local_path",
    "md_path",
    "interest_level",
    "source_keyword",
    "added_date",
    "updated_date",
]

MANUAL_FIELDS = {
    "interest_level",
    "md_path",
    "pdf_local_path",
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _encode_authors(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return json.dumps([str(v) for v in value], ensure_ascii=False)
    return json.dumps([str(value)], ensure_ascii=False)


def _encode_list(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        return json.dumps([str(v) for v in value], ensure_ascii=False)
    if isinstance(value, str):
        return json.dumps([value], ensure_ascii=False)
    return json.dumps([str(value)], ensure_ascii=False)


def _decode_authors(value: Any) -> list[str] | Any:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if not isinstance(value, str):
        return value
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list):
            return [str(v) for v in parsed]
    except json.JSONDecodeError:
        return [value]
    return [value]


def _decode_list(value: Any) -> list[str] | Any:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if not isinstance(value, str):
        return value
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list):
            return [str(v) for v in parsed]
    except json.JSONDecodeError:
        return [value]
    return [value]


class SQLiteDAO:
    """SQLite data access layer for lit_knowledge_sync."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def create_tables(self) -> None:
        """Create tables and indexes if they do not exist."""
        schema = """
        CREATE TABLE IF NOT EXISTS works_raw (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            authors TEXT,
            affiliations TEXT,
            corresponding_author TEXT,
            keywords TEXT,
            type TEXT,
            year INTEGER,
            journal TEXT,
            doi TEXT,
            openalex_id TEXT,
            pdf_local_path TEXT,
            md_path TEXT,
            interest_level INTEGER DEFAULT 0,
            source_keyword TEXT,
            added_date TEXT DEFAULT (datetime('now')),
            updated_date TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            started_at TEXT,
            ended_at TEXT,
            source TEXT,
            keyword TEXT,
            cursor_in TEXT,
            cursor_out TEXT,
            inserted_count INTEGER DEFAULT 0,
            updated_count INTEGER DEFAULT 0,
            skipped_count INTEGER DEFAULT 0,
            error_count INTEGER DEFAULT 0,
            status TEXT,
            message TEXT
        );

        CREATE TABLE IF NOT EXISTS sync_cursors (
            source TEXT NOT NULL,
            keyword TEXT NOT NULL,
            cursor TEXT,
            updated_at TEXT DEFAULT (datetime('now')),
            PRIMARY KEY (source, keyword)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS ux_works_raw_openalex_id
            ON works_raw(openalex_id)
            WHERE openalex_id IS NOT NULL AND openalex_id <> '';

        CREATE UNIQUE INDEX IF NOT EXISTS ux_works_raw_doi
            ON works_raw(doi)
            WHERE doi IS NOT NULL AND doi <> '';

        """
        with self._connect() as conn:
            conn.executescript(schema)
            self._ensure_columns(conn)
            conn.commit()

    def _ensure_columns(self, conn: sqlite3.Connection) -> None:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(works_raw)").fetchall()}
        missing = {
            "affiliations": "TEXT",
            "corresponding_author": "TEXT",
            "keywords": "TEXT",
            "type": "TEXT",
        }
        for name, col_type in missing.items():
            if name not in cols:
                conn.execute(f"ALTER TABLE works_raw ADD COLUMN {name} {col_type}")

    def upsert_work(self, work: Mapping[str, Any], preserve_fields: bool = True) -> int:
        """
        Insert or update a work item.

        Strategy:
        - Prefer matching by openalex_id when provided.
        - Fallback to doi if openalex_id is missing.
        - If preserve_fields=True, never overwrite manual fields:
          interest_level, md_path, pdf_local_path.
        """
        row_id, _, _ = self.upsert_work_with_status(work, preserve_fields=preserve_fields)
        return row_id

    def upsert_work_with_status(
        self, work: Mapping[str, Any], preserve_fields: bool = True
    ) -> tuple[int, bool, bool]:
        """
        Insert or update a work item and return (row_id, inserted, updated).
        """
        openalex_id = _clean_str(work.get("openalex_id"))
        doi = _clean_str(work.get("doi"))
        title = _clean_str(work.get("title"))
        authors = _encode_authors(work.get("authors"))
        journal = _clean_str(work.get("journal"))
        source_keyword = _clean_str(work.get("source_keyword"))

        payload: dict[str, Any] = {
            "title": title,
            "authors": authors,
            "affiliations": _encode_list(work.get("affiliations")),
            "corresponding_author": _clean_str(work.get("corresponding_author")),
            "keywords": _encode_list(work.get("keywords")),
            "type": _clean_str(work.get("type")),
            "year": work.get("year"),
            "journal": journal,
            "doi": doi,
            "openalex_id": openalex_id,
            "pdf_local_path": _clean_str(work.get("pdf_local_path")),
            "md_path": _clean_str(work.get("md_path")),
            "interest_level": work.get("interest_level"),
            "source_keyword": source_keyword,
            "updated_date": _utc_now(),
        }

        if preserve_fields:
            for key in MANUAL_FIELDS:
                payload.pop(key, None)

        match_clause = None
        match_value = None
        if openalex_id:
            match_clause = "openalex_id = ?"
            match_value = openalex_id
        elif doi:
            match_clause = "doi = ?"
            match_value = doi

        with self._connect() as conn:
            existing_id = None
            if match_clause:
                row = conn.execute(
                    f"SELECT id FROM works_raw WHERE {match_clause}",
                    (match_value,),
                ).fetchone()
                if row:
                    existing_id = row["id"]

            if existing_id is None:
                insert_payload = {k: v for k, v in payload.items() if v is not None}
                if "added_date" in work:
                    insert_payload["added_date"] = work.get("added_date")
                columns = ", ".join(insert_payload.keys())
                placeholders = ", ".join("?" for _ in insert_payload)
                values = list(insert_payload.values())
                if not columns:
                    conn.execute(
                        "INSERT INTO works_raw DEFAULT VALUES"
                    )
                else:
                    conn.execute(
                        f"INSERT INTO works_raw ({columns}) VALUES ({placeholders})",
                        values,
                    )
                row_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
                conn.commit()
                return int(row_id), True, False

            update_payload = {k: v for k, v in payload.items() if v is not None}
            if not update_payload:
                conn.execute(
                    "UPDATE works_raw SET updated_date = ? WHERE id = ?",
                    (_utc_now(), existing_id),
                )
            else:
                assignments = ", ".join(f"{k} = ?" for k in update_payload)
                values = list(update_payload.values()) + [existing_id]
                conn.execute(
                    f"UPDATE works_raw SET {assignments} WHERE id = ?",
                    values,
                )
            conn.commit()
            return int(existing_id), False, bool(update_payload)

    def start_run(
        self,
        run_id: str,
        source: str,
        keyword: str,
        cursor_in: str | None,
    ) -> None:
        """Insert a run record with status='running'."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (run_id, started_at, source, keyword, cursor_in, status)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (run_id, _utc_now(), source, keyword, cursor_in, "running"),
            )
            conn.commit()

    def finish_run(
        self,
        run_id: str,
        cursor_out: str | None,
        inserted_count: int,
        updated_count: int,
        skipped_count: int,
        error_count: int,
        status: str,
        message: str | None = None,
    ) -> None:
        """Finalize a run with counters and status."""
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE runs
                SET ended_at = ?, cursor_out = ?, inserted_count = ?, updated_count = ?,
                    skipped_count = ?, error_count = ?, status = ?, message = ?
                WHERE run_id = ?
                """,
                (
                    _utc_now(),
                    cursor_out,
                    inserted_count,
                    updated_count,
                    skipped_count,
                    error_count,
                    status,
                    message,
                    run_id,
                ),
            )
            conn.commit()

    def get_cursor(self, source: str, keyword: str) -> str | None:
        """Return cursor waterline for a keyword."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT cursor FROM sync_cursors WHERE source = ? AND keyword = ?",
                (source, keyword),
            ).fetchone()
        if row:
            return row["cursor"]
        return None

    def set_cursor(self, source: str, keyword: str, cursor: str | None) -> None:
        """Upsert cursor waterline for a keyword."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_cursors (source, keyword, cursor, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(source, keyword) DO UPDATE SET
                    cursor = excluded.cursor,
                    updated_at = excluded.updated_at
                """,
                (source, keyword, cursor, _utc_now()),
            )
            conn.commit()

    def get_pending_llm_jobs(self, limit: int = 100) -> list[dict[str, Any]]:
        """
        Return works that are pending LLM processing (md_path missing).
        """
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT *
                FROM works_raw
                WHERE md_path IS NULL OR md_path = ''
                ORDER BY added_date ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        results = []
        for row in rows:
            item = dict(row)
            item["authors"] = _decode_authors(item.get("authors"))
            item["affiliations"] = _decode_list(item.get("affiliations"))
            item["keywords"] = _decode_list(item.get("keywords"))
            results.append(item)
        return results

    def mark_md_path(self, work_id: int, md_path: str) -> None:
        """Set md_path for a work."""
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE works_raw
                SET md_path = ?, updated_date = ?
                WHERE id = ?
                """,
                (_clean_str(md_path), _utc_now(), work_id),
            )
            conn.commit()

    def mark_pdf_attached(self, work_id: int, pdf_local_path: str) -> None:
        """Set pdf_local_path for a work."""
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE works_raw
                SET pdf_local_path = ?, updated_date = ?
                WHERE id = ?
                """,
                (_clean_str(pdf_local_path), _utc_now(), work_id),
            )
            conn.commit()

    def get_work_by_id(self, work_id: int) -> dict[str, Any] | None:
        """Return a work row as dict by id."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM works_raw WHERE id = ?",
                (work_id,),
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        item["authors"] = _decode_authors(item.get("authors"))
        item["affiliations"] = _decode_list(item.get("affiliations"))
        item["keywords"] = _decode_list(item.get("keywords"))
        return item

    def get_work_id_by_openalex_id(self, openalex_id: str) -> int | None:
        """Return work id by openalex_id."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM works_raw WHERE openalex_id = ?",
                (openalex_id,),
            ).fetchone()
        return int(row["id"]) if row else None

    def get_work_id_by_doi(self, doi: str) -> int | None:
        """Return work id by doi."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM works_raw WHERE doi = ?",
                (doi,),
            ).fetchone()
        return int(row["id"]) if row else None
