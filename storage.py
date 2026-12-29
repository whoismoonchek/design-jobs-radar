"""Работа с памятью бота: хеши просмотренных вакансий в data/seen.json и защита от повторного запуска.
Сохраняет только SHA-256 хеши и даты обнаружения без названий компаний, а также проверяет 48-часовой интервал.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse

from models import Vacancy, clean_whitespace

logger = logging.getLogger("design_jobs_radar")

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_SEEN_PATH = DATA_DIR / "seen.json"
DEFAULT_LAST_RUN_PATH = DATA_DIR / "last_run.txt"
DEFAULT_MIN_HOURS_BETWEEN_RUNS = 48

_POLISH_TRANSLATION = str.maketrans(
    {
        "ą": "a",
        "ć": "c",
        "ę": "e",
        "ł": "l",
        "ń": "n",
        "ó": "o",
        "ś": "s",
        "ź": "z",
        "ż": "z",
        "Ą": "a",
        "Ć": "c",
        "Ę": "e",
        "Ł": "l",
        "Ń": "n",
        "Ó": "o",
        "Ś": "s",
        "Ź": "z",
        "Ż": "z",
    }
)

_LEGAL_SUFFIX_RE = re.compile(
    r"\b("
    r"spolka\s+z\s+ograniczona\s+odpowiedzialnoscia|"
    r"spolka\s+akcyjna|spolka\s+komandytowa|spolka\s+jawna|spolka\s+cywilna|"
    r"sp\s*z\s*o\s*o|sp\s*k|sp\s*j|sp\s*p|sp\s*c|"
    r"s\s*a|s\s*c|"
    r"gmbh|inc|ltd|llc|corp|plc|"
    r"polska|poland"
    r")\b",
    re.I,
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_REMOTE_CITY_WORDS = {
    "zdalnie",
    "praca zdalna",
    "zdalna",
    "remote",
    "fully remote",
    "home office",
    "cala polska",
    "polska",
    "poland",
}


def normalize_text(value: str | None) -> str:
    """Приводит строку к нижнему регистру без польских диакритик и лишней пунктуации."""
    if not value:
        return ""
    translit = value.translate(_POLISH_TRANSLATION).lower()
    decomposed = unicodedata.normalize("NFKD", translit)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    alnum = re.sub(r"[^a-z0-9\s]", " ", ascii_only)
    return clean_whitespace(alnum)


def normalize_company(company: str | None, url: str = "") -> str:
    """Нормализует название компании для дедупликации, убирая юрформы (Sp. z o.o., S.A. и др.)."""
    base = normalize_text(company)
    if base:
        stripped = clean_whitespace(_LEGAL_SUFFIX_RE.sub(" ", base))
        if stripped:
            return stripped
        return base

    if url:
        host = (urlparse(url).netloc or "").lower().removeprefix("www.")
        host_base = host.split(".")[0] if host else ""
        return normalize_text(host_base)
    return "unknown"


def normalize_title(title: str | None) -> str:
    """Нормализует название должности для ключа дублей."""
    cleaned = normalize_text(title)
    # Убираем частые пометки пола в польских заголовках вроде (m/k), (k/m), (m/f)
    cleaned = re.sub(r"\b(m\s*k|k\s*m|m\s*f|f\s*m|k\s*m\s*x|m\s*f\s*d)\b", " ", cleaned)
    return clean_whitespace(cleaned)


# Города, у которых в вакансиях часто пишут район
_BIG_CITIES = ("warszawa", "krakow", "lodz", "wroclaw", "poznan", "gdansk", "katowice")


def normalize_city(location: str | None, work_format: str = "unknown") -> str:
    """Выделяет нормализованный город из строки локации для ключа дедупликации."""
    raw = clean_whitespace(location)
    if not raw:
        return "remote" if work_format == "remote" else "polska"

    # Берём первую содержательную часть до запятой, слэша или скобок
    primary = re.split(r"[,/|(\[]", raw, maxsplit=1)[0]
    norm = normalize_text(primary)
    # Убираем районы больших городов ("krakow podgorze" -> "krakow")
    for city in _BIG_CITIES:
        if norm == city or norm.startswith(f"{city} "):
            return city
    if not norm or norm in _REMOTE_CITY_WORDS:
        return "remote" if work_format == "remote" else (norm or "polska")
    return norm


def build_dedup_key(
    company: str | None,
    title: str | None,
    location: str | None,
    url: str = "",
    work_format: str = "unknown",
) -> str:
    """Строит нормализованный ключ дубля: компания + должность + город."""
    norm_company = normalize_company(company, url=url)
    norm_title = normalize_title(title)
    norm_city = normalize_city(location, work_format=work_format)
    return f"{norm_company}|{norm_title}|{norm_city}"


def compute_seen_hash(dedup_key: str) -> str:
    """Возвращает SHA-256 хеш ключа вакансии для обезличенного хранения в data/seen.json."""
    return hashlib.sha256(dedup_key.encode("utf-8")).hexdigest()


def assign_vacancy_identity(vacancy: Vacancy) -> Vacancy:
    """Заполняет dedup_key и seen_hash у объекта Vacancy на месте."""
    vacancy.dedup_key = build_dedup_key(
        company=vacancy.company,
        title=vacancy.title,
        location=vacancy.location,
        url=vacancy.url,
        work_format=vacancy.work_format,
    )
    vacancy.seen_hash = compute_seen_hash(vacancy.dedup_key)
    return vacancy


def load_seen(path: Path = DEFAULT_SEEN_PATH) -> dict[str, str]:
    """Загружает словарь {sha256_hash: YYYY-MM-DD} из data/seen.json."""
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logger.warning("Could not read seen store; starting with empty set.")
        return {}

    if not isinstance(raw, dict):
        logger.warning("Unexpected format in seen store; starting with empty set.")
        return {}

    cleaned: dict[str, str] = {}
    for key, val in raw.items():
        if isinstance(key, str) and isinstance(val, str) and _SHA256_RE.match(key):
            cleaned[key] = val
    return cleaned


def save_seen(seen: dict[str, str], path: Path = DEFAULT_SEEN_PATH) -> None:
    """Сохраняет в data/seen.json строго SHA-256 хеши и даты первого обнаружения."""
    path.parent.mkdir(parents=True, exist_ok=True)
    safe_payload: dict[str, str] = {}
    for key in sorted(seen.keys()):
        if not isinstance(key, str) or not _SHA256_RE.match(key):
            continue
        date_val = str(seen[key] or "").strip()
        if date_val:
            safe_payload[key] = date_val

    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(safe_payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(path)


def mark_seen(
    seen: dict[str, str],
    seen_hashes: Iterable[str],
    first_seen_date: str | None = None,
) -> int:
    """Добавляет новые хеши в память seen, не перезаписывая дату первого обнаружения."""
    today_iso = first_seen_date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    added = 0
    for h in seen_hashes:
        if h and _SHA256_RE.match(h) and h not in seen:
            seen[h] = today_iso
            added += 1
    return added


def get_recent_run_timestamp(
    now_utc: datetime,
    force_run: bool,
    min_hours: int = DEFAULT_MIN_HOURS_BETWEEN_RUNS,
    path: Path = DEFAULT_LAST_RUN_PATH,
) -> str | None:
    """Возвращает ISO-метку последнего запуска, если прошло меньше min_hours и force_run не задан."""
    if force_run or not path.exists():
        return None
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        logger.warning("Could not read last_run guard file.")
        return None
    if not raw:
        return None
    try:
        last_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if last_dt.tzinfo is None:
            last_dt = last_dt.replace(tzinfo=timezone.utc)
    except ValueError:
        logger.warning("Invalid ISO timestamp in last_run guard file.")
        return None

    if now_utc - last_dt < timedelta(hours=min_hours):
        return raw
    return None


def record_last_run(
    published_at: datetime | None = None,
    path: Path = DEFAULT_LAST_RUN_PATH,
) -> str:
    """Записывает время последнего успешного запуска бота в data/last_run.txt."""
    path.parent.mkdir(parents=True, exist_ok=True)
    ts = (published_at or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    path.write_text(ts + "\n", encoding="utf-8")
    return ts


def forget_previous_owner(repository: str, data_dir: Path = DATA_DIR) -> bool:
    """Очищает память, если проект скопировали в другой репозиторий.

    В data/owner.txt записано, чья это память. Без этой проверки новый пользователь получил бы чужой список
    просмотренных вакансий и не увидел бы их. Возвращает True, если память была очищена.
    """
    repo = (repository or "").strip()
    if not repo:
        return False
    owner_path = data_dir / "owner.txt"
    previous = owner_path.read_text(encoding="utf-8").strip() if owner_path.exists() else ""
    if previous.lower() == repo.lower():
        return False
    if previous:
        save_seen({}, data_dir / DEFAULT_SEEN_PATH.name)
        (data_dir / DEFAULT_LAST_RUN_PATH.name).unlink(missing_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    owner_path.write_text(repo + "\n", encoding="utf-8")
    return bool(previous)
