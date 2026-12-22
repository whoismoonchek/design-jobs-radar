"""Общие утилиты для источников вакансий (очистка HTML, парсинг дат и проверка URL).
Объединяет вспомогательные функции, используемые в jooble.py, adzuna.py и tavily.py.
"""

from __future__ import annotations

import html
import re
from datetime import datetime
from urllib.parse import urlparse

from models import clean_whitespace

_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def strip_html(raw_html: str | None) -> str:
    """Сначала декодирует HTML-сущности, затем удаляет теги из сниппетов API и JSON-LD."""
    if not raw_html:
        return ""
    unescaped = html.unescape(raw_html)
    no_scripts = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", unescaped, flags=re.I | re.S)
    no_tags = re.sub(r"<[^>]+>", " ", no_scripts)
    return clean_whitespace(no_tags)


def normalize_http_url(url: str | None) -> str | None:
    """Проверяет, что ссылка использует http/https и содержит домен."""
    if not url or not isinstance(url, str):
        return None
    cleaned = html.unescape(url.strip())
    parsed = urlparse(cleaned)
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return cleaned
    return None


def parse_iso_date(raw_value: str | None) -> str | None:
    """Извлекает дату YYYY-MM-DD из ISO-строки без угадывания отсутствующей даты."""
    if not raw_value or not isinstance(raw_value, str):
        return None
    text = raw_value.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d")
    except ValueError:
        pass

    match = _ISO_DATE_PREFIX_RE.match(text)
    if match:
        candidate = match.group(1)
        try:
            datetime.strptime(candidate, "%Y-%m-%d")
            return candidate
        except ValueError:
            return None
    return None


def host_matches_excluded(url: str, excluded_domains: list[str]) -> bool:
    """Возвращает True, если домен URL совпадает с одним из исключённых доменов или его поддоменом."""
    host = (urlparse(url).netloc or "").lower().split(":", 1)[0].removeprefix("www.")
    if not host:
        return True
    for domain in excluded_domains:
        clean_domain = domain.strip().lower().removeprefix("www.")
        if not clean_domain:
            continue
        if host == clean_domain or host.endswith(f".{clean_domain}"):
            return True
    return False
