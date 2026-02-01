from __future__ import annotations

import json
from pathlib import Path
import typer
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

from .client import OpenAlexClient
from .config import load_config
from .db import SQLiteDAO
from .logging import init_logging
from .obsidian_sync import sync_work_to_obsidian
from .openai_provider import OpenAIProvider
from .pdf_extract import extract_pdf_text
from .pdf_manager import (
    attach_pdf,
    copy_pdf_to_dir,
    register_pdf_index,
    sanitize_windows_filename,
    scan_pdf_dir_and_update_db,
)
from .pdf_importer import (
    extract_metadata_simple,
    extract_metadata_with_pages,
    split_pdf_by_ranges,
)
from .sync_service import SyncService


app = typer.Typer(help="lit_knowledge_sync CLI")
pdf_app = typer.Typer(help="PDF management commands")
llm_app = typer.Typer(help="LLM pipeline commands")
app.add_typer(pdf_app, name="pdf")
app.add_typer(llm_app, name="llm")


@app.callback()
def main(
    config_path: str = typer.Option(
        None, "--config", "-c", help="Path to config.yaml"
    ),
):
    config = load_config(config_path)
    init_logging(
        log_path=config.logging.file,
        level=config.logging.level,
        console=config.logging.console,
        rotate=config.logging.rotate.enabled,
        max_bytes=config.logging.rotate.max_bytes,
        backup_count=config.logging.rotate.backup_count,
    )


@app.command()
def sync(
    keyword_group: str = typer.Option(
        "default",
        "--keyword-group",
        help="Topic group name or 'default' for all enabled topics",
    ),
):
    """Sync OpenAlex works by keyword group."""
    cfg = load_config()
    dao = SQLiteDAO(cfg.storage.sqlite_path)
    client = OpenAlexClient(cfg.openalex)
    service = SyncService(dao, client)

    topics = cfg.topics
    if keyword_group != "default":
        topics = [t for t in topics if t.name == keyword_group]
    else:
        topics = [t for t in topics if t.enabled]

    if not topics:
        typer.echo("No topics found for the given keyword group.")
        raise typer.Exit(code=1)

    total = {"inserted": 0, "updated": 0, "skipped": 0, "errors": 0}
    for topic in topics:
        for keyword in topic.keywords:
            stats, cursor_out = service.sync_keyword(keyword)
            total["inserted"] += stats.inserted
            total["updated"] += stats.updated
            total["skipped"] += stats.skipped
            total["errors"] += stats.errors
            typer.echo(
                f"[{topic.name}] {keyword}: "
                f"+{stats.inserted} ~{stats.updated} "
                f"skip {stats.skipped} err {stats.errors} "
                f"cursor {cursor_out}"
            )

    typer.echo(
        "TOTAL: "
        f"+{total['inserted']} ~{total['updated']} "
        f"skip {total['skipped']} err {total['errors']}"
    )


@pdf_app.command("scan")
def pdf_scan():
    """Scan pdf_dir and update DB based on pdf_index.json."""
    cfg = load_config()
    stats = scan_pdf_dir_and_update_db(cfg.storage.pdf_dir)
    typer.echo(json.dumps(stats, ensure_ascii=False))


@pdf_app.command("attach")
def pdf_attach(
    work_id: int = typer.Option(..., "--work-id", help="Work ID in works_raw"),
    path: str = typer.Option(..., "--path", help="Path to PDF file"),
):
    """Attach a local PDF to a work and update DB/index."""
    new_path = attach_pdf(work_id, path)
    typer.echo(new_path)


@pdf_app.command("import")
def pdf_import(
    path: str = typer.Option(..., "--path", help="Path to PDF file"),
    source: str = typer.Option("pdf_import", "--source", help="Source tag to store in source_keyword"),
    mode: str = typer.Option(
        "article",
        "--mode",
        help="Import mode: article or proceeding",
    ),
):
    """Parse a PDF and import metadata into DB (article or proceedings)."""
    cfg = load_config()
    dao = SQLiteDAO(cfg.storage.sqlite_path)
    dao.create_tables()

    provider_name = (cfg.llm.provider or "openai").lower()
    if provider_name == "openai":
        provider = OpenAIProvider(cfg.llm.openai)
    elif provider_name == "deepseek":
        provider = OpenAIProvider(cfg.llm.deepseek)
    else:
        typer.echo(f"Unsupported provider: {provider_name}")
        raise typer.Exit(code=1)

    mode = (mode or "article").strip().lower()
    if mode not in {"article", "proceeding"}:
        typer.echo("Invalid mode. Use --mode article or --mode proceeding.")
        raise typer.Exit(code=1)

    imported = 0
    if mode == "article":
        papers = extract_metadata_simple(path, provider)
        if not papers:
            typer.echo("No paper detected.")
            raise typer.Exit(code=1)
        paper = papers[0]
        dest = copy_pdf_to_dir(path, cfg.storage.pdf_dir, overwrite=True)
        work = {
            "title": paper.get("title") or None,
            "authors": paper.get("authors") or [],
            "year": paper.get("year"),
            "journal": paper.get("journal") or None,
            "doi": paper.get("doi") or None,
            "type": "article",
            "source_keyword": source,
            "pdf_local_path": str(dest),
        }
        row_id, _, _ = dao.upsert_work_with_status(work, preserve_fields=True)
        dao.mark_pdf_attached(row_id, str(dest))
        register_pdf_index(work, dest, cfg.storage.pdf_dir)
        imported = 1
    else:
        papers, _total_pages = extract_metadata_with_pages(path, provider)
        if not papers:
            typer.echo("No papers detected.")
            raise typer.Exit(code=1)

        common_journal = next((p.get("journal") for p in papers if p.get("journal")), None)
        common_year = next((p.get("year") for p in papers if p.get("year") is not None), None)

        for paper in papers:
            if not paper.get("journal") and common_journal:
                paper["journal"] = common_journal
            if paper.get("year") is None and common_year is not None:
                paper["year"] = common_year

        split_items = split_pdf_by_ranges(
            path, papers, cfg.storage.pdf_dir, sanitize_windows_filename
        )

        for paper in split_items:
            work = {
                "title": paper.get("title") or None,
                "authors": paper.get("authors") or [],
                "year": paper.get("year"),
                "journal": paper.get("journal") or None,
                "doi": paper.get("doi") or None,
                "type": "proceeding",
                "source_keyword": source,
                "pdf_local_path": paper.get("pdf_path"),
            }
            row_id, _, _ = dao.upsert_work_with_status(work, preserve_fields=True)
            if paper.get("pdf_path"):
                dao.mark_pdf_attached(row_id, str(paper.get("pdf_path")))
            register_pdf_index(work, paper.get("pdf_path"), cfg.storage.pdf_dir)
            imported += 1

    typer.echo(f"Imported {imported} papers from {path}")


@llm_app.command("run")
def llm_run(
    limit: int = typer.Option(10, "--limit", help="Max pending works to process"),
):
    """Run LLM pipeline on pending works and write Obsidian notes."""
    cfg = load_config()
    dao = SQLiteDAO(cfg.storage.sqlite_path)
    dao.create_tables()

    provider_name = (cfg.llm.provider or "openai").lower()
    if provider_name == "openai":
        provider = OpenAIProvider(cfg.llm.openai)
    elif provider_name == "deepseek":
        provider = OpenAIProvider(cfg.llm.deepseek)
    else:
        typer.echo(f"Unsupported provider: {provider_name}")
        raise typer.Exit(code=1)

    works = dao.get_pending_llm_jobs(limit=limit)
    for work in works:
        pdf_path = work.get("pdf_local_path")
        if not pdf_path or not Path(pdf_path).exists():
            typer.echo(f"skip {work['id']}: pdf missing")
            continue
        result = extract_pdf_text(pdf_path, max_chars=20000, chunk_strategy="paragraph")
        if result.get("error"):
            typer.echo(f"skip {work['id']}: extract error {result.get('message')}")
            continue
        analysis = provider.call_llm(result["chunks"])
        md_path = sync_work_to_obsidian(work["id"], analysis)
        typer.echo(f"ok {work['id']} -> {md_path}")


@app.command()
def doctor(
    check_network: bool = typer.Option(
        False, "--check-network", help="Check OpenAlex connectivity"
    ),
):
    """Diagnostics and environment checks."""
    cfg = load_config()
    issues = []

    # Config completeness
    if not cfg.storage.sqlite_path:
        issues.append("config: sqlite_path missing")
    if not cfg.storage.pdf_dir:
        issues.append("config: pdf_dir missing")
    if not cfg.storage.obsidian_vault:
        issues.append("config: obsidian_vault missing")
    if not cfg.openalex.email:
        issues.append("config: openalex.email missing")

    # DB writable
    try:
        db_path = Path(cfg.storage.sqlite_path)
        if db_path.parent and not db_path.parent.exists():
            db_path.parent.mkdir(parents=True, exist_ok=True)
        dao = SQLiteDAO(str(db_path))
        dao.create_tables()
        issues.append(f"db: ok ({db_path})")
    except Exception as exc:
        issues.append(f"db: error {exc}")

    # Vault exists
    vault_ok = Path(cfg.storage.obsidian_vault).exists()
    issues.append(f"vault: {'ok' if vault_ok else 'missing'}")

    # pdf_dir permissions
    pdf_dir = Path(cfg.storage.pdf_dir)
    if not pdf_dir.exists():
        try:
            pdf_dir.mkdir(parents=True, exist_ok=True)
            issues.append("pdf_dir: created")
        except Exception as exc:
            issues.append(f"pdf_dir: missing ({exc})")
    if pdf_dir.exists():
        try:
            test_path = pdf_dir / ".perm_test"
            test_path.write_text("ok", encoding="utf-8")
            test_path.unlink()
            issues.append("pdf_dir: ok")
        except Exception as exc:
            issues.append(f"pdf_dir: not writable ({exc})")

    # LLM key set
    provider = (cfg.llm.provider or "openai").lower()
    if provider == "openai":
        key = cfg.llm.openai.api_key
    else:
        key = cfg.llm.deepseek.api_key
    if not key:
        issues.append("llm: api_key missing")
    elif key.strip().startswith("${") and key.strip().endswith("}"):
        env_name = key.strip()[2:-1]
        issues.append(f"llm: api_key missing (set env {env_name})")
    else:
        issues.append("llm: ok")

    # OpenAlex connectivity (optional)
    if check_network:
        try:
            req = Request(cfg.openalex.base_url, headers={"User-Agent": "lit_knowledge_sync/0.1"})
            with urlopen(req, timeout=5):
                issues.append("openalex: ok")
        except (URLError, HTTPError) as exc:
            issues.append(f"openalex: error {exc}")
    else:
        issues.append("openalex: skipped (use --check-network)")

    for line in issues:
        typer.echo(line)
