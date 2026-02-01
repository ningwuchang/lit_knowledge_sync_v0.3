from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path
import json
import os
import re
import yaml


_ENV_PREFIX = "LIT__"
_ENV_COMPAT = {
    "LIT_LOG_LEVEL": ("logging", "level"),
    "LIT_SQLITE_PATH": ("storage", "sqlite_path"),
    "LIT_PDF_DIR": ("storage", "pdf_dir"),
    "LIT_OBSIDIAN_VAULT": ("storage", "obsidian_vault"),
}


def _as_bool(value, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        val = value.strip().lower()
        if val in {"true", "1", "yes", "y", "on"}:
            return True
        if val in {"false", "0", "no", "n", "off"}:
            return False
    return default


def _as_int(value, default: int) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _as_float(value, default: float) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value.strip())
        except ValueError:
            return default
    return default


def _as_str(value, default: str) -> str:
    if value is None:
        return default
    return str(value)


def _as_optional_str(value, default: str | None) -> str | None:
    if value is None:
        return None
    return str(value)


def _parse_env_value(value: str):
    raw = value.strip()
    if raw.startswith("{") or raw.startswith("["):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return value
    low = raw.lower()
    if low in {"true", "false", "null"}:
        return {"true": True, "false": False, "null": None}[low]
    try:
        if "." in raw:
            return float(raw)
        return int(raw)
    except ValueError:
        return value


_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


def _expand_env_in_string(value: str) -> str:
    def repl(match: re.Match) -> str:
        key = match.group(1)
        return os.getenv(key, match.group(0))

    return _ENV_PATTERN.sub(repl, value)


def _expand_env_vars(data):
    if isinstance(data, dict):
        return {k: _expand_env_vars(v) for k, v in data.items()}
    if isinstance(data, list):
        return [_expand_env_vars(v) for v in data]
    if isinstance(data, str):
        return _expand_env_in_string(data)
    return data


def _merge_dict(base: dict, override: dict) -> dict:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            base[key] = _merge_dict(base[key], value)
        else:
            base[key] = value
    return base


def _apply_env_overrides(data: dict) -> dict:
    for key, value in os.environ.items():
        if not key.startswith(_ENV_PREFIX):
            continue
        path = key[len(_ENV_PREFIX) :].lower().split("__")
        parsed = _parse_env_value(value)
        cursor = data
        for part in path[:-1]:
            if part not in cursor or not isinstance(cursor[part], dict):
                cursor[part] = {}
            cursor = cursor[part]
        cursor[path[-1]] = parsed

    for key, path in _ENV_COMPAT.items():
        if key in os.environ:
            parsed = _parse_env_value(os.environ[key])
            cursor = data
            for part in path[:-1]:
                cursor = cursor.setdefault(part, {})
            cursor[path[-1]] = parsed

    return data


@dataclass
class ScheduleConfig:
    enabled: bool = True
    time: str = "02:00"

    @classmethod
    def from_dict(cls, data: dict | None) -> "ScheduleConfig":
        data = data if isinstance(data, dict) else {}
        return cls(
            enabled=_as_bool(data.get("enabled"), True),
            time=_as_str(data.get("time"), "02:00"),
        )


@dataclass
class AppSection:
    name: str = "lit_knowledge_sync"
    timezone: str = "Asia/Shanghai"
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)

    @classmethod
    def from_dict(cls, data: dict | None) -> "AppSection":
        data = data if isinstance(data, dict) else {}
        return cls(
            name=_as_str(data.get("name"), "lit_knowledge_sync"),
            timezone=_as_str(data.get("timezone"), "Asia/Shanghai"),
            schedule=ScheduleConfig.from_dict(data.get("schedule")),
        )


@dataclass
class OpenAlexFilters:
    from_publication_date: str | None = None
    to_publication_date: str | None = None
    type: str | None = None
    is_oa: bool | None = None

    @classmethod
    def from_dict(cls, data: dict | None) -> "OpenAlexFilters":
        data = data if isinstance(data, dict) else {}
        is_oa = None
        if "is_oa" in data and data.get("is_oa") is not None:
            is_oa = _as_bool(data.get("is_oa"), False)
        return cls(
            from_publication_date=_as_optional_str(
                data.get("from_publication_date"), None
            ),
            to_publication_date=_as_optional_str(
                data.get("to_publication_date"), None
            ),
            type=_as_optional_str(data.get("type"), None),
            is_oa=is_oa,
        )


@dataclass
class OpenAlexConfig:
    email: str = ""
    api_key: str = ""
    base_url: str = "https://api.openalex.org"
    per_page: int = 50
    max_pages: int = 5
    filters: OpenAlexFilters = field(default_factory=OpenAlexFilters)
    polite_pool: bool = True
    rate_limit_qps: float = 3.0
    timeout_sec: int = 30
    max_retries: int = 5
    backoff_base_sec: float = 1.0

    @classmethod
    def from_dict(cls, data: dict | None) -> "OpenAlexConfig":
        data = data if isinstance(data, dict) else {}
        return cls(
            email=_as_str(data.get("email"), ""),
            api_key=_as_str(data.get("api_key"), ""),
            base_url=_as_str(data.get("base_url"), "https://api.openalex.org"),
            per_page=_as_int(data.get("per_page"), 50),
            max_pages=_as_int(data.get("max_pages"), 5),
            filters=OpenAlexFilters.from_dict(data.get("filters")),
            polite_pool=_as_bool(data.get("polite_pool"), True),
            rate_limit_qps=_as_float(data.get("rate_limit_qps"), 3.0),
            timeout_sec=_as_int(data.get("timeout_sec"), 30),
            max_retries=_as_int(data.get("max_retries"), 5),
            backoff_base_sec=_as_float(data.get("backoff_base_sec"), 1.0),
        )


@dataclass
class StorageConfig:
    sqlite_path: str = "./data/lit.db"
    pdf_dir: str = "./data/pdfs"
    obsidian_vault: str = ""

    @classmethod
    def from_dict(cls, data: dict | None) -> "StorageConfig":
        data = data if isinstance(data, dict) else {}
        return cls(
            sqlite_path=_as_str(data.get("sqlite_path"), "./data/lit.db"),
            pdf_dir=_as_str(data.get("pdf_dir"), "./data/pdfs"),
            obsidian_vault=_as_str(data.get("obsidian_vault"), ""),
        )


@dataclass
class TopicOpenAlexConfig:
    additional_filters: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict | None) -> "TopicOpenAlexConfig":
        data = data if isinstance(data, dict) else {}
        additional = data.get("additional_filters") or {}
        if not isinstance(additional, dict):
            additional = {}
        return cls(additional_filters=additional)


@dataclass
class TopicConfig:
    name: str = "topic-1"
    enabled: bool = True
    keywords: list[str] = field(default_factory=list)
    openalex: TopicOpenAlexConfig = field(default_factory=TopicOpenAlexConfig)

    @classmethod
    def from_dict(cls, data: dict | None) -> "TopicConfig":
        data = data if isinstance(data, dict) else {}
        keywords = data.get("keywords") or []
        if not isinstance(keywords, list):
            keywords = []
        keywords = [str(item) for item in keywords]
        return cls(
            name=_as_str(data.get("name"), "topic-1"),
            enabled=_as_bool(data.get("enabled"), True),
            keywords=keywords,
            openalex=TopicOpenAlexConfig.from_dict(data.get("openalex")),
        )


@dataclass
class LLMProviderConfig:
    api_key: str = ""
    base_url: str = ""
    model: str = ""
    timeout_sec: int = 60
    max_retries: int = 3

    @classmethod
    def from_dict(
        cls, data: dict | None, defaults: dict | None = None
    ) -> "LLMProviderConfig":
        data = data if isinstance(data, dict) else {}
        defaults = defaults or {}
        return cls(
            api_key=_as_str(data.get("api_key"), _as_str(defaults.get("api_key"), "")),
            base_url=_as_str(
                data.get("base_url"), _as_str(defaults.get("base_url"), "")
            ),
            model=_as_str(data.get("model"), _as_str(defaults.get("model"), "")),
            timeout_sec=_as_int(
                data.get("timeout_sec"), _as_int(defaults.get("timeout_sec"), 60)
            ),
            max_retries=_as_int(
                data.get("max_retries"), _as_int(defaults.get("max_retries"), 3)
            ),
        )


@dataclass
class LLMConfig:
    provider: str = "openai"
    openai: LLMProviderConfig = field(
        default_factory=lambda: LLMProviderConfig(
            api_key="${OPENAI_API_KEY}",
            base_url="https://api.openai.com/v1",
            model="gpt-4o-mini",
            timeout_sec=60,
            max_retries=3,
        )
    )
    deepseek: LLMProviderConfig = field(
        default_factory=lambda: LLMProviderConfig(
            api_key="${DEEPSEEK_API_KEY}",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            timeout_sec=60,
            max_retries=3,
        )
    )

    @classmethod
    def from_dict(cls, data: dict | None) -> "LLMConfig":
        data = data if isinstance(data, dict) else {}
        default_openai = asdict(cls().openai)
        default_deepseek = asdict(cls().deepseek)
        return cls(
            provider=_as_str(data.get("provider"), "openai"),
            openai=LLMProviderConfig.from_dict(
                data.get("openai"), defaults=default_openai
            ),
            deepseek=LLMProviderConfig.from_dict(
                data.get("deepseek"), defaults=default_deepseek
            ),
        )


@dataclass
class LoggingRotateConfig:
    enabled: bool = False
    max_bytes: int = 10485760
    backup_count: int = 5

    @classmethod
    def from_dict(cls, data: dict | None) -> "LoggingRotateConfig":
        data = data if isinstance(data, dict) else {}
        return cls(
            enabled=_as_bool(data.get("enabled"), False),
            max_bytes=_as_int(data.get("max_bytes"), 10485760),
            backup_count=_as_int(data.get("backup_count"), 5),
        )


@dataclass
class LoggingConfig:
    level: str = "INFO"
    file: str = "./logs/app.log"
    console: bool = True
    rotate: LoggingRotateConfig = field(default_factory=LoggingRotateConfig)

    @classmethod
    def from_dict(cls, data: dict | None) -> "LoggingConfig":
        data = data if isinstance(data, dict) else {}
        return cls(
            level=_as_str(data.get("level"), "INFO"),
            file=_as_str(data.get("file"), "./logs/app.log"),
            console=_as_bool(data.get("console"), True),
            rotate=LoggingRotateConfig.from_dict(data.get("rotate")),
        )


@dataclass
class RuntimeConfig:
    dry_run: bool = False
    concurrency: int = 4
    http_timeout_sec: int = 30
    user_agent: str = "lit_knowledge_sync/0.1"

    @classmethod
    def from_dict(cls, data: dict | None) -> "RuntimeConfig":
        data = data if isinstance(data, dict) else {}
        return cls(
            dry_run=_as_bool(data.get("dry_run"), False),
            concurrency=_as_int(data.get("concurrency"), 4),
            http_timeout_sec=_as_int(data.get("http_timeout_sec"), 30),
            user_agent=_as_str(data.get("user_agent"), "lit_knowledge_sync/0.1"),
        )


@dataclass
class Config:
    version: str = "1"
    app: AppSection = field(default_factory=AppSection)
    openalex: OpenAlexConfig = field(default_factory=OpenAlexConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    topics: list[TopicConfig] = field(default_factory=list)
    llm: LLMConfig = field(default_factory=LLMConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)

    @classmethod
    def from_dict(cls, data: dict | None) -> "Config":
        data = data if isinstance(data, dict) else {}
        topics_raw = data.get("topics") or []
        topics = []
        if isinstance(topics_raw, list):
            topics = [TopicConfig.from_dict(item) for item in topics_raw]
        return cls(
            version=_as_str(data.get("version"), "1"),
            app=AppSection.from_dict(data.get("app")),
            openalex=OpenAlexConfig.from_dict(data.get("openalex")),
            storage=StorageConfig.from_dict(data.get("storage")),
            topics=topics,
            llm=LLMConfig.from_dict(data.get("llm")),
            logging=LoggingConfig.from_dict(data.get("logging")),
            runtime=RuntimeConfig.from_dict(data.get("runtime")),
        )


def load_config(path: str | Path | None = None) -> Config:
    if path is None:
        path = Path("config.yaml")
    else:
        path = Path(path)

    base = asdict(Config())

    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if isinstance(data, dict):
            base = _merge_dict(base, data)

    base = _apply_env_overrides(base)
    base = _expand_env_vars(base)

    return Config.from_dict(base)
