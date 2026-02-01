from __future__ import annotations

import json
import random
import time
from typing import Any, Dict, Generator, Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

from .config import OpenAlexConfig, OpenAlexFilters, TopicConfig


def _normalize_doi(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("https://doi.org/", "").replace("http://doi.org/", "")
    return text.lower()


def _extract_authors(authorships: Any) -> list[str]:
    if not isinstance(authorships, list):
        return []
    authors: list[str] = []
    for item in authorships:
        author = None
        if isinstance(item, dict):
            author = item.get("author", {})
            if isinstance(author, dict):
                name = author.get("display_name")
            else:
                name = None
        else:
            name = None
        if name:
            authors.append(str(name))
    return authors


def _extract_affiliations(authorships: Any) -> list[str]:
    if not isinstance(authorships, list):
        return []
    names: list[str] = []
    for item in authorships:
        if not isinstance(item, dict):
            continue
        institutions = item.get("institutions") or []
        if not isinstance(institutions, list):
            continue
        for inst in institutions:
            if isinstance(inst, dict):
                name = inst.get("display_name")
            else:
                name = None
            if name:
                names.append(str(name))
    # de-dup while preserving order
    seen = set()
    unique = []
    for name in names:
        key = name.strip().lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(name)
    return unique


def _extract_corresponding_author(authorships: Any) -> str | None:
    if not isinstance(authorships, list):
        return None
    for item in authorships:
        if not isinstance(item, dict):
            continue
        if item.get("is_corresponding"):
            author = item.get("author") or {}
            if isinstance(author, dict):
                name = author.get("display_name")
                if name:
                    return str(name)
    return None


def _extract_keywords(work: Dict[str, Any]) -> list[str]:
    keywords = work.get("keywords")
    if isinstance(keywords, list):
        names: list[str] = []
        for item in keywords:
            if isinstance(item, dict):
                name = item.get("keyword") or item.get("display_name")
            else:
                name = None
            if name:
                names.append(str(name))
        return names
    return []


def _first_non_empty(*values: Any) -> str | None:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return None


def _extract_journal(work: Dict[str, Any]) -> str | None:
    host_venue = work.get("host_venue") or {}
    if not isinstance(host_venue, dict):
        host_venue = {}

    primary_location = work.get("primary_location") or {}
    if not isinstance(primary_location, dict):
        primary_location = {}
    primary_source = primary_location.get("source") or {}
    if not isinstance(primary_source, dict):
        primary_source = {}

    best_oa = work.get("best_oa_location") or {}
    if not isinstance(best_oa, dict):
        best_oa = {}
    best_source = best_oa.get("source") or {}
    if not isinstance(best_source, dict):
        best_source = {}

    locations = work.get("locations") or []
    loc_source_name = None
    if isinstance(locations, list):
        for loc in locations:
            if not isinstance(loc, dict):
                continue
            source = loc.get("source") or {}
            if isinstance(source, dict):
                name = source.get("display_name")
                if name:
                    loc_source_name = name
                    break

    return _first_non_empty(
        host_venue.get("display_name"),
        primary_source.get("display_name"),
        best_source.get("display_name"),
        loc_source_name,
    )


def _extract_pdf_url(work: Dict[str, Any]) -> str | None:
    best_oa = work.get("best_oa_location") or {}
    if isinstance(best_oa, dict):
        pdf_url = best_oa.get("pdf_url")
        if pdf_url:
            return str(pdf_url).strip()
    return None


def _normalize_type(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    mapping = {
        "journal-article": "article",
        "article": "article",
        "proceedings-article": "proceeding",
        "conference-paper": "proceeding",
        "review": "review",
        "review-article": "review",
    }
    return mapping.get(text, text)


def _normalize_work(work: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "title": work.get("title"),
        "authors": _extract_authors(work.get("authorships")),
        "affiliations": _extract_affiliations(work.get("authorships")),
        "corresponding_author": _extract_corresponding_author(work.get("authorships")),
        "keywords": _extract_keywords(work),
        "type": _normalize_type(work.get("type")),
        "year": work.get("publication_year"),
        "journal": _extract_journal(work),
        "doi": _normalize_doi(work.get("doi")),
        "openalex_id": work.get("id"),
        "pdf_url": _extract_pdf_url(work),
        "updated_date": work.get("updated_date"),
    }


def _effective_api_key(value: Any) -> str | None:
    if not value:
        return None
    key = str(value).strip()
    if not key:
        return None
    if key.startswith("${") and key.endswith("}"):
        return None
    return key


def _filter_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "|".join(str(item) for item in value if item is not None)
    return str(value)


def _filters_from_config(filters: OpenAlexFilters) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if filters.from_publication_date:
        data["from_publication_date"] = filters.from_publication_date
    if filters.to_publication_date:
        data["to_publication_date"] = filters.to_publication_date
    if filters.type:
        type_value = filters.type
        if type_value == "journal-article":
            type_value = "article"
        data["type"] = type_value
    if filters.is_oa is not None:
        data["is_oa"] = filters.is_oa
    return data


def _build_filter_string(*filter_maps: dict[str, Any]) -> str | None:
    merged: dict[str, Any] = {}
    for item in filter_maps:
        if not isinstance(item, dict):
            continue
        for key, value in item.items():
            if value is None:
                continue
            merged[key] = value
    if not merged:
        return None
    parts = [f"{key}:{_filter_value(value)}" for key, value in merged.items()]
    return ",".join(parts)


class OpenAlexClient:
    """
    OpenAlex API client with cursor pagination, rate limiting, and retry backoff.
    """

    def __init__(self, config: OpenAlexConfig) -> None:
        self.config = config
        self._last_request_at = 0.0

    def _sleep_for_rate_limit(self) -> None:
        if self.config.rate_limit_qps <= 0:
            return
        min_interval = 1.0 / self.config.rate_limit_qps
        now = time.monotonic()
        elapsed = now - self._last_request_at
        if elapsed < min_interval:
            time.sleep(min_interval - elapsed)

    def _request(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        base = self.config.base_url.rstrip("/") + "/"
        url = urljoin(base, path.lstrip("/"))
        query = urlencode(params, doseq=True)
        full_url = f"{url}?{query}" if query else url

        headers = {"User-Agent": "lit_knowledge_sync/0.1"}
        api_key = _effective_api_key(self.config.api_key)
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        attempt = 0
        while True:
            self._sleep_for_rate_limit()
            self._last_request_at = time.monotonic()
            req = Request(full_url, headers=headers)
            try:
                with urlopen(req, timeout=self.config.timeout_sec) as resp:
                    data = resp.read().decode("utf-8")
                    return json.loads(data)
            except HTTPError as exc:
                if exc.code == 429 or 500 <= exc.code <= 599:
                    if attempt >= self.config.max_retries:
                        raise
                    delay = self.config.backoff_base_sec * (2**attempt)
                    delay += random.uniform(0, self.config.backoff_base_sec)
                    time.sleep(delay)
                    attempt += 1
                    continue
                raise
            except URLError:
                if attempt >= self.config.max_retries:
                    raise
                delay = self.config.backoff_base_sec * (2**attempt)
                delay += random.uniform(0, self.config.backoff_base_sec)
                time.sleep(delay)
                attempt += 1
                continue

    def search_works(
        self,
        keyword: str,
        cursor: str | int | None = None,
        from_updated_date: str | None = None,
        per_page: int = 200,
        extra_filters: dict[str, Any] | None = None,
    ) -> Generator[dict[str, Any], None, None]:
        """
        Search works by keyword and yield normalized work dicts.

        Pagination:
        - Prefer cursor pagination. If cursor is None, uses cursor="*".
        - If cursor is an int or "page:N", uses page-based pagination.
        """
        use_cursor = True
        page = 1
        if cursor is None:
            cursor_value: str | None = "*"
        else:
            if isinstance(cursor, int):
                use_cursor = False
                page = cursor
                cursor_value = None
            else:
                cursor_text = str(cursor)
                if cursor_text.startswith("page:"):
                    use_cursor = False
                    page = int(cursor_text.split(":", 1)[1])
                    cursor_value = None
                else:
                    cursor_value = cursor_text

        pages_fetched = 0
        max_pages = self.config.max_pages

        while True:
            params: dict[str, Any] = {
                "search": keyword,
                "per-page": per_page,
            }
            base_filters = _filters_from_config(self.config.filters)
            runtime_filters: dict[str, Any] = {}
            if from_updated_date:
                runtime_filters["from_updated_date"] = from_updated_date
            filter_string = _build_filter_string(
                base_filters, extra_filters or {}, runtime_filters
            )
            if filter_string:
                params["filter"] = filter_string
            if self.config.email:
                params["mailto"] = self.config.email
            api_key = _effective_api_key(self.config.api_key)
            if api_key:
                params["api_key"] = api_key

            if use_cursor:
                params["cursor"] = cursor_value or "*"
            else:
                params["page"] = page

            payload = self._request("/works", params)
            results = payload.get("results") or []
            if not isinstance(results, list):
                results = []

            for item in results:
                if isinstance(item, dict):
                    yield _normalize_work(item)

            pages_fetched += 1
            if max_pages and pages_fetched >= max_pages:
                break

            if use_cursor:
                meta = payload.get("meta") or {}
                next_cursor = meta.get("next_cursor")
                if not next_cursor or next_cursor == cursor_value:
                    break
                cursor_value = next_cursor
            else:
                if not results:
                    break
                page += 1

    def search_topic(
        self,
        topic: TopicConfig,
        cursor: str | int | None = None,
        from_updated_date: str | None = None,
        per_page: int | None = None,
        annotate: bool = True,
    ) -> Generator[dict[str, Any], None, None]:
        """
        Search works for a topic's keywords and optionally annotate results.
        """
        if not topic.enabled:
            return
        per_page = per_page or self.config.per_page
        for keyword in topic.keywords:
            for work in self.search_works(
                keyword,
                cursor=cursor,
                from_updated_date=from_updated_date,
                per_page=per_page,
                extra_filters=topic.openalex.additional_filters,
            ):
                if annotate:
                    work = dict(work)
                    work["topic"] = topic.name
                    work["source_keyword"] = keyword
                yield work

    def search_topics(
        self,
        topics: Iterable[TopicConfig],
        cursor: str | int | None = None,
        from_updated_date: str | None = None,
        per_page: int | None = None,
        annotate: bool = True,
    ) -> Generator[dict[str, Any], None, None]:
        """
        Search works across multiple topics (enabled only).
        """
        for topic in topics:
            yield from self.search_topic(
                topic,
                cursor=cursor,
                from_updated_date=from_updated_date,
                per_page=per_page,
                annotate=annotate,
            )

    def get_work_by_openalex_id(self, openalex_id: str) -> dict[str, Any] | None:
        if not openalex_id:
            return None
        text = str(openalex_id).strip()
        if not text:
            return None
        if "openalex.org/" in text:
            text = text.rstrip("/").split("/")[-1]
        if text.startswith("https://api.openalex.org/works/"):
            text = text.rsplit("/", 1)[-1]
        payload = self._request(f"/works/{text}", params={})
        if isinstance(payload, dict) and payload.get("id"):
            return _normalize_work(payload)
        return None

    def get_work_by_doi(self, doi: str) -> dict[str, Any] | None:
        norm = _normalize_doi(doi)
        if not norm:
            return None
        payload = self._request(
            "/works",
            params={
                "filter": f"doi:{norm}",
                "per-page": 1,
            },
        )
        results = payload.get("results") if isinstance(payload, dict) else None
        if isinstance(results, list) and results:
            item = results[0]
            if isinstance(item, dict):
                return _normalize_work(item)
        return None
