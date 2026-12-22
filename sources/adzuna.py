"""Сбор вакансий через Adzuna Jobs API для Польши (страна pl, сортировка по дате, max_days_old=45).
Игнорирует расчётные зарплаты (salary_is_predicted) и не выводит ключи в публичные логи.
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

_CONTRACT_LABELS = {
    "permanent": "Постоянный договор",
    "contract": "Контракт / B2B",
    "full_time": "Полная занятость",
    "part_time": "Частичная занятость",
}


def _format_adzuna_salary(job: dict[str, Any]) -> str | None:
    """Возвращает зарплату из Adzuna только если она указана явно (не предсказана сервисом)."""
    predicted = job.get("salary_is_predicted")
    if str(predicted).strip().lower() in ("1", "true", "yes"):
        return None

    s_min = job.get("salary_min")
    s_max = job.get("salary_max")
    try:
        min_val = int(round(float(s_min))) if s_min is not None else None
    except (TypeError, ValueError):
        min_val = None
    try:
        max_val = int(round(float(s_max))) if s_max is not None else None
    except (TypeError, ValueError):
        max_val = None

    if min_val and max_val:
        if min_val == max_val:
            return f"{min_val} PLN"
        return f"{min_val} - {max_val} PLN"
    if min_val:
        return f"od {min_val} PLN"
    if max_val:
        return f"do {max_val} PLN"
    return None


def _format_adzuna_contract(job: dict[str, Any]) -> str | None:
    parts: list[str] = []
    for key in ("contract_type", "contract_time"):
        raw = clean_whitespace(str(job.get(key) or "")).lower()
        if raw:
            parts.append(_CONTRACT_LABELS.get(raw, raw))
    return ", ".join(parts) if parts else None


def _to_float(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def parse_adzuna_job(job: dict[str, Any]) -> Vacancy | None:
    """Преобразует один элемент из массива results ответа Adzuna в Vacancy."""
    if not isinstance(job, dict):
        return None

    url = normalize_http_url(job.get("redirect_url"))
    title = strip_html(str(job.get("title") or ""))
    if not url or not title:
        return None

    company_obj = job.get("company")
    company = (
        clean_whitespace(str(company_obj.get("display_name") or ""))
        if isinstance(company_obj, dict)
        else ""
    )

    loc_obj = job.get("location")
    location = ""
    if isinstance(loc_obj, dict):
        location = clean_whitespace(str(loc_obj.get("display_name") or ""))
        if not location and isinstance(loc_obj.get("area"), list):
            location = clean_whitespace(", ".join(str(x) for x in loc_obj["area"] if x))

    description = strip_html(str(job.get("description") or ""))
    date_iso = parse_iso_date(str(job.get("created") or ""))
    date_status = "published" if date_iso else "unknown"

    return Vacancy(
        title=title,
        company=company,
        location=location,
        url=url,
        source="adzuna",
        description=description,
        is_company_site=False,
        date_iso=date_iso,
        date_status=date_status,
        salary=_format_adzuna_salary(job),
        contract_type=_format_adzuna_contract(job),
        latitude=_to_float(job.get("latitude")),
        longitude=_to_float(job.get("longitude")),
    )


def fetch_adzuna_vacancies(
    app_id: str,
    app_key: str,
    config: dict[str, Any],
    session: requests.Session | None = None,
    delay_seconds: float = REQUEST_DELAY_SECONDS,
) -> tuple[list[Vacancy], bool]:
    """Выполняет GET-запросы к Adzuna API (страна pl) и возвращает (вакансии, был_ли_сбой)."""
    adzuna_cfg = (config.get("sources") or {}).get("adzuna") or {}
    if not adzuna_cfg.get("enabled", True):
        logger.info("Adzuna: disabled in config.")
        return [], False

    clean_id = (app_id or "").strip()
    clean_key = (app_key or "").strip()
    if not clean_id or not clean_key:
        logger.warning("Adzuna skipped: ADZUNA_APP_ID or ADZUNA_APP_KEY is not set.")
        return [], False

    country = str(adzuna_cfg.get("country") or "pl").strip().lower()
    sort_by = str(adzuna_cfg.get("sort_by") or "date").strip()
    max_days_old = int(adzuna_cfg.get("max_days_old") or 45)
    results_per_page = int(adzuna_cfg.get("results_per_page") or 50)
    queries = adzuna_cfg.get("queries") or []
    endpoint = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1"

    http = session or requests.Session()
    vacancies: list[Vacancy] = []
    seen_urls: set[str] = set()
    ok_queries = 0
    failed_queries = 0

    for idx, query in enumerate(queries):
        if not isinstance(query, dict):
            continue
        what = str(query.get("what") or "").strip()
        if not what:
            continue

        if idx > 0 and delay_seconds > 0:
            time.sleep(delay_seconds)

        params: dict[str, Any] = {
            "app_id": clean_id,
            "app_key": clean_key,
            "what": what,
            "sort_by": sort_by,
            "max_days_old": max_days_old,
            "results_per_page": results_per_page,
            "content-type": "application/json",
        }
        where = str(query.get("where") or "").strip()
        if where:
            params["where"] = where
        distance = query.get("distance")
        if where and distance is not None:
            params["distance"] = int(distance)

        try:
            resp = http.get(endpoint, params=params, timeout=HTTP_TIMEOUT)
            if resp.status_code != 200:
                failed_queries += 1
                logger.warning(
                    "Adzuna query %d/%d failed with HTTP %d.",
                    idx + 1,
                    len(queries),
                    resp.status_code,
                )
                continue
            data = resp.json()
        except Exception as exc:
            failed_queries += 1
            logger.warning(
                "Adzuna query %d/%d error (%s): %s",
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

        for raw_job in results:
            vacancy = parse_adzuna_job(raw_job)
            if vacancy is None or vacancy.url in seen_urls:
                continue
            seen_urls.add(vacancy.url)
            vacancies.append(vacancy)

    logger.info(
        "Adzuna finished: %d vacancies collected (%d/%d queries ok, %d failed).",
        len(vacancies),
        ok_queries,
        len(queries),
        failed_queries,
    )
    return vacancies, failed_queries > 0
