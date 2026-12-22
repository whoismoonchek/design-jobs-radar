"""Сбор вакансий через польский Jooble REST API (POST https://pl.jooble.org/api/{key}).
Помечает поле updated как дату обновления (date_status='updated'), а не дату публикации.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from models import Vacancy, clean_whitespace, sanitize_log_text
from sources import normalize_http_url, parse_iso_date, strip_html

logger = logging.getLogger("design_jobs_radar")

HTTP_TIMEOUT = 20
REQUEST_DELAY_SECONDS = 0.25


def parse_jooble_job(job: dict[str, Any]) -> Vacancy | None:
    """Преобразует один объект вакансии из ответа Jooble API в Vacancy."""
    if not isinstance(job, dict):
        return None

    url = normalize_http_url(job.get("link"))
    title = strip_html(str(job.get("title") or ""))
    if not url or not title:
        return None

    company = clean_whitespace(str(job.get("company") or ""))
    location = clean_whitespace(str(job.get("location") or ""))
    description = strip_html(str(job.get("snippet") or ""))
    salary = clean_whitespace(str(job.get("salary") or "")) or None
    contract_type = clean_whitespace(str(job.get("type") or "")) or None

    # По документации Jooble поле updated — это дата обновления/индексации, а не публикации.
    date_iso = parse_iso_date(str(job.get("updated") or ""))
    date_status = "updated" if date_iso else "unknown"

    return Vacancy(
        title=title,
        company=company,
        location=location,
        url=url,
        source="jooble",
        description=description,
        is_company_site=False,
        date_iso=date_iso,
        date_status=date_status,
        salary=salary,
        contract_type=contract_type,
    )


def fetch_jooble_vacancies(
    api_key: str,
    config: dict[str, Any],
    session: requests.Session | None = None,
    delay_seconds: float = REQUEST_DELAY_SECONDS,
) -> tuple[list[Vacancy], bool]:
    """Выполняет POST-запросы к pl.jooble.org и возвращает (список вакансий, был_ли_сбой)."""
    jooble_cfg = (config.get("sources") or {}).get("jooble") or {}
    if not jooble_cfg.get("enabled", True):
        logger.info("Jooble: disabled in config.")
        return [], False

    clean_key = (api_key or "").strip()
    if not clean_key:
        logger.warning("Jooble skipped: JOOBLE_API_KEY is not set.")
        return [], False

    domain = str(jooble_cfg.get("domain") or "pl.jooble.org").strip()
    results_per_page = int(jooble_cfg.get("results_per_page") or 20)
    queries = jooble_cfg.get("queries") or []
    endpoint = f"https://{domain}/api/{clean_key}"

    http = session or requests.Session()
    vacancies: list[Vacancy] = []
    seen_urls: set[str] = set()
    ok_queries = 0
    failed_queries = 0

    for idx, query in enumerate(queries):
        if not isinstance(query, dict):
            continue
        keywords = str(query.get("keywords") or "").strip()
        location = str(query.get("location") or "").strip()
        if not keywords or not location:
            continue

        if idx > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)

        payload: dict[str, Any] = {
            "keywords": keywords,
            "location": location,
            "page": 1,
            "ResultOnPage": results_per_page,
        }
        radius = query.get("radius")
        if radius is not None and str(radius).strip() != "":
            payload["radius"] = str(radius).strip()

        try:
            resp = http.post(
                endpoint,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=HTTP_TIMEOUT,
            )
            if resp.status_code != 200:
                failed_queries += 1
                logger.warning(
                    "Jooble query %d/%d failed with HTTP %d.",
                    idx + 1,
                    len(queries),
                    resp.status_code,
                )
                continue
            data = resp.json()
        except Exception as exc:
            failed_queries += 1
            logger.warning(
                "Jooble query %d/%d error (%s): %s",
                idx + 1,
                len(queries),
                type(exc).__name__,
                sanitize_log_text(exc)[:140],
            )
            continue

        ok_queries += 1
        jobs = data.get("jobs") if isinstance(data, dict) else None
        if not isinstance(jobs, list):
            continue

        for raw_job in jobs:
            vacancy = parse_jooble_job(raw_job)
            if vacancy is None or vacancy.url in seen_urls:
                continue
            seen_urls.add(vacancy.url)
            vacancies.append(vacancy)

    logger.info(
        "Jooble finished: %d vacancies collected (%d/%d queries ok, %d failed).",
        len(vacancies),
        ok_queries,
        len(queries),
        failed_queries,
    )
    return vacancies, failed_queries > 0
