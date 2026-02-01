from __future__ import annotations

from pathlib import Path

from lit import pdf_extract


def test_extract_clean_and_chunk(tmp_path: Path, monkeypatch):
    pdf_path = tmp_path / "sample.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    def _fake_extract(_):
        return [
            {"page": 1, "text": "Hel-\nlo   world\n\nPara  two"},
            {"page": 2, "text": "Another   para"},
        ]

    monkeypatch.setattr(pdf_extract, "_extract_with_pymupdf", _fake_extract)

    result = pdf_extract.extract_pdf_text(pdf_path, max_chars=20, chunk_strategy="paragraph")
    assert result["full_text"].startswith("Hello world")
    assert all(len(chunk["text"]) <= 20 for chunk in result["chunks"])


def test_extract_error_handling(tmp_path: Path, monkeypatch):
    pdf_path = tmp_path / "bad.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    def _boom(_):
        raise RuntimeError("boom")

    monkeypatch.setattr(pdf_extract, "_extract_with_pymupdf", _boom)

    result = pdf_extract.extract_pdf_text(pdf_path)
    assert result["error"] == "extract_failed"
    assert "boom" in result["message"]
