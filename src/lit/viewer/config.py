from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict

from lit.config import load_config as load_app_config


DEFAULT_CONFIG_PATH = Path("config/viewer.json")
ENV_CONFIG_PATH = "DB_VIEWER_CONFIG"
ENV_CONFIG_PATH_ALT = "LIT_VIEWER_CONFIG"


@dataclass
class AppConfig:
    db_path: str
    table: str
    pdf_dir: str
    md_dir: str
    obsidian_vault: str
    recent_db_store: str
    uploaded_db_dir: str
    page_size: int
    max_recent_dbs: int
    verify_file_paths: bool


def _default_md_dir(app_cfg) -> str:
    # Keep the legacy default if it exists; otherwise fall back to obsidian vault.
    legacy = Path("vault/notes")
    if legacy.exists():
        return str(legacy)
    vault = app_cfg.storage.obsidian_vault
    if vault:
        return str(Path(vault) / "papers")
    return str(legacy)


def _base_config() -> AppConfig:
    app_cfg = load_app_config()
    return AppConfig(
        db_path=app_cfg.storage.sqlite_path,
        table="works_raw",
        pdf_dir=app_cfg.storage.pdf_dir,
        md_dir=_default_md_dir(app_cfg),
        obsidian_vault=app_cfg.storage.obsidian_vault,
        recent_db_store="data/.recent_dbs.json",
        uploaded_db_dir="data/opened_dbs",
        page_size=100,
        max_recent_dbs=10,
        verify_file_paths=True,
    )


def resolve_config_path() -> Path:
    env_path = os.environ.get(ENV_CONFIG_PATH, "").strip() or os.environ.get(
        ENV_CONFIG_PATH_ALT, ""
    ).strip()
    if env_path:
        return Path(env_path)
    return DEFAULT_CONFIG_PATH


def load_config(path: Path | None) -> AppConfig:
    cfg = _base_config()
    if path is None or not path.exists():
        return cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return cfg
    if not isinstance(data, dict):
        return cfg
    for key, value in data.items():
        if hasattr(cfg, key):
            setattr(cfg, key, value)
    return cfg


def save_config(cfg: AppConfig, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: Dict[str, Any] = asdict(cfg)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

