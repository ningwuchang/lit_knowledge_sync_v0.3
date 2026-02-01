from __future__ import annotations

import os
import re
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pandas as pd


WIN_INVALID_CHARS = r'<>:"/\\|?*'
WIN_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_windows_filename(name: str, max_len: int = 150) -> str:
    name = (name or "").strip()
    name = re.sub(rf"[{re.escape(WIN_INVALID_CHARS)}]", " ", name)
    name = re.sub(r"\s+", " ", name).strip()
    name = name.rstrip(". ").strip()
    if not name:
        name = "untitled"
    upper = name.upper()
    if upper in WIN_RESERVED_NAMES:
        name = f"{name}_file"
    if len(name) > max_len:
        name = name[:max_len].rstrip()
    return name


def normalize_doi(doi: str) -> str:
    if not doi:
        return ""
    d = doi.strip()
    d = re.sub(r"^doi:\s*", "", d, flags=re.IGNORECASE)
    d = re.sub(r"^https?://(dx\.)?doi\.org/", "", d, flags=re.IGNORECASE)
    return d.strip()


def doi_to_url(doi: str) -> str:
    d = normalize_doi(doi)
    return f"https://doi.org/{d}" if d else ""


def openalex_to_url(openalex_id: str) -> str:
    if not openalex_id:
        return ""
    text = str(openalex_id).strip()
    if not text:
        return ""
    if text.startswith("http://") or text.startswith("https://"):
        return text
    return f"https://openalex.org/{text}"


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def normalize_value(value: Any) -> Any:
    if pd.isna(value):
        return None
    return value


def path_to_file_url(path_str: str) -> str:
    if not path_str:
        return ""
    p = Path(path_str).resolve()
    return "file:///" + quote(str(p).replace("\\", "/"))


def resolve_path(path_str: str, base_dir: str | None = None) -> Path | None:
    if not path_str:
        return None
    p = Path(path_str)
    if p.is_absolute():
        return p
    if base_dir:
        return (Path(base_dir) / p).resolve()
    return p.resolve()


def open_local_path(path: Path) -> tuple[bool, str | None]:
    try:
        if hasattr(os, "startfile"):
            os.startfile(path)
        else:
            webbrowser.open(path_to_file_url(str(path)))
        return True, None
    except OSError as exc:
        return False, str(exc)

