"""Поиск страниц карьеры и вакансий компаний через Tavily Search API (search_depth=basic, country=poland).
Выполняет все запросы за один запуск без привязки к дню недели (не более 60 запросов) и исключает агрегаторы.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from models import SourceCandidate, clean_whitespace, sanitize_log_text
from sources import host_matches_excluded, normalize_http_url

logger = logging.getLogger("design_jobs_radar")

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
HTTP_TIMEOUT = 20
REQUEST_DELAY_SECONDS = 0.2


def fetch_tavily_candidates(
    api_key: str,
    config: dict[str, Any],
    session: requests.Session | None = None,
    delay_seconds: float = REQUEST_DELAY_SECONDS,
) -> tuple[list[SourceCandidate], bool]:
    """Ищет URL страниц компаний через Tavily API и возвращает (кандидаты, был_ли_сбой)."""
    tavily_cfg = (config.get("sources") or {}).get("tavily") or {}
    if not tavily_cfg.get("enabled", True):
        logger.info("Tavily: disabled in config.")
        return [], False

    clean_key = (api_key or "").strip()
    if not clean_key:
        logger.warning("Tavily skipped: TAVILY_API_KEY is not set.")
        return [], False

    limits = config.get("limits") or {}
    max_requests = int(limits.get("max_tavily_requests") or 60)
    search_depth = str(tavily_cfg.get("search_depth") or "basic").strip()
    topic = str(tavily_cfg.get("topic") or "general").strip()
    country = str(tavily_cfg.get("country") or "poland").strip().lower()
    max_results = int(tavily_cfg.get("max_results") or 10)
    sources_cfg = config.get("sources") or {}
    raw_exclude = list(tavily_cfg.get("exclude_domains") or []) + list(sources_cfg.get("freelance_domains") or [])
    exclude_domains: list[str] = []
    for d in raw_exclude:
        clean_d = str(d).strip().lower()
        if clean_d and clean_d not in exclude_domains:
            exclude_domains.append(clean_d)

    all_queries = [
        str(q).strip()
        for q in (tavily_cfg.get("queries") or [])
        if isinstance(q, str) and q.strip()
    ]
    # Выполняем все запросы за один запуск без ротации по дням, соблюдая жёсткий лимит max_requests.
    queries = all_queries[:max_requests]

    http = session or requests.Session()
    headers = {
        "Authorization": f"Bearer {clean_key}",
        "Content-Type": "application/json",
    }

    candidates: list[SourceCandidate] = []
    seen_urls: set[str] = set()
    ok_queries = 0
    failed_queries = 0

    for idx, query in enumerate(queries):
        if idx > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)

        payload: dict[str, Any] = {
            "query": query,
            "search_depth": search_depth,
            "topic": topic,
            "country": country,
            "max_results": max_results,
            "exclude_domains": exclude_domains,
        }

        try:
            resp = http.post(
                TAVILY_SEARCH_URL,
                json=payload,
                headers=headers,
                timeout=HTTP_TIMEOUT,
            )
            if resp.status_code != 200:
                failed_queries += 1
                logger.warning(
                    "Tavily query %d/%d failed with HTTP %d.",
                    idx + 1,
                    len(queries),
                    resp.status_code,
                )
                continue
            data = resp.json()
        except Exception as exc:
            failed_queries += 1
            logger.warning(
                "Tavily query %d/%d error (%s): %s",
                idx + 1,
                len(queries),
                type(exc).__name__,
                sanitize_log_text(exc)[:140],
            )
            continue

        ok_queries += 1
        results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(results, list):
            continue

        for item in results:
            if not isinstance(item, dict):
                continue
            url = normalize_http_url(item.get("url"))
            if not url or url in seen_urls:
                continue
            if host_matches_excluded(url, exclude_domains):
                continue
            seen_urls.add(url)
            candidates.append(
                SourceCandidate(
                    url=url,
                    title=clean_whitespace(str(item.get("title") or "")),
                    snippet=clean_whitespace(str(item.get("content") or "")),
                    query=query,
                )
            )

    logger.info(
        "Tavily finished: %d candidate URLs collected (%d/%d queries ok, %d failed).",
        len(candidates),
        ok_queries,
        len(queries),
        failed_queries,
    )
    return candidates, failed_queries > 0
