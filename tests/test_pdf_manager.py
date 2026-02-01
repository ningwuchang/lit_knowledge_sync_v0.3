from __future__ import annotations

from pathlib import Path

from lit.db import SQLiteDAO
from lit.pdf_manager import attach_pdf, suggest_pdf_filename


def test_suggest_pdf_filename_sanitize():
    work = {
        "year": 2024,
        "authors": ["Ada Lovelace"],
        "title": "A Study on: RAG/LLM? * Systems",
    }
    filename = suggest_pdf_filename(work)
    assert filename.endswith(".pdf")
    assert "2024_Ada_Lovelace_A_Study_on_RAG_LLM_Systems.pdf" == filename


def test_attach_pdf_updates_db(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "test.db"
    pdf_dir = tmp_path / "pdfs"
    pdf_dir.mkdir()

    dao = SQLiteDAO(str(db_path))
    dao.create_tables()
    row_id, _, _ = dao.upsert_work_with_status(
        {
            "openalex_id": "OA:10",
            "title": "PDF Test",
            "authors": ["Grace Hopper"],
            "year": 2023,
        },
        preserve_fields=False,
    )

    src_pdf = tmp_path / "source.pdf"
    src_pdf.write_bytes(b"%PDF-1.4 test")

    def _fake_load_config():
        class _Storage:
            pass

        class _Config:
            pass

        storage = _Storage()
        storage.sqlite_path = str(db_path)
        storage.pdf_dir = str(pdf_dir)

        cfg = _Config()
        cfg.storage = storage
        return cfg

    monkeypatch.setattr("lit.pdf_manager.load_config", _fake_load_config)

    dest_path = attach_pdf(row_id, str(src_pdf))
    assert Path(dest_path).exists()

    work = dao.get_work_by_id(row_id)
    assert work["pdf_local_path"] == dest_path
