from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import uuid
from typing import Any, Iterable

from .client import OpenAlexClient
from .config import load_config
from .db import SQLiteDAO
from .pdf_manager import download_pdf


def _parse_updated_date(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


@dataclass
class SyncStats:
    inserted: int = 0
    updated: int = 0
    skipped: int = 0
    errors: int = 0


class SyncService:
    """Incremental sync service for OpenAlex works by keyword."""

    def __init__(self, dao: SQLiteDAO, client: OpenAlexClient, source: str = "openalex") -> None:
        self.dao = dao
        self.client = client
        self.source = source

    def sync_keyword(
        self,
        keyword: str,
        cursor_in: str | None = None,
        per_page: int | None = None,
    ) -> tuple[SyncStats, str | None]:
        """
        Sync works for a single keyword.

        The cursor is stored as an updated_date waterline. The same cursor can be
        re-run safely because upsert enforces unique constraints and preserves
        manual fields.
        """
        self.dao.create_tables()
        if cursor_in is None:
            cursor_in = self.dao.get_cursor(self.source, keyword)

        run_id = uuid.uuid4().hex
        self.dao.start_run(run_id, self.source, keyword, cursor_in)

        stats = SyncStats()
        max_dt: datetime | None = None
        max_dt_raw: str | None = None

        status = "success"
        message = None

        try:
            for work in self.client.search_works(
                keyword,
                from_updated_date=cursor_in,
                per_page=per_page or self.client.config.per_page,
            ):
                try:
                    if not work.get("openalex_id") and not work.get("doi"):
                        stats.skipped += 1
                        continue
                    work = dict(work)
                    work.setdefault("source_keyword", keyword)
                    row_id, inserted, updated = self.dao.upsert_work_with_status(
                        work, preserve_fields=True
                    )
                    if inserted:
                        stats.inserted += 1
                    elif updated:
                        stats.updated += 1
                    else:
                        stats.skipped += 1

                    pdf_url = work.get("pdf_url")
                    if pdf_url:
                        try:
                            current = self.dao.get_work_by_id(row_id)
                        except Exception:
                            current = None
                        if current:
                            pdf_local = current.get("pdf_local_path")
                            if not pdf_local:
                                cfg = load_config()
                                dest = download_pdf(current, str(pdf_url), pdf_dir=cfg.storage.pdf_dir)
                                self.dao.mark_pdf_attached(row_id, dest)

                    updated_date = work.get("updated_date")
                    parsed = _parse_updated_date(updated_date)
                    if parsed and (max_dt is None or parsed > max_dt):
                        max_dt = parsed
                        max_dt_raw = str(updated_date)
                except Exception:
                    stats.errors += 1
                    continue
        except Exception as exc:
            status = "failed"
            message = str(exc)

        cursor_out = max_dt_raw or cursor_in
        self.dao.finish_run(
            run_id=run_id,
            cursor_out=cursor_out,
            inserted_count=stats.inserted,
            updated_count=stats.updated,
            skipped_count=stats.skipped,
            error_count=stats.errors,
            status=status,
            message=message,
        )

        if status == "success" and cursor_out:
            self.dao.set_cursor(self.source, keyword, cursor_out)

        return stats, cursor_out
