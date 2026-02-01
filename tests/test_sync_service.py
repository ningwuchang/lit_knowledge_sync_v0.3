from __future__ import annotations

from pathlib import Path

from lit.config import OpenAlexConfig
from lit.db import SQLiteDAO
from lit.sync_service import SyncService


class DummyClient:
    def __init__(self, works_by_keyword: dict[str, list[dict]]):
        self.works_by_keyword = works_by_keyword
        self.config = OpenAlexConfig()
        self.last_from_updated_date: str | None = None

    def search_works(self, keyword: str, from_updated_date=None, per_page=200):
        self.last_from_updated_date = from_updated_date
        for item in self.works_by_keyword.get(keyword, []):
            yield item


def _make_dao(tmp_path: Path) -> SQLiteDAO:
    db_path = tmp_path / "test.db"
    dao = SQLiteDAO(str(db_path))
    dao.create_tables()
    return dao


def test_sync_dedup(tmp_path: Path):
    dao = _make_dao(tmp_path)
    keyword = "rag"
    works = [
        {"openalex_id": "OA:1", "title": "A", "updated_date": "2025-01-01T00:00:00Z"},
        {"openalex_id": "OA:1", "title": "A2", "updated_date": "2025-01-01T00:00:00Z"},
    ]
    client = DummyClient({keyword: works})
    service = SyncService(dao, client)

    stats, cursor_out = service.sync_keyword(keyword)
    assert stats.inserted == 1

    with dao._connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS cnt FROM works_raw").fetchone()
        assert row["cnt"] == 1


def test_preserve_manual_fields(tmp_path: Path):
    dao = _make_dao(tmp_path)
    keyword = "rag"

    dao.upsert_work_with_status(
        {
            "openalex_id": "OA:2",
            "title": "Seed",
            "interest_level": 1,
            "md_path": "note.md",
            "pdf_local_path": "a.pdf",
        },
        preserve_fields=False,
    )

    client = DummyClient(
        {
            keyword: [
                {
                    "openalex_id": "OA:2",
                    "title": "Updated",
                    "interest_level": -1,
                    "md_path": None,
                    "pdf_local_path": None,
                    "updated_date": "2025-01-02T00:00:00Z",
                }
            ]
        }
    )
    service = SyncService(dao, client)
    service.sync_keyword(keyword)

    with dao._connect() as conn:
        row = conn.execute(
            "SELECT interest_level, md_path, pdf_local_path FROM works_raw WHERE openalex_id = ?",
            ("OA:2",),
        ).fetchone()
        assert row["interest_level"] == 1
        assert row["md_path"] == "note.md"
        assert row["pdf_local_path"] == "a.pdf"


def test_cursor_update(tmp_path: Path):
    dao = _make_dao(tmp_path)
    keyword = "vector"
    works = [
        {"openalex_id": "OA:3", "updated_date": "2025-01-01T00:00:00Z"},
        {"openalex_id": "OA:4", "updated_date": "2025-01-03T00:00:00Z"},
    ]
    client = DummyClient({keyword: works})
    service = SyncService(dao, client)

    stats, cursor_out = service.sync_keyword(keyword)
    assert cursor_out == "2025-01-03T00:00:00Z"
    assert dao.get_cursor("openalex", keyword) == "2025-01-03T00:00:00Z"

    service.sync_keyword(keyword)
    assert client.last_from_updated_date == "2025-01-03T00:00:00Z"
