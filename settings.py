"""Личные настройки (язык, город, навыки), которые накладываются поверх подробного config.json.

Где их искать, решает find_settings(): секрет SETTINGS_JSON, settings.local.json или settings.json.
config.json — для тонкой настройки: лимиты, поисковые запросы, списки сайтов.
"""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from i18n import DEFAULT_LANGUAGE, LANGUAGES
from storage import normalize_text

BASE_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = BASE_DIR / "settings.json"
LOCAL_SETTINGS_PATH = BASE_DIR / "settings.local.json"
SECRET_NAME = "SETTINGS_JSON"

# Города Польши: координаты, английское написание для запросов и пригороды.
# Если города здесь нет, бот ищет его просто по названию, без расчёта расстояния.
KNOWN_CITIES: dict[str, dict[str, Any]] = json.loads((BASE_DIR / "cities.json").read_text(encoding="utf-8"))
DEFAULT_CITY = "Warszawa"
DEFAULT_RADIUS_KM = 25
# При меньшем радиусе пригороды не добавляются сами: человек ищет только в городе.
MIN_RADIUS_FOR_SUBURBS_KM = 20


class SettingsError(ValueError):
    """Понятная человеку ошибка в настройках. Сами настройки в текст ошибки не попадают: логи видны всем."""


def load_settings(path: Path = SETTINGS_PATH) -> dict[str, Any]:
    """Читает settings.json. Если файла нет — возвращает пустые настройки (работает один config.json)."""
    if not path.exists():
        return {}
    return parse_settings(path.read_text(encoding="utf-8-sig"), path.name)


def parse_settings(text: str, name: str) -> dict[str, Any]:
    """Разбирает и проверяет текст настроек. name — откуда они взяты, для сообщений об ошибках."""
    try:
        data = json.loads(text.strip().lstrip("\ufeff"))
    except json.JSONDecodeError as exc:
        raise SettingsError(
            f"{name} has a typo near line {exc.lineno}: check commas and quotes ({exc.msg})."
        ) from exc
    if not isinstance(data, dict):
        raise SettingsError(f"{name} must start with {{ and end with }}.")

    language = str(data.get("language") or DEFAULT_LANGUAGE).strip().lower()
    if language not in LANGUAGES:
        raise SettingsError(f'{name}: "language" must be one of: {", ".join(LANGUAGES)}.')
    data["language"] = language

    for key, minimum in (("radius_km", 1), ("max_experience_years", 1)):
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not minimum <= value <= 1000:
            raise SettingsError(f'{name}: "{key}" must be a number from {minimum}, without quotes.')
        data[key] = int(value)

    for key in ("skills", "skills_i_dont_have", "nearby_towns"):
        if key not in data:
            continue
        if not isinstance(data[key], list) or not all(isinstance(item, str) for item in data[key]):
            raise SettingsError(f'{name}: "{key}" must be a list in [square brackets] with every item in "quotes".')
    for key in ("city", "experience"):
        if key in data and not isinstance(data[key], str):
            raise SettingsError(f'{name}: "{key}" must be text in "quotes".')
    languages = data.get("my_languages", {})
    if not isinstance(languages, dict) or not all(isinstance(level, str) for level in languages.values()):
        raise SettingsError(f'{name}: "my_languages" must look like {{"polish": "C1", "english": "B2"}}.')
    return data


def find_settings() -> tuple[Path | None, str]:
    """Находит личные настройки. Возвращает (файл или None, понятное название места).

    1. Секрет SETTINGS_JSON на GitHub: его не видит никто, даже в открытом репозитории.
    2. settings.local.json на своём компьютере: в Git он не попадает.
    3. settings.json: подходит для закрытой (Private) копии. В исходном проекте там лежит пример.
    """
    if os.getenv(SECRET_NAME, "").strip():
        return None, f"secret {SECRET_NAME}"
    if LOCAL_SETTINGS_PATH.exists():
        return LOCAL_SETTINGS_PATH, LOCAL_SETTINGS_PATH.name
    return SETTINGS_PATH, SETTINGS_PATH.name


def load_active_settings() -> dict[str, Any]:
    """Читает личные настройки и не даёт запустить бота с нетронутым примером."""
    path, name = find_settings()
    data = parse_settings(os.environ[SECRET_NAME], name) if path is None else load_settings(path)
    if data.get("example"):
        raise SettingsError(
            f"{name} still holds the example. Put your own settings there or into the {SECRET_NAME} secret (step 6 in the README)."
        )
    return data


def find_known_city(name: str) -> tuple[str, dict[str, Any]] | None:
    """Находит город по польскому или английскому написанию ('Warsaw', 'krakow')."""
    wanted = normalize_text(name)
    for polish_name, info in KNOWN_CITIES.items():
        if wanted in (normalize_text(polish_name), normalize_text(info["english"])):
            return polish_name, info
    return None


def _fill_placeholders(node: Any, city: str, city_en: str, radius: int) -> Any:
    """Подставляет {city}, {city_en} и {radius} во все поисковые запросы из config.json."""
    if isinstance(node, dict):
        return {k: _fill_placeholders(v, city, city_en, radius) for k, v in node.items()}
    if isinstance(node, list):
        return [_fill_placeholders(v, city, city_en, radius) for v in node]
    if isinstance(node, str):
        return node.replace("{city}", city).replace("{city_en}", city_en).replace("{radius}", str(radius))
    return node


def apply_settings(config: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    """Возвращает новый config, в котором учтены простые настройки из settings.json."""
    merged = copy.deepcopy(config)
    merged["language"] = settings.get("language") or DEFAULT_LANGUAGE

    geo = merged.setdefault("geography", {})
    city = str(settings.get("city") or DEFAULT_CITY).strip()
    radius = int(settings.get("radius_km") or DEFAULT_RADIUS_KM)
    city_en, coords, suburbs = city, None, []
    known = find_known_city(city)
    if known:
        city, info = known
        city_en = info["english"]
        coords = {"lat": info["lat"], "lon": info["lon"]}
        suburbs = info["nearby"] if radius >= MIN_RADIUS_FOR_SUBURBS_KM else []

    geo["target_city"] = city
    geo["target_radius_km"] = radius
    geo["target_coords"] = coords
    extra_towns = [str(town).strip() for town in settings.get("nearby_towns") or [] if str(town).strip()]
    geo["nearby_towns"] = [city, city_en, *suburbs, *extra_towns]

    merged["sources"] = _fill_placeholders(merged.get("sources") or {}, city, city_en, radius)

    if "max_experience_years" in settings:
        merged.setdefault("criteria", {})["max_required_experience_years"] = settings["max_experience_years"]

    profile = merged.setdefault("candidate_profile", {})
    for settings_key, profile_key in (
        ("skills", "skills"),
        ("skills_i_dont_have", "missing_skills"),
        ("experience", "experience"),
        ("my_languages", "languages"),
    ):
        if settings_key in settings:
            profile[profile_key] = settings[settings_key]
    return merged


def load_config(config_path: Path = BASE_DIR / "config.json", settings_path: Path | None = None) -> dict[str, Any]:
    """Читает config.json и накладывает на него личные настройки."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    return apply_settings(config, load_settings(settings_path) if settings_path else load_active_settings())
