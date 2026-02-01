from __future__ import annotations

import re
from pathlib import Path

from lit.db import SQLiteDAO
from lit.obsidian_sync import AUTO_END, AUTO_START, sync_work_to_obsidian, validate_consistency


def _fake_config(db_path: str, vault_dir: str, pdf_dir: str):
    class _Storage:
        pass

    class _Config:
        pass

    storage = _Storage()
    storage.sqlite_path = db_path
    storage.obsidian_vault = vault_dir
    storage.pdf_dir = pdf_dir

    cfg = _Config()
    cfg.storage = storage
    return cfg


def _analysis(problem: str) -> dict:
    return {
        "problem": problem,
        "methods": "m",
        "key_findings": ["a", "b", "c"],
        "why_it_matters": "w",
        "limitations": "l",
        "keywords": ["k1", "k2", "k3"],
        "related_concepts": ["c"],
        "related_methods": ["m1"],
        "confidence": 0.5,
    }


def test_obsidian_idempotent_replace(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "db.sqlite"
    vault_dir = tmp_path / "vault"
    pdf_dir = tmp_path / "pdfs"
    vault_dir.mkdir()
    pdf_dir.mkdir()

    dao = SQLiteDAO(str(db_path))
    dao.create_tables()
    work_id, _, _ = dao.upsert_work_with_status(
        {
            "title": "Paper A",
            "authors": ["Alice"],
            "year": 2024,
            "pdf_local_path": str(pdf_dir / "a.pdf"),
        },
        preserve_fields=False,
    )

    monkeypatch.setattr(
        "lit.obsidian_sync.load_config",
        lambda: _fake_config(str(db_path), str(vault_dir), str(pdf_dir)),
    )

    md_path = sync_work_to_obsidian(work_id, _analysis("p1"))
    md_file = Path(md_path)
    content = md_file.read_text(encoding="utf-8")
    content += "\n\n## Notes\nManual note"
    md_file.write_text(content, encoding="utf-8")

    sync_work_to_obsidian(work_id, _analysis("p2"))
    updated = md_file.read_text(encoding="utf-8")

    assert "Manual note" in updated
    auto_block = re.search(
        re.escape(AUTO_START) + r"(.*?)" + re.escape(AUTO_END),
        updated,
        flags=re.DOTALL,
    )
    assert auto_block
    assert "p2" in auto_block.group(1)
    assert "p1" not in auto_block.group(1)


def test_obsidian_relative_pdf_link(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "db.sqlite"
    vault_dir = tmp_path / "vault"
    pdf_dir = vault_dir / "pdfs"
    vault_dir.mkdir()
    pdf_dir.mkdir()
    (pdf_dir / "a.pdf").write_bytes(b"%PDF-1.4")

    dao = SQLiteDAO(str(db_path))
    dao.create_tables()
    work_id, _, _ = dao.upsert_work_with_status(
        {
            "title": "Paper B",
            "authors": ["Bob"],
            "year": 2023,
            "pdf_local_path": str(pdf_dir / "a.pdf"),
        },
        preserve_fields=False,
    )

    monkeypatch.setattr(
        "lit.obsidian_sync.load_config",
        lambda: _fake_config(str(db_path), str(vault_dir), str(pdf_dir)),
    )

    md_path = sync_work_to_obsidian(work_id, _analysis("p"))
    text = Path(md_path).read_text(encoding="utf-8")
    assert "[PDF](../pdfs/a.pdf)" in text


def test_validate_consistency(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "db.sqlite"
    vault_dir = tmp_path / "vault"
    pdf_dir = vault_dir / "pdfs"
    vault_dir.mkdir()
    pdf_dir.mkdir()
    (pdf_dir / "a.pdf").write_bytes(b"%PDF-1.4")

    dao = SQLiteDAO(str(db_path))
    dao.create_tables()
    work_id, _, _ = dao.upsert_work_with_status(
        {
            "title": "Paper C",
            "authors": ["Cora"],
            "year": 2022,
            "pdf_local_path": str(pdf_dir / "a.pdf"),
        },
        preserve_fields=False,
    )

    monkeypatch.setattr(
        "lit.obsidian_sync.load_config",
        lambda: _fake_config(str(db_path), str(vault_dir), str(pdf_dir)),
    )

    md_path = sync_work_to_obsidian(work_id, _analysis("p"))
    work = dao.get_work_by_id(work_id)
    ok = validate_consistency(work, vault_dir=str(vault_dir))
    assert ok["ok"] is True

    broken = Path(md_path).read_text(encoding="utf-8").replace("../pdfs/a.pdf", "../pdfs/missing.pdf")
    Path(md_path).write_text(broken, encoding="utf-8")
    bad = validate_consistency(work, vault_dir=str(vault_dir))
    assert bad["ok"] is False
