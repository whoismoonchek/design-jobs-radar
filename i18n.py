"""Тексты сообщений бота на четырёх языках. Язык выбирается в личных настройках, поле "language".

Чтобы поправить формулировку, найди её здесь. Чтобы добавить язык, допиши его код в LANGUAGES
и строку перевода в каждый блок ниже (тест проверит, что ничего не забыто).
"""

from __future__ import annotations

DEFAULT_LANGUAGE = "ru"

# код -> название языка для Gemini
LANGUAGES: dict[str, str] = {"en": "English", "ru": "Russian", "uk": "Ukrainian", "pl": "Polish"}

TEXTS: dict[str, dict[str, str]] = {
    # --- карточка вакансии ---
    "company": {"en": "Company", "ru": "Компания", "uk": "Компанія", "pl": "Firma"},
    "city_format": {"en": "City and format", "ru": "Город и формат", "uk": "Місто і формат", "pl": "Miasto i tryb"},
    "salary": {"en": "Salary", "ru": "Зарплата", "uk": "Зарплата", "pl": "Wynagrodzenie"},
    "contract": {"en": "Contract", "ru": "Договор", "uk": "Договір", "pl": "Umowa"},
    "date": {"en": "Date", "ru": "Дата", "uk": "Дата", "pl": "Data"},
    "summary": {"en": "In short", "ru": "Суть", "uk": "Суть", "pl": "W skrócie"},
    "requirements": {"en": "Requirements", "ru": "Требования", "uk": "Вимоги", "pl": "Wymagania"},
    "languages": {"en": "Languages", "ru": "Языки", "uk": "Мови", "pl": "Języki"},
    "missing": {"en": "What you're missing", "ru": "Чего не хватает", "uk": "Чого бракує", "pl": "Czego brakuje"},
    "score": {"en": "Match", "ru": "Оценка", "uk": "Оцінка", "pl": "Ocena"},
    "open_button": {"en": "Open the job", "ru": "Открыть вакансию", "uk": "Відкрити вакансію", "pl": "Otwórz ofertę"},
    "try_note": {
        "en": "worth a try",
        "ru": "можно попробовать",
        "uk": "можна спробувати",
        "pl": "warto spróbować",
    },
    "check_format": {
        "en": "check the work format",
        "ru": "формат уточнить",
        "uk": "формат уточнити",
        "pl": "sprawdź tryb pracy",
    },
    "company_unknown": {"en": "not specified", "ru": "не указана", "uk": "не вказана", "pl": "nie podano"},
    "salary_unknown": {"en": "not specified", "ru": "не указана", "uk": "не вказана", "pl": "nie podano"},
    "contract_unknown": {"en": "not specified", "ru": "не указан", "uk": "не вказаний", "pl": "nie podano"},
    # --- дата ---
    "published": {
        "en": "posted {date}",
        "ru": "опубликовано {date}",
        "uk": "опубліковано {date}",
        "pl": "opublikowano {date}",
    },
    "updated": {
        "en": "updated {date}",
        "ru": "обновлено {date}",
        "uk": "оновлено {date}",
        "pl": "zaktualizowano {date}",
    },
    "date_unknown": {"en": "date unknown", "ru": "дата неизвестна", "uk": "дата невідома", "pl": "data nieznana"},
    "date_unknown_header": {
        "en": "📅 Date unknown: check that it's still open",
        "ru": "📅 Дата неизвестна — проверь, свежая ли",
        "uk": "📅 Дата невідома — перевір, чи свіжа",
        "pl": "📅 Data nieznana: sprawdź, czy oferta jest aktualna",
    },
    # --- место и формат ---
    "poland": {"en": "Poland", "ru": "Польша", "uk": "Польща", "pl": "Polska"},
    "office": {"en": "office", "ru": "офис", "uk": "офіс", "pl": "stacjonarnie"},
    "hybrid": {"en": "hybrid", "ru": "гибрид", "uk": "гібрид", "pl": "hybrydowo"},
    "remote": {"en": "remote", "ru": "удалённо", "uk": "віддалено", "pl": "zdalnie"},
    "format_unknown": {
        "en": "format not specified",
        "ru": "формат не указан",
        "uk": "формат не вказано",
        "pl": "nie podano trybu pracy",
    },
    "remote_countries": {
        "en": "Remote: Poland + {n} more countries",
        "ru": "Удалённо: Польша + ещё {n} стран",
        "uk": "Віддалено: Польща + ще {n} країн",
        "pl": "Zdalnie: Polska + {n} innych krajów",
    },
    "and_more": {"en": "and {n} more", "ru": "и ещё {n}", "uk": "і ще {n}", "pl": "i {n} więcej"},
    # --- языки ---
    "polish": {"en": "Polish", "ru": "польский", "uk": "польська", "pl": "polski"},
    "english": {"en": "English", "ru": "английский", "uk": "англійська", "pl": "angielski"},
    "fluent": {"en": "fluent", "ru": "свободный", "uk": "вільно", "pl": "biegle"},
    "native": {"en": "native", "ru": "родной", "uk": "рідна", "pl": "ojczysty"},
    "required": {"en": "required", "ru": "требуется", "uk": "потрібна", "pl": "wymagany"},
    # --- служебные сообщения ---
    "company_sites": {"en": "Company websites", "ru": "Сайты компаний", "uk": "Сайти компаній", "pl": "Strony firm"},
    "rest_list": {
        "en": "Other matching jobs ({n})",
        "ru": "Остальные подходящие вакансии ({n})",
        "uk": "Інші відповідні вакансії ({n})",
        "pl": "Pozostałe pasujące oferty ({n})",
    },
    "empty": {
        "en": "📭 No new matching graphic design jobs this time.",
        "ru": "📭 Новых подходящих вакансий графического дизайнера не найдено.",
        "uk": "📭 Нових відповідних вакансій графічного дизайнера не знайдено.",
        "pl": "📭 Brak nowych pasujących ofert dla grafika.",
    },
    "empty_partial": {
        "en": "📭 No match among the jobs checked so far.",
        "ru": "📭 Среди оценённых вакансий подходящих не найдено.",
        "uk": "📭 Серед оцінених вакансій відповідних не знайдено.",
        "pl": "📭 Wśród sprawdzonych ofert nic nie pasuje.",
    },
    "deferred_short": {
        "en": "⏳ Gemini checked only part of them. Left for the next run: <b>{n}</b>.",
        "ru": "⏳ Gemini оценил только часть: отложено до следующего запуска — <b>{n}</b>.",
        "uk": "⏳ Gemini оцінив лише частину: відкладено до наступного запуску — <b>{n}</b>.",
        "pl": "⏳ Gemini ocenił tylko część. Na następny raz zostało: <b>{n}</b>.",
    },
    "deferred": {
        "en": "⏳ Gemini checked only part of the jobs. Left for the next run: <b>{n}</b>.",
        "ru": "⏳ Gemini оценил только часть вакансий: отложено до следующего запуска — <b>{n}</b>.",
        "uk": "⏳ Gemini оцінив лише частину вакансій: відкладено до наступного запуску — <b>{n}</b>.",
        "pl": "⏳ Gemini ocenił tylko część ofert. Na następny raz zostało: <b>{n}</b>.",
    },
    "sources_unreachable": {
        "en": "⚠️ These sources didn't respond: <b>{sources}</b>.",
        "ru": "⚠️ Не удалось опросить источники: <b>{sources}</b>.",
        "uk": "⚠️ Не вдалося опитати джерела: <b>{sources}</b>.",
        "pl": "⚠️ Te źródła nie odpowiedziały: <b>{sources}</b>.",
    },
    "sources_errors": {
        "en": "⚠️ Some sources had errors this time: <b>{sources}</b>.",
        "ru": "⚠️ В этом запуске были ошибки в источниках: <b>{sources}</b>.",
        "uk": "⚠️ У цьому запуску були помилки в джерелах: <b>{sources}</b>.",
        "pl": "⚠️ Tym razem wystąpiły błędy w źródłach: <b>{sources}</b>.",
    },
    "sources_also": {
        "en": "⚠️ Some sources also had errors: <b>{sources}</b>.",
        "ru": "⚠️ Также были ошибки в источниках: <b>{sources}</b>.",
        "uk": "⚠️ Також були помилки в джерелах: <b>{sources}</b>.",
        "pl": "⚠️ Błędy wystąpiły też w źródłach: <b>{sources}</b>.",
    },
    "gemini_down": {
        "en": "Gemini is unavailable, so these jobs have no score",
        "ru": "Gemini недоступен, вакансии без оценки",
        "uk": "Gemini недоступний, вакансії без оцінки",
        "pl": "Gemini jest niedostępny, oferty bez oceny",
    },
    "no_candidates": {
        "en": "No new jobs left after filtering.",
        "ru": "Новых кандидатов после фильтрации не найдено.",
        "uk": "Після фільтрації нових вакансій не залишилося.",
        "pl": "Po filtrowaniu nie zostały żadne nowe oferty.",
    },
    "more_deferred": {
        "en": "… and <b>{n}</b> more left for the next run.",
        "ru": "… и ещё <b>{n}</b> вакансий отложено до следующего запуска.",
        "uk": "… і ще <b>{n}</b> вакансій відкладено до наступного запуску.",
        "pl": "… i jeszcze <b>{n}</b> ofert na następny raz.",
    },
}

_current_language = DEFAULT_LANGUAGE


def set_language(code: str | None) -> None:
    """Включает язык сообщений (en, ru, uk, pl)."""
    global _current_language
    _current_language = code if code in LANGUAGES else DEFAULT_LANGUAGE


def get_language() -> str:
    return _current_language


def t(key: str, **values: object) -> str:
    """Возвращает текст на выбранном языке: t('rest_list', n=5)."""
    return TEXTS[key][_current_language].format(**values)


def all_variants(key: str) -> set[str]:
    """Все переводы одной фразы в нижнем регистре (чтобы узнавать её на любом языке)."""
    return {text.lower() for text in TEXTS[key].values()}
