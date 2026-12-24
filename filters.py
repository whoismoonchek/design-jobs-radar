"""Дешёвая фильтрация вакансий кодом до отправки в Gemini: свежесть, город/удалёнка, роль, уровень и дубли.
Отсеивает закрытые, устаревшие (>45 дней), неподходящие по профилю и дублирующиеся вакансии с приоритетом сайта компании.
"""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from i18n import t
from models import Vacancy, clean_whitespace
from page_parser import has_closed_vacancy_text
from sources import host_matches_excluded
from storage import (
    assign_vacancy_identity,
    normalize_city,
    normalize_company,
    normalize_text,
    normalize_title,
)

logger = logging.getLogger("design_jobs_radar")

DEFAULT_FREELANCE_DOMAINS: tuple[str, ...] = (
    "freelancer.com",
    "freelancer.pl",
    "upwork.com",
    "fiverr.com",
    "useme.com",
    "oferia.pl",
    "peopleperhour.com",
    "guru.com",
)
_FREELANCE_COMPANY_NAMES = {
    "freelancer",
    "freelancer com",
    "freelancer pl",
    "upwork",
    "upwork com",
    "fiverr",
    "fiverr com",
    "useme",
    "useme com",
    "oferia",
    "oferia pl",
    "peopleperhour",
    "peopleperhour com",
    "guru com",
}

# Форматы работы (польский + английский)
_NEGATED_REMOTE_RE = re.compile(
    r"\b(brak\s+pracy\s+zdalnej|nie\s+oferujemy\s+pracy\s+zdalnej|"
    r"praca\s+nie\s+jest\s+zdalna|bez\s+mo[zż]liwo[sś]ci\s+pracy\s+zdalnej|"
    r"not\s+remote|no\s+remote|non-remote)\b",
    re.I,
)
_REMOTE_CHOICE_RE = re.compile(
    r"\b((?:100%\s*)?(?:zdaln[aei]|praca\s+zdalna|remote)\s*(?:lub|albo|/|or)\s*(?:hybryd\w*|stacjonar\w*|biur\w*|hybrid|on-?site|office)|"
    r"(?:hybryd\w*|stacjonar\w*|hybrid|on-?site)\s*(?:lub|albo|/|or)\s*(?:100%\s*)?(?:w\s+pe[łl]ni\s+)?(?:zdaln[aei]|praca\s+zdalna|remote))\b",
    re.I,
)
_HYBRID_RE = re.compile(
    r"\b(hybrydow[aey]|praca\s+hybrydowa|tryb\s+hybrydowy|model\s+hybrydowy|"
    r"hybrid|cz[eę][sś]ciowo\s+zdalnie|\d+\s*[-–]?\s*\d*\s*dni\s+w\s+biurze|"
    r"days?\s+in\s+(?:the\s+)?office)\b",
    re.I,
)
_REMOTE_RE = re.compile(
    r"\b(100%\s*zdalni[ae]|w\s+pe[łl]ni\s+zdalni[ae]|praca\s+zdalna|tryb\s+zdalny|"
    r"zdalnie|zdalna|ca[łl]a\s+polska\s+zdalnie|fully\s+remote|100%\s*remote|"
    r"remote\s+work|remote\s+poland|work\s+from\s+home|home\s+office|remote)\b",
    re.I,
)
_OFFICE_RE = re.compile(
    r"\b(stacjonarn[aey]|praca\s+stacjonarna|tryb\s+stacjonarny|"
    r"w\s+biurze|w\s+siedzibie|on-?site|in-?office)\b",
    re.I,
)

# Зарубежные локации, которые нельзя принимать за удалёнку в Польше без явного указания Польши
_FOREIGN_ONLY_RE = re.compile(
    r"\b(united\s+states|usa\s+only|us\s+only|uk\s+only|united\s+kingdom|"
    r"germany|deutschland|berlin|munich|m[uü]nchen|london|new\s+york|california|"
    r"texas|canada\s+only|australia\s+only|france|paris|spain|madrid|barcelona|"
    r"netherlands|amsterdam|switzerland|zurich)\b",
    re.I,
)
_POLISH_TEXT_HINT_RE = re.compile(
    r"\b(poszukujemy|wymagania|oferujemy|obowi[aą]zki|umowa\s+o\s+prac[eę]|"
    r"umowa\s+zlecenie|wynagrodzenie|zdalnie|grafik|projektant|sta[zż]|praktyki|polska|poland)\b",
    re.I,
)

# Исключаемые роли (проверяются по заголовку и при сильных маркерах в описании)
_EXCLUDE_ROLE_TITLE_RE = re.compile(
    r"(?:"
    r"\bux\s*[/&+-]\s*ui\b|\bui\s*[/&+-]\s*ux\b|\bux\b|\bui\b|"
    r"\bux\s+designer\b|\bui\s+designer\b|\bux\s+researcher\b|\bux\s+writer\b|"
    r"\bprojektant\w*\s+ux\b|\bprojektant\w*\s+ui\b|\bui\s+artist\b|"
    r"\bproduct\s+designer\b|\bprojektant\w*\s+produkt\w*(?:\s+cyfrow\w*)?\b|"
    r"\bweb\s+developer\b|\bfront-?end\b|\bback-?end\b|\bfull-?stack\b|\bfullstack\b|"
    r"\bsoftware\s+engineer\b|\bprogramist\w*\b|\bwordpress\s+developer\b|"
    r"\barchitekt\w*\b|\bwn[eę]trz\w*\b|\binterior\s+design\w*\b|"
    r"\b(?:auto)?cad\b|\barchicad\b|\brevit\b|\bsolidworks\b|\bbim\b|\bkonstruktor\w*\b"
    r")",
    re.I,
)

_EXCLUDE_ROLE_DESC_RE = re.compile(
    r"(?:"
    r"poszukujemy\s+(?:osoby\s+na\s+stanowisko\s+)?(?:ux/ui|ui/ux|ux\s+designer|ui\s+designer|product\s+designer|web\s+developer|architekt\w*)|"
    r"stanowisko:\s*(?:ux/ui|ui/ux|product\s+designer|architekt\w*|projektant\s+wn[eę]trz|operator\s+cad)|"
    r"projektowanie\s+wn[eę]trz|projekty\s+architektoniczne|dokumentacj[aęi]\s+cad|"
    r"rysunk[ioów]+\s+technicz\w*\s+w\s+autocad|modelowanie\s+bim"
    r")",
    re.I,
)

# Исключаемый уровень (senior / lead / art director и т.п.)
_EXCLUDE_SENIORITY_RE = re.compile(
    r"\b("
    r"senior|sr\.?\s+(?:graphic|grafik|designer|projektant)|"
    r"starsz[ay]\s+(?:grafik|graficzk\w*|projektant|designer)|"
    r"g[łl][oó]wny\s+(?:grafik|projektant)|"
    r"lead|team\s+lead|design\s+lead|"
    r"art\s+director|dyrektor\s+artystyczny|"
    r"creative\s+director|dyrektor\s+kreatywny|"
    r"head\s+of\s+design|principal|staff\s+designer"
    r")\b",
    re.I,
)

# Желаемый начальный уровень
_PREFERRED_LEVEL_RE = re.compile(
    r"\b("
    r"sta[zż]\w*|praktyk\w*|junior|m[łl]odsz\w*|"
    r"intern(?:ship)?|trainee|entry[\s-]+level|asystent\w*|"
    r"bez\s+do[sś]wiadczenia|no\s+experience"
    r")\b",
    re.I,
)

# Фразы про расписание/график работы, где польское слово "grafik" не означает дизайнера
_SCHEDULE_GRAFIK_RE = re.compile(
    r"(?:"
    r"\b(?:elastyczn\w*|sta[łl]\w*|dogodn\w*|ruchom\w*|indywidualn\w*|zmianow\w*|ustalan\w*|dopasowan\w*|nienormowan\w*)\s+grafik\w*\b"
    r"|"
    r"\bgrafik\w*\s+(?:prac[yei]|zmian\w*|dy[zż]ur\w*|ustalan\w*|elastyczn\w*|sta[łl]\w*|dogodn\w*|ruchom\w*|godzin\w*|urlop\w*|zaj[eę][cć])\b"
    r")",
    re.I,
)

# Дизайнерская роль в названии вакансии (проверяется после удаления фраз про график работы)
_DESIGN_TITLE_RE = re.compile(
    r"(?:"
    r"\bgrafik(?:a|iem|owi|u)?\b|"
    r"\bgraficzk(?:a|i|[eę]|ą|o)\b|\bgraficzce\b|"
    r"\bgraphic\s+design\w*\b|"
    r"\bprojektant\w*\s+graf\w*\b|"
    r"\bsocial\s+media\s+design\w*\b|"
    r"\bthumbnail\s+design\w*\b|"
    r"\bcontent\s+design\w*\b|"
    r"\bvisual\s+design\w*\b|"
    r"\bdigital\s+design\w*\b|"
    r"\boperator\s+dtp\b|\bdtp\b|"
    r"\bsk[łl]ad\w*\s+komputer\w*\b"
    r")",
    re.I,
)

# Общее название "Junior Designer" или "Designer" без уточнения специализации
_GENERIC_DESIGNER_TITLE_RE = re.compile(
    r"(?<!\bux\s)(?<!\bui\s)(?<!\bproduct\s)(?<!\binterior\s)(?<!\bfashion\s)"
    r"(?<!\bgame\s)(?<!\bsound\s)(?<!\bindustrial\s)(?<!\bmechanical\s)(?<!\belectrical\s)"
    r"(?<!\bcad\s)(?<!\bpcb\s)(?<!\bhardware\s)(?<!\blevel\s)"
    r"\b(?:junior\s+|m[łl]odsz\w*\s+|sta[zż]\w*\s+)?designer\b",
    re.I,
)

# Дополнительные признаки графического дизайна в описании для общих названий "Junior Designer" / "Designer"
_GENERIC_DESIGNER_DESC_RE = re.compile(
    r"(?:"
    r"\bbaner\w*\b|\bbanner\w*\b|"
    r"\bsocial\s+media\b|"
    r"\bmateria[łl]\w*\s+marketingow\w*\b|"
    r"\bplakat\w*\b|\bposter\w*\b|"
    r"\bidentyfikacj\w*\s+wizualn\w*\b|"
    r"\bcanv(?:a|y|ie|[eę])\b"
    r")",
    re.I,
)

# Явные признаки графического дизайна в описании (одного слова "grafik" в описании недостаточно)
_DESIGN_DESC_EXPLICIT_RE = re.compile(
    r"(?:"
    r"\bphotoshop\b|"
    r"\billustrator\b|"
    r"\bfigma\b|"
    r"\bindesign\b|"
    r"\bdtp\b|"
    r"\bprojektowani[aeu]\s+graficzn\w*\b|"
    r"\bgraphic\s+design\b|"
    r"\badobe\s+creative\s+(?:cloud|suite)\b|"
    r"\bcorel\s*draw\b"
    r")",
    re.I,
)

# Извлечение требуемых лет опыта (польский + английский)
_EXP_STRICT_MORE_THAN_RE = re.compile(
    r"(?:"
    r"\b(?:powy[zż]ej|ponad|more\s+than|over|above)\s+(\d{1,2})\s*"
    r"(?:lat[a]?|roku|rok|years?|yrs?)\s+"
    r"(?:[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ-]+\s+){0,3}"
    r"(?:do[sś]wiadczeni\w*|experience|pracy|na\s+podobnym|komercyjn\w*|w\s+projektowaniu|w\s+agencji)"
    r"|"
    r"\b(?:do[sś]wiadczeni\w*|experience)\b[^.\n]{0,30}?\b"
    r"(?:powy[zż]ej|ponad|more\s+than|over|above)\s+(\d{1,2})\s*"
    r"(?:lat[a]?|roku|rok|years?|yrs?)\b"
    r")",
    re.I,
)
_EXP_MIN_YEARS_RE = re.compile(
    r"\b(?:min\.?|minimum|co\s+najmniej|przynajmniej|od|at\s+least)\s+(\d{1,2})\s*"
    r"(?:\+\s*)?(?:lat[a]?|roku|rok|years?|yrs?)\b"
    r"(?:\s+(?:[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ-]+\s+){0,3}"
    r"(?:do[sś]wiadczeni\w*|experience|pracy|w\s+bran[zż]y|na\s+podobnym|komercyjn\w*|w\s+projektowaniu|w\s+agencji))",
    re.I,
)
_EXP_PLUS_YEARS_RE = re.compile(
    r"\b(\d{1,2})\s*\+\s*(?:lat[a]?|years?|yrs?)\b"
    r"(?:\s+(?:[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ-]+\s+){0,3}"
    r"(?:do[sś]wiadczeni\w*|experience|pracy|w\s+bran[zż]y|na\s+podobnym|komercyjn\w*|in\s+graphic|in\s+design))",
    re.I,
)
_EXP_RANGE_YEARS_RE = re.compile(
    r"\b(\d{1,2})\s*[-–—]\s*(\d{1,2})\s*(?:lat[a]?|years?|yrs?)\b"
    r"(?:\s+(?:[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ-]+\s+){0,3}"
    r"(?:do[sś]wiadczeni\w*|experience|pracy|w\s+bran[zż]y|na\s+podobnym|komercyjn\w*))",
    re.I,
)
_EXP_DIRECT_YEARS_RE = re.compile(
    r"\b(?:do[sś]wiadczeni\w*|experience)\b[^.\n]{0,40}?\b"
    r"(?:(?:min\.?|minimum|co\s+najmniej|at\s+least)\s+)?(\d{1,2})\s*"
    r"(?:\+|[-–—]\s*\d{1,2})?\s*(?:lat[a]?|roku|rok|years?|yrs?)\b",
    re.I,
)
_EXP_SIMPLE_BEFORE_RE = re.compile(
    r"\b(\d{1,2})\s*(?:lat[a]?|roku|rok|years?|yrs?)\s+"
    r"(?:do[sś]wiadczeni\w*|komercyjnego\s+do[sś]wiadczeni\w*|of\s+experience|experience)\b",
    re.I,
)
_EXP_UP_TO_RE = re.compile(
    r"\b(?:do|up\s+to|maks\.?|max\.?)\s+(\d{1,2})\s*(?:lat[a]?|roku|rok|years?|yrs?)\s*"
    r"(?:do[sś]wiadczeni\w*|experience)?\b",
    re.I,
)
_COMPANY_AGE_RE = re.compile(
    r"\b(na\s+rynku\s+(?:od\s+)?\d+\s+lat|dzia[łl]amy\s+(?:od\s+)?\d+\s+lat|"
    r"ponad\s+\d+\s+lat\s+(?:na\s+rynku|istnienia|tradycji|historii)|"
    r"over\s+\d+\s+years\s+(?:on\s+the\s+market|in\s+business))\b",
    re.I,
)

# Даты в тексте для обнаружения явно старых страниц с date_status='unknown'
_DEADLINE_DATE_RE = re.compile(
    r"\b(?:aplikuj\s+do|zg[łl]oszenia\s+do|termin\s+(?:sk[łl]adania|aplikacji)[^0-9]{0,15}|"
    r"oferta\s+wa[zż]na\s+do|wa[zż]ne\s+do|apply\s+by|deadline[^0-9]{0,15})"
    r"(\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4})",
    re.I,
)
_POSTED_TEXT_DATE_RE = re.compile(
    r"\b(?:opublikowano|dodano|data\s+publikacji|aktualizacja|zaktualizowano|posted\s+on|published\s+on)"
    r"[^0-9]{0,15}(\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4})",
    re.I,
)
_OLD_RECRUITMENT_YEAR_RE = re.compile(
    r"\b(?:rekrutacja|sta[zż]|praktyki|nab[oó]r|oferta\s+pracy|og[łl]oszenie|edycja|internship|hiring)"
    r"\s+(?:(?:na\s+rok|w\s+roku|lato|wakacje|wiosna|jesie[nń]|zima|summer|winter|spring|fall)\s+)?"
    r"(20\d{2})\b",
    re.I,
)


@dataclass
class FilterResult:
    """Итог работы детерминированных фильтров: прошедшие вакансии, окончательно отсеянные хеши и статистика."""

    kept: list[Vacancy] = field(default_factory=list)
    definitively_rejected_hashes: set[str] = field(default_factory=set)
    reason_counts: Counter[str] = field(default_factory=Counter)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Вычисляет расстояние в километрах между двумя точками по формуле гаверсинуса."""
    earth_r = 6371.0
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (
        math.sin(d_lat / 2) ** 2
        + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(d_lon / 2) ** 2
    )
    return 2 * earth_r * math.asin(min(1.0, math.sqrt(a)))


def detect_work_format(vacancy: Vacancy) -> str:
    """Определяет формат работы (remote / hybrid / office / unknown) по полям и тексту вакансии."""
    text = f"{vacancy.title} {vacancy.location} {vacancy.description}"

    if _NEGATED_REMOTE_RE.search(text):
        return "office"
    if _REMOTE_CHOICE_RE.search(text):
        return "remote"
    if _HYBRID_RE.search(text):
        return "hybrid"
    if vacancy.work_format == "remote" or _REMOTE_RE.search(text):
        return "remote"
    if vacancy.work_format in ("office", "hybrid"):
        return vacancy.work_format
    if _OFFICE_RE.search(text):
        return "office"
    return "unknown"


def _parse_date_string(raw: str) -> date | None:
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def is_text_obviously_old(text: str, today: date, max_age_days: int = 45) -> bool:
    """Определяет, видно ли по тексту страницы без даты, что вакансия явно старая."""
    if not text:
        return False

    for match in _DEADLINE_DATE_RE.finditer(text):
        parsed = _parse_date_string(match.group(1))
        if parsed and parsed < today:
            return True

    for match in _POSTED_TEXT_DATE_RE.finditer(text):
        parsed = _parse_date_string(match.group(1))
        if parsed and (today - parsed).days > max_age_days:
            return True

    cutoff_year = (today - timedelta(days=max_age_days)).year
    for match in _OLD_RECRUITMENT_YEAR_RE.finditer(text):
        year_val = int(match.group(1))
        if 2000 <= year_val < cutoff_year:
            return True

    return False


def check_freshness(
    vacancy: Vacancy,
    config: dict[str, Any],
    today_utc: datetime | None = None,
) -> tuple[bool, str | None]:
    """Проверяет актуальность вакансии: закрытие, validThrough, 45 дней и старый текст."""
    now = today_utc or datetime.now(timezone.utc)
    today = now.date()
    max_age_days = int((config.get("limits") or {}).get("max_age_days") or 45)

    # Код 403 / таймаут (blocked_or_timeout) НЕ считается закрытой вакансией.
    if vacancy.is_closed or vacancy.page_status == "closed":
        return False, "closed_vacancy"

    combined_text = f"{vacancy.title} {vacancy.description}"
    if has_closed_vacancy_text(combined_text):
        vacancy.is_closed = True
        return False, "closed_vacancy"

    if vacancy.valid_through_iso:
        valid_until = _parse_date_string(vacancy.valid_through_iso)
        if valid_until and valid_until < today:
            return False, "expired_valid_through"

    if vacancy.date_iso:
        posted_date = _parse_date_string(vacancy.date_iso)
        if posted_date:
            age_days = (today - posted_date).days
            if age_days > max_age_days:
                return False, "too_old"
            return True, None

    # Даты нет: не угадываем, ставим unknown, но отбрасываем явно старые страницы по тексту.
    vacancy.date_status = "unknown"
    if is_text_obviously_old(combined_text, today=today, max_age_days=max_age_days):
        return False, "old_page_text"

    return True, None


def is_in_wroclaw_area(vacancy: Vacancy, config: dict[str, Any]) -> bool:
    """Проверяет, находится ли вакансия в выбранном городе (settings.json → city) или рядом с ним."""
    geo = config.get("geography") or {}
    radius_km = float(geo.get("target_radius_km") or 26)
    coords = geo.get("target_coords") or {}

    # Координаты есть не для каждого города: тогда проверяем только по названию.
    if coords and vacancy.latitude is not None and vacancy.longitude is not None:
        target_lat, target_lon = float(coords["lat"]), float(coords["lon"])
        if haversine_km(vacancy.latitude, vacancy.longitude, target_lat, target_lon) <= radius_km:
            return True

    nearby = [normalize_text(c) for c in (geo.get("nearby_cities_26km") or []) if normalize_text(c)]
    search_pool = normalize_text(f"{vacancy.location} {vacancy.title}")
    if not vacancy.location:
        search_pool = normalize_text(f"{vacancy.title} {vacancy.description[:1500]}")

    for city_norm in nearby:
        if re.search(rf"\b{re.escape(city_norm)}\b", search_pool):
            return True

    return False


def _is_poland_relevant(vacancy: Vacancy, config: dict[str, Any]) -> bool:
    """Проверяет, что удалённая вакансия относится к Польше, а не только к другой стране."""
    geo = config.get("geography") or {}
    poland_markers = [normalize_text(m) for m in (geo.get("poland_markers") or []) if normalize_text(m)]

    loc_and_title = f"{vacancy.location} {vacancy.title}"
    full_text = f"{loc_and_title} {vacancy.description[:1500]}"
    norm_full = normalize_text(full_text)

    has_poland_marker = any(re.search(rf"\b{re.escape(m)}\b", norm_full) for m in poland_markers)
    host = (urlparse(vacancy.url).netloc or "").lower()
    is_pl_domain = host.endswith(".pl") or host.startswith("pl.")
    has_polish_text = bool(_POLISH_TEXT_HINT_RE.search(full_text))

    if has_poland_marker or is_pl_domain or has_polish_text:
        return True

    if _FOREIGN_ONLY_RE.search(full_text):
        return False

    # Вакансии из pl.jooble.org и api.adzuna.com/.../pl уже ограничены Польшей.
    return vacancy.source in ("jooble", "adzuna")


_GENERIC_POLAND_LOCATIONS = {"", "polska", "poland", "cala polska", "pl"}


def _is_generic_poland_or_empty_location(location: str | None) -> bool:
    """Возвращает True, если локация пустая или указана только страна ('Polska' / 'Poland')."""
    return normalize_text(location) in _GENERIC_POLAND_LOCATIONS


def check_geography(vacancy: Vacancy, config: dict[str, Any]) -> tuple[bool, str | None]:
    """Вроцлав + 26 км: любой формат; остальная Польша: удалённо; 'Polska'/пусто/список стран с Польшей
    при неизвестном формате -> 'формат уточнить'.
    """
    vacancy.work_format = detect_work_format(vacancy)
    vacancy.format_check_note = False

    if is_in_wroclaw_area(vacancy, config):
        return True, None

    if vacancy.work_format == "remote":
        if not _is_poland_relevant(vacancy, config):
            return False, "outside_poland"
        return True, None

    # Если место "Polska", пустое или список стран с Польшей, а формат неизвестен —
    # пропускаем в Gemini с пометкой "формат уточнить".
    if vacancy.work_format == "unknown" and (
        _is_generic_poland_or_empty_location(vacancy.location)
        or _is_country_list_with_poland(vacancy.location)
    ):
        if not _is_poland_relevant(vacancy, config):
            return False, "outside_poland"
        vacancy.format_check_note = True
        return True, None

    return False, "location_not_wroclaw_or_remote"


def extract_min_required_experience_years(text: str) -> tuple[int | None, bool]:
    """Возвращает (минимально_требуемое_число_лет, строго_больше_этого_числа) из текста вакансии."""
    if not text:
        return None, False

    # Убираем фразы про возраст самой компании ("działamy ponad 10 lat na rynku").
    sanitized = _COMPANY_AGE_RE.sub(" ", text)

    # 1. "powyżej 2 lat" / "ponad 2 lata" / "more than 2 years"
    for match in _EXP_STRICT_MORE_THAN_RE.finditer(sanitized):
        raw_num = match.group(1) or match.group(2)
        if not raw_num:
            continue
        val = int(raw_num)
        if val <= 20:
            return val, True

    candidates: list[int] = []
    for pattern in (_EXP_MIN_YEARS_RE, _EXP_PLUS_YEARS_RE, _EXP_DIRECT_YEARS_RE, _EXP_SIMPLE_BEFORE_RE):
        for match in pattern.finditer(sanitized):
            val = int(match.group(1))
            if 0 < val <= 20:
                candidates.append(val)

    for match in _EXP_RANGE_YEARS_RE.finditer(sanitized):
        low = int(match.group(1))
        if 0 < low <= 20:
            candidates.append(low)

    if candidates:
        return max(candidates), False

    return None, False


def strip_schedule_grafik_phrases(text: str) -> str:
    """Вырезает польские фразы о графике работы (elastyczny grafik, grafik pracy/zmian и т.д.)."""
    if not text:
        return ""
    return clean_whitespace(_SCHEDULE_GRAFIK_RE.sub(" ", text))


def has_graphic_design_relevance(title: str, description: str) -> bool:
    """Проверяет дизайнерскую роль в названии (включая graficzka/graficzki), явные признаки дизайна в описании
    либо общее название Junior Designer / Designer при наличии маркетингово-графических задач в описании.
    """
    clean_title = strip_schedule_grafik_phrases(title)
    if _DESIGN_TITLE_RE.search(clean_title):
        return True
    clean_desc = strip_schedule_grafik_phrases(description)
    if _DESIGN_DESC_EXPLICIT_RE.search(clean_desc):
        return True
    if _GENERIC_DESIGNER_TITLE_RE.search(clean_title) and _GENERIC_DESIGNER_DESC_RE.search(clean_desc):
        return True
    return False


def check_role_and_level(vacancy: Vacancy, config: dict[str, Any]) -> tuple[bool, str | None, bool]:
    """Проверяет роль, исключения (UX/UI, CAD, senior, >2 лет опыта) и флаг 'можно попробовать'."""
    criteria = config.get("criteria") or {}
    max_exp_years = int(criteria.get("max_required_experience_years") or 2)

    title = clean_whitespace(vacancy.title)
    desc = clean_whitespace(vacancy.description)
    combined = f"{title}\n{desc}"

    # 1. Исключаемые роли (UX/UI, product designer, web dev, архитектура, интерьеры, CAD).
    if _EXCLUDE_ROLE_TITLE_RE.search(title):
        return False, "excluded_role", False
    if _EXCLUDE_ROLE_DESC_RE.search(desc):
        return False, "excluded_role", False

    # 2. Исключаемый уровень (senior, lead, art director и т.д.).
    if _EXCLUDE_SENIORITY_RE.search(title):
        return False, "excluded_seniority", False

    # 3. Опыт строго больше 2 лет.
    min_years, strictly_more = extract_min_required_experience_years(combined)
    if min_years is not None:
        if strictly_more and min_years >= max_exp_years:
            return False, "experience_over_2y", False
        if not strictly_more and min_years > max_exp_years:
            return False, "experience_over_2y", False

    # 4. Проверка релевантности: дизайнерская роль в названии ИЛИ явные признаки дизайна в описании.
    if not has_graphic_design_relevance(title, desc):
        return False, "not_graphic_design", False

    # 5. Пометка "можно попробовать": если уровень не указан или требуется опыт до 2 лет.
    has_preferred_level = bool(_PREFERRED_LEVEL_RE.search(title))
    has_up_to_exp = bool(_EXP_UP_TO_RE.search(combined))
    needs_up_to_2y = (min_years is not None and min_years <= max_exp_years) or has_up_to_exp

    try_note = (not has_preferred_level) or needs_up_to_2y
    return True, None, try_note


def _vacancy_priority_tuple(vacancy: Vacancy) -> tuple[int, int, int, int]:
    """Приоритет при выборе лучшей копии дубля: сайт компании всегда главнее агрегатора."""
    date_rank = {"published": 2, "updated": 1, "unknown": 0}.get(vacancy.date_status, 0)
    return (
        1 if vacancy.is_company_site else 0,
        1 if vacancy.page_status == "ok" else 0,
        date_rank,
        len(vacancy.description or ""),
    )


_POLISH_VOIVODESHIPS = {
    "dolnoslaskie",
    "mazowieckie",
    "malopolskie",
    "wielkopolskie",
    "pomorskie",
    "slaskie",
    "lodzkie",
    "zachodniopomorskie",
    "kujawsko pomorskie",
    "lubelskie",
    "podkarpackie",
    "podlaskie",
    "warminsko mazurskie",
    "opolskie",
    "lubuskie",
    "swietokrzyskie",
}
_BROAD_LOCATION_TOKENS = {
    "",
    "polska",
    "poland",
    "cala polska",
    "pl",
    "remote",
    "fully remote",
    "zdalnie",
    "zdalna",
    "praca zdalna",
    "europe",
    "eu",
    "emea",
    "worldwide",
    "global",
    "anywhere",
}
_COUNTRY_NAMES_NORM = {
    "albania",
    "algeria",
    "andorra",
    "argentina",
    "armenia",
    "australia",
    "austria",
    "azerbaijan",
    "belgia",
    "belgium",
    "bosnia",
    "bosnia and herzegovina",
    "brazil",
    "brazylia",
    "bulgaria",
    "canada",
    "chile",
    "chorwacja",
    "colombia",
    "croatia",
    "cypr",
    "cyprus",
    "czech republic",
    "czechia",
    "czechy",
    "dania",
    "denmark",
    "egypt",
    "estonia",
    "finland",
    "finlandia",
    "france",
    "francja",
    "georgia",
    "germany",
    "grecja",
    "greece",
    "hiszpania",
    "holandia",
    "hungary",
    "iceland",
    "india",
    "ireland",
    "irlandia",
    "islandia",
    "israel",
    "italy",
    "japan",
    "kanada",
    "latvia",
    "lithuania",
    "litwa",
    "lotwa",
    "luksemburg",
    "luxembourg",
    "malta",
    "mexico",
    "moldova",
    "montenegro",
    "morocco",
    "netherlands",
    "new zealand",
    "niemcy",
    "north macedonia",
    "norway",
    "norwegia",
    "peru",
    "philippines",
    "poland",
    "polska",
    "portugal",
    "portugalia",
    "romania",
    "rumunia",
    "serbia",
    "singapore",
    "slovakia",
    "slovenia",
    "slowacja",
    "slowenia",
    "south africa",
    "south korea",
    "spain",
    "sweden",
    "switzerland",
    "szwajcaria",
    "szwecja",
    "turkey",
    "turcja",
    "uk",
    "ukraine",
    "ukraina",
    "united arab emirates",
    "united kingdom",
    "united states",
    "uruguay",
    "usa",
    "vietnam",
    "wegry",
    "wielka brytania",
    "wlochy",
}


def _is_country_list_with_poland(location: str | None) -> bool:
    """Возвращает True, если в location перечислено несколько стран и среди них есть Польша."""
    if not location:
        return False
    parts = [normalize_text(p) for p in re.split(r"[,;]", location) if normalize_text(p)]
    if len(parts) < 2:
        return False
    if not any(p in ("poland", "polska") for p in parts):
        return False
    country_hits = sum(1 for p in parts if p in _COUNTRY_NAMES_NORM)
    return country_hits >= 2


def is_country_list_location(location: str | None) -> bool:
    """Возвращает True, если в поле location указан список стран (а не один адрес 'Город, воеводство, Польша')."""
    if not location:
        return False
    parts = [normalize_text(p) for p in re.split(r"[,;]", location) if normalize_text(p)]
    if len(parts) < 2:
        return False
    country_hits = sum(1 for p in parts if p in _COUNTRY_NAMES_NORM)
    if country_hits >= 2:
        return True
    if len(parts) >= 3:
        # "Wrocław, dolnośląskie, Polska" — это один адрес с воеводством, не список стран.
        if any(p in _POLISH_VOIVODESHIPS for p in parts):
            return False
        return True
    return False


def is_broad_or_remote_location(vacancy: Vacancy) -> bool:
    """Возвращает True, если у вакансии удалённый формат, 'Polska'/'Poland' или список стран."""
    if vacancy.work_format == "remote":
        return True
    norm_loc = normalize_text(vacancy.location)
    if norm_loc in _BROAD_LOCATION_TOKENS:
        return True
    return is_country_list_location(vacancy.location)


def _is_wroclaw_copy(vacancy: Vacancy, config: dict[str, Any] | None = None) -> bool:
    """Проверяет, относится ли копия вакансии ко Вроцлаву (+26 км при наличии config)."""
    if config is not None:
        return is_in_wroclaw_area(vacancy, config)
    loc_norm = normalize_text(f"{vacancy.location} {vacancy.title}")
    if re.search(r"\b(wroclaw|breslau)\b", loc_norm):
        return True
    if vacancy.latitude is not None and vacancy.longitude is not None:
        return haversine_km(vacancy.latitude, vacancy.longitude, 51.1079, 17.0385) <= 26.0
    return False


def _target_city(config: dict[str, Any] | None) -> str:
    """Название выбранного города для карточки."""
    return str(((config or {}).get("geography") or {}).get("target_city") or "Wrocław")


def _pick_preferred_wroclaw_location(
    winner: Vacancy,
    winner_was_wroclaw: bool,
    winner_orig_location: str,
    wroclaw_copies: list[Vacancy],
    city: str = "Wrocław",
) -> str:
    """Выбирает лучшее отображаемое место среди копий из Вроцлава (+26 км)."""
    if winner_was_wroclaw and winner_orig_location:
        return winner_orig_location
    for vac in wroclaw_copies:
        loc = clean_whitespace(vac.location)
        if loc and normalize_text(loc) == normalize_text(city):
            return loc
    for vac in wroclaw_copies:
        loc = clean_whitespace(vac.location)
        if loc:
            return loc
    return city


def _merge_missing_fields(winner: Vacancy, other: Vacancy) -> None:
    """Дополняет выбранную копию вакансии недостающими полями из дубля, не меняя URL победителя."""
    if not winner.salary and other.salary:
        winner.salary = other.salary
    if not winner.contract_type and other.contract_type:
        winner.contract_type = other.contract_type
    if winner.date_status == "unknown" and other.date_iso:
        winner.date_iso = other.date_iso
        winner.date_status = other.date_status
    elif winner.date_status == "updated" and other.date_status == "published" and other.date_iso:
        winner.date_iso = other.date_iso
        winner.date_status = "published"
    if not winner.valid_through_iso and other.valid_through_iso:
        winner.valid_through_iso = other.valid_through_iso
    if winner.work_format == "unknown" and other.work_format != "unknown":
        winner.work_format = other.work_format
    if winner.latitude is None and other.latitude is not None:
        winner.latitude = other.latitude
        winner.longitude = other.longitude
    if not winner.location and other.location:
        winner.location = other.location
    if len(other.description or "") > len(winner.description or "") and not winner.description:
        winner.description = other.description


def _merge_cluster(
    cluster: list[Vacancy],
    config: dict[str, Any] | None = None,
) -> tuple[Vacancy, int, set[str]]:
    """Объединяет группу дублей: оставляет сайт компании, переносит зарплату/договор/дату
    и выбирает место, по которому вакансия прошла (предпочитая Вроцлав; при Вроцлав + удалённо -> 'Wrocław · удалённо').
    """
    city = _target_city(config)
    any_closed = any(v.is_closed or v.page_status == "closed" for v in cluster)
    source_hashes = {v.seen_hash for v in cluster if v.seen_hash}

    # Фиксируем исходную классификацию локаций и форматов до слияния полей.
    wroclaw_copies = [v for v in cluster if _is_wroclaw_copy(v, config)]
    remote_copies = [v for v in cluster if v.work_format == "remote"]
    non_wroclaw_remote_copies = [v for v in remote_copies if v not in wroclaw_copies]
    non_remote_wroclaw_copies = [v for v in wroclaw_copies if v.work_format != "remote"]
    orig_formats = {id(v): v.work_format for v in cluster}
    orig_locations = {id(v): clean_whitespace(v.location) for v in cluster}

    cluster_sorted = sorted(cluster, key=_vacancy_priority_tuple, reverse=True)
    winner = cluster_sorted[0]
    winner_was_wroclaw = winner in wroclaw_copies
    winner_orig_location = orig_locations[id(winner)]

    for other in cluster_sorted[1:]:
        _merge_missing_fields(winner, other)

    # Выбор итогового места с приоритетом Вроцлава:
    # - Вроцлав + подтверждённая удалёнка -> "Wrocław · удалённо"
    # - Вроцлав (без подтверждённой удалёнки) -> Вроцлав (сбрасываем "формат уточнить")
    # - Только подтверждённая удалёнка -> сохраняем remote и непустое место
    if wroclaw_copies and non_wroclaw_remote_copies:
        winner.location = f"{city} · {t('remote')}"
        winner.work_format = "remote"
        winner.format_check_note = False
    elif wroclaw_copies:
        if remote_copies and non_remote_wroclaw_copies:
            winner.location = f"{city} · {t('remote')}"
            winner.work_format = "remote"
        else:
            winner.location = _pick_preferred_wroclaw_location(
                winner=winner,
                winner_was_wroclaw=winner_was_wroclaw,
                winner_orig_location=winner_orig_location,
                wroclaw_copies=wroclaw_copies,
                city=city,
            )
            if orig_formats[id(winner)] == "unknown":
                for v in wroclaw_copies:
                    if orig_formats[id(v)] != "unknown":
                        winner.work_format = orig_formats[id(v)]
                        break
        winner.format_check_note = False
    elif remote_copies:
        winner.work_format = "remote"
        winner.format_check_note = False
        if not clean_whitespace(winner.location):
            for v in remote_copies:
                if orig_locations[id(v)]:
                    winner.location = orig_locations[id(v)]
                    break
    else:
        winner.format_check_note = all(v.format_check_note for v in cluster)

    if any_closed:
        winner.is_closed = True
        winner.page_status = "closed"

    assign_vacancy_identity(winner)
    if winner.seen_hash:
        source_hashes.add(winner.seen_hash)

    return winner, len(cluster) - 1, source_hashes


def _deduplicate_with_source_hashes(
    vacancies: list[Vacancy],
    config: dict[str, Any] | None = None,
) -> tuple[list[Vacancy], int, dict[int, set[str]]]:
    """Внутренняя дедупликация с сохранением исходных хешей всех склеенных копий."""
    by_company_title: dict[tuple[str, str], list[Vacancy]] = {}
    pair_order: list[tuple[str, str]] = []

    for vac in vacancies:
        vac.work_format = detect_work_format(vac)
        assign_vacancy_identity(vac)
        pair = (
            normalize_company(vac.company, url=vac.url),
            normalize_title(vac.title),
        )
        if pair not in by_company_title:
            by_company_title[pair] = []
            pair_order.append(pair)
        by_company_title[pair].append(vac)

    deduped: list[Vacancy] = []
    duplicates_removed = 0
    source_hashes_by_id: dict[int, set[str]] = {}

    for pair in pair_order:
        items = by_company_title[pair]
        if len(items) == 1:
            vac = items[0]
            deduped.append(vac)
            source_hashes_by_id[id(vac)] = {vac.seen_hash} if vac.seen_hash else set()
            continue

        # Если хотя бы у одной вакансии в паре (компания, должность) место удалённое, Polska/Poland или список стран —
        # склеиваем всю группу в одну вакансию (даже если у другой указан конкретный город, например Wrocław).
        if any(is_broad_or_remote_location(v) for v in items):
            winner, removed, hashes = _merge_cluster(items, config=config)
            deduped.append(winner)
            duplicates_removed += removed
            source_hashes_by_id[id(winner)] = hashes
            continue

        # Иначе (все офлайн/гибрид в конкретных городах) группируем строго по нормализованному городу.
        city_groups: dict[str, list[Vacancy]] = {}
        city_order: list[str] = []
        for vac in items:
            city_key = normalize_city(vac.location, work_format=vac.work_format)
            if city_key not in city_groups:
                city_groups[city_key] = []
                city_order.append(city_key)
            city_groups[city_key].append(vac)

        for city_key in city_order:
            winner, removed, hashes = _merge_cluster(city_groups[city_key], config=config)
            deduped.append(winner)
            duplicates_removed += removed
            source_hashes_by_id[id(winner)] = hashes

    return deduped, duplicates_removed, source_hashes_by_id


def deduplicate_vacancies(
    vacancies: list[Vacancy],
    config: dict[str, Any] | None = None,
) -> tuple[list[Vacancy], int]:
    """Удаляет дубли по компания+должность+город; при удалёнке, 'Polska'/'Poland' или списке стран
    склеивает одинаковые компания+должность независимо от города, оставляя ссылку на сайт компании
    и выбирая место, по которому вакансия прошла (предпочитая Вроцлав).
    """
    deduped, duplicates_removed, _ = _deduplicate_with_source_hashes(vacancies, config=config)
    return deduped, duplicates_removed


def get_freelance_domains(config: dict[str, Any] | None = None) -> list[str]:
    """Возвращает список доменов бирж фриланса из config.json (или список по умолчанию)."""
    if config:
        raw = (config.get("sources") or {}).get("freelance_domains")
        if isinstance(raw, list):
            return [str(d).strip().lower() for d in raw if str(d).strip()]
    return list(DEFAULT_FREELANCE_DOMAINS)


def check_not_freelance(vacancy: Vacancy, config: dict[str, Any]) -> tuple[bool, str | None]:
    """Отбрасывает биржи фриланса (и их поддомены) — заказы с бирж не являются вакансиями."""
    domains = get_freelance_domains(config)
    if domains and host_matches_excluded(vacancy.url, domains):
        return False, "freelance_platform"
    norm_comp = normalize_text(vacancy.company)
    if norm_comp in _FREELANCE_COMPANY_NAMES:
        return False, "freelance_platform"
    return True, None


def filter_vacancies(
    vacancies: list[Vacancy],
    seen: dict[str, str],
    config: dict[str, Any],
    today_utc: datetime | None = None,
) -> FilterResult:
    """Запускает полную детерминированную фильтрацию:
    фриланс -> свежесть -> география (по каждой копии отдельно) -> склейка прошедших дублей -> seen -> роль.
    """
    result = FilterResult()
    geo_passed: list[Vacancy] = []

    for vac in vacancies:
        vac.work_format = detect_work_format(vac)
        assign_vacancy_identity(vac)

        not_freelance_ok, freelance_reason = check_not_freelance(vac, config=config)
        if not not_freelance_ok:
            result.reason_counts[freelance_reason or "freelance_platform"] += 1
            continue

        fresh_ok, fresh_reason = check_freshness(vac, config=config, today_utc=today_utc)
        if not fresh_ok:
            reason = fresh_reason or "stale"
            result.reason_counts[reason] += 1
            if vac.page_status != "blocked_or_timeout":
                result.definitively_rejected_hashes.add(vac.seen_hash)
            continue

        geo_ok, geo_reason = check_geography(vac, config=config)
        if not geo_ok:
            reason = geo_reason or "geography_mismatch"
            result.reason_counts[reason] += 1
            if vac.page_status != "blocked_or_timeout":
                result.definitively_rejected_hashes.add(vac.seen_hash)
            continue

        geo_passed.append(vac)

    deduped, dup_count, source_hashes_by_id = _deduplicate_with_source_hashes(geo_passed, config=config)
    if dup_count:
        result.reason_counts["duplicate"] = dup_count

    for vac in deduped:
        candidate_hashes = source_hashes_by_id.get(id(vac), set())
        if vac.seen_hash in seen or any(h in seen for h in candidate_hashes):
            result.reason_counts["already_seen"] += 1
            continue

        role_ok, role_reason, try_note = check_role_and_level(vac, config=config)
        if not role_ok:
            reason = role_reason or "role_mismatch"
            result.reason_counts[reason] += 1
            if vac.page_status != "blocked_or_timeout":
                result.definitively_rejected_hashes.add(vac.seen_hash)
            continue

        vac.try_note = try_note
        result.kept.append(vac)

    reasons_summary = ", ".join(
        f"{k}={v}" for k, v in sorted(result.reason_counts.items())
    ) or "none"
    logger.info(
        "Code filter finished: input=%d, kept=%d, dropped_reasons=(%s).",
        len(vacancies),
        len(result.kept),
        reasons_summary,
    )
    return result
