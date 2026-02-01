from __future__ import annotations

from pathlib import Path
import os
import re
from typing import Any

from .config import load_config
from .db import SQLiteDAO
from .md_renderer import json_to_markdown
from .pdf_manager import suggest_pdf_filename


AUTO_START = "<!--AUTO-START-->"
AUTO_END = "<!--AUTO-END-->"


def _split_front_matter(md_text: str) -> tuple[str, str]:
    if not md_text.startswith("---"):
        return "", md_text
    parts = md_text.split("\n")
    if len(parts) < 3:
        return "", md_text
    try:
        end_idx = parts[1:].index("---") + 1
    except ValueError:
        return "", md_text
    front = "\n".join(parts[: end_idx + 1])
    body = "\n".join(parts[end_idx + 1 :]).lstrip("\n")
    return front, body


def _extract_pdf_link(md_text: str) -> str | None:
    match = re.search(r"\[PDF\]\(([^)]+)\)", md_text)
    if not match:
        return None
    return match.group(1).strip()


def _build_pdf_relative_link(
    work: dict[str, Any],
    md_path: Path,
    pdf_dir: str,
) -> str:
    pdf_path = work.get("pdf_local_path")
    if pdf_path:
        pdf_path = Path(pdf_path)
    else:
        pdf_path = Path(pdf_dir) / suggest_pdf_filename(work)
    md_dir = md_path.parent
    rel = os.path.relpath(str(pdf_path), str(md_dir))
    return Path(rel).as_posix()


def _build_auto_block(body: str, pdf_link: str) -> str:
    body_lines = body.splitlines()
    if body_lines and body_lines[0].startswith("# "):
        header = body_lines[0]
        rest = "\n".join(body_lines[1:]).lstrip("\n")
        auto_body = f"{header}\n\n[PDF]({pdf_link})\n\n{rest}".strip()
    else:
        auto_body = f"[PDF]({pdf_link})\n\n{body}".strip()
    return f"{AUTO_START}\n{auto_body}\n{AUTO_END}"


def sync_work_to_obsidian(
    work_id: int,
    analysis_json: dict[str, Any],
    vault_dir: str | None = None,
) -> str:
    """
    Write/update Markdown for a work in Obsidian vault.

    The auto-generated block is replaced on each run; manual notes outside it
    are preserved.
    """
    cfg = load_config()
    dao = SQLiteDAO(cfg.storage.sqlite_path)
    dao.create_tables()

    work = dao.get_work_by_id(work_id)
    if not work:
        raise ValueError(f"Work not found: {work_id}")

    vault_dir = vault_dir or cfg.storage.obsidian_vault
    if not vault_dir:
        raise ValueError("obsidian_vault is not configured")
    vault_path = Path(vault_dir)
    papers_dir = vault_path / "papers"
    papers_dir.mkdir(parents=True, exist_ok=True)

    md_path = papers_dir / f"{work_id}.md"
    markdown_full = json_to_markdown(work, analysis_json)
    front_matter, body = _split_front_matter(markdown_full)

    pdf_link = _build_pdf_relative_link(
        work, md_path=md_path, pdf_dir=cfg.storage.pdf_dir
    )
    auto_block = _build_auto_block(body, pdf_link=pdf_link)

    manual_part = ""
    if md_path.exists():
        existing = md_path.read_text(encoding="utf-8")
        _, existing_body = _split_front_matter(existing)
        existing_body = re.sub(
            re.compile(
                re.escape(AUTO_START) + r".*?" + re.escape(AUTO_END),
                re.DOTALL,
            ),
            "",
            existing_body,
        ).strip("\n")
        manual_part = existing_body.strip()

    pieces = [front_matter, "", auto_block]
    if manual_part:
        pieces.extend(["", manual_part])
    content = "\n".join(pieces).strip() + "\n"
    md_path.write_text(content, encoding="utf-8")

    dao.mark_md_path(work_id, str(md_path.resolve()))

    return str(md_path)


def validate_consistency(work: dict[str, Any], vault_dir: str | None = None) -> dict[str, Any]:
    """
    Validate DB path, file existence, and PDF link availability.
    """
    cfg = load_config()
    vault_dir = vault_dir or cfg.storage.obsidian_vault
    errors: list[str] = []

    md_path = work.get("md_path")
    if not md_path:
        return {"ok": False, "errors": ["md_path_missing"]}

    md_path_obj = Path(md_path)
    if not md_path_obj.is_absolute():
        if not vault_dir:
            return {"ok": False, "errors": ["vault_dir_missing"]}
        md_path_obj = Path(vault_dir) / md_path_obj

    if not md_path_obj.exists():
        errors.append("md_file_missing")
        return {"ok": False, "errors": errors}

    content = md_path_obj.read_text(encoding="utf-8")
    link = _extract_pdf_link(content)
    if not link:
        errors.append("pdf_link_missing")
        return {"ok": False, "errors": errors}

    if link.startswith("http://") or link.startswith("https://"):
        return {"ok": True, "errors": []}

    pdf_path = (md_path_obj.parent / link).resolve()
    if not pdf_path.exists():
        errors.append("pdf_missing")
        return {"ok": False, "errors": errors}

    return {"ok": True, "errors": []}
