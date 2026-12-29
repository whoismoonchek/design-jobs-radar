"""Офлайн-тесты фильтров: даты (45 дней, validThrough, старый текст), закрытые вакансии, 403,
география Люблин + 25 км / удалёнка по Польше, исключения UX/UI/CAD/senior/>2 лет и дедупликация.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from filters import (
    _parse_date_string,
    check_freshness,
    check_geography,
    check_role_and_level,
    deduplicate_vacancies,
    filter_vacancies,
    is_text_obviously_old,
)
from settings import load_config
from models import Vacancy

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


def _load_config() -> dict:
    return load_config(CONFIG_PATH, CONFIG_PATH.parent / "tests" / "fixtures" / "settings.json")


class TestFilters(unittest.TestCase):
    def setUp(self) -> None:
        self.config = _load_config()
        self.today = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)

    # --- Даты и свежесть ---

    def test_freshness_accepts_recent_published_and_updated(self) -> None:
        v_pub = Vacancy(
            title="Junior Grafik Komputerowy",
            company="Studio A",
            location="Lublin",
            url="https://example.pl/job/1",
            source="adzuna",
            date_iso="2026-12-01",
            date_status="published",
        )
        ok, reason = check_freshness(v_pub, self.config, today_utc=self.today)
        self.assertTrue(ok)
        self.assertIsNone(reason)

        v_upd = Vacancy(
            title="Grafik",
            company="Studio B",
            location="Lublin",
            url="https://example.pl/job/2",
            source="jooble",
            date_iso="2026-11-10",  # 42 дня назад <= 45
            date_status="updated",
        )
        ok2, reason2 = check_freshness(v_upd, self.config, today_utc=self.today)
        self.assertTrue(ok2)
        self.assertIsNone(reason2)
        self.assertEqual(v_upd.date_status, "updated")

    def test_freshness_rejects_older_than_45_days(self) -> None:
        vac = Vacancy(
            title="Grafik Komputerowy",
            company="Studio Old",
            location="Lublin",
            url="https://example.pl/job/old",
            source="adzuna",
            date_iso="2026-11-01",  # 51 день назад > 45
            date_status="published",
        )
        ok, reason = check_freshness(vac, self.config, today_utc=self.today)
        self.assertFalse(ok)
        self.assertEqual(reason, "too_old")

    def test_freshness_rejects_expired_valid_through(self) -> None:
        vac = Vacancy(
            title="Graphic Designer",
            company="Studio Exp",
            location="Lublin",
            url="https://example.pl/job/exp",
            source="tavily",
            date_iso="2026-12-10",
            date_status="published",
            valid_through_iso="2026-12-20",  # истёк до 2026-12-22
        )
        ok, reason = check_freshness(vac, self.config, today_utc=self.today)
        self.assertFalse(ok)
        self.assertEqual(reason, "expired_valid_through")

    def test_freshness_unknown_date_not_guessed_and_old_text_rejected(self) -> None:
        v_fresh_unknown = Vacancy(
            title="Grafik komputerowy",
            company="Agencja X",
            location="Lublin",
            url="https://example.pl/job/u1",
            source="tavily",
            description="Działamy od 2015 roku i mamy ponad 10 lat na rynku. Szukamy grafika (Photoshop, Figma).",
            date_iso=None,
            date_status="unknown",
        )
        ok, reason = check_freshness(v_fresh_unknown, self.config, today_utc=self.today)
        self.assertTrue(ok)
        self.assertIsNone(reason)
        self.assertIsNone(v_fresh_unknown.date_iso)
        self.assertEqual(v_fresh_unknown.date_status, "unknown")

        v_old_text = Vacancy(
            title="Staż Grafik",
            company="Agencja Y",
            location="Lublin",
            url="https://example.pl/job/u2",
            source="tavily",
            description="Rekrutacja lato 2024. Aplikuj do 15.06.2024. Szukamy stażysty grafika.",
            date_iso=None,
            date_status="unknown",
        )
        ok2, reason2 = check_freshness(v_old_text, self.config, today_utc=self.today)
        self.assertFalse(ok2)
        self.assertEqual(reason2, "old_page_text")

    # --- Закрытые вакансии и 403 ---

    def test_closed_vacancies_rejected_but_403_timeout_not_closed(self) -> None:
        for phrase in ("Oferta nieaktualna", "Ta oferta wygasła", "Rekrutacja zakończona"):
            vac = Vacancy(
                title="Grafik komputerowy",
                company="Firma",
                location="Lublin",
                url="https://example.pl/job/closed",
                source="tavily",
                description=f"Uwaga: {phrase}. Dziękujemy za zgłoszenia.",
                date_iso="2026-12-20",
                date_status="published",
            )
            ok, reason = check_freshness(vac, self.config, today_utc=self.today)
            self.assertFalse(ok, msg=f"Phrase should close vacancy: {phrase}")
            self.assertEqual(reason, "closed_vacancy")

        # 403 / таймаут НЕ означает, что вакансия закрыта
        v_403 = Vacancy(
            title="Junior Grafik Komputerowy",
            company="Protected Studio",
            location="Lublin",
            url="https://protected.pl/kariera/grafik",
            source="tavily",
            description="Szukamy grafika komputerowego (Photoshop, Figma). Praca w Lublinie.",
            is_closed=False,
            page_status="blocked_or_timeout",
            date_status="unknown",
        )
        ok_403, reason_403 = check_freshness(v_403, self.config, today_utc=self.today)
        self.assertTrue(ok_403)
        self.assertIsNone(reason_403)

    # --- География и удалёнка ---

    def test_geography_lublin_and_25km_allows_office_hybrid_remote(self) -> None:
        for loc, desc in (
            ("Lublin", "Praca stacjonarna w biurze."),
            ("Lublin", "Praca hybrydowa 2 dni w biurze."),
            ("Lublin", "Praca 100% zdalna."),
            ("Świdnik", "Praca stacjonarna."),
            ("Łęczna", "Praca na miejscu w siedzibie firmy."),
        ):
            vac = Vacancy(
                title="Grafik komputerowy",
                company="Firma",
                location=loc,
                url="https://example.pl/job",
                source="jooble",
                description=desc,
            )
            ok, reason = check_geography(vac, self.config)
            self.assertTrue(ok, msg=f"Should accept {loc} / {desc}, got {reason}")

        # Проверка радиуса 25 км по координатам (Świdnik ~9 км от Люблина)
        v_near = Vacancy(
            title="Grafik",
            company="Firma Near",
            location="Lubelskie",
            url="https://example.pl/near",
            source="adzuna",
            description="Praca stacjonarna.",
            latitude=51.2197,
            longitude=22.6962,
        )
        ok_near, _ = check_geography(v_near, self.config)
        self.assertTrue(ok_near)

        # Легница (~450 км от Люблина) в офисе -> отклонить
        v_far = Vacancy(
            title="Grafik",
            company="Firma Far",
            location="Legnica",
            url="https://example.pl/far",
            source="adzuna",
            description="Praca stacjonarna w biurze.",
            latitude=51.207,
            longitude=16.155,
        )
        ok_far, reason_far = check_geography(v_far, self.config)
        self.assertFalse(ok_far)
        self.assertEqual(reason_far, "location_not_city_or_remote")

    def test_geography_rest_of_poland_remote_only(self) -> None:
        # Варшава офис / гибрид -> отклонить
        for desc in ("Praca stacjonarna w biurze w Warszawie.", "Praca hybrydowa (2 dni w biurze)."):
            vac = Vacancy(
                title="Grafik komputerowy",
                company="Warsaw Co",
                location="Warszawa",
                url="https://example.pl/waw",
                source="jooble",
                description=desc,
            )
            ok, reason = check_geography(vac, self.config)
            self.assertFalse(ok)
            self.assertEqual(reason, "location_not_city_or_remote")

        # Краков полностью удалённо -> принять
        v_remote_pl = Vacancy(
            title="Social Media Designer",
            company="Krakow Studio",
            location="Kraków",
            url="https://example.pl/krk",
            source="jooble",
            description="Praca 100% zdalna z całej Polski.",
        )
        ok_rem, reason_rem = check_geography(v_remote_pl, self.config)
        self.assertTrue(ok_rem)
        self.assertIsNone(reason_rem)
        self.assertEqual(v_remote_pl.work_format, "remote")

        # Отрицание удалёнки ("brak pracy zdalnej") -> отклонить
        v_no_remote = Vacancy(
            title="Grafik",
            company="Gdansk Co",
            location="Gdańsk",
            url="https://example.pl/gdn",
            source="jooble",
            description="Brak pracy zdalnej. Zapraszamy do biura.",
        )
        ok_no, _ = check_geography(v_no_remote, self.config)
        self.assertFalse(ok_no)

        # Зарубежная удалёнка без Польши -> отклонить
        v_us = Vacancy(
            title="Graphic Designer",
            company="US Corp",
            location="Remote, United States",
            url="https://example.com/us-job",
            source="tavily",
            description="Fully remote role for US only residents.",
        )
        ok_us, reason_us = check_geography(v_us, self.config)
        self.assertFalse(ok_us)
        self.assertEqual(reason_us, "outside_poland")

    # --- Исключение UX/UI, CAD, senior, >2 лет и пометка "можно попробовать" ---

    def test_role_exclusions_ux_ui_cad_architecture_senior_and_experience(self) -> None:
        excluded_cases = [
            ("Junior UX/UI Designer", "Figma, prototypes, design systems.", "excluded_role"),
            ("UI/UX Grafik", "Projektowanie aplikacji mobilnych.", "excluded_role"),
            ("Product Designer", "SaaS product design in Figma.", "excluded_role"),
            ("Web Developer", "HTML, CSS, JavaScript, React.", "excluded_role"),
            ("Architekt wnętrz", "Projektowanie wnętrz i wizualizacje.", "excluded_role"),
            ("Grafik 3D AutoCAD / CAD", "Dokumentacja techniczna CAD.", "excluded_role"),
            ("Senior Graphic Designer", "Photoshop, Figma, social media.", "excluded_seniority"),
            ("Art Director", "Kierowanie zespołem graficznym.", "excluded_seniority"),
            ("Lead Visual Designer", "Brand and campaign design.", "excluded_seniority"),
            ("Grafik komputerowy", "Wymagane min. 3 lata doświadczenia w agencji. Photoshop.", "experience_over_2y"),
            ("Graphic Designer", "We require 4+ years of experience in graphic design.", "experience_over_2y"),
            ("Grafik", "Wymagane doświadczenie powyżej 2 lat w projektowaniu banerów.", "experience_over_2y"),
        ]
        for title, desc, expected_reason in excluded_cases:
            vac = Vacancy(
                title=title,
                company="Test Co",
                location="Lublin",
                url="https://example.pl/excl",
                source="jooble",
                description=desc,
            )
            ok, reason, _ = check_role_and_level(vac, self.config)
            self.assertFalse(ok, msg=f"Should reject '{title}' / '{desc}'")
            self.assertEqual(reason, expected_reason, msg=f"Wrong reason for '{title}'")

    def test_role_try_note_and_preferred_levels(self) -> None:
        # Staż без требования опыта -> без пометки "можно попробовать"
        v_intern = Vacancy(
            title="Staż Grafik Komputerowy",
            company="Agencja",
            location="Lublin",
            url="https://example.pl/intern",
            source="jooble",
            description="Zapraszamy na płatny staż. Photoshop, Figma, grafika do social media.",
        )
        ok, reason, try_note = check_role_and_level(v_intern, self.config)
        self.assertTrue(ok)
        self.assertIsNone(reason)
        self.assertFalse(try_note)

        # Уровень не указан -> оставить с пометкой "можно попробовать"
        v_unspecified = Vacancy(
            title="Grafik komputerowy",
            company="Agencja",
            location="Lublin",
            url="https://example.pl/unspec",
            source="jooble",
            description="Tworzenie banerów, plakatów i grafik do social media w Photoshop i Figma.",
        )
        ok2, _, try_note2 = check_role_and_level(v_unspecified, self.config)
        self.assertTrue(ok2)
        self.assertTrue(try_note2)

        # Опыт до 2 лет (и возраст компании 12 лет не мешает!) -> оставить с пометкой "можно попробовать"
        v_two_years = Vacancy(
            title="Junior Graphic Designer",
            company="Agencja",
            location="Lublin",
            url="https://example.pl/2y",
            source="jooble",
            description="Działamy ponad 12 lat na rynku. Wymagane 1-2 lata doświadczenia. Photoshop, Figma.",
        )
        ok3, _, try_note3 = check_role_and_level(v_two_years, self.config)
        self.assertTrue(ok3)
        self.assertTrue(try_note3)

    # --- Дедупликация с приоритетом сайта компании ---

    def test_deduplication_prefers_company_site_and_merges_fields(self) -> None:
        v_agg = Vacancy(
            title="Grafik komputerowy",
            company="Kreatywna Firma Sp. z o.o.",
            location="Lublin, lubelskie",
            url="https://pl.jooble.org/desc/12345",
            source="jooble",
            is_company_site=False,
            date_iso="2026-12-18",
            date_status="updated",
            salary="5500 - 6500 PLN",
            contract_type="Umowa o pracę",
            description="Krótki opis z Jooble.",
        )
        v_company = Vacancy(
            title="Grafik Komputerowy (m/k)",
            company="Kreatywna Firma",
            location="Lublin",
            url="https://kreatywnafirma.pl/kariera/grafik-komputerowy",
            source="tavily",
            is_company_site=True,
            date_iso=None,
            date_status="unknown",
            salary=None,
            contract_type=None,
            description="Pełny opis ze strony firmy. Tworzenie banerów i grafik do social media.",
        )
        deduped, removed = deduplicate_vacancies([v_agg, v_company])
        self.assertEqual(removed, 1)
        self.assertEqual(len(deduped), 1)
        winner = deduped[0]
        self.assertEqual(winner.url, "https://kreatywnafirma.pl/kariera/grafik-komputerowy")
        self.assertTrue(winner.is_company_site)
        # Недостающие поля подтянулись из дубля
        self.assertEqual(winner.salary, "5500 - 6500 PLN")
        self.assertEqual(winner.contract_type, "Umowa o pracę")
        self.assertEqual(winner.date_iso, "2026-12-18")
        self.assertEqual(winner.date_status, "updated")

    def test_filter_pipeline_skips_seen_and_collects_definitive_rejects(self) -> None:
        v_good = Vacancy(
            title="Junior Grafik Komputerowy",
            company="Good Studio",
            location="Lublin",
            url="https://goodstudio.pl/kariera/grafik",
            source="tavily",
            is_company_site=True,
            date_iso="2026-12-20",
            date_status="published",
            description="Photoshop, Figma, grafika social media, praca hybrydowa w Lublinie.",
        )
        v_bad = Vacancy(
            title="Senior UX/UI Designer",
            company="Bad Studio",
            location="Lublin",
            url="https://badstudio.pl/ux",
            source="adzuna",
            date_iso="2026-12-20",
            date_status="published",
            description="UX/UI research and product design.",
        )
        res = filter_vacancies([v_good, v_bad], seen={}, config=self.config, today_utc=self.today)
        self.assertEqual(len(res.kept), 1)
        self.assertEqual(res.kept[0].url, v_good.url)
        self.assertIn(v_bad.seen_hash, res.definitively_rejected_hashes)
        self.assertNotIn(v_good.seen_hash, res.definitively_rejected_hashes)

        # Повторный запуск с seen пропускает уже известную вакансию
        res2 = filter_vacancies(
            [v_good],
            seen={v_good.seen_hash: "2026-12-22"},
            config=self.config,
            today_utc=self.today,
        )
        self.assertEqual(len(res2.kept), 0)
        self.assertEqual(res2.reason_counts["already_seen"], 1)

    # --- Пункт 1: польское слово "grafik" (график работы vs графический дизайнер) ---

    def test_polish_work_schedule_grafik_rejected_while_graphic_designer_passes(self) -> None:
        # Кладовщик / недизайнерские роли с "elastyczny grafik" и т.п. -> отсеиваются
        non_design_cases = [
            (
                "Magazynier / Pracownik magazynu",
                "Oferujemy elastyczny grafik pracy, stały grafik zmian i umowę o pracę.",
            ),
            (
                "Magazynier - elastyczny grafik",
                "Dogodny grafik dyżurów, grafik ustalany co tydzień, ruchomy grafik.",
            ),
            (
                "Specjalista ds. obsługi klienta",
                "W firmie pracuje grafik, ale ty obsługujesz infolinię i faktury.",
            ),
        ]
        for title, desc in non_design_cases:
            vac = Vacancy(
                title=title,
                company="Logistyka PL",
                location="Lublin",
                url="https://logistyka.pl/job/1",
                source="jooble",
                description=desc,
            )
            ok, reason, _ = check_role_and_level(vac, self.config)
            self.assertFalse(ok, msg=f"Should reject non-designer '{title}' / '{desc}'")
            self.assertEqual(reason, "not_graphic_design")

        # "Grafik komputerowy" в названии -> проходит даже без перечисления софта
        v_designer_title = Vacancy(
            title="Grafik komputerowy",
            company="Studio Kreacji",
            location="Lublin",
            url="https://studio.pl/kariera/grafik",
            source="jooble",
            description="Tworzenie materiałów promocyjnych, elastyczny grafik pracy.",
        )
        ok_title, reason_title, _ = check_role_and_level(v_designer_title, self.config)
        self.assertTrue(ok_title)
        self.assertIsNone(reason_title)

        # Нейтральное название, но явные признаки дизайна в описании (Photoshop, Figma, projektowanie graficzne) -> проходит
        v_explicit_desc = Vacancy(
            title="Specjalista ds. Social Media",
            company="Agencja Media",
            location="Lublin",
            url="https://media.pl/kariera/sm",
            source="jooble",
            description="Projektowanie graficzne postów w Photoshop i Figma. Elastyczny grafik pracy.",
        )
        ok_desc, reason_desc, _ = check_role_and_level(v_explicit_desc, self.config)
        self.assertTrue(ok_desc)
        self.assertIsNone(reason_desc)

    # --- Пункт 7: "Polska" или пустое место + неизвестный формат -> пометка "формат уточнить" ---

    def test_geography_poland_or_empty_unknown_format_gets_format_check_note(self) -> None:
        for loc in ("Polska", "Poland", ""):
            vac = Vacancy(
                title="Grafik komputerowy",
                company="Firma PL",
                location=loc,
                url="https://firmapl.pl/kariera/grafik",
                source="tavily",
                description="Szukamy grafika komputerowego. Wymagania: Photoshop, Figma.",
            )
            ok, reason = check_geography(vac, self.config)
            self.assertTrue(ok, msg=f"Should keep generic location {loc!r} with unknown format")
            self.assertIsNone(reason)
            self.assertTrue(vac.format_check_note)

        # Явный другой город без слов об удалёнке -> по-прежнему отбрасывается
        for city in ("Warszawa", "Kraków", "Polska, Gdańsk"):
            vac_city = Vacancy(
                title="Grafik komputerowy",
                company="Firma City",
                location=city,
                url="https://firmacity.pl/kariera/grafik",
                source="tavily",
                description="Szukamy grafika komputerowego. Wymagania: Photoshop, Figma.",
            )
            ok_c, reason_c = check_geography(vac_city, self.config)
            self.assertFalse(ok_c, msg=f"Should reject specific city {city!r} without remote")
            self.assertEqual(reason_c, "location_not_city_or_remote")
            self.assertFalse(vac_city.format_check_note)

    # --- Пункт 8: исправление формата даты %d/%m/%Y ---

    def test_parse_date_string_slash_format_and_old_deadline(self) -> None:
        parsed = _parse_date_string("15/03/2025")
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual((parsed.year, parsed.month, parsed.day), (2025, 3, 15))
        self.assertTrue(is_text_obviously_old("Deadline: 15/03/2025", today=self.today.date()))

    # --- Новые дизайнерские названия (graficzka/graficzki, Junior Designer/Designer) vs UX Designer ---

    def test_graficzka_and_unqualified_designer_pass_while_ux_designer_rejected(self) -> None:
        passing_cases = [
            ("Graficzka", "Tworzenie grafik do kampanii reklamowych."),
            ("Szukamy graficzki do zespołu", "Praca w Lublinie, elastyczne godziny."),
            ("Junior Designer", "Tworzenie banerów i materiałów marketingowych w Canva."),
            ("Designer", "Social media, plakaty oraz identyfikacja wizualna marki."),
        ]
        for title, desc in passing_cases:
            vac = Vacancy(
                title=title,
                company="Studio Kreacji",
                location="Lublin",
                url="https://studio.pl/kariera/1",
                source="tavily",
                description=desc,
            )
            ok, reason, _ = check_role_and_level(vac, self.config)
            self.assertTrue(ok, msg=f"Should accept '{title}' / '{desc}', rejected with {reason}")

        # Designer без графических/маркетинговых признаков -> отсеян
        v_empty_designer = Vacancy(
            title="Designer",
            company="Firma",
            location="Lublin",
            url="https://firma.pl/kariera/2",
            source="tavily",
            description="Obsługa zapytań i kontakt telefoniczny z klientami.",
        )
        ok_empty, reason_empty, _ = check_role_and_level(v_empty_designer, self.config)
        self.assertFalse(ok_empty)
        self.assertEqual(reason_empty, "not_graphic_design")

        # Исключения UX/UI, product, wnętrz остаются главнее даже при наличии Canva / banery / social media
        for bad_title in ("UX Designer", "Junior UX Designer", "Product Designer", "Designer wnętrz"):
            vac_bad = Vacancy(
                title=bad_title,
                company="Studio Bad",
                location="Lublin",
                url="https://studio.pl/kariera/bad",
                source="tavily",
                description="Banery, social media, materiały marketingowe, plakaty, identyfikacja wizualna, Canva.",
            )
            ok_bad, reason_bad, _ = check_role_and_level(vac_bad, self.config)
            self.assertFalse(ok_bad, msg=f"Should reject excluded role '{bad_title}'")
            self.assertEqual(reason_bad, "excluded_role")

    # --- Биржи фриланса (пункт 1) и склейка дублей по удалёнке/списку стран (пункт 4) ---

    def test_freelance_platforms_and_subdomains_are_rejected(self) -> None:
        freelance_urls = [
            "https://www.freelancer.com/projects/graphic-design/logo-123",
            "https://pl.freelancer.pl/projects/grafika/baner",
            "https://jobs.upwork.com/job/graphic-designer",
            "https://useme.com/pl/jobs/grafik-123",
            "https://www.fiverr.com/gigs/thumbnail-designer",
        ]
        vacs = [
            Vacancy(
                title=f"Junior Graphic Designer {idx}",
                company=f"Client {idx}",
                location="Lublin",
                url=u,
                source="jooble",
                date_iso="2026-12-20",
                date_status="updated",
                description="Photoshop, Figma, banery, social media.",
            )
            for idx, u in enumerate(freelance_urls)
        ]
        res = filter_vacancies(vacs, seen={}, config=self.config, today_utc=self.today)
        self.assertEqual(len(res.kept), 0)
        self.assertEqual(res.reason_counts["freelance_platform"], len(freelance_urls))

    def test_deduplication_merges_pixelmost_lublin_and_country_list_keeping_company_url(self) -> None:
        v_jooble = Vacancy(
            title="Graphic Designer",
            company="PIXELMOST",
            location="Lublin",
            url="https://pl.jooble.org/desc/98765",
            source="jooble",
            is_company_site=False,
            date_iso="2026-12-20",
            date_status="updated",
            salary="6000 - 7500 PLN",
            contract_type="B2B",
            description="Graphic Designer role (Photoshop, Figma).",
        )
        v_company = Vacancy(
            title="Graphic Designer",
            company="PIXELMOST Sp. z o.o.",
            location="Austria, Belgium, Bulgaria, Croatia, France, Germany, Poland, Spain",
            url="https://pixelmost.example.com/careers/graphic-designer",
            source="tavily",
            is_company_site=True,
            work_format="remote",
            date_iso=None,
            date_status="unknown",
            salary=None,
            contract_type=None,
            description="Fully remote Graphic Designer across Europe. Photoshop, Figma.",
        )
        deduped, removed = deduplicate_vacancies([v_jooble, v_company], config=self.config)
        self.assertEqual(removed, 1)
        self.assertEqual(len(deduped), 1)
        winner = deduped[0]
        self.assertEqual(winner.url, "https://pixelmost.example.com/careers/graphic-designer")
        self.assertTrue(winner.is_company_site)
        self.assertEqual(winner.location, "Lublin · удалённо")
        self.assertEqual(winner.salary, "6000 - 7500 PLN")
        self.assertEqual(winner.contract_type, "B2B")
        self.assertEqual(winner.date_iso, "2026-12-20")
        self.assertEqual(winner.date_status, "updated")

        # Две офлайн-вакансии в разных конкретных городах НЕ склеиваются
        v_wro = Vacancy(
            title="Grafik komputerowy",
            company="Drukarnia X",
            location="Lublin",
            url="https://drukarnia.pl/lublin",
            source="jooble",
            work_format="office",
            description="Praca stacjonarna w Lublinie.",
        )
        v_krk = Vacancy(
            title="Grafik komputerowy",
            company="Drukarnia X",
            location="Kraków",
            url="https://drukarnia.pl/krakow",
            source="jooble",
            work_format="office",
            description="Praca stacjonarna w Krakowie.",
        )
        deduped_cities, removed_cities = deduplicate_vacancies([v_wro, v_krk])
        self.assertEqual(removed_cities, 0)
        self.assertEqual(len(deduped_cities), 2)

    def test_pixelmost_jooble_lublin_and_company_40_countries_without_remote_merge_after_geography(self) -> None:
        forty_countries = ", ".join(
            [
                "Albania", "Algeria", "Andorra", "Argentina", "Armenia", "Australia", "Austria",
                "Azerbaijan", "Belgium", "Bosnia", "Brazil", "Bulgaria", "Canada", "Chile",
                "Colombia", "Croatia", "Cyprus", "Czech Republic", "Denmark", "Egypt", "Estonia",
                "Finland", "France", "Georgia", "Germany", "Greece", "Hungary", "Iceland",
                "India", "Ireland", "Israel", "Italy", "Japan", "Latvia", "Lithuania",
                "Luxembourg", "Malta", "Netherlands", "Norway", "Poland",
            ]
        )

        def _make_pair() -> tuple[Vacancy, Vacancy]:
            v_jooble = Vacancy(
                title="Graphic Designer",
                company="PIXELMOST",
                location="Lublin",
                url="https://pl.jooble.org/desc/98765",
                source="jooble",
                is_company_site=False,
                date_iso="2026-12-20",
                date_status="updated",
                salary="6000 - 7500 PLN",
                contract_type="B2B",
                description="Graphic Designer needed. Requirements: Photoshop, Figma.",
            )
            v_company = Vacancy(
                title="Graphic Designer",
                company="PIXELMOST",
                location=forty_countries,
                url="https://pixelmost.example.com/careers/graphic-designer",
                source="tavily",
                is_company_site=True,
                date_iso=None,
                date_status="unknown",
                salary=None,
                contract_type=None,
                description="Graphic Designer role. Requirements: Photoshop, Figma, banners, social media.",
            )
            return v_jooble, v_company

        # Порядок [Jooble, сайт компании] и обратный [сайт компании, Jooble] дают одинаковый итог
        for reverse_order in (False, True):
            v_j, v_c = _make_pair()
            pair = [v_c, v_j] if reverse_order else [v_j, v_c]
            res = filter_vacancies(pair, seen={}, config=self.config, today_utc=self.today)
            self.assertEqual(len(res.kept), 1)
            merged = res.kept[0]
            self.assertEqual(merged.url, "https://pixelmost.example.com/careers/graphic-designer")
            self.assertTrue(merged.is_company_site)
            self.assertEqual(merged.location, "Lublin")
            self.assertFalse(merged.format_check_note)
            self.assertEqual(merged.salary, "6000 - 7500 PLN")
            self.assertEqual(merged.contract_type, "B2B")
            self.assertEqual(merged.date_iso, "2026-12-20")
            self.assertEqual(res.reason_counts["duplicate"], 1)

        # Повторный запуск с сохранённым seen_hash пропускает обе копии как already_seen
        v_j2, v_c2 = _make_pair()
        res_seen = filter_vacancies(
            [v_j2, v_c2],
            seen={merged.seen_hash: "2026-12-22"},
            config=self.config,
            today_utc=self.today,
        )
        self.assertEqual(len(res_seen.kept), 0)
        self.assertEqual(res_seen.reason_counts["already_seen"], 1)

        # Если копия с сайта компании подтверждённо удалённая, а копия с Jooble — Люблин -> "Lublin · удалённо"
        v_j3, v_c3 = _make_pair()
        v_c3.description = "Fully remote Graphic Designer. Requirements: Photoshop, Figma."
        res_both = filter_vacancies([v_j3, v_c3], seen={}, config=self.config, today_utc=self.today)
        self.assertEqual(len(res_both.kept), 1)
        self.assertEqual(res_both.kept[0].url, "https://pixelmost.example.com/careers/graphic-designer")
        self.assertEqual(res_both.kept[0].location, "Lublin · удалённо")
        self.assertEqual(res_both.kept[0].work_format, "remote")

        # Копия, не прошедшая фильтр по месту (офис в Кракове), отбрасывается ДО склейки и не портит удалённую копию
        v_krk_office = Vacancy(
            title="Graphic Designer",
            company="OtherCo",
            location="Kraków",
            url="https://otherco.pl/kariera/grafik",
            source="tavily",
            is_company_site=True,
            date_iso="2026-12-20",
            date_status="published",
            description="Praca stacjonarna w biurze w Krakowie. Photoshop, Figma.",
        )
        v_pl_remote = Vacancy(
            title="Graphic Designer",
            company="OtherCo",
            location="Polska",
            url="https://pl.jooble.org/desc/55555",
            source="jooble",
            is_company_site=False,
            date_iso="2026-12-20",
            date_status="updated",
            description="Praca 100% zdalna z całej Polski. Photoshop, Figma.",
        )
        res_geo = filter_vacancies([v_krk_office, v_pl_remote], seen={}, config=self.config, today_utc=self.today)
        self.assertEqual(len(res_geo.kept), 1)
        self.assertEqual(res_geo.kept[0].url, "https://pl.jooble.org/desc/55555")
        self.assertEqual(res_geo.kept[0].location, "Polska")
        self.assertEqual(res_geo.reason_counts["location_not_city_or_remote"], 1)


if __name__ == "__main__":
    unittest.main()
