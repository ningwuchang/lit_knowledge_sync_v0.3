from __future__ import annotations

import json
import math
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

import pandas as pd
import streamlit as st

from lit.client import OpenAlexClient
from lit.config import load_config as load_app_config
from lit.db import SQLiteDAO
from lit.openai_provider import OpenAIProvider
from lit.pdf_manager import download_pdf
from lit.pdf_extract import extract_pdf_text
from lit.sync_service import SyncService

from .config import AppConfig, load_config, resolve_config_path, save_config
from .db import (
    build_md_content,
    connect,
    get_columns,
    load_recent_dbs,
    load_works,
    normalize_updates,
    remember_recent_db,
    save_recent_dbs,
    update_row,
)
from .utils import (
    doi_to_url,
    normalize_doi,
    now_iso,
    open_local_path,
    openalex_to_url,
    resolve_path,
    sanitize_windows_filename,
)


@st.cache_resource
def get_conn_cached(db_path: str):
    return connect(db_path)


@st.cache_data(show_spinner=False)
def load_works_cached(db_path: str, table: str, data_version: int) -> pd.DataFrame:
    conn = get_conn_cached(db_path)
    return load_works(conn, table)


@st.cache_data(show_spinner=False)
def load_row_cached(db_path: str, table: str, row_id: int, data_version: int) -> Dict[str, Any] | None:
    conn = get_conn_cached(db_path)
    df = pd.read_sql_query(f"SELECT * FROM {table} WHERE id = ?", conn, params=[row_id])
    if df.empty:
        return None
    return df.iloc[0].to_dict()


def init_state_defaults(cfg: AppConfig, cfg_path: Path) -> None:
    st.session_state.setdefault("config_path_input", str(cfg_path))
    st.session_state.setdefault("loaded_config_path", str(cfg_path))
    st.session_state.setdefault("db_path_input", cfg.db_path)
    st.session_state.setdefault("table_name_input", cfg.table)
    st.session_state.setdefault("pdf_dir_input", cfg.pdf_dir)
    st.session_state.setdefault("md_dir_input", cfg.md_dir)
    st.session_state.setdefault("page_size_input", int(cfg.page_size))
    st.session_state.setdefault("max_recent_dbs_input", int(cfg.max_recent_dbs))
    st.session_state.setdefault("recent_dbs", load_recent_dbs(Path(cfg.recent_db_store)))
    st.session_state.setdefault("last_db_path", "")
    st.session_state.setdefault("dialog_type", None)
    st.session_state.setdefault("dialog_row_id", None)
    st.session_state.setdefault("data_version", 0)


def apply_config_to_state(cfg: AppConfig) -> None:
    st.session_state.db_path_input = cfg.db_path
    st.session_state.table_name_input = cfg.table
    st.session_state.pdf_dir_input = cfg.pdf_dir
    st.session_state.md_dir_input = cfg.md_dir
    st.session_state.page_size_input = int(cfg.page_size)
    st.session_state.max_recent_dbs_input = int(cfg.max_recent_dbs)
    st.session_state.recent_dbs = load_recent_dbs(Path(cfg.recent_db_store))
    st.session_state.last_db_path = ""


def current_config_from_state(cfg: AppConfig) -> AppConfig:
    return AppConfig(
        db_path=st.session_state.db_path_input,
        table=st.session_state.table_name_input,
        pdf_dir=st.session_state.pdf_dir_input,
        md_dir=st.session_state.md_dir_input,
        obsidian_vault=cfg.obsidian_vault,
        recent_db_store=cfg.recent_db_store,
        uploaded_db_dir=cfg.uploaded_db_dir,
        page_size=int(st.session_state.page_size_input),
        max_recent_dbs=int(st.session_state.max_recent_dbs_input),
        verify_file_paths=bool(cfg.verify_file_paths),
    )


def bump_data_version() -> None:
    st.session_state.data_version += 1


def values_equal(field: str, new_val: Any, old_val: Any) -> bool:
    new_norm = normalize_updates({field: new_val}).get(field)
    old_norm = normalize_updates({field: old_val}).get(field)
    return new_norm == old_norm


def update_if_changed(conn, table: str, row_id: int, field: str, new_val: Any, old_val: Any) -> bool:
    if values_equal(field, new_val, old_val):
        return False
    updates = normalize_updates({field: new_val})
    updates["updated_date"] = now_iso()
    updated = update_row(conn, table, str(row_id), updates)
    return updated


def _resolve_pdf_path(path_str: str, pdf_dir: str) -> Path | None:
    return resolve_path(path_str, base_dir=pdf_dir)


def _resolve_md_path(path_str: str, md_dir: str, obsidian_vault: str) -> Path | None:
    if not path_str:
        return None
    raw = Path(path_str)
    if raw.is_absolute():
        return raw
    candidates = []
    if obsidian_vault:
        candidates.append(Path(obsidian_vault) / raw)
    if md_dir:
        candidates.append(Path(md_dir) / raw)
    for cand in candidates:
        if cand.exists():
            return cand.resolve()
    return (candidates[0] if candidates else raw).resolve()


def _yaml_escape(value: str) -> str:
    text = value.replace('"', '\\"')
    return f'"{text}"'


def _yaml_list(values: list[str]) -> str:
    if not values:
        return "[]"
    items = ", ".join(_yaml_escape(v) for v in values)
    return f"[{items}]"


def _parse_authors(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value if v]
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return [value]
        if isinstance(parsed, list):
            return [str(v) for v in parsed if v]
        if parsed:
            return [str(parsed)]
    return []


def _split_front_matter(text: str) -> tuple[list[str], str]:
    if not text.startswith("---"):
        return [], text
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return [], text
    front = lines[: end_idx + 1]
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    return front, body


def _load_template_text(obsidian_vault: str) -> str:
    candidates = []
    if obsidian_vault:
        candidates.append(Path(obsidian_vault) / "template" / "Paper.md")
        candidates.append(Path(obsidian_vault) / "template" / "paper.md")
    candidates.append(Path("vault/template/Paper.md"))
    candidates.append(Path("vault/template/paper.md"))
    for path in candidates:
        if path.exists():
            return path.read_text(encoding="utf-8")
    raise FileNotFoundError("Template not found (vault/template/Paper.md)")


def _build_pdf_link(work: dict[str, Any], md_path: Path, pdf_dir: str) -> str | None:
    pdf_path = work.get("pdf_local_path")
    if not pdf_path:
        return None
    pdf_path = Path(pdf_path)
    if not pdf_path.is_absolute():
        pdf_path = (Path(pdf_dir) / pdf_path).resolve()
    try:
        rel = pdf_path.relative_to(md_path.parent)
        return rel.as_posix()
    except Exception:
        return pdf_path.as_posix()


def _render_md_from_template(
    template_text: str,
    work: dict[str, Any],
    analysis: dict[str, Any],
    pdf_link: str | None,
) -> str:
    title = (work.get("title") or "Untitled").strip()
    authors = _parse_authors(work.get("authors"))
    year = work.get("year")
    journal = work.get("journal")
    doi = work.get("doi")
    keywords = analysis.get("keywords") or []
    date_str = datetime.now().strftime("%Y-%m-%d")

    front_lines, _ = _split_front_matter(template_text)
    if not front_lines:
        front_lines = ["---", "---"]

    rendered_front: list[str] = []
    for line in front_lines:
        stripped = line.strip()
        if stripped.startswith("title:"):
            rendered_front.append(f"title: {_yaml_escape(str(title))}")
        elif stripped.startswith("authors:"):
            rendered_front.append(f"authors: {_yaml_list([str(a) for a in authors])}")
        elif stripped.startswith("year:"):
            rendered_front.append(f"year: {year if year is not None else ''}".rstrip())
        elif stripped.startswith("journal:"):
            rendered_front.append(f"journal: {_yaml_escape(str(journal))}" if journal else "journal:")
        elif stripped.startswith("doi:"):
            rendered_front.append(f"doi: {_yaml_escape(str(doi))}" if doi else "doi:")
        elif stripped.startswith("keywords:"):
            rendered_front.append(f"keywords: {_yaml_list([str(k) for k in keywords])}")
        else:
            rendered_front.append(line.replace("{{date:YYYY-MM-DD}}", date_str))

    def _bullets(items: list[str]) -> list[str]:
        if not items:
            return ["-"]
        return [f"- {item}" for item in items]

    related_concepts = analysis.get("related_concepts") or []
    related_methods = analysis.get("related_methods") or []
    key_findings = analysis.get("key_findings") or []

    body_lines = [
        f"# {title}",
        "",
    ]
    if pdf_link:
        body_lines.extend([f"[PDF]({pdf_link})", ""])

    body_lines.extend(
        [
            "## 1. Research Problem",
            analysis.get("problem", "-") or "-",
            "",
            "## 2. Method / Approach",
            analysis.get("methods", "-") or "-",
            "",
            "## 3. Key Findings",
            *_bullets([str(item) for item in key_findings]),
            "",
            "## 4. Why it Matters",
            analysis.get("why_it_matters", "-") or "-",
            "",
            "## 5. Weakness / Open Questions",
            analysis.get("limitations", "-") or "-",
            "",
            "## 6. Related Concepts",
        ]
    )
    if related_concepts:
        body_lines.extend([f"- [[Concept: {item}]]" for item in related_concepts])
    else:
        body_lines.append("- [[Concept: ]]")

    body_lines.extend(["", "## 7. Related Methods"])
    if related_methods:
        body_lines.extend([f"- [[Method: {item}]]" for item in related_methods])
    else:
        body_lines.append("- [[Method: ]]")

    body = "\n".join(body_lines).strip()
    return "\n".join(rendered_front + ["", body]).strip() + "\n"


def _load_pdf_index(pdf_dir: Path) -> dict[str, dict[str, str]]:
    index_path = pdf_dir / "pdf_index.json"
    if not index_path.exists():
        return {"openalex_id": {}, "doi": {}}
    try:
        data = json.loads(index_path.read_text(encoding="utf-8") or "{}")
    except json.JSONDecodeError:
        return {"openalex_id": {}, "doi": {}}
    openalex_map = data.get("openalex_id") if isinstance(data.get("openalex_id"), dict) else {}
    doi_map = data.get("doi") if isinstance(data.get("doi"), dict) else {}
    return {"openalex_id": openalex_map, "doi": doi_map}


def _save_pdf_index(pdf_dir: Path, data: dict[str, dict[str, str]]) -> None:
    index_path = pdf_dir / "pdf_index.json"
    index_path.write_text(json.dumps(data, ensure_ascii=True, indent=2), encoding="utf-8")


def _update_pdf_index(work: dict[str, Any], pdf_dir: Path, dest: Path) -> None:
    index = _load_pdf_index(pdf_dir)
    openalex_id = work.get("openalex_id")
    doi = work.get("doi")
    if openalex_id:
        index["openalex_id"][str(openalex_id)] = dest.name
    if doi:
        index["doi"][str(doi)] = dest.name
    _save_pdf_index(pdf_dir, index)


def main() -> None:
    st.set_page_config(page_title="Literature DB Viewer", layout="wide")

    default_cfg_path = resolve_config_path()
    default_cfg = load_config(default_cfg_path)
    init_state_defaults(default_cfg, default_cfg_path)
    cfg_path = Path(st.session_state.get("loaded_config_path", str(default_cfg_path)))
    cfg = load_config(cfg_path)

    st.markdown(
        """
        <style>
        header[data-testid="stHeader"] {
            z-index: 1100;
        }
        .sticky-header {
            position: sticky;
            top: 0;
            background: rgba(255, 255, 255, 0.98);
            backdrop-filter: blur(6px);
            z-index: 1000;
            padding: 0.35rem 0.75rem 0.5rem 0.75rem;
            border-bottom: 1px solid #eee;
        }
        .header-grid {
            display: grid;
            grid-template-columns: 0.6fr 2.8fr 1.8fr 0.7fr 1.2fr 1.2fr 1.6fr 2.0fr;
            gap: 0.35rem;
            font-weight: 600;
            font-size: 1.05rem;
            color: #444;
        }
        .block-container {
            padding-top: 0.6rem;
        }
        .row-divider {
            border-bottom: 1px solid #f0f0f0;
            margin: 0.15rem 0 0.3rem 0;
        }
        .stTextInput, .stNumberInput, .stRadio, .stCheckbox, .stButton {
            margin-bottom: 0.1rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        """
        <div class="sticky-header">
            <div style="font-size:16px; font-weight:600;">Literature DB</div>
            <div class="header-grid">
                <div>ID</div>
                <div>Title</div>
                <div>Journal</div>
                <div>Year</div>
                <div>Links</div>
                <div>Interest</div>
                <div>Open</div>
                <div>Actions</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("Menu", expanded=False):
        st.subheader("Configuration")
        cfg_cols = st.columns([3, 1, 1, 1])
        with cfg_cols[0]:
            config_path_input = st.text_input("Viewer config path", key="config_path_input")
        if cfg_cols[1].button("Load"):
            loaded_cfg = load_config(Path(config_path_input))
            apply_config_to_state(loaded_cfg)
            st.session_state.loaded_config_path = config_path_input
            st.success("Viewer config loaded.")
            st.rerun()
        if cfg_cols[2].button("Save"):
            current_cfg = current_config_from_state(cfg)
            save_config(current_cfg, Path(config_path_input))
            st.success("Viewer config saved.")
        if cfg_cols[3].button("Refresh data"):
            bump_data_version()
            st.success("Data refreshed.")

        st.caption(f"Obsidian vault: {cfg.obsidian_vault or '(not set)'}")

        st.divider()
        st.subheader("Database")
        db_cols = st.columns(4)
        with db_cols[0]:
            st.text_input("SQLite DB Path", key="db_path_input")
        with db_cols[1]:
            st.text_input("Table Name", key="table_name_input")
        with db_cols[2]:
            st.text_input("PDF Directory", key="pdf_dir_input")
        with db_cols[3]:
            st.text_input("MD Directory", key="md_dir_input")

        st.subheader("Performance")
        perf_cols = st.columns(4)
        with perf_cols[0]:
            st.number_input("Page size", min_value=10, max_value=1000, step=10, key="page_size_input")
        with perf_cols[1]:
            st.number_input("Max recent items", min_value=3, max_value=30, step=1, key="max_recent_dbs_input")
        with perf_cols[2]:
            uploaded_db = st.file_uploader("Open DB file", type=["db", "sqlite", "sqlite3"])
        with perf_cols[3]:
            clear_recent = st.button("Clear recent list", use_container_width=True)

        if uploaded_db is not None:
            upload_dir = Path(cfg.uploaded_db_dir)
            upload_dir.mkdir(parents=True, exist_ok=True)
            base = sanitize_windows_filename(Path(uploaded_db.name).stem, max_len=80)
            stamp = pd.Timestamp.now().strftime("%Y%m%d_%H%M%S")
            dest = upload_dir / f"{base}_{stamp}.db"
            with open(dest, "wb") as f:
                f.write(uploaded_db.getbuffer())
            st.session_state.db_path_input = str(dest)
            st.success("DB uploaded and selected.")

        if clear_recent:
            st.session_state.recent_dbs = []
            save_recent_dbs(Path(cfg.recent_db_store), [])

        st.subheader("Recent DBs")
        if st.session_state.recent_dbs:
            for item in st.session_state.recent_dbs:
                label = Path(item).name
                if st.button(label, key=f"recent_{hash(item)}"):
                    st.session_state.db_path_input = item

        st.divider()
        st.subheader("Workflow")
        st.markdown(
            """
            1. Run `lit sync --keyword-group default` to fetch OpenAlex metadata.
            2. Use this viewer to attach PDFs and fix metadata.
            3. Generate MD via LLM (Gen MD).
            """
        )

        st.divider()
        st.subheader("Import by DOI / OpenAlex")
        import_cols = st.columns([3, 1, 1, 1])
        with import_cols[0]:
            import_input = st.text_input(
                "DOI or OpenAlex link",
                key="import_input",
                placeholder="10.xxxx/yyy or https://openalex.org/Wxxxx",
            )
        with import_cols[1]:
            import_trigger = st.button("Import", use_container_width=True)
        with import_cols[2]:
            import_update = st.checkbox("Allow update", value=True)
        with import_cols[3]:
            import_download = st.checkbox("Auto-download PDF", value=True)

        if import_trigger:
            text = (import_input or "").strip()
            if not text:
                st.warning("Please enter a DOI or OpenAlex link.")
            else:
                app_cfg = load_app_config()
                client = OpenAlexClient(app_cfg.openalex)
                work = None
                if "openalex.org" in text:
                    openalex_id = text.rstrip("/").split("/")[-1]
                    work = client.get_work_by_openalex_id(openalex_id)
                elif text.upper().startswith("W") and len(text) > 5:
                    work = client.get_work_by_openalex_id(text)
                else:
                    work = client.get_work_by_doi(text)

                if not work:
                    st.error("No work found for the given input.")
                else:
                    dao = SQLiteDAO(str(st.session_state.get("db_path_input", cfg.db_path)))
                    existing_id = None
                    if work.get("openalex_id"):
                        existing_id = dao.get_work_id_by_openalex_id(str(work["openalex_id"]))
                    if existing_id is None and work.get("doi"):
                        existing_id = dao.get_work_id_by_doi(str(work["doi"]))
                    if existing_id and not import_update:
                        st.warning(f"Work already exists (id {existing_id}).")
                    else:
                        row_id, inserted, updated = dao.upsert_work_with_status(
                            work, preserve_fields=True
                        )
                        if import_download and work.get("pdf_url"):
                            try:
                                dest = download_pdf(work, str(work["pdf_url"]), pdf_dir=cfg.pdf_dir)
                                dao.mark_pdf_attached(row_id, dest)
                            except Exception as exc:
                                st.warning(f"PDF download failed: {exc}")
                        bump_data_version()
                        st.success(f"Imported work id {row_id} (inserted={inserted}, updated={updated}).")

        st.divider()
        with st.expander("Advanced: Sync OpenAlex", expanded=False):
            app_cfg = load_app_config()
            topics = app_cfg.topics or []
            topic_names = [t.name for t in topics]
            adv_row1 = st.columns([2, 1, 1, 1])
            with adv_row1[0]:
                keyword_group = st.selectbox(
                    "Keyword group",
                    options=["default"] + topic_names + ["manual"],
                    index=0,
                )
            with adv_row1[1]:
                per_page = st.number_input(
                    "per_page",
                    min_value=10,
                    max_value=200,
                    step=10,
                    value=int(app_cfg.openalex.per_page),
                )
            with adv_row1[2]:
                max_pages = st.number_input(
                    "max_pages",
                    min_value=0,
                    max_value=1000,
                    step=1,
                    value=int(app_cfg.openalex.max_pages or 0),
                    help="0 means unlimited",
                )
            with adv_row1[3]:
                override_filters = st.checkbox("Override filters", value=False)
            adv_row2 = st.columns(4)
            with adv_row2[0]:
                cursor_override = st.text_input(
                    "cursor / from_updated_date (optional)",
                    value="",
                    help="Leave blank to use stored cursor. Use page:N for page mode.",
                )

            manual_keywords_text = st.text_area(
                "Manual keywords (one per line)",
                value="",
                height=100,
                disabled=keyword_group != "manual",
            )
            if override_filters:
                fcols = st.columns(4)
                with fcols[0]:
                    from_pub = st.text_input(
                        "from_publication_date",
                        value=app_cfg.openalex.filters.from_publication_date or "",
                    )
                with fcols[1]:
                    to_pub = st.text_input(
                        "to_publication_date",
                        value=app_cfg.openalex.filters.to_publication_date or "",
                    )
                with fcols[2]:
                    type_filter = st.text_input(
                        "type",
                        value=app_cfg.openalex.filters.type or "",
                    )
                with fcols[3]:
                    is_oa = st.selectbox(
                        "is_oa",
                        options=["(no override)", True, False],
                        index=0,
                    )
            run_sync = st.button("Sync OpenAlex", type="secondary", use_container_width=True)
            if run_sync:
                keywords: list[str] = []
                if keyword_group == "manual":
                    keywords = [k.strip() for k in manual_keywords_text.splitlines() if k.strip()]
                elif keyword_group == "default":
                    for topic in topics:
                        if topic.enabled:
                            keywords.extend(topic.keywords)
                else:
                    for topic in topics:
                        if topic.name == keyword_group:
                            keywords.extend(topic.keywords)
                            break

                if not keywords:
                    st.warning("No keywords to sync.")
                else:
                    client = OpenAlexClient(app_cfg.openalex)
                    client.config.per_page = int(per_page)
                    client.config.max_pages = int(max_pages)
                    if override_filters:
                        client.config.filters.from_publication_date = from_pub or None
                        client.config.filters.to_publication_date = to_pub or None
                        client.config.filters.type = type_filter or None
                        if is_oa != "(no override)":
                            client.config.filters.is_oa = bool(is_oa)
                    db_for_sync = st.session_state.get("db_path_input", cfg.db_path)
                    dao = SQLiteDAO(str(db_for_sync))
                    service = SyncService(dao, client)
                    cursor_in = cursor_override.strip() or None
                    rows = []
                    with st.spinner("Syncing OpenAlex..."):
                        for keyword in keywords:
                            stats, cursor_out = service.sync_keyword(
                                keyword, cursor_in=cursor_in, per_page=int(per_page)
                            )
                            rows.append(
                                {
                                    "keyword": keyword,
                                    "inserted": stats.inserted,
                                    "updated": stats.updated,
                                    "skipped": stats.skipped,
                                    "errors": stats.errors,
                                    "cursor_out": cursor_out,
                                }
                            )
                    if rows:
                        st.dataframe(pd.DataFrame(rows), use_container_width=True)
                        bump_data_version()

    _db_path = st.session_state.get("db_path_input", cfg.db_path)
    _table = st.session_state.get("table_name_input", cfg.table)
    _pdf_dir = st.session_state.get("pdf_dir_input", cfg.pdf_dir)
    _md_dir = st.session_state.get("md_dir_input", cfg.md_dir)
    _page_size = int(st.session_state.get("page_size_input", cfg.page_size))
    _max_recent = int(st.session_state.get("max_recent_dbs_input", cfg.max_recent_dbs))

    if not Path(_db_path).exists():
        st.error(f"DB not found: {_db_path}")
        st.stop()

    pdf_dir_path = Path(_pdf_dir)
    pdf_dir_path.mkdir(parents=True, exist_ok=True)
    md_dir_path = Path(_md_dir)
    md_dir_path.mkdir(parents=True, exist_ok=True)

    resolved_db_path = str(Path(_db_path).resolve())
    if resolved_db_path and resolved_db_path != st.session_state.last_db_path:
        st.session_state.recent_dbs = remember_recent_db(
            Path(cfg.recent_db_store), resolved_db_path, limit=_max_recent
        )
        st.session_state.last_db_path = resolved_db_path

    conn = get_conn_cached(_db_path)

    try:
        _ = get_columns(conn, _table)
    except Exception as e:
        st.error(f"Cannot read table '{_table}': {e}")
        st.stop()

    df = load_works_cached(_db_path, _table, st.session_state.data_version)

    stats_df = df
    if "interest_level" in stats_df.columns:
        stats_df = stats_df[stats_df["interest_level"].fillna(0) != -1]

    total_rows = len(stats_df)
    pdf_missing = 0
    md_missing = 0
    if "pdf_local_path" in stats_df.columns:
        pdf_missing = int(stats_df["pdf_local_path"].fillna("").eq("").sum())
    if "md_path" in stats_df.columns:
        md_missing = int(stats_df["md_path"].fillna("").eq("").sum())

    st.subheader("Status")
    m1, m2, m3 = st.columns(3)
    m1.metric("Total", total_rows)
    m2.metric("PDF missing", pdf_missing)
    m3.metric("MD pending", md_missing)

    c1, c2 = st.columns([2, 2])
    with c1:
        q = st.text_input("Search title/doi", value="")
    with c2:
        interest_filter = st.selectbox("interest_level", options=["(all)", -1, 0, 1], index=0)

    df_view = df

    if q.strip():
        qq = q.strip().lower()
        doi_series = (
            df_view["doi"]
            if "doi" in df_view.columns
            else pd.Series([""] * len(df_view), index=df_view.index)
        )
        df_view = df_view[
            df_view["title"].fillna("").str.lower().str.contains(qq)
            | doi_series.fillna("").str.lower().str.contains(qq)
        ]

    if interest_filter != "(all)" and "interest_level" in df_view.columns:
        df_view = df_view[df_view["interest_level"] == interest_filter]

    if "interest_level" in df_view.columns:
        interest_order = {0: 0, 1: 1, -1: 2}
        sort_cols = ["_interest_rank"]
        sort_asc = [True]
        if "added_date" in df_view.columns:
            sort_cols.append("added_date")
            sort_asc.append(True)
        if "id" in df_view.columns:
            sort_cols.append("id")
            sort_asc.append(True)
        df_view = (
            df_view.assign(
                _interest_rank=df_view["interest_level"].fillna(0).map(interest_order).fillna(0)
            )
            .sort_values(sort_cols, ascending=sort_asc)
        )
        df_view = df_view.drop(columns=["_interest_rank"])

    df_view = df_view.copy()
    if "doi" in df_view.columns:
        df_view["doi"] = df_view["doi"].fillna("").apply(normalize_doi)
        df_view["doi_url"] = df_view["doi"].apply(doi_to_url)
    else:
        df_view["doi_url"] = ""
    if "openalex_id" in df_view.columns:
        df_view["openalex_url"] = df_view["openalex_id"].fillna("").apply(openalex_to_url)
    else:
        df_view["openalex_url"] = ""

    total_rows = len(df_view)
    total_pages = max(1, math.ceil(total_rows / _page_size))
    page = st.number_input("Page", min_value=1, max_value=total_pages, value=1)
    start = (page - 1) * _page_size
    end = start + _page_size
    df_page = df_view.iloc[start:end]
    st.caption(f"Showing {len(df_page)} of {total_rows} rows")

    interest_labels = {
        -1: "Not interested",
        0: "Unset",
        1: "Interested",
    }
    interest_reverse = {v: k for k, v in interest_labels.items()}

    col_widths = [0.6, 2.8, 1.8, 0.7, 1.2, 1.2, 1.6, 2.0]

    for _, row in df_page.iterrows():
        row_id = int(row.get("id"))
        row_cols = st.columns(col_widths)

        row_cols[0].markdown(str(row_id))

        title_val = row.get("title") or ""
        row_cols[1].markdown(title_val or "-")

        journal_val = row.get("journal") or ""
        row_cols[2].markdown(journal_val or "-")

        year_val = "" if pd.isna(row.get("year")) else str(int(row.get("year")))
        row_cols[3].markdown(year_val or "-")

        doi_url = row.get("doi_url") or ""
        openalex_url = row.get("openalex_url") or ""
        if doi_url or openalex_url:
            link_cols = row_cols[4].columns(2)
            if doi_url:
                link_cols[0].link_button("DOI", doi_url, use_container_width=True)
            else:
                link_cols[0].markdown("-")
            if openalex_url:
                link_cols[1].link_button("OA", openalex_url, use_container_width=True)
            else:
                link_cols[1].markdown("-")
        else:
            row_cols[4].markdown("-")

        current_interest = row.get("interest_level")
        if pd.isna(current_interest):
            current_interest = 0
        current_interest = int(current_interest or 0)
        interest_label = interest_labels.get(current_interest, "Unset")
        row_cols[5].radio(
            "interest",
            list(interest_labels.values()),
            index=list(interest_labels.values()).index(interest_label),
            key=f"interest_{row_id}",
            label_visibility="collapsed",
            horizontal=False,
        )
        if update_if_changed(
            conn,
            _table,
            row_id,
            "interest_level",
            interest_reverse.get(st.session_state.get(f"interest_{row_id}"), 0),
            row.get("interest_level"),
        ):
            bump_data_version()

        open_col = row_cols[6]
        pdf_path = row.get("pdf_local_path") or ""
        md_path = row.get("md_path") or ""
        pdf_target = _resolve_pdf_path(pdf_path, _pdf_dir) if pdf_path else None
        md_target = _resolve_md_path(md_path, _md_dir, cfg.obsidian_vault) if md_path else None

        pdf_exists = bool(pdf_path) and (
            not cfg.verify_file_paths or (pdf_target is not None and pdf_target.exists())
        )
        md_exists = bool(md_path) and (
            not cfg.verify_file_paths or (md_target is not None and md_target.exists())
        )

        open_btns = open_col.columns(2)
        if open_btns[0].button("PDF", key=f"open_pdf_{row_id}", disabled=not pdf_exists):
            if pdf_target is None:
                st.error("PDF path not set.")
            else:
                ok, err = open_local_path(pdf_target)
                if not ok:
                    st.error(f"Failed to open PDF: {err}")
        if open_btns[1].button("MD", key=f"open_md_{row_id}", disabled=not md_exists):
            if md_target is None:
                st.error("MD path not set.")
            else:
                ok, err = open_local_path(md_target)
                if not ok:
                    st.error(f"Failed to open MD: {err}")

        if cfg.verify_file_paths:
            if bool(pdf_path) and (pdf_target is None or not pdf_target.exists()):
                open_col.markdown(
                    "<span style='color:#c00; font-size:0.85rem;'>PDF path missing</span>",
                    unsafe_allow_html=True,
                )
            if bool(md_path) and (md_target is None or not md_target.exists()):
                open_col.markdown(
                    "<span style='color:#c00; font-size:0.85rem;'>MD path missing</span>",
                    unsafe_allow_html=True,
                )

        action_col = row_cols[7]
        act_c1, act_c2, act_c3 = action_col.columns(3)
        if act_c1.button("Edit", key=f"edit_{row_id}"):
            st.session_state.dialog_type = "edit"
            st.session_state.dialog_row_id = row_id
        if act_c2.button("Link PDF", key=f"link_pdf_{row_id}"):
            st.session_state.dialog_type = "link_pdf"
            st.session_state.dialog_row_id = row_id
        if act_c3.button("Gen MD", key=f"gen_md_{row_id}"):
            st.session_state.dialog_type = "gen_md"
            st.session_state.dialog_row_id = row_id

        st.markdown("<div class='row-divider'></div>", unsafe_allow_html=True)

    def open_edit_dialog(row_id: int) -> None:
        @st.dialog(f"Edit row (id {row_id})")
        def _dlg() -> None:
            row = load_row_cached(_db_path, _table, row_id, st.session_state.data_version)
            if not row:
                st.warning("Row not found.")
                return
            current_year = row.get("year")
            current_title = row.get("title") or ""
            current_journal = row.get("journal") or ""
            current_doi = row.get("doi") or ""
            year_input = st.text_input("Year", value="" if current_year is None else str(current_year))
            title_input = st.text_input("Title", value=str(current_title))
            journal_input = st.text_input("Journal", value=str(current_journal))
            doi_input = st.text_input("DOI", value=str(current_doi))
            c1, c2 = st.columns(2)
            if c1.button("Save"):
                updates: Dict[str, Any] = {}
                if not values_equal("year", year_input, current_year):
                    updates["year"] = year_input
                if not values_equal("title", title_input, current_title):
                    updates["title"] = title_input
                if not values_equal("journal", journal_input, current_journal):
                    updates["journal"] = journal_input
                if not values_equal("doi", doi_input, current_doi):
                    updates["doi"] = doi_input
                if updates:
                    updates = normalize_updates(updates)
                    updates["updated_date"] = now_iso()
                    update_row(conn, _table, str(row_id), updates)
                    bump_data_version()
                st.session_state.dialog_type = None
            if c2.button("Cancel"):
                st.session_state.dialog_type = None

        _dlg()

    def open_gen_md_dialog(row_id: int) -> None:
        @st.dialog(f"Generate MD (id {row_id})")
        def _dlg() -> None:
            row = load_row_cached(_db_path, _table, row_id, st.session_state.data_version)
            if not row:
                st.warning("Row not found.")
                return
            st.write(row.get("title") or "(no title)")
            use_llm = st.checkbox("Use LLM (PDF -> template)", value=True)
            mark_md_path = st.checkbox("Update md_path", value=True)
            c1, c2 = st.columns(2)
            if c1.button("Generate"):
                if use_llm:
                    pdf_path = row.get("pdf_local_path") or ""
                    if not pdf_path:
                        st.error("PDF not linked for this row.")
                        return
                    pdf_target = _resolve_pdf_path(pdf_path, _pdf_dir)
                    if not pdf_target or not pdf_target.exists():
                        st.error("PDF file missing.")
                        return
                    result = extract_pdf_text(pdf_target, max_chars=20000, chunk_strategy="paragraph")
                    if result.get("error"):
                        st.error(f"PDF extract failed: {result.get('message')}")
                        return
                    app_cfg = load_app_config()
                    provider_name = (app_cfg.llm.provider or "openai").lower()
                    if provider_name == "openai":
                        provider = OpenAIProvider(app_cfg.llm.openai)
                    elif provider_name == "deepseek":
                        provider = OpenAIProvider(app_cfg.llm.deepseek)
                    else:
                        st.error(f"Unsupported provider: {provider_name}")
                        return
                    with st.spinner("Calling LLM..."):
                        analysis = provider.call_llm(result["chunks"])
                    template_text = _load_template_text(cfg.obsidian_vault)
                    safe_title = sanitize_windows_filename(row.get("title") or f"work_{row_id}", max_len=150)
                    md_path = md_dir_path / f"{safe_title}.md"
                    pdf_link = _build_pdf_link(row, md_path, _pdf_dir)
                    md_content = _render_md_from_template(template_text, row, analysis, pdf_link)
                    md_path.parent.mkdir(parents=True, exist_ok=True)
                    md_path.write_text(md_content, encoding="utf-8")
                else:
                    safe_title = sanitize_windows_filename(row.get("title") or f"work_{row_id}", max_len=150)
                    md_path = md_dir_path / f"{safe_title}.md"
                    md_content = build_md_content(row, normalize_doi, doi_to_url)
                    md_path.parent.mkdir(parents=True, exist_ok=True)
                    md_path.write_text(md_content, encoding="utf-8")
                if not md_path.exists():
                    st.error(f"MD write failed: {md_path}")
                    return
                updates = {
                    "updated_date": now_iso(),
                }
                if mark_md_path:
                    updates["md_path"] = str(md_path.resolve())
                update_row(conn, _table, row_id, updates)
                bump_data_version()
                st.success(f"MD created: {md_path}")
                st.session_state.dialog_type = None
            if c2.button("Cancel"):
                st.session_state.dialog_type = None

        _dlg()

    def open_link_pdf_dialog(row_id: int) -> None:
        @st.dialog("Link PDF")
        def _dlg() -> None:
            row = load_row_cached(_db_path, _table, row_id, st.session_state.data_version)
            if not row:
                st.warning("Row not found.")
                return

            title_default = row.get("title") or f"untitled_{row_id}"
            st.markdown(f"**ID:** {row_id}")
            st.markdown(f"**Title:** {title_default}")

            st.caption("Upload a PDF (copy into PDF directory)")
            uploaded = st.file_uploader(
                "Choose PDF",
                type=["pdf"],
                key=f"link_pdf_upload_{row_id}",
                accept_multiple_files=False,
            )

            if uploaded is not None:
                safe_title = sanitize_windows_filename(str(title_default), max_len=150)
                dest = pdf_dir_path / f"{safe_title}.pdf"
                if dest.exists():
                    dest.unlink()
                with open(dest, "wb") as f:
                    f.write(uploaded.getbuffer())
                _update_pdf_index(row, pdf_dir_path, dest)
                updates = {
                    "pdf_local_path": str(dest.resolve()),
                    "updated_date": now_iso(),
                }
                update_row(conn, _table, row_id, updates)
                bump_data_version()
                st.success(f"Linked: {dest}")
                st.session_state.dialog_type = None
                st.session_state.dialog_row_id = None
                st.session_state.pop(f"link_pdf_upload_{row_id}", None)
                st.rerun()

            st.divider()
            st.caption("Move a local PDF into the PDF directory")
            local_path = st.text_input("Local PDF path", key=f"local_pdf_{row_id}")
            if st.button("Move and attach", key=f"move_attach_{row_id}"):
                try:
                    src_path = Path(local_path)
                    if not src_path.exists():
                        raise FileNotFoundError(str(src_path))
                    safe_title = sanitize_windows_filename(str(title_default), max_len=150)
                    suffix = src_path.suffix if src_path.suffix else ".pdf"
                    dest = pdf_dir_path / f"{safe_title}{suffix}"
                    if dest.exists():
                        dest.unlink()
                    shutil.move(str(src_path), dest)
                    _update_pdf_index(row, pdf_dir_path, dest)
                    updates = {
                        "pdf_local_path": str(dest.resolve()),
                        "updated_date": now_iso(),
                    }
                    update_row(conn, _table, row_id, updates)
                    bump_data_version()
                    st.success(f"PDF moved and attached: {dest}")
                    st.session_state.dialog_type = None
                    st.session_state.dialog_row_id = None
                except FileNotFoundError:
                    st.error("Local file not found.")

            if st.button("Close", key=f"close_pdf_{row_id}"):
                st.session_state.dialog_type = None
                st.session_state.dialog_row_id = None

        _dlg()

    if st.session_state.dialog_type == "edit" and st.session_state.dialog_row_id:
        open_edit_dialog(st.session_state.dialog_row_id)
    elif st.session_state.dialog_type == "link_pdf" and st.session_state.dialog_row_id:
        open_link_pdf_dialog(st.session_state.dialog_row_id)
    elif st.session_state.dialog_type == "gen_md" and st.session_state.dialog_row_id:
        open_gen_md_dialog(st.session_state.dialog_row_id)


if __name__ == "__main__":
    main()

