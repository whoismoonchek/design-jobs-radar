"""Загрузка и разбор страниц вакансий на сайтах компаний с учётом robots.txt и лимитов.
Сначала извлекает JSON-LD JobPosting, затем текст через trafilatura, отсеивает статьи/курсы/портфолио
и переходит со страниц-списков по ссылкам на вакансии в пределах того же домена.
"""

from __future__ import annotations

import codecs
import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

try:
    import trafilatura
except ImportError:  # pragma: no cover
    trafilatura = None

from models import SourceCandidate, Vacancy, clean_whitespace
from sources import host_matches_excluded, normalize_http_url, parse_iso_date, strip_html

logger = logging.getLogger("design_jobs_radar")
logging.getLogger("trafilatura").setLevel(logging.ERROR)

USER_AGENT = "DesignJobsRadar/1.0 (+https://github.com/whoismoonchek/design-jobs-radar)"
REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
}

DEFAULT_MAX_PAGES = 100
DEFAULT_WAVE1_MAX_PAGES = 60
DEFAULT_WAVE2_MIN_PAGES = 40
DEFAULT_MAX_PAGES_PER_DOMAIN_WAVE1 = 3
DEFAULT_MAX_JOB_BOARD_PAGES_WAVE1 = 20
DEFAULT_CONCURRENCY = 5
DEFAULT_TIMEOUT_SECONDS = 15
DEFAULT_PRESEND_TIMEOUT_SECONDS = 10
DEFAULT_MAX_PRESEND_CHECKS = 50
DEFAULT_SAME_DOMAIN_DELAY = 0.5
DEFAULT_MAX_LINKS_PER_LISTING = 10

DEFAULT_JOB_BOARD_DOMAINS: tuple[str, ...] = (
    "rocketjobs.pl",
    "justjoin.it",
    "nofluffjobs.com",
    "olx.pl",
    "gowork.pl",
    "aplikuj.pl",
    "praca.pl",
    "infopraca.pl",
    "careerjet.pl",
    "talent.com",
    "glassdoor.com",
    "remoterocketship.com",
    "himalayas.app",
    "remoteok.com",
    "weworkremotely.com",
    "jobgether.com",
    "jobrapido.com",
    "jobted.pl",
    "whatjobs.com",
    "trovit.pl",
    "jobsora.com",
)

CLOSED_VACANCY_PHRASES = (
    "oferta nieaktualna",
    "oferta wygasła",
    "oferta wygasla",
    "rekrutacja zakończona",
    "rekrutacja zakonczona",
    "ogłoszenie nieaktualne",
    "ogloszenie nieaktualne",
    "ogłoszenie wygasło",
    "ogloszenie wygaslo",
    "nie jest już dostępna",
    "nie jest juz dostepna",
    "ta oferta jest już nieaktualna",
    "ta oferta pracy jest już nieaktualna",
    "ta oferta pracy wygasła",
    "nabór zakończony",
    "nabor zakonczony",
    "stanowisko zostało obsadzone",
    "no longer available",
    "job is no longer available",
    "job has expired",
    "this job has expired",
    "this job is closed",
    "position has been filled",
    "recruitment is closed",
    "applications are closed",
    "vacancy closed",
)

_ARTICLE_JSONLD_TYPES = {
    "article",
    "blogposting",
    "newsarticle",
    "scholarlyarticle",
    "report",
    "liveblogposting",
}
_COURSE_JSONLD_TYPES = {"course", "courseinstance", "educationaloccupationalprogram"}

_ARTICLE_PATH_RE = re.compile(
    r"/(blog|artykul|artykuly|poradnik|poradniki|aktualnosci|news|magazine|insights|"
    r"wiki|slownik|knowledge|baza-wiedzy|case-study|case-studies|inspiracje)(/|$)",
    re.I,
)
_COURSE_PATH_RE = re.compile(
    r"/(kurs|kursy|szkolenie|szkolenia|course|courses|bootcamp|akademia|webinar|studia|warsztaty)(/|$)",
    re.I,
)
_PORTFOLIO_PATH_RE = re.compile(
    r"/(portfolio|realizacje|nasze-prace|cennik|uslugi|services|pricing|showcase)(/|$)",
    re.I,
)
_PORTFOLIO_HOSTS = {
    "behance.net",
    "dribbble.com",
    "artstation.com",
    "deviantart.com",
    "pinterest.com",
    "pinterest.pl",
    "instagram.com",
    "youtube.com",
    "youtu.be",
    "vimeo.com",
    "fiverr.com",
    "upwork.com",
    "useme.com",
    "oferteo.pl",
    "fixly.pl",
}

_ARTICLE_TITLE_RE = re.compile(
    r"\b(jak\s+zosta[cć]\s+grafikiem|ile\s+zarabia\s+grafik|co\s+robi\s+grafik|"
    r"kim\s+jest\s+grafik|przewodnik|poradnik|how\s+to\s+become\s+a\s+graphic\s+designer|"
    r"salary\s+guide|top\s+\d+\s+tools|najlepsze\s+programy)\b",
    re.I,
)
_COURSE_TEXT_RE = re.compile(
    r"\b(zapisz\s+si[eę]\s+na\s+kurs|kup\s+kurs|program\s+kursu|cena\s+kursu|"
    r"kurs\s+grafiki|szkolenie\s+z\s+(photoshop|illustrator|figma|blender)|"
    r"certyfikat\s+uko[nń]czenia|enroll\s+now|buy\s+course|course\s+curriculum)\b",
    re.I,
)
_PORTFOLIO_TEXT_RE = re.compile(
    r"\b(zam[oó]w\s+projekt|popro[sś]\s+o\s+wycen[eę]|wycena\s+projektu|"
    r"cennik\s+us[łl]ug|moje\s+portfolio|nasze\s+realizacje|hire\s+me\s+for)\b",
    re.I,
)

_RECRUITMENT_SIGNAL_RE = re.compile(
    r"\b(aplikuj|wy[sś]lij\s+cv|prze[sś]lij\s+cv|wymagania|obowi[aą]zki|"
    r"zakres\s+obowi[aą]zk[oó]w|oferujemy|co\s+oferujemy|poszukujemy|szukamy|"
    r"do[łl][aą]cz\s+do\s+nas|stanowisko|rekrutacja|umowa\s+o\s+prac[eę]|b2b|"
    r"umowa\s+zlecenie|wynagrodzenie|wide[łl]ki|apply\s+now|send\s+your\s+cv|"
    r"requirements|responsibilities|what\s+we\s+offer|we\s+are\s+looking\s+for|"
    r"your\s+role|job\s+description)\b",
    re.I,
)

_LISTING_PATH_END_RE = re.compile(
    r"/(kariera|praca|careers|career|jobs|oferty-pracy|oferty|dolacz-do-nas|"
    r"do%C5%82%C4%85cz-do-nas|rekrutacja|open-positions|vacancies|join-us|work-with-us)/?$",
    re.I,
)
_LISTING_TITLE_RE = re.compile(
    r"^(kariera|praca|oferty\s+pracy|do[łl][aą]cz\s+do\s+nas|rekrutacja|"
    r"careers?|jobs?|open\s+positions|join\s+us|work\s+with\s+us)(\s*[-|–—:].*)?$",
    re.I,
)
_ROUNDUP_HEADING_RE = re.compile(
    r"(?:"
    r"\bjobs\s+in\b|"
    r"\bjobs\s+found\b|"
    r"\btotal\s+jobs\b|"
    r"\bofert[ya]\s+pracy\b|"
    r"\b\d[\d\s,.]*\+?\s*(?:aktualn\w*\s+|now\w*\s+|remote\s+)?(?:\w+\s+){0,3}"
    r"(?:jobs|vacancies|open\s+positions|openings|ofert(?:y|\s+pracy)?|stanowisk[a]?|wakat(?:y|[oó]w))\b|"
    r"\b(?:jobs|vacancies|open\s+positions|ofert[ya]\s+pracy|wolne\s+stanowiska)\s*[:(\-–—]?\s*\d+\b"
    r")",
    re.I,
)

_DESIGN_LINK_HINT_RE = re.compile(
    r"(grafik|graphic|projektant|designer|design|dtp|social[\s_-]*media|"
    r"thumbnail|content[\s_-]*design|creative|kreacj|visual|sta[zż]|praktyk|junior|intern)",
    re.I,
)
_JOB_URL_HINT_RE = re.compile(
    r"/(kariera|praca|careers|jobs|oferta|oferty|offer|offers|position|vacancy|rekrutacja|job)/.+",
    re.I,
)
_SKIP_LINK_RE = re.compile(
    r"(\.(pdf|jpg|jpeg|png|gif|svg|webp|zip|doc|docx|mp4|mp3)(\?|$)|"
    r"/(login|logowanie|register|rejestracja|privacy|polityka-prywatnosci|cookies|"
    r"regulamin|kontakt|contact|o-nas|about|blog|aktualnosci|news|kurs|szkolenie)(/|$))",
    re.I,
)


@dataclass
class PageFetchResult:
    """Результат загрузки и разбора одной страницы компании."""

    url: str
    page_status: str  # "ok" | "closed" | "blocked_or_timeout" | "robots_disallowed" | "non_vacancy" | "listing"
    is_closed: bool = False
    classification: str = "unknown"  # "vacancy" | "listing" | "article" | "course" | "portfolio" | "non_vacancy" | "closed"
    vacancy: Vacancy | None = None
    discovered_links: list[str] = field(default_factory=list)


@dataclass
class PageCrawlStats:
    """Агрегированная статистика загрузки страниц компаний (для публичных логов без URL/названий)."""

    pages_fetched: int = 0
    vacancies_found: int = 0
    closed_pages: int = 0
    blocked_or_timeout: int = 0
    robots_disallowed: int = 0
    non_vacancy_pages: int = 0
    listing_pages: int = 0
    listing_links_followed: int = 0


class _SimpleHTMLInspector(HTMLParser):
    """Лёгкий HTML-парсер на стандартной библиотеке: JSON-LD, title, h1, meta и ссылки."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.jsonld_blocks: list[str] = []
        self.title_parts: list[str] = []
        self.h1_parts: list[str] = []
        self.og_site_name: str = ""
        self.og_title: str = ""
        self.links: list[tuple[str, str]] = []

        self._in_jsonld = False
        self._jsonld_buf: list[str] = []
        self._in_title = False
        self._in_h1 = False
        self._in_a = False
        self._a_href = ""
        self._a_text_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag_l == "script":
            script_type = attr_map.get("type", "").lower()
            if "ld+json" in script_type:
                self._in_jsonld = True
                self._jsonld_buf = []
        elif tag_l == "title" and not self.title_parts:
            self._in_title = True
        elif tag_l == "h1" and not self.h1_parts:
            self._in_h1 = True
        elif tag_l == "meta":
            prop = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = clean_whitespace(attr_map.get("content") or "")
            if prop == "og:site_name" and content and not self.og_site_name:
                self.og_site_name = content
            elif prop == "og:title" and content and not self.og_title:
                self.og_title = content
        elif tag_l == "a":
            href = (attr_map.get("href") or "").strip()
            if href:
                self._in_a = True
                self._a_href = href
                self._a_text_buf = []

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "script" and self._in_jsonld:
            self._in_jsonld = False
            block = "".join(self._jsonld_buf).strip()
            if block:
                self.jsonld_blocks.append(block)
            self._jsonld_buf = []
        elif tag_l == "title" and self._in_title:
            self._in_title = False
        elif tag_l == "h1" and self._in_h1:
            self._in_h1 = False
        elif tag_l == "a" and self._in_a:
            self._in_a = False
            text = clean_whitespace(" ".join(self._a_text_buf))
            self.links.append((self._a_href, text))
            self._a_href = ""
            self._a_text_buf = []

    def handle_data(self, data: str) -> None:
        if self._in_jsonld:
            self._jsonld_buf.append(data)
        elif self._in_title:
            self.title_parts.append(data)
        elif self._in_h1:
            self.h1_parts.append(data)
        if self._in_a:
            self._a_text_buf.append(data)


_HEADER_CHARSET_RE = re.compile(r"charset\s*=\s*[\"']?([A-Za-z0-9._-]+)", re.I)
_META_CHARSET_RE = re.compile(
    rb"<meta[^>]+charset\s*=\s*[\"']?\s*([A-Za-z0-9._-]+)",
    re.I,
)


def _is_valid_encoding(name: str | None) -> bool:
    if not name:
        return False
    try:
        codecs.lookup(name.strip())
        return True
    except LookupError:
        return False


def detect_html_encoding(
    content_bytes: bytes,
    content_type_header: str = "",
    apparent_encoding: str | None = None,
) -> str:
    """Определяет кодировку HTML: заголовок Content-Type -> meta charset -> apparent_encoding -> UTF-8."""
    # 1. Явный charset в HTTP-заголовке Content-Type (без ложного ISO-8859-1 от requests).
    if content_type_header:
        header_match = _HEADER_CHARSET_RE.search(content_type_header)
        if header_match:
            enc = header_match.group(1).strip()
            if _is_valid_encoding(enc):
                return enc

    # 2. <meta charset="..."> или <meta http-equiv="Content-Type" content="...; charset=...">
    if content_bytes:
        head_chunk = content_bytes[:4096]
        meta_match = _META_CHARSET_RE.search(head_chunk)
        if meta_match:
            enc = meta_match.group(1).decode("ascii", errors="ignore").strip()
            if _is_valid_encoding(enc):
                return enc

    # 3. apparent_encoding (например, из charset_normalizer в requests)
    if apparent_encoding and _is_valid_encoding(apparent_encoding):
        return apparent_encoding.strip()

    # 4. По умолчанию UTF-8
    return "utf-8"


def decode_response_html(resp: Any) -> str:
    """Декодирует тело HTTP-ответа с правильной кодировкой, чтобы не ломать польские диакритики."""
    raw_content = getattr(resp, "content", None)
    if isinstance(raw_content, (bytes, bytearray)):
        raw_bytes = bytes(raw_content)
        headers = getattr(resp, "headers", None) or {}
        content_type = str(headers.get("Content-Type") or headers.get("content-type") or "")
        apparent = getattr(resp, "apparent_encoding", None)
        encoding = detect_html_encoding(
            content_bytes=raw_bytes,
            content_type_header=content_type,
            apparent_encoding=apparent if isinstance(apparent, str) else None,
        )
        try:
            return raw_bytes.decode(encoding, errors="replace")
        except LookupError:
            return raw_bytes.decode("utf-8", errors="replace")
    return str(getattr(resp, "text", "") or "")


def has_closed_vacancy_text(text: str | None) -> bool:
    """Проверяет, содержит ли текст явный признак закрытой или неактуальной вакансии."""
    lowered = clean_whitespace(text).lower()
    if not lowered:
        return False
    return any(phrase in lowered for phrase in CLOSED_VACANCY_PHRASES)


def _iter_jsonld_objects(node: Any) -> list[dict[str, Any]]:
    """Рекурсивно собирает все JSON-LD объекты (включая списки и @graph)."""
    objects: list[dict[str, Any]] = []
    if isinstance(node, dict):
        objects.append(node)
        graph = node.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                objects.extend(_iter_jsonld_objects(item))
    elif isinstance(node, list):
        for item in node:
            objects.extend(_iter_jsonld_objects(item))
    return objects


def _extract_jsonld_types(obj: dict[str, Any]) -> set[str]:
    raw_type = obj.get("@type")
    if isinstance(raw_type, str):
        return {raw_type.strip().lower()}
    if isinstance(raw_type, list):
        return {str(t).strip().lower() for t in raw_type if isinstance(t, str) and t.strip()}
    return set()


def extract_jsonld_info(jsonld_blocks: list[str]) -> tuple[dict[str, Any] | None, set[str]]:
    """Извлекает первый объект JobPosting и множество всех @type из JSON-LD блоков."""
    job_posting: dict[str, Any] | None = None
    all_types: set[str] = set()

    for block in jsonld_blocks:
        try:
            parsed = json.loads(block)
        except json.JSONDecodeError:
            continue
        for obj in _iter_jsonld_objects(parsed):
            types = _extract_jsonld_types(obj)
            all_types.update(types)
            if "jobposting" in types and job_posting is None:
                job_posting = obj

    return job_posting, all_types


def _extract_job_location_from_jsonld(job_ld: dict[str, Any]) -> tuple[str, str, float | None, float | None]:
    """Извлекает локацию, формат работы и координаты (если есть) из JSON-LD JobPosting."""
    work_format = "unknown"
    loc_type = str(job_ld.get("jobLocationType") or "").upper()
    if "TELECOMMUTE" in loc_type:
        work_format = "remote"

    parts: list[str] = []
    lat: float | None = None
    lon: float | None = None

    raw_loc = job_ld.get("jobLocation")
    locations = raw_loc if isinstance(raw_loc, list) else ([raw_loc] if isinstance(raw_loc, dict) else [])
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        geo = loc.get("geo")
        if isinstance(geo, dict) and lat is None and lon is None:
            try:
                lat = float(geo["latitude"]) if geo.get("latitude") is not None else None
                lon = float(geo["longitude"]) if geo.get("longitude") is not None else None
            except (TypeError, ValueError):
                lat, lon = None, None
        address = loc.get("address")
        if isinstance(address, dict):
            for key in ("addressLocality", "addressRegion", "addressCountry"):
                val = address.get(key)
                if isinstance(val, dict):
                    val = val.get("name")
                text_val = clean_whitespace(str(val or ""))
                if text_val and text_val not in parts:
                    parts.append(text_val)
        elif isinstance(address, str):
            text_val = clean_whitespace(address)
            if text_val and text_val not in parts:
                parts.append(text_val)

    if not parts:
        req = job_ld.get("applicantLocationRequirements")
        reqs = req if isinstance(req, list) else ([req] if isinstance(req, dict) else [])
        for r in reqs:
            if isinstance(r, dict):
                name = clean_whitespace(str(r.get("name") or ""))
                if name and name not in parts:
                    parts.append(name)

    return ", ".join(parts), work_format, lat, lon


def _extract_salary_from_jsonld(job_ld: dict[str, Any]) -> str | None:
    """Извлекает явно указанную зарплату из baseSalary JSON-LD, не выдумывая её."""
    base = job_ld.get("baseSalary")
    if not isinstance(base, dict):
        return None
    currency = clean_whitespace(str(base.get("currency") or ""))
    val_obj = base.get("value")
    if isinstance(val_obj, dict):
        min_v = val_obj.get("minValue")
        max_v = val_obj.get("maxValue")
        exact_v = val_obj.get("value")
        unit = clean_whitespace(str(val_obj.get("unitText") or ""))
        suffix = f" {currency}" if currency else ""
        unit_suffix = f"/{unit.lower()}" if unit else ""
        if min_v is not None and max_v is not None:
            return f"{min_v} - {max_v}{suffix}{unit_suffix}".strip()
        if min_v is not None:
            return f"od {min_v}{suffix}{unit_suffix}".strip()
        if max_v is not None:
            return f"do {max_v}{suffix}{unit_suffix}".strip()
        if exact_v is not None:
            return f"{exact_v}{suffix}{unit_suffix}".strip()
    elif val_obj is not None:
        return f"{val_obj} {currency}".strip()
    return None


def _extract_company_from_jsonld(job_ld: dict[str, Any]) -> str:
    org = job_ld.get("hiringOrganization")
    if isinstance(org, dict):
        return clean_whitespace(str(org.get("name") or ""))
    if isinstance(org, str):
        return clean_whitespace(org)
    return ""


def _extract_contract_from_jsonld(job_ld: dict[str, Any]) -> str | None:
    emp = job_ld.get("employmentType")
    if isinstance(emp, list):
        vals = [clean_whitespace(str(v)) for v in emp if clean_whitespace(str(v))]
        return ", ".join(vals) if vals else None
    if isinstance(emp, str):
        return clean_whitespace(emp) or None
    return None


def _extract_same_domain_job_links(
    base_url: str,
    raw_links: list[tuple[str, str]],
    max_links: int = DEFAULT_MAX_LINKS_PER_LISTING,
) -> list[str]:
    """Собирает ссылки на отдельные вакансии в пределах того же домена со страницы-списка."""
    base_parsed = urlparse(base_url)
    base_host = (base_parsed.netloc or "").lower().removeprefix("www.")
    base_clean = urldefrag(base_url)[0].rstrip("/")

    prioritized: list[str] = []
    secondary: list[str] = []
    seen: set[str] = {base_clean}

    for href, anchor_text in raw_links:
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        resolved = normalize_http_url(urljoin(base_url, href))
        if not resolved:
            continue
        resolved = urldefrag(resolved)[0]
        clean_resolved = resolved.rstrip("/")
        if clean_resolved in seen:
            continue

        parsed = urlparse(resolved)
        link_host = (parsed.netloc or "").lower().removeprefix("www.")
        if link_host != base_host:
            continue
        if _SKIP_LINK_RE.search(parsed.path):
            continue
        if _LISTING_PATH_END_RE.search(parsed.path):
            continue

        path_and_text = f"{parsed.path} {anchor_text}"
        is_design_hint = bool(_DESIGN_LINK_HINT_RE.search(path_and_text))
        is_job_url = bool(_JOB_URL_HINT_RE.search(parsed.path))

        if is_design_hint:
            seen.add(clean_resolved)
            prioritized.append(resolved)
        elif is_job_url and len(anchor_text) >= 4:
            seen.add(clean_resolved)
            secondary.append(resolved)

    combined = prioritized + secondary
    return combined[:max_links]


def _extract_text_with_trafilatura(html_text: str, url: str) -> str:
    """Извлекает основной текст HTML через trafilatura с безопасным фоллбэком."""
    if trafilatura is not None:
        try:
            extracted = trafilatura.extract(
                html_text,
                url=url,
                include_comments=False,
                include_tables=True,
                favor_recall=True,
            )
            if extracted:
                return clean_whitespace(extracted)
        except Exception:
            pass
    return strip_html(html_text)


def _company_fallback_from_url(url: str) -> str:
    """Возвращает чистый домен сайта компании без www. (например besta.wroc.pl)."""
    return (urlparse(url).netloc or "").lower().split(":", 1)[0].removeprefix("www.")


def get_job_board_domains(config: dict[str, Any] | None = None) -> list[str]:
    """Возвращает список доменов сайтов вакансий из config.json (или встроенный список по умолчанию)."""
    if config:
        raw = (config.get("sources") or {}).get("job_board_domains")
        if isinstance(raw, list):
            return [str(d).strip().lower() for d in raw if str(d).strip()]
    return list(DEFAULT_JOB_BOARD_DOMAINS)


def is_job_board_url(url: str, job_board_domains: list[str] | tuple[str, ...] | None = None) -> bool:
    """Возвращает True, если URL относится к сайту вакансий (или его поддомену), а не к сайту компании."""
    domains = list(job_board_domains) if job_board_domains is not None else list(DEFAULT_JOB_BOARD_DOMAINS)
    if not domains:
        return False
    return host_matches_excluded(url, domains)


def is_roundup_heading(html_title: str, h1_text: str) -> bool:
    """Возвращает True, если title или h1 явно указывают на страницу-подборку вакансий."""
    return bool(
        (html_title and _ROUNDUP_HEADING_RE.search(html_title))
        or (h1_text and _ROUNDUP_HEADING_RE.search(h1_text))
    )


def parse_html_page(
    url: str,
    html_text: str,
    fallback_title: str = "",
    max_links_per_listing: int = DEFAULT_MAX_LINKS_PER_LISTING,
    job_board_domains: list[str] | tuple[str, ...] | None = None,
) -> PageFetchResult:
    """Разбирает HTML-страницу компании без сетевых запросов: JSON-LD -> trafilatura -> классификация."""
    is_company = not is_job_board_url(url, job_board_domains)
    inspector = _SimpleHTMLInspector()
    try:
        inspector.feed(html_text)
    except Exception:
        pass

    html_title = clean_whitespace(" ".join(inspector.title_parts)) or inspector.og_title or fallback_title
    h1_text = clean_whitespace(" ".join(inspector.h1_parts))
    job_ld, jsonld_types = extract_jsonld_info(inspector.jsonld_blocks)
    extracted_text = _extract_text_with_trafilatura(html_text, url)

    # Проверка закрытой вакансии по тексту страницы (даже если JSON-LD ещё остался в HTML).
    combined_status_check = f"{html_title} {h1_text} {extracted_text[:2500]}"
    if has_closed_vacancy_text(combined_status_check):
        return PageFetchResult(
            url=url,
            page_status="closed",
            is_closed=True,
            classification="closed",
        )

    # Подборка по title или h1 на любом сайте ("Jobs in", "jobs found", "total jobs", "oferty/ofert pracy", число вакансий).
    if is_roundup_heading(html_title, h1_text):
        if not is_company:
            # С агрегатора без одиночной вакансии по ссылкам не ходим.
            return PageFetchResult(
                url=url,
                page_status="non_vacancy",
                is_closed=False,
                classification="listing",
                discovered_links=[],
            )
        same_domain_links = _extract_same_domain_job_links(
            base_url=url,
            raw_links=inspector.links,
            max_links=max_links_per_listing,
        )
        return PageFetchResult(
            url=url,
            page_status="listing",
            is_closed=False,
            classification="listing",
            discovered_links=same_domain_links,
        )

    # 1. Приоритет: структурированный JSON-LD JobPosting.
    if job_ld is not None:
        title = clean_whitespace(str(job_ld.get("title") or "")) or h1_text or html_title
        ld_company = _extract_company_from_jsonld(job_ld)
        if is_company:
            company = ld_company or inspector.og_site_name or _company_fallback_from_url(url)
        else:
            # Для сайтов вакансий не подставляем og:site_name или домен агрегатора как компанию.
            company = ld_company
        location, work_format, lat, lon = _extract_job_location_from_jsonld(job_ld)
        date_iso = parse_iso_date(str(job_ld.get("datePosted") or ""))
        date_status = "published" if date_iso else "unknown"
        valid_through_iso = parse_iso_date(str(job_ld.get("validThrough") or ""))
        ld_description = strip_html(str(job_ld.get("description") or ""))
        description = ld_description if len(ld_description) >= len(extracted_text) // 2 else extracted_text
        if not description:
            description = ld_description or extracted_text

        vacancy = Vacancy(
            title=title,
            company=company,
            location=location,
            url=url,
            source="tavily",
            description=description[:6000],
            is_company_site=is_company,
            date_iso=date_iso,
            date_status=date_status,
            valid_through_iso=valid_through_iso,
            work_format=work_format,
            salary=_extract_salary_from_jsonld(job_ld),
            contract_type=_extract_contract_from_jsonld(job_ld),
            latitude=lat,
            longitude=lon,
            is_closed=False,
            page_status="ok",
        )
        return PageFetchResult(
            url=url,
            page_status="ok",
            is_closed=False,
            classification="vacancy",
            vacancy=vacancy,
        )

    # 2. С сайтов из job_board_domains берём страницу ТОЛЬКО при наличии JSON-LD JobPosting.
    # Иначе считаем её подборкой и по ссылкам с неё не ходим.
    if not is_company:
        return PageFetchResult(
            url=url,
            page_status="non_vacancy",
            is_closed=False,
            classification="listing",
            discovered_links=[],
        )

    # 3. Для сайтов компаний без JSON-LD JobPosting отсеиваем статьи, курсы, портфолио и списки вакансий.
    parsed_url = urlparse(url)
    host = (parsed_url.netloc or "").lower().removeprefix("www.")
    path = parsed_url.path or ""
    same_domain_links = _extract_same_domain_job_links(
        base_url=url,
        raw_links=inspector.links,
        max_links=max_links_per_listing,
    )

    # Статья / блог
    if (jsonld_types & _ARTICLE_JSONLD_TYPES) or _ARTICLE_PATH_RE.search(path) or _ARTICLE_TITLE_RE.search(html_title):
        return PageFetchResult(url=url, page_status="non_vacancy", classification="article")

    # Курс / обучение
    if (
        (jsonld_types & _COURSE_JSONLD_TYPES)
        or _COURSE_PATH_RE.search(path)
        or _COURSE_TEXT_RE.search(f"{html_title} {extracted_text[:2000]}")
    ):
        return PageFetchResult(url=url, page_status="non_vacancy", classification="course")

    # Портфолио / продажа услуг
    recruitment_matches = len(_RECRUITMENT_SIGNAL_RE.findall(extracted_text))
    if (
        host in _PORTFOLIO_HOSTS
        or any(host.endswith(f".{ph}") for ph in _PORTFOLIO_HOSTS)
        or _PORTFOLIO_PATH_RE.search(path)
        or (_PORTFOLIO_TEXT_RE.search(f"{html_title} {extracted_text[:2000]}") and recruitment_matches < 2)
    ):
        return PageFetchResult(url=url, page_status="non_vacancy", classification="portfolio")

    # Страница-список вакансий (можно перейти по ссылкам в пределах того же домена)
    is_listing_url = bool(_LISTING_PATH_END_RE.search(path))
    is_listing_title = bool(_LISTING_TITLE_RE.match(html_title) or _LISTING_TITLE_RE.match(h1_text))
    if (is_listing_url or is_listing_title) and same_domain_links:
        return PageFetchResult(
            url=url,
            page_status="listing",
            classification="listing",
            discovered_links=same_domain_links,
        )
    if is_listing_url or (len(same_domain_links) >= 4 and not _DESIGN_LINK_HINT_RE.search(h1_text or html_title)):
        return PageFetchResult(
            url=url,
            page_status="listing",
            classification="listing",
            discovered_links=same_domain_links,
        )

    # Обычная HTML-страница одной вакансии (без JSON-LD): требуем явные признаки вакансии.
    if recruitment_matches < 2 or len(extracted_text) < 120:
        return PageFetchResult(url=url, page_status="non_vacancy", classification="non_vacancy")

    title = h1_text or html_title or fallback_title
    if not title:
        return PageFetchResult(url=url, page_status="non_vacancy", classification="non_vacancy")

    company = inspector.og_site_name or _company_fallback_from_url(url)
    vacancy = Vacancy(
        title=title,
        company=company,
        location="",
        url=url,
        source="tavily",
        description=extracted_text[:6000],
        is_company_site=is_company,
        # Не угадываем дату без явного JSON-LD datePosted.
        date_iso=None,
        date_status="unknown",
        is_closed=False,
        page_status="ok",
    )
    return PageFetchResult(
        url=url,
        page_status="ok",
        is_closed=False,
        classification="vacancy",
        vacancy=vacancy,
    )


class DomainPoliteFetcher:
    """Контролирует robots.txt, общий лимит страниц и последовательные запросы к одному домену."""

    def __init__(
        self,
        max_pages: int = DEFAULT_MAX_PAGES,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        same_domain_delay: float = DEFAULT_SAME_DOMAIN_DELAY,
        session: requests.Session | None = None,
        job_board_domains: list[str] | tuple[str, ...] | None = None,
    ) -> None:
        self.max_pages = max_pages
        self.timeout_seconds = timeout_seconds
        self.same_domain_delay = same_domain_delay
        self.job_board_domains = (
            list(job_board_domains) if job_board_domains is not None else list(DEFAULT_JOB_BOARD_DOMAINS)
        )
        self._session = session or requests.Session()
        self._meta_lock = threading.Lock()
        self._domain_locks: dict[str, threading.Lock] = {}
        self._domain_last_ts: dict[str, float] = {}
        self._robots_cache: dict[str, RobotFileParser | bool] = {}
        self._pages_fetched = 0

    @property
    def pages_fetched(self) -> int:
        with self._meta_lock:
            return self._pages_fetched

    def _get_domain_lock(self, domain: str) -> threading.Lock:
        with self._meta_lock:
            lock = self._domain_locks.get(domain)
            if lock is None:
                lock = threading.Lock()
                self._domain_locks[domain] = lock
            return lock

    def _reserve_page_slot(self) -> bool:
        with self._meta_lock:
            if self._pages_fetched >= self.max_pages:
                return False
            self._pages_fetched += 1
            return True

    def _wait_for_domain_politeness(self, domain: str) -> None:
        if self.same_domain_delay <= 0:
            return
        last_ts = self._domain_last_ts.get(domain)
        if last_ts is not None:
            elapsed = time.monotonic() - last_ts
            remaining = self.same_domain_delay - elapsed
            if remaining > 0:
                time.sleep(remaining)

    def _is_allowed_by_robots(self, url: str) -> bool:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        cached = self._robots_cache.get(origin)
        if cached is None:
            robots_url = f"{origin}/robots.txt"
            try:
                resp = self._session.get(
                    robots_url,
                    headers=REQUEST_HEADERS,
                    timeout=self.timeout_seconds,
                )
                if resp.status_code == 200:
                    rp = RobotFileParser()
                    rp.set_url(robots_url)
                    rp.parse(resp.text.splitlines())
                    cached = rp
                elif resp.status_code in (404, 410):
                    cached = True
                elif resp.status_code in (401, 403):
                    cached = False
                else:
                    cached = True
            except requests.RequestException:
                # При таймауте/сетевой ошибке robots.txt не обходим защиту и не считаем страницу закрытой.
                cached = False
            self._robots_cache[origin] = cached

        if isinstance(cached, bool):
            return cached
        return cached.can_fetch(USER_AGENT, url)

    def fetch_and_parse(
        self,
        url: str,
        fallback_title: str = "",
        max_links_per_listing: int = DEFAULT_MAX_LINKS_PER_LISTING,
        job_board_domains: list[str] | tuple[str, ...] | None = None,
    ) -> PageFetchResult | None:
        """Загружает страницу с соблюдением robots.txt, таймаута 15с и очереди на один домен."""
        parsed = urlparse(url)
        domain = (parsed.netloc or "").lower()
        if not domain:
            return None

        if not self._reserve_page_slot():
            return None

        domain_lock = self._get_domain_lock(domain)
        with domain_lock:
            if not self._is_allowed_by_robots(url):
                return PageFetchResult(
                    url=url,
                    page_status="robots_disallowed",
                    is_closed=False,
                    classification="non_vacancy",
                )

            self._wait_for_domain_politeness(domain)
            try:
                resp = self._session.get(
                    url,
                    headers=REQUEST_HEADERS,
                    timeout=self.timeout_seconds,
                    allow_redirects=True,
                )
            except requests.Timeout:
                self._domain_last_ts[domain] = time.monotonic()
                # Таймаут НЕ означает, что вакансия закрыта.
                return PageFetchResult(
                    url=url,
                    page_status="blocked_or_timeout",
                    is_closed=False,
                    classification="unknown",
                )
            except requests.RequestException:
                self._domain_last_ts[domain] = time.monotonic()
                return PageFetchResult(
                    url=url,
                    page_status="blocked_or_timeout",
                    is_closed=False,
                    classification="unknown",
                )
            finally:
                self._domain_last_ts[domain] = time.monotonic()

        status = resp.status_code
        if status in (404, 410):
            return PageFetchResult(
                url=url,
                page_status="closed",
                is_closed=True,
                classification="closed",
            )
        if status == 403 or status >= 400:
            # Код 403 (и другие временные ошибки) НЕ означает, что вакансия закрыта.
            return PageFetchResult(
                url=url,
                page_status="blocked_or_timeout",
                is_closed=False,
                classification="unknown",
            )

        content_type = (resp.headers.get("Content-Type") or "").lower()
        if content_type and "html" not in content_type and "xml" not in content_type:
            return PageFetchResult(
                url=url,
                page_status="non_vacancy",
                is_closed=False,
                classification="non_vacancy",
            )

        final_url = normalize_http_url(resp.url) or url
        html_text = decode_response_html(resp)
        domains = job_board_domains if job_board_domains is not None else self.job_board_domains
        return parse_html_page(
            url=final_url,
            html_text=html_text,
            fallback_title=fallback_title,
            max_links_per_listing=max_links_per_listing,
            job_board_domains=domains,
        )

    def check_url_live(self, url: str) -> str:
        """Проверяет актуальность ссылки перед отправкой в Telegram: 'alive' | 'closed' | 'blocked_or_timeout' | 'robots_disallowed' | 'budget_exhausted'."""
        parsed = urlparse(url)
        domain = (parsed.netloc or "").lower()
        if not domain:
            return "blocked_or_timeout"

        if not self._reserve_page_slot():
            return "budget_exhausted"

        domain_lock = self._get_domain_lock(domain)
        with domain_lock:
            if not self._is_allowed_by_robots(url):
                return "robots_disallowed"

            self._wait_for_domain_politeness(domain)
            try:
                resp = self._session.get(
                    url,
                    headers=REQUEST_HEADERS,
                    timeout=self.timeout_seconds,
                    allow_redirects=True,
                )
            except requests.RequestException:
                return "blocked_or_timeout"
            finally:
                self._domain_last_ts[domain] = time.monotonic()

        status = resp.status_code
        if status in (404, 410):
            return "closed"
        if status == 403 or status >= 400:
            # Код 403 и временные ошибки не считаются закрытием вакансии.
            return "blocked_or_timeout"

        content_type = (resp.headers.get("Content-Type") or "").lower()
        if content_type and "html" not in content_type and "xml" not in content_type and "text" not in content_type:
            return "alive"

        html_text = decode_response_html(resp)
        visible_text = strip_html(html_text)[:6000]
        if has_closed_vacancy_text(visible_text):
            return "closed"
        return "alive"


def _snippet_fallback_vacancy(
    candidate: SourceCandidate,
    job_board_domains: list[str] | tuple[str, ...] | None = None,
) -> Vacancy | None:
    """Если страница вернула 403/таймаут (не закрыта!), строит осторожный фоллбэк из сниппета Tavily."""
    # С сайтов вакансий (job_board_domains) берём страницы только при подтверждённом JSON-LD JobPosting.
    if is_job_board_url(candidate.url, job_board_domains):
        return None
    if is_roundup_heading(candidate.title, ""):
        return None

    parsed_url = urlparse(candidate.url)
    host = (parsed_url.netloc or "").lower().removeprefix("www.")
    path = parsed_url.path or ""

    if (
        host in _PORTFOLIO_HOSTS
        or any(host.endswith(f".{ph}") for ph in _PORTFOLIO_HOSTS)
        or _ARTICLE_PATH_RE.search(path)
        or _COURSE_PATH_RE.search(path)
        or _PORTFOLIO_PATH_RE.search(path)
        or _LISTING_PATH_END_RE.search(path)
    ):
        return None

    combined = f"{candidate.title} {candidate.snippet}"
    if has_closed_vacancy_text(combined):
        return None
    if _ARTICLE_TITLE_RE.search(candidate.title) or _COURSE_TEXT_RE.search(combined):
        return None
    if not candidate.title or len(candidate.snippet) < 80:
        return None
    if len(_RECRUITMENT_SIGNAL_RE.findall(combined)) < 1:
        return None

    return Vacancy(
        title=candidate.title,
        company=_company_fallback_from_url(candidate.url),
        location="",
        url=candidate.url,
        source="tavily",
        description=candidate.snippet[:3000],
        is_company_site=not is_job_board_url(candidate.url, job_board_domains),
        date_iso=None,
        date_status="unknown",
        is_closed=False,
        page_status="blocked_or_timeout",
    )


def _normalized_host(url: str) -> str:
    return (urlparse(url).netloc or "").lower().split(":", 1)[0].removeprefix("www.")


def order_wave1_candidates_round_robin(
    candidates: list[SourceCandidate],
    max_per_domain: int = DEFAULT_MAX_PAGES_PER_DOMAIN_WAVE1,
    job_board_domains: list[str] | tuple[str, ...] | None = None,
    max_job_board_pages: int = DEFAULT_MAX_JOB_BOARD_PAGES_WAVE1,
) -> list[SourceCandidate]:
    """Берёт кандидатов Tavily по кругу по запросам с лимитом на домен и лимитом на сайты вакансий."""
    buckets: dict[str, list[SourceCandidate]] = {}
    query_order: list[str] = []
    for cand in candidates:
        key = cand.query or "__default__"
        if key not in buckets:
            buckets[key] = []
            query_order.append(key)
        buckets[key].append(cand)

    ordered: list[SourceCandidate] = []
    seen_urls: set[str] = set()
    domain_counts: dict[str, int] = {}
    job_board_count = 0

    rank = 0
    while True:
        added_in_round = False
        for key in query_order:
            items = buckets[key]
            if rank >= len(items):
                continue
            added_in_round = True
            cand = items[rank]
            clean_url = urldefrag(cand.url)[0].rstrip("/")
            if clean_url in seen_urls:
                continue
            host = _normalized_host(cand.url)
            if not host:
                continue
            if domain_counts.get(host, 0) >= max_per_domain:
                continue
            is_board = is_job_board_url(cand.url, job_board_domains)
            if is_board and job_board_count >= max_job_board_pages:
                continue
            seen_urls.add(clean_url)
            domain_counts[host] = domain_counts.get(host, 0) + 1
            if is_board:
                job_board_count += 1
            ordered.append(cand)
        if not added_in_round:
            break
        rank += 1

    return ordered


def interleave_urls_by_domain(urls: list[str]) -> list[str]:
    """Перемешивает ссылки из страниц-списков по кругу между доменами."""
    buckets: dict[str, list[str]] = {}
    domain_order: list[str] = []
    seen_urls: set[str] = set()

    for url in urls:
        clean_url = urldefrag(url)[0].rstrip("/")
        if clean_url in seen_urls:
            continue
        host = _normalized_host(url)
        if not host:
            continue
        seen_urls.add(clean_url)
        if host not in buckets:
            buckets[host] = []
            domain_order.append(host)
        buckets[host].append(url)

    ordered: list[str] = []
    rank = 0
    while True:
        added_in_round = False
        for host in domain_order:
            items = buckets[host]
            if rank >= len(items):
                continue
            added_in_round = True
            ordered.append(items[rank])
        if not added_in_round:
            break
        rank += 1
    return ordered


def crawl_company_pages(
    candidates: list[SourceCandidate],
    config: dict[str, Any],
    fetcher: DomainPoliteFetcher | None = None,
) -> tuple[list[Vacancy], PageCrawlStats]:
    """Параллельно (до 5 потоков, к одному домену по очереди) разбирает до 100 страниц:
    волна 1 по кругу запросов (до 60, <=3/домен), волна 2 по кругу доменов (минимум 40), остаток отдаётся другой волне.
    """
    limits = config.get("limits") or {}
    max_pages = int(limits.get("max_company_pages") or DEFAULT_MAX_PAGES)
    wave1_max_cfg = int(limits.get("wave1_max_pages") or DEFAULT_WAVE1_MAX_PAGES)
    wave2_min_cfg = int(limits.get("wave2_min_pages") or DEFAULT_WAVE2_MIN_PAGES)
    max_per_domain = max(1, int(limits.get("max_pages_per_domain_wave1") or DEFAULT_MAX_PAGES_PER_DOMAIN_WAVE1))
    max_job_board_pages = max(0, int(limits.get("max_job_board_pages_wave1", DEFAULT_MAX_JOB_BOARD_PAGES_WAVE1)))
    job_board_domains = get_job_board_domains(config)
    concurrency = max(1, int(limits.get("page_concurrency") or DEFAULT_CONCURRENCY))
    timeout_seconds = int(limits.get("page_timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
    same_domain_delay = float(limits.get("same_domain_delay_seconds", DEFAULT_SAME_DOMAIN_DELAY))
    max_links_per_listing = int(limits.get("max_links_per_listing_page") or DEFAULT_MAX_LINKS_PER_LISTING)

    worker_fetcher = fetcher or DomainPoliteFetcher(
        max_pages=max_pages,
        timeout_seconds=timeout_seconds,
        same_domain_delay=same_domain_delay,
        job_board_domains=job_board_domains,
    )

    stats = PageCrawlStats()
    vacancies: list[Vacancy] = []
    visited_urls: set[str] = set()
    discovered_queue: list[str] = []

    ordered_wave1 = order_wave1_candidates_round_robin(
        candidates=candidates,
        max_per_domain=max_per_domain,
        job_board_domains=job_board_domains,
        max_job_board_pages=max_job_board_pages,
    )

    # Резервируем минимум wave2_min_cfg (40) под вакансии со страниц Kariera, когда общий лимит это позволяет.
    if max_pages >= wave1_max_cfg + wave2_min_cfg:
        wave1_initial_budget = wave1_max_cfg
    elif max_pages > wave2_min_cfg:
        wave1_initial_budget = max_pages - wave2_min_cfg
    else:
        wave1_initial_budget = max_pages

    wave1_primary = ordered_wave1[:wave1_initial_budget]
    wave1_leftover = ordered_wave1[wave1_initial_budget:]
    for cand in wave1_primary:
        visited_urls.add(urldefrag(cand.url)[0].rstrip("/"))

    def _record_result(res: PageFetchResult | None, cand: SourceCandidate | None = None) -> None:
        if res is None:
            return
        if res.page_status == "ok" and res.vacancy is not None:
            stats.vacancies_found += 1
            vacancies.append(res.vacancy)
        elif res.page_status == "closed":
            stats.closed_pages += 1
        elif res.page_status == "blocked_or_timeout":
            stats.blocked_or_timeout += 1
            if cand is not None:
                fallback = _snippet_fallback_vacancy(cand, job_board_domains=job_board_domains)
                if fallback is not None:
                    stats.vacancies_found += 1
                    vacancies.append(fallback)
        elif res.page_status == "robots_disallowed":
            stats.robots_disallowed += 1
        elif res.page_status == "listing":
            stats.listing_pages += 1
            for link in res.discovered_links:
                clean_link = urldefrag(link)[0].rstrip("/")
                if clean_link not in visited_urls:
                    visited_urls.add(clean_link)
                    discovered_queue.append(link)
        else:
            stats.non_vacancy_pages += 1

    def _run_wave1_batch(batch: list[SourceCandidate], follow_listings: bool) -> None:
        if not batch:
            return
        link_limit = max_links_per_listing if follow_listings else 0
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            future_map = {
                pool.submit(
                    worker_fetcher.fetch_and_parse,
                    cand.url,
                    cand.title,
                    link_limit,
                    job_board_domains,
                ): cand
                for cand in batch
            }
            for future in as_completed(future_map):
                cand = future_map[future]
                try:
                    result = future.result()
                except Exception:
                    stats.blocked_or_timeout += 1
                    continue
                _record_result(result, cand=cand)

    def _run_wave2_urls(urls: list[str]) -> None:
        if not urls:
            return
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            future_map = {
                pool.submit(
                    worker_fetcher.fetch_and_parse,
                    child_url,
                    "",
                    0,
                    job_board_domains,
                ): child_url
                for child_url in urls
            }
            for future in as_completed(future_map):
                try:
                    result = future.result()
                except Exception:
                    stats.blocked_or_timeout += 1
                    continue
                if result is not None:
                    stats.listing_links_followed += 1
                    _record_result(result, cand=None)

    # Волна 1: основные URL-кандидаты по кругу запросов (до 60 страниц, <= 3 с домена).
    _run_wave1_batch(wave1_primary, follow_listings=True)

    # Волна 2: дочерние ссылки со страниц "Kariera" по кругу между доменами.
    # Если волна 1 использовала меньше 60 страниц, весь остаток автоматически переходит волне 2.
    remaining_for_wave2 = max(0, max_pages - worker_fetcher.pages_fetched)
    wave2_urls = interleave_urls_by_domain(discovered_queue)[:remaining_for_wave2]
    _run_wave2_urls(wave2_urls)

    # Неиспользованный остаток второй волны отдаём оставшимся кандидатам первой волны.
    remaining_after_wave2 = max(0, max_pages - worker_fetcher.pages_fetched)
    if remaining_after_wave2 > 0 and wave1_leftover:
        extra_wave1: list[SourceCandidate] = []
        for cand in wave1_leftover:
            clean_url = urldefrag(cand.url)[0].rstrip("/")
            if clean_url in visited_urls:
                continue
            visited_urls.add(clean_url)
            extra_wave1.append(cand)
            if len(extra_wave1) >= remaining_after_wave2:
                break
        discovered_before_extra = len(discovered_queue)
        _run_wave1_batch(extra_wave1, follow_listings=True)

        # Если при доборе ещё остался бюджет и нашлись новые списки, доходим и по ним.
        final_remaining = max(0, max_pages - worker_fetcher.pages_fetched)
        if final_remaining > 0 and len(discovered_queue) > discovered_before_extra:
            extra_wave2 = interleave_urls_by_domain(discovered_queue[discovered_before_extra:])[:final_remaining]
            _run_wave2_urls(extra_wave2)

    stats.pages_fetched = worker_fetcher.pages_fetched
    logger.info(
        "Company pages finished: fetched=%d, vacancies=%d, listings=%d (followed=%d), "
        "closed=%d, blocked_or_timeout=%d, robots_disallowed=%d, non_vacancy=%d.",
        stats.pages_fetched,
        stats.vacancies_found,
        stats.listing_pages,
        stats.listing_links_followed,
        stats.closed_pages,
        stats.blocked_or_timeout,
        stats.robots_disallowed,
        stats.non_vacancy_pages,
    )
    return vacancies, stats


def verify_vacancies_before_send(
    vacancies: list[Vacancy],
    config: dict[str, Any],
    fetcher: DomainPoliteFetcher | None = None,
) -> tuple[list[Vacancy], set[str]]:
    """Перед отправкой в Telegram повторно проверяет ссылки (таймаут 10 с, robots.txt, <=50 проверок, очередь на домен).
    404/410 и фразы закрытия удаляют вакансию (её хеш возвращается для seen.json); 403/таймаут/robots — пропускают.
    """
    if not vacancies:
        return [], set()

    limits = config.get("limits") or {}
    max_checks = max(1, int(limits.get("max_presend_checks") or DEFAULT_MAX_PRESEND_CHECKS))
    timeout_seconds = max(1, int(limits.get("presend_timeout_seconds") or DEFAULT_PRESEND_TIMEOUT_SECONDS))
    concurrency = max(1, int(limits.get("page_concurrency") or DEFAULT_CONCURRENCY))
    same_domain_delay = float(limits.get("same_domain_delay_seconds", DEFAULT_SAME_DOMAIN_DELAY))

    worker_fetcher = fetcher or DomainPoliteFetcher(
        max_pages=max_checks,
        timeout_seconds=timeout_seconds,
        same_domain_delay=same_domain_delay,
    )

    to_check = vacancies[:max_checks]
    unchecked_tail = vacancies[max_checks:]

    statuses: dict[int, str] = {}
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        future_map = {
            pool.submit(worker_fetcher.check_url_live, vac.url): idx
            for idx, vac in enumerate(to_check)
        }
        for future in as_completed(future_map):
            idx = future_map[future]
            try:
                statuses[idx] = future.result()
            except Exception:
                statuses[idx] = "blocked_or_timeout"

    alive: list[Vacancy] = []
    closed_hashes: set[str] = set()
    closed_count = 0
    blocked_or_timeout_count = 0
    robots_count = 0

    for idx, vac in enumerate(to_check):
        st = statuses.get(idx, "blocked_or_timeout")
        if st == "closed":
            closed_count += 1
            vac.is_closed = True
            vac.page_status = "closed"
            if vac.seen_hash:
                closed_hashes.add(vac.seen_hash)
        else:
            if st == "blocked_or_timeout":
                blocked_or_timeout_count += 1
            elif st == "robots_disallowed":
                robots_count += 1
            alive.append(vac)

    alive.extend(unchecked_tail)

    logger.info(
        "Pre-send link check finished: checked=%d, kept=%d, closed_removed=%d, "
        "blocked_or_timeout=%d, robots_disallowed=%d, skipped_over_cap=%d.",
        worker_fetcher.pages_fetched,
        len(alive),
        closed_count,
        blocked_or_timeout_count,
        robots_count,
        len(unchecked_tail),
    )
    return alive, closed_hashes
