"""Простые настройки из settings.json, которые накладываются поверх подробного config.json.

settings.json правит каждый, кто пользуется ботом: язык, город, навыки.
config.json — для тонкой настройки: лимиты, поисковые запросы, списки сайтов.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from i18n import DEFAULT_LANGUAGE, LANGUAGES
from storage import normalize_text

BASE_DIR = Path(__file__).resolve().parent
SETTINGS_PATH = BASE_DIR / "settings.json"

# Город: (широта, долгота, английское написание для запросов на английском).
# Если города здесь нет, бот ищет его просто по названию, без расчёта расстояния.
KNOWN_CITIES: dict[str, tuple[float, float, str]] = {
    "Wrocław": (51.1079, 17.0385, "Wroclaw"),
    "Warszawa": (52.2297, 21.0122, "Warsaw"),
    "Kraków": (50.0647, 19.9450, "Krakow"),
    "Łódź": (51.7592, 19.4560, "Lodz"),
    "Poznań": (52.4064, 16.9252, "Poznan"),
    "Gdańsk": (54.3520, 18.6466, "Gdansk"),
    "Gdynia": (54.5189, 18.5305, "Gdynia"),
    "Szczecin": (53.4285, 14.5528, "Szczecin"),
    "Bydgoszcz": (53.1235, 18.0084, "Bydgoszcz"),
    "Lublin": (51.2465, 22.5684, "Lublin"),
    "Białystok": (53.1325, 23.1688, "Bialystok"),
    "Katowice": (50.2649, 19.0238, "Katowice"),
    "Gliwice": (50.2945, 18.6714, "Gliwice"),
    "Częstochowa": (50.8118, 19.1203, "Czestochowa"),
    "Bielsko-Biała": (49.8224, 19.0584, "Bielsko-Biala"),
    "Toruń": (53.0138, 18.5984, "Torun"),
    "Rzeszów": (50.0412, 21.9991, "Rzeszow"),
    "Kielce": (50.8661, 20.6286, "Kielce"),
    "Radom": (51.4027, 21.1471, "Radom"),
    "Olsztyn": (53.7784, 20.4801, "Olsztyn"),
    "Opole": (50.6751, 17.9213, "Opole"),
    "Zielona Góra": (51.9356, 15.5062, "Zielona Gora"),
}


class SettingsError(ValueError):
    """Понятная человеку ошибка в settings.json."""


def load_settings(path: Path = SETTINGS_PATH) -> dict[str, Any]:
    """Читает settings.json. Если файла нет — возвращает пустые настройки (работает один config.json)."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise SettingsError(
            f"settings.json has a typo near line {exc.lineno}: check commas and quotes ({exc.msg})."
        ) from exc
    if not isinstance(data, dict):
        raise SettingsError("settings.json must start with { and end with }.")

    language = str(data.get("language") or DEFAULT_LANGUAGE).strip().lower()
    if language not in LANGUAGES:
        raise SettingsError(f'settings.json: "language" must be one of: {", ".join(LANGUAGES)}.')
    data["language"] = language

    for key, minimum in (("radius_km", 1), ("max_experience_years", 1)):
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < minimum:
            raise SettingsError(f'settings.json: "{key}" must be a number from {minimum}, without quotes.')
        data[key] = int(value)

    for key in ("skills", "skills_i_dont_have", "nearby_towns"):
        if key in data and not isinstance(data[key], list):
            raise SettingsError(f'settings.json: "{key}" must be a list in [square brackets].')
    if "my_languages" in data and not isinstance(data["my_languages"], dict):
        raise SettingsError('settings.json: "my_languages" must look like {"polish": "B1", "english": "A2"}.')
    return data


def find_known_city(name: str) -> tuple[str, tuple[float, float, str]] | None:
    """Находит город по польскому или английскому написанию ('Warsaw', 'krakow')."""
    wanted = normalize_text(name)
    for polish_name, info in KNOWN_CITIES.items():
        if wanted in (normalize_text(polish_name), normalize_text(info[2])):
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
    default_city = str(geo.get("target_city") or "Wrocław")
    city = str(settings.get("city") or default_city).strip()
    known = find_known_city(city)
    city_en = city
    if known:
        city, (lat, lon, city_en) = known

    if normalize_text(city) != normalize_text(default_city):
        # Список пригородов в config.json относится к городу по умолчанию — для другого города он не подходит.
        geo["nearby_cities_26km"] = [city, city_en]
        geo["target_coords"] = {"lat": lat, "lon": lon} if known else None
    geo["target_city"] = city
    radius = int(settings.get("radius_km") or geo.get("target_radius_km") or 26)
    geo["target_radius_km"] = radius
    extra_towns = [str(t).strip() for t in settings.get("nearby_towns") or [] if str(t).strip()]
    geo["nearby_cities_26km"] = list(geo.get("nearby_cities_26km") or [city]) + extra_towns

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
    """Читает config.json и накладывает на него settings.json из той же папки."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    return apply_settings(config, load_settings(settings_path or config_path.with_name("settings.json")))
