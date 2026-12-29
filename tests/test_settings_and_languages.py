"""Тесты простых настроек, языков, других городов и чистой памяти в копиях проекта."""

from __future__ import annotations

import json
import string
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai import build_batch_prompt
from filters import filter_vacancies
from i18n import DEFAULT_LANGUAGE, LANGUAGES, TEXTS, set_language
from models import EvaluationResult, Vacancy
import settings as settings_module
from settings import SettingsError, apply_settings, find_settings, load_active_settings, load_config, load_settings
from storage import forget_previous_owner, load_seen
from telegram import build_open_button_markup, format_empty_message, format_vacancy_card

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "settings.json"


def _raw_config() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def _vacancy(location: str, **extra) -> Vacancy:
    fields = dict(
        title="Junior Graphic Designer",
        company="Studio Przykład",
        location=location,
        url="https://example.com/job",
        description="Photoshop, Figma, social media",
        source="jooble",
        date_iso="2026-12-20",
        date_status="published",
    )
    fields.update(extra)
    return Vacancy(**fields)


class SettingsTests(unittest.TestCase):
    def test_suburbs_come_with_big_cities_unless_radius_is_small(self) -> None:
        wide = apply_settings(_raw_config(), {"city": "Poznań", "radius_km": 25})
        narrow = apply_settings(_raw_config(), {"city": "Poznań", "radius_km": 5})
        self.assertIn("Swarzędz", wide["geography"]["nearby_towns"])
        self.assertEqual(narrow["geography"]["nearby_towns"], ["Poznań", "Poznan"])

    def _load_text(self, text: str) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(text, encoding="utf-8")
            return load_settings(path)

    def test_no_placeholders_left_in_queries(self) -> None:
        text = json.dumps(load_config(settings_path=FIXTURE)["sources"], ensure_ascii=False)
        for name in ("{city}", "{city_en}", "{radius}"):
            self.assertNotIn(name, text)

    def test_other_city_changes_queries_and_geography(self) -> None:
        cfg = apply_settings(_raw_config(), {"city": "warsaw", "radius_km": 15})
        text = json.dumps(cfg, ensure_ascii=False)
        self.assertEqual(cfg["geography"]["target_city"], "Warszawa")
        self.assertIn("kariera grafik komputerowy Warszawa", text)
        self.assertIn("careers graphic designer Warsaw", text)
        self.assertNotIn("Lublin", json.dumps(cfg["sources"], ensure_ascii=False))
        self.assertNotIn("Świdnik", text)

    def test_filters_follow_the_chosen_city(self) -> None:
        from datetime import datetime, timezone

        cfg = apply_settings(_raw_config(), {"city": "Kraków", "nearby_towns": ["Wieliczka"]})
        jobs = [
            _vacancy("Kraków", company="A"),
            _vacancy("Wieliczka", company="B"),
            _vacancy("Lublin", company="C"),
            # координаты другого города без названия города не должны проходить как «рядом с Краковом»
            _vacancy("lubelskie", company="D", latitude=51.2465, longitude=22.5684),
        ]
        result = filter_vacancies(jobs, seen={}, config=cfg, today_utc=datetime(2026, 12, 24, tzinfo=timezone.utc))
        self.assertEqual(sorted(v.company for v in result.kept), ["A", "B"])

    def test_unknown_town_works_without_coordinates(self) -> None:
        from datetime import datetime, timezone

        cfg = apply_settings(_raw_config(), {"city": "Zakopane"})
        self.assertIsNone(cfg["geography"]["target_coords"])
        jobs = [_vacancy("Zakopane", latitude=49.3, longitude=19.95), _vacancy("Lublin", latitude=51.1, longitude=17.0)]
        result = filter_vacancies(jobs, seen={}, config=cfg, today_utc=datetime(2026, 12, 24, tzinfo=timezone.utc))
        self.assertEqual([v.location for v in result.kept], ["Zakopane"])

    def test_mistakes_get_a_clear_message(self) -> None:
        for text, expected in (
            ('{\n "city": "Łódź"\n "radius_km": 5\n}', "line 3"),
            ('{"language": "fr"}', "language"),
            ('{"radius_km": "25"}', "without quotes"),
            ('{"skills": "Figma"}', "square brackets"),
            ('{"skills": ["Figma", 5]}', "every item"),
            ('{"city": ["Lublin"]}', "city"),
            ('{"my_languages": {"polish": ["B1"]}}', "my_languages"),
            ('{"radius_km": Infinity}', "radius_km"),
        ):
            with self.assertRaises(SettingsError) as ctx:
                self._load_text(text)
            self.assertIn(expected, str(ctx.exception))


class LanguageTests(unittest.TestCase):
    def tearDown(self) -> None:
        set_language(DEFAULT_LANGUAGE)

    def test_every_text_is_translated_with_same_placeholders(self) -> None:
        for key, variants in TEXTS.items():
            self.assertEqual(set(variants), set(LANGUAGES), key)
            fields = {
                lang: sorted(name for _, name, _, _ in string.Formatter().parse(text) if name)
                for lang, text in variants.items()
            }
            self.assertEqual(len({tuple(f) for f in fields.values()}), 1, key)

    def test_english_card_has_no_russian(self) -> None:
        set_language("en")
        vac = _vacancy("Lublin · remote", work_format="remote", try_note=True, format_check_note=True)
        vac.evaluation = EvaluationResult(
            suitable=True,
            score=8,
            title_ru="Junior Graphic Designer",
            summary_ru="Social media graphics for a small studio.",
            requirements=["Photoshop", "Polish B2"],
            missing_for_candidate=["InDesign"],
            polish_level="B2",
            english_level="свободный",
            salary=None,
            contract_type=None,
            work_format="удалённо",
        )
        card = format_vacancy_card(vac) + format_empty_message(["Jooble"], 3)
        card += str(build_open_button_markup(vac.url))
        self.assertNotRegex(card, r"[А-Яа-яЁё]")
        self.assertIn("English — fluent", card)
        self.assertEqual(card.count("remote"), 1)

    def test_prompt_asks_for_chosen_language_and_city(self) -> None:
        cfg = apply_settings(_raw_config(), {"language": "pl", "city": "Gdańsk", "max_experience_years": 3})
        prompt = build_batch_prompt([(1, _vacancy("Gdańsk"))], cfg)
        self.assertIn("in Polish", prompt)
        self.assertIn("Gdańsk + 25 км", prompt)
        self.assertIn(">3 лет", prompt)
        self.assertNotIn("Люблин", prompt)


class PrivateSettingsTests(unittest.TestCase):
    """Личные настройки берутся из секрета или локального файла, а пример из репозитория не запускается."""

    def test_order_secret_then_local_file_then_public_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            public, local = Path(tmp) / "settings.json", Path(tmp) / "settings.local.json"
            public.write_text('{"example": true, "language": "en"}', encoding="utf-8")
            with mock.patch.multiple(settings_module, SETTINGS_PATH=public, LOCAL_SETTINGS_PATH=local):
                with mock.patch.dict("os.environ", {"SETTINGS_JSON": ""}):
                    with self.assertRaisesRegex(SettingsError, "still holds the example"):
                        load_active_settings()
                    local.write_text('{"language": "uk"}', encoding="utf-8")
                    self.assertEqual(load_active_settings()["language"], "uk")
                with mock.patch.dict("os.environ", {"SETTINGS_JSON": '\n{\n  "language": "pl"\n}\n'}):
                    self.assertEqual(load_active_settings()["language"], "pl")
                    self.assertEqual(find_settings()[1], "secret SETTINGS_JSON")

    def test_error_does_not_show_private_text(self) -> None:
        with mock.patch.dict("os.environ", {"SETTINGS_JSON": '{"city": "Tajne Miasto" "language": "pl"}'}):
            with self.assertRaises(SettingsError) as ctx:
                load_active_settings()
        self.assertNotIn("Tajne", str(ctx.exception))


class FreshCopyTests(unittest.TestCase):
    def test_copy_starts_with_empty_memory_but_owner_keeps_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            (data / "owner.txt").write_text("someone/design-jobs-radar\n", encoding="utf-8")
            (data / "seen.json").write_text(json.dumps({"a" * 64: "2026-12-22"}), encoding="utf-8")
            (data / "last_run.txt").write_text("2026-12-22T13:56:15+00:00\n", encoding="utf-8")

            self.assertFalse(forget_previous_owner("Someone/design-jobs-radar", data))
            self.assertFalse(forget_previous_owner("", data))
            self.assertEqual(len(load_seen(data / "seen.json")), 1)

            self.assertTrue(forget_previous_owner("newbie/my-jobs", data))
            self.assertEqual(load_seen(data / "seen.json"), {})
            self.assertFalse((data / "last_run.txt").exists())
            self.assertFalse(forget_previous_owner("newbie/my-jobs", data))


if __name__ == "__main__":
    unittest.main()
