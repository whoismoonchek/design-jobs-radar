"""Общие структуры данных (вакансия, оценка ИИ) и безопасная очистка логов.
Используется всеми модулями проекта, чтобы передавать вакансии в едином формате и не раскрывать ключи.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class EvaluationResult:
    """Структурированная оценка одной вакансии от Gemini."""

    suitable: bool
    score: int
    title_ru: str
    summary_ru: str
    requirements: list[str] = field(default_factory=list)
    missing_for_candidate: list[str] = field(default_factory=list)
    polish_level: str | None = None
    english_level: str | None = None
    salary: str | None = None
    contract_type: str | None = None
    work_format: str | None = None


@dataclass
class Vacancy:
    """Единое представление вакансии из любого источника (Jooble, Adzuna, сайты компаний)."""

    title: str
    company: str
    location: str
    url: str
    source: str  # "jooble" | "adzuna" | "tavily"
    description: str = ""
    is_company_site: bool = False
    date_iso: str | None = None  # YYYY-MM-DD
    date_status: str = "unknown"  # "published" | "updated" | "unknown"
    valid_through_iso: str | None = None  # YYYY-MM-DD
    work_format: str = "unknown"  # "office" | "hybrid" | "remote" | "unknown"
    salary: str | None = None
    contract_type: str | None = None
    latitude: float | None = None
    longitude: float | None = None
    try_note: bool = False
    format_check_note: bool = False
    is_closed: bool = False
    page_status: str = "ok"  # "ok" | "closed" | "blocked_or_timeout" | "robots_disallowed"
    dedup_key: str = ""
    seen_hash: str = ""
    evaluation: EvaluationResult | None = None


@dataclass
class SourceCandidate:
    """Сырой URL со сниппетом из поиска Tavily до загрузки страницы компании."""

    url: str
    title: str = ""
    snippet: str = ""
    query: str = ""


_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Jooble API key in URL path
    (re.compile(r"(jooble\.org/api/)[^\s'\"/?#]+", re.I), r"\1[REDACTED]"),
    # Telegram bot token in URL path
    (re.compile(r"(api\.telegram\.org/bot)[^/\s'\"]+", re.I), r"\1[REDACTED]"),
    # Query parameters containing keys or tokens
    (
        re.compile(r"([?&](?:app_id|app_key|api_key|key|token|access_token)=)[^&\s'\"]+", re.I),
        r"\1[REDACTED]",
    ),
    # Authorization Bearer tokens
    (re.compile(r"(Bearer\s+)[^\s'\"]+", re.I), r"\1[REDACTED]"),
    # Tavily keys if echoed directly
    (re.compile(r"\btvly-[A-Za-z0-9_-]+", re.I), "[REDACTED]"),
)


def sanitize_log_text(text: Any) -> str:
    """Удаляет секреты, токены и ключи из строки перед выводом в публичные логи."""
    cleaned = str(text or "")
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def clean_whitespace(text: str | None) -> str:
    """Схлопывает лишние пробелы и переносы строк."""
    return re.sub(r"\s+", " ", text or "").strip()
