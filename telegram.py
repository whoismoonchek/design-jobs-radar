"""Отправка вакансий в Telegram на выбранном языке (тексты в i18n.py) с HTML-экранированием, кнопками и обработкой 429 retry_after.
Отправляет до 25 карточек (лучшие первыми), отдельный блок «Дата неизвестна» (до 5) и компактный список остальных.
"""

from __future__ import annotations

import html
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from i18n import all_variants, t
from models import Vacancy, clean_whitespace, sanitize_log_text

logger = logging.getLogger("design_jobs_radar")

TELEGRAM_MAX_MESSAGE_LEN = 4096
TELEGRAM_SAFE_LIST_LEN = 3950
TELEGRAM_TIMEOUT_SECONDS = 20
DEFAULT_MAX_CARDS = 25
DEFAULT_MAX_UNRATED_ITEMS = 30
DEFAULT_MAX_UNKNOWN_DATE = 5
DEFAULT_BETWEEN_MESSAGES_DELAY = 0.35

_WORK_FORMAT_KEYS = ("office", "hybrid", "remote")


def _localize_work_format(value: str | None) -> str:
    """Переводит формат работы ('remote', 'удалённо'…) на выбранный язык; незнакомый текст не трогает."""
    raw = clean_whitespace(value)
    lower = raw.lower().replace("удаленно", "удалённо")
    for key in _WORK_FORMAT_KEYS:
        if lower == key or lower in all_variants(key):
            return t(key)
    return raw if raw and lower != "unknown" else t("format_unknown")


@dataclass
class DeliveryPlan:
    """Распределение подходящих вакансий по карточкам, блоку «Дата неизвестна» и компактному списку."""

    dated_cards: list[Vacancy] = field(default_factory=list)
    unknown_cards: list[Vacancy] = field(default_factory=list)
    dated_overflow: list[Vacancy] = field(default_factory=list)
    unknown_overflow: list[Vacancy] = field(default_factory=list)

    @property
    def total_to_send(self) -> int:
        return (
            len(self.dated_cards)
            + len(self.unknown_cards)
            + len(self.dated_overflow)
            + len(self.unknown_overflow)
        )


@dataclass
class TelegramDeliveryResult:
    """Статистика отправки в Telegram (используется для публичных логов и транзакционной записи seen)."""

    sent_cards: int = 0
    sent_unknown_cards: int = 0
    sent_list_items: int = 0
    all_succeeded: bool = True


def escape_html(text: str | None) -> str:
    """Безопасно экранирует HTML-символы для Telegram parse_mode='HTML'."""
    return html.escape(text or "", quote=True)


def _is_valid_button_url(url: str | None) -> bool:
    if not url:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _truncate_plain(text: str, max_chars: int) -> str:
    cleaned = clean_whitespace(text)
    if len(cleaned) <= max_chars:
        return cleaned
    if max_chars <= 1:
        return cleaned[:max_chars]
    cut = cleaned[: max_chars - 1].rsplit(" ", 1)[0]
    return (cut if cut else cleaned[: max_chars - 1]) + "…"


def _format_date_line(vacancy: Vacancy) -> str:
    if vacancy.date_status == "published" and vacancy.date_iso:
        return t("published", date=vacancy.date_iso)
    if vacancy.date_status == "updated" and vacancy.date_iso:
        return t("updated", date=vacancy.date_iso)
    return t("date_unknown")


_POLAND_PART_RE = re.compile(r"\b(poland|polska)\b", re.I)
_CEFR_CARD_RE = re.compile(r"\b([ABC][12](?:\s*[/\-–]\s*[ABC][12])?)\b", re.I)
_POLISH_REQUIRED_RE = re.compile(r"\b(польск\w*|польськ\w*|polski\w*|polish)\b", re.I)
_ENGLISH_REQUIRED_RE = re.compile(r"\b(английск\w*|англійськ\w*|angielsk\w*|english)\b", re.I)


def _format_language_part(label: str, raw_level: str | None, required_in_text: bool) -> str | None:
    """Форматирует строку языка без повтора его названия ('польский — B2' или 'польский — требуется')."""
    cleaned = clean_whitespace(raw_level)
    if cleaned:
        cefr = _CEFR_CARD_RE.search(cleaned)
        if cefr:
            cefr_norm = re.sub(r"\s+", "", cefr.group(1).upper())
            return f"{label} — {cefr_norm}"
        lower = cleaned.lower()
        if any(w in lower for w in ("свободн", "fluent", "biegł", "biegl")):
            return f"{label} — {t('fluent')}"
        if any(w in lower for w in ("родн", "native", "ojczyst")):
            return f"{label} — {t('native')}"
        if lower not in ("null", "none", "н/д", "не указан", "не указано"):
            # Любой текст без конкретного уровня (напр. "Polski", "wymagany") -> "требуется", без повтора названия языка.
            return f"{label} — {t('required')}"
    if required_in_text:
        return f"{label} — {t('required')}"
    return None


def format_short_location(location: str | None) -> str:
    """Сокращает место в карточке, если в нём больше 3 частей через запятую."""
    raw = clean_whitespace(location)
    if not raw:
        return t("poland")

    parts: list[str] = []
    seen_lower: set[str] = set()
    for part in raw.split(","):
        cleaned = clean_whitespace(part)
        key = cleaned.lower()
        if cleaned and key not in seen_lower:
            seen_lower.add(key)
            parts.append(cleaned)

    if len(parts) <= 3:
        return ", ".join(parts) if parts else t("poland")

    has_poland = any(_POLAND_PART_RE.search(p) for p in parts)
    if has_poland:
        other_count = len(parts) - 1
        return t("remote_countries", n=other_count)

    rest_count = len(parts) - 3
    return f"{', '.join(parts[:3])} {t('and_more', n=rest_count)}"


def _format_location_and_format(vacancy: Vacancy) -> str:
    ev = vacancy.evaluation
    city = format_short_location(vacancy.location)
    city_lower = city.lower().replace("удаленно", "удалённо")
    city_has_remote = any(word in city_lower for word in all_variants("remote"))
    remote = t("remote")
    check_format = t("check_format")
    if ev and ev.work_format:
        fmt = _localize_work_format(ev.work_format)
        if city_has_remote and fmt == remote:
            return f"{city} ({check_format})" if vacancy.format_check_note else city
        if vacancy.format_check_note:
            return f"{city} · {fmt} ({check_format})"
        return f"{city} · {fmt}"
    if vacancy.format_check_note:
        return f"{city} · {check_format}"
    if city_has_remote and vacancy.work_format == "remote":
        return city
    return f"{city} · {_localize_work_format(vacancy.work_format)}"


def format_company_display(vacancy: Vacancy) -> str:
    """Возвращает название компании; если его нет — домен для сайта компании (напр. studio.example.pl),
    а для сайтов вакансий/агрегаторов — 'не указана'.
    """
    raw = clean_whitespace(vacancy.company)
    if raw and raw.lower() not in ("не указана", "не указано", "unknown", "none", "null", "n/a"):
        return raw
    if vacancy.is_company_site and vacancy.url:
        domain = (urlparse(vacancy.url).netloc or "").lower().split(":", 1)[0].removeprefix("www.")
        if domain:
            return domain
    return t("company_unknown")


def _build_card_html(
    vacancy: Vacancy,
    max_summary_chars: int = 500,
    max_req_chars: int = 220,
    max_missing_chars: int = 200,
    max_title_chars: int = 200,
    max_company_chars: int = 160,
    header_line: str | None = None,
) -> str:
    ev = vacancy.evaluation
    orig_title = _truncate_plain(vacancy.title, max_title_chars)
    ru_title = _truncate_plain(ev.title_ru if ev else "", max_title_chars)
    if ru_title and ru_title.lower() != orig_title.lower():
        title_line = f"🎨 <b>{escape_html(orig_title)}</b> ({escape_html(ru_title)})"
    else:
        title_line = f"🎨 <b>{escape_html(orig_title)}</b>"

    lines: list[str] = []
    if header_line:
        lines.append(f"<b>{escape_html(header_line)}</b>\n")
    lines.append(title_line)
    if vacancy.try_note:
        lines.append(f"💡 <i>{t('try_note')}</i>")
    if vacancy.format_check_note:
        lines.append(f"🔎 <i>{t('check_format')}</i>")

    company = _truncate_plain(format_company_display(vacancy), max_company_chars)
    loc_fmt = _truncate_plain(_format_location_and_format(vacancy), 180)
    salary = (ev.salary if ev and ev.salary else vacancy.salary) or t("salary_unknown")
    contract = (ev.contract_type if ev and ev.contract_type else vacancy.contract_type) or t("contract_unknown")
    date_label = _format_date_line(vacancy)

    lines.append(f"🏢 <b>{t('company')}:</b> {escape_html(company)}")
    lines.append(f"📍 <b>{t('city_format')}:</b> {escape_html(loc_fmt)}")
    lines.append(f"💰 <b>{t('salary')}:</b> {escape_html(_truncate_plain(salary, 140))}")
    lines.append(f"📄 <b>{t('contract')}:</b> {escape_html(_truncate_plain(contract, 140))}")
    lines.append(f"📅 <b>{t('date')}:</b> {escape_html(date_label)}")

    if ev and ev.summary_ru:
        lines.append(f"\n📝 <b>{t('summary')}:</b> {escape_html(_truncate_plain(ev.summary_ru, max_summary_chars))}")

    if ev and ev.requirements:
        req_lines = [
            f"• {escape_html(_truncate_plain(item, max_req_chars))}"
            for item in ev.requirements[:4]
            if clean_whitespace(item)
        ]
        if req_lines:
            lines.append(f"\n✅ <b>{t('requirements')}:</b>\n" + "\n".join(req_lines))

    lang_parts: list[str] = []
    if ev:
        req_and_missing_text = " ".join((ev.requirements or []) + (ev.missing_for_candidate or []))
        pl_part = _format_language_part(
            t("polish"),
            ev.polish_level,
            required_in_text=bool(_POLISH_REQUIRED_RE.search(req_and_missing_text)),
        )
        en_part = _format_language_part(
            t("english"),
            ev.english_level,
            required_in_text=bool(_ENGLISH_REQUIRED_RE.search(req_and_missing_text)),
        )
        if pl_part:
            lang_parts.append(pl_part)
        if en_part:
            lang_parts.append(en_part)
    if lang_parts:
        lines.append(f"🌐 <b>{t('languages')}:</b> {escape_html(', '.join(lang_parts))}")

    if ev and ev.missing_for_candidate:
        missing_clean = [
            _truncate_plain(item, max_missing_chars)
            for item in ev.missing_for_candidate
            if clean_whitespace(item)
        ]
        if missing_clean:
            lines.append(f"⚠️ <b>{t('missing')}:</b> {escape_html('; '.join(missing_clean))}")

    score = ev.score if ev else 0
    lines.append(f"\n⭐ <b>{t('score')}:</b> {score}/10")

    return "\n".join(lines)


def format_vacancy_card(
    vacancy: Vacancy,
    max_len: int = TELEGRAM_MAX_MESSAGE_LEN,
    header_line: str | None = None,
) -> str:
    """Форматирует карточку одной вакансии в безопасный HTML строго в пределах 4096 символов."""
    budgets = (
        (500, 220, 200, 200, 160),
        (300, 140, 120, 160, 120),
        (180, 90, 80, 120, 100),
        (100, 60, 60, 80, 60),
    )
    rendered = ""
    for summary_l, req_l, miss_l, title_l, comp_l in budgets:
        rendered = _build_card_html(
            vacancy,
            max_summary_chars=summary_l,
            max_req_chars=req_l,
            max_missing_chars=miss_l,
            max_title_chars=title_l,
            max_company_chars=comp_l,
            header_line=header_line,
        )
        if len(rendered) <= max_len:
            return rendered

    # Крайний защитный случай (если max_len задан очень маленьким).
    safe_title = escape_html(_truncate_plain(vacancy.title, 80))
    safe_company = escape_html(_truncate_plain(format_company_display(vacancy), 60))
    ev = vacancy.evaluation
    score = ev.score if ev else 0
    minimal_lines: list[str] = []
    if header_line:
        minimal_lines.append(f"<b>{escape_html(header_line)}</b>")
    minimal_lines.extend([f"🎨 <b>{safe_title}</b>", f"🏢 {safe_company}"])
    if ev and ev.missing_for_candidate:
        miss_items = [_truncate_plain(m, 50) for m in ev.missing_for_candidate if clean_whitespace(m)]
        if miss_items:
            minimal_lines.append(f"⚠️ <b>{t('missing')}:</b> {escape_html('; '.join(miss_items[:3]))}")
    minimal_lines.append(f"⭐ {score}/10")
    minimal = "\n".join(minimal_lines)
    if len(minimal) <= max_len:
        return minimal
    return escape_html(_truncate_plain(f"{vacancy.title} — {vacancy.company}", max_len))


def build_open_button_markup(url: str) -> dict[str, Any] | None:
    """Возвращает inline-кнопку «Открыть вакансию», если URL валиден."""
    if not _is_valid_button_url(url):
        return None
    return {
        "inline_keyboard": [
            [{"text": t("open_button"), "url": url.strip()}]
        ]
    }


def _sort_key_vacancy(vacancy: Vacancy) -> tuple[int, int, str]:
    score = vacancy.evaluation.score if vacancy.evaluation else 0
    company_site_rank = 1 if vacancy.is_company_site else 0
    date_rank = vacancy.date_iso or ""
    return (score, company_site_rank, date_rank)


def plan_telegram_delivery(
    vacancies: list[Vacancy],
    max_cards: int = DEFAULT_MAX_CARDS,
    max_unknown_date: int = DEFAULT_MAX_UNKNOWN_DATE,
) -> DeliveryPlan:
    """Сортирует подходящие вакансии (лучшие первыми), ограничивает 25 карточек и до 5 без даты."""
    dated = [v for v in vacancies if v.date_status != "unknown"]
    unknown = [v for v in vacancies if v.date_status == "unknown"]

    dated.sort(key=_sort_key_vacancy, reverse=True)
    unknown.sort(key=_sort_key_vacancy, reverse=True)

    unknown_capped = unknown[:max_unknown_date]
    dated_cards = dated[:max_cards]
    dated_overflow = dated[max_cards:]

    remaining_card_slots = max(0, max_cards - len(dated_cards))
    unknown_cards = unknown_capped[:remaining_card_slots]
    unknown_overflow = unknown_capped[remaining_card_slots:]

    return DeliveryPlan(
        dated_cards=dated_cards,
        unknown_cards=unknown_cards,
        dated_overflow=dated_overflow,
        unknown_overflow=unknown_overflow,
    )


def format_overflow_list_chunks(
    dated_overflow: list[Vacancy],
    unknown_overflow: list[Vacancy],
    max_len: int = TELEGRAM_SAFE_LIST_LEN,
) -> list[tuple[str, list[Vacancy]]]:
    """Собирает остальные подходящие вакансии в один компактный список (разбивая только при > 4096)."""
    total = len(dated_overflow) + len(unknown_overflow)
    if total == 0:
        return []

    entries: list[tuple[str, Vacancy | None]] = [
        (f"📋 <b>{t('rest_list', n=total)}</b>", None),
    ]

    def _format_row(vac: Vacancy) -> str:
        title = escape_html(_truncate_plain(vac.title, 110))
        company = escape_html(_truncate_plain(format_company_display(vac), 80))
        url = escape_html(vac.url.strip())
        score = vac.evaluation.score if vac.evaluation else 0
        if _is_valid_button_url(vac.url):
            return f'• <a href="{url}">{title}</a> — {company} ({score}/10)'
        return f"• {title} — {company} ({score}/10)"

    for vac in dated_overflow:
        entries.append((_format_row(vac), vac))

    if unknown_overflow:
        entries.append((f"\n<b>{escape_html(t('date_unknown_header'))}</b>", None))
        for vac in unknown_overflow:
            entries.append((_format_row(vac), vac))

    chunks: list[tuple[str, list[Vacancy]]] = []
    cur_lines: list[str] = []
    cur_vacs: list[Vacancy] = []
    cur_len = 0

    for line, vac in entries:
        addition = len(line) + (1 if cur_lines else 0)
        if cur_lines and cur_len + addition > max_len:
            chunks.append(("\n".join(cur_lines), cur_vacs))
            cur_lines = [line]
            cur_vacs = [vac] if vac is not None else []
            cur_len = len(line)
        else:
            cur_lines.append(line)
            if vac is not None:
                cur_vacs.append(vac)
            cur_len += addition

    if cur_lines:
        chunks.append(("\n".join(cur_lines), cur_vacs))

    return chunks


def format_empty_message(
    failed_sources: list[str] | None = None,
    deferred_count: int = 0,
) -> str:
    """Форматирует короткое сообщение, когда новых подходящих вакансий нет."""
    if deferred_count > 0:
        text = f"{t('empty_partial')}\n{t('deferred_short', n=deferred_count)}"
    else:
        text = t("empty")
    if failed_sources:
        safe_sources = escape_html(", ".join(failed_sources))
        text += "\n" + t("sources_unreachable", sources=safe_sources)
    return text


def format_failed_sources_note(
    failed_sources: list[str] | None = None,
    deferred_count: int = 0,
) -> str:
    """Форматирует короткую заметку об отложенных вакансиях и/или сбойных источниках."""
    parts: list[str] = []
    if deferred_count > 0:
        parts.append(t("deferred", n=deferred_count))
    if failed_sources:
        safe_sources = escape_html(", ".join(failed_sources))
        parts.append(t("sources_errors", sources=safe_sources))
    return "\n".join(parts)


def format_unrated_vacancies_chunks(
    vacancies: list[Vacancy],
    failed_sources: list[str] | None = None,
    max_items: int = DEFAULT_MAX_UNRATED_ITEMS,
    max_len: int = TELEGRAM_SAFE_LIST_LEN,
) -> list[str]:
    """Формирует сообщение «Gemini недоступен, вакансии без оценки» и список до 30 вакансий."""
    shown = vacancies[:max_items]
    extra_count = max(0, len(vacancies) - len(shown))

    lines: list[str] = [f"⚠️ <b>{t('gemini_down')}</b>"]
    if not shown:
        lines.append(t("no_candidates"))
    else:
        for vac in shown:
            title = escape_html(_truncate_plain(vac.title, 100))
            company = escape_html(_truncate_plain(format_company_display(vac), 70))
            city = escape_html(_truncate_plain(format_short_location(vac.location), 60))
            url = escape_html(vac.url.strip())
            if _is_valid_button_url(vac.url):
                lines.append(f'• <a href="{url}">{title}</a> — {company}, {city}')
            else:
                lines.append(f"• {title} — {company}, {city}")

    if extra_count > 0:
        lines.append("\n" + t("more_deferred", n=extra_count))
    if failed_sources:
        safe_sources = escape_html(", ".join(failed_sources))
        lines.append("\n" + t("sources_also", sources=safe_sources))

    chunks: list[str] = []
    cur_lines: list[str] = []
    cur_len = 0
    for line in lines:
        addition = len(line) + (1 if cur_lines else 0)
        if cur_lines and cur_len + addition > max_len:
            chunks.append("\n".join(cur_lines))
            cur_lines = [line]
            cur_len = len(line)
        else:
            cur_lines.append(line)
            cur_len += addition
    if cur_lines:
        chunks.append("\n".join(cur_lines))
    return chunks


def deliver_unrated_vacancies(
    vacancies: list[Vacancy],
    bot_token: str,
    chat_id: str,
    config: dict[str, Any],
    failed_sources: list[str] | None = None,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    between_messages_delay: float = DEFAULT_BETWEEN_MESSAGES_DELAY,
) -> bool:
    """Отправляет в Telegram список до 30 вакансий без оценки, когда все модели Gemini недоступны."""
    limits = config.get("limits") or {}
    max_items = max(1, int(limits.get("max_unrated_list_items") or DEFAULT_MAX_UNRATED_ITEMS))
    chunks = format_unrated_vacancies_chunks(
        vacancies=vacancies,
        failed_sources=failed_sources,
        max_items=max_items,
    )
    http = session or requests.Session()
    try:
        for idx, chunk in enumerate(chunks):
            if idx > 0 and between_messages_delay > 0:
                sleep_fn(between_messages_delay)
            send_telegram_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=chunk,
                session=http,
                sleep_fn=sleep_fn,
            )
    except Exception as exc:
        logger.error(
            "Failed to deliver unrated vacancies list to Telegram (%s): %s",
            type(exc).__name__,
            sanitize_log_text(exc)[:140],
        )
        return False

    logger.info(
        "Telegram unrated fallback delivered: shown=%d, total_candidates=%d, messages=%d.",
        min(len(vacancies), max_items),
        len(vacancies),
        len(chunks),
    )
    return True


def send_telegram_message(
    bot_token: str,
    chat_id: str,
    text: str,
    reply_markup: dict[str, Any] | None = None,
    disable_web_page_preview: bool = True,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    max_attempts: int = 5,
) -> None:
    """Отправляет одно HTML-сообщение в Telegram с учётом лимита 4096 символов и 429 retry_after."""
    if len(text) > TELEGRAM_MAX_MESSAGE_LEN:
        raise ValueError(f"Telegram message exceeds {TELEGRAM_MAX_MESSAGE_LEN} characters ({len(text)}).")

    http = session or requests.Session()
    api_url = f"https://api.telegram.org/bot{bot_token.strip()}/sendMessage"
    payload: dict[str, Any] = {
        "chat_id": chat_id.strip(),
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_web_page_preview,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    retry_delays = (2, 5, 10, 20)
    last_error = "unknown"

    for attempt in range(1, max_attempts + 1):
        try:
            resp = http.post(api_url, json=payload, timeout=TELEGRAM_TIMEOUT_SECONDS)
        except requests.RequestException as exc:
            last_error = f"{type(exc).__name__}: {sanitize_log_text(exc)[:120]}"
            if attempt >= max_attempts:
                raise RuntimeError(f"Telegram network error: {last_error}") from exc
            wait = retry_delays[min(attempt - 1, len(retry_delays) - 1)]
            logger.warning("Telegram request error on attempt %d/%d; retrying in %ds.", attempt, max_attempts, wait)
            sleep_fn(wait)
            continue

        if resp.status_code == 429:
            retry_after = 5
            try:
                body = resp.json()
                retry_after = int(((body.get("parameters") or {}).get("retry_after")) or 5)
            except (ValueError, TypeError):
                retry_after = 5
            wait = max(1, retry_after) + 1
            if attempt >= max_attempts:
                raise RuntimeError(f"Telegram rate limit 429 persisted after {max_attempts} attempts.")
            logger.warning("Telegram 429 rate limit; sleeping %ds before retry %d/%d.", wait, attempt, max_attempts)
            sleep_fn(wait)
            continue

        if resp.status_code >= 500:
            last_error = f"HTTP {resp.status_code}"
            if attempt >= max_attempts:
                raise RuntimeError(f"Telegram server error: {last_error}")
            wait = retry_delays[min(attempt - 1, len(retry_delays) - 1)]
            logger.warning("Telegram HTTP %d on attempt %d/%d; retrying in %ds.", resp.status_code, attempt, max_attempts, wait)
            sleep_fn(wait)
            continue

        try:
            data = resp.json()
        except ValueError as exc:
            raise RuntimeError(f"Telegram invalid JSON response (HTTP {resp.status_code}).") from exc

        if resp.status_code != 200 or not data.get("ok"):
            desc = sanitize_log_text(data.get("description") or f"HTTP {resp.status_code}")
            raise RuntimeError(f"Telegram sendMessage failed: {desc}")
        return

    raise RuntimeError(f"Telegram sendMessage failed: {last_error}")


def deliver_vacancies(
    vacancies: list[Vacancy],
    bot_token: str,
    chat_id: str,
    config: dict[str, Any],
    failed_sources: list[str] | None = None,
    deferred_count: int = 0,
    on_sent: Callable[[list[Vacancy]], None] | None = None,
    session: requests.Session | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    between_messages_delay: float = DEFAULT_BETWEEN_MESSAGES_DELAY,
) -> TelegramDeliveryResult:
    """Отправляет все подходящие вакансии (или короткое пустое сообщение) в Telegram."""
    limits = config.get("limits") or {}
    max_cards = int(limits.get("max_telegram_cards") or DEFAULT_MAX_CARDS)
    max_unknown = int(limits.get("max_unknown_date_per_run") or DEFAULT_MAX_UNKNOWN_DATE)

    plan = plan_telegram_delivery(
        vacancies=vacancies,
        max_cards=max_cards,
        max_unknown_date=max_unknown,
    )
    result = TelegramDeliveryResult()
    http = session or requests.Session()
    messages_sent = 0

    def _pace() -> None:
        nonlocal messages_sent
        if messages_sent > 0 and between_messages_delay > 0:
            sleep_fn(between_messages_delay)
        messages_sent += 1

    if plan.total_to_send == 0:
        try:
            send_telegram_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=format_empty_message(failed_sources, deferred_count=deferred_count),
                session=http,
                sleep_fn=sleep_fn,
            )
        except Exception as exc:
            result.all_succeeded = False
            logger.error("Failed to send empty summary to Telegram (%s).", type(exc).__name__)
        return result

    try:
        # 1. Карточки с известной датой (лучшие первыми).
        for vac in plan.dated_cards:
            _pace()
            card_html = format_vacancy_card(vac)
            markup = build_open_button_markup(vac.url)
            send_telegram_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=card_html,
                reply_markup=markup,
                session=http,
                sleep_fn=sleep_fn,
            )
            result.sent_cards += 1
            if on_sent:
                on_sent([vac])

        # 2. Блок «Дата неизвестна» (максимум 5 за запуск): без отдельного сообщения,
        # первая карточка начинается со строки "📅 Дата неизвестна — проверь, свежая ли".
        for idx, vac in enumerate(plan.unknown_cards):
            _pace()
            card_html = format_vacancy_card(
                vac,
                header_line=t("date_unknown_header") if idx == 0 else None,
            )
            markup = build_open_button_markup(vac.url)
            send_telegram_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=card_html,
                reply_markup=markup,
                session=http,
                sleep_fn=sleep_fn,
            )
            result.sent_cards += 1
            result.sent_unknown_cards += 1
            if on_sent:
                on_sent([vac])

        # 3. Компактный список всех остальных подходящих вакансий (> 25).
        overflow_chunks = format_overflow_list_chunks(
            dated_overflow=plan.dated_overflow,
            unknown_overflow=plan.unknown_overflow,
        )
        for chunk_text, chunk_vacancies in overflow_chunks:
            _pace()
            send_telegram_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=chunk_text,
                session=http,
                sleep_fn=sleep_fn,
            )
            result.sent_list_items += len(chunk_vacancies)
            if on_sent and chunk_vacancies:
                on_sent(chunk_vacancies)

        # 4. Уведомление об отложенных вакансиях и/или упавших источниках.
        if failed_sources or deferred_count > 0:
            _pace()
            send_telegram_message(
                bot_token=bot_token,
                chat_id=chat_id,
                text=format_failed_sources_note(failed_sources=failed_sources, deferred_count=deferred_count),
                session=http,
                sleep_fn=sleep_fn,
            )
    except Exception as exc:
        result.all_succeeded = False
        logger.error(
            "Telegram delivery interrupted (%s): %s",
            type(exc).__name__,
            sanitize_log_text(exc)[:140],
        )

    logger.info(
        "Telegram delivery finished: cards=%d (unknown_date=%d), list_items=%d, ok=%s.",
        result.sent_cards,
        result.sent_unknown_cards,
        result.sent_list_items,
        result.all_succeeded,
    )
    return result
