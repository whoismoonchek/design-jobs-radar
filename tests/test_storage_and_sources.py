"""Офлайн-тесты хранилища (data/seen.json без названий компаний, 48-часовая защита),
очистки секретов в логах и парсеров источников Jooble, Adzuna и Tavily.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from models import Vacancy, sanitize_log_text
from sources import strip_html
from sources.adzuna import fetch_adzuna_vacancies, parse_adzuna_job
from sources.jooble import fetch_jooble_vacancies, parse_jooble_job
from sources.tavily import fetch_tavily_candidates
from settings import load_config
from storage import (
    assign_vacancy_identity,
    get_recent_run_timestamp,
    load_seen,
    mark_seen,
    record_last_run,
    save_seen,
)


class _MockHTTPResponse:
    def __init__(self, status_code: int, payload: Any) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> Any:
        return self._payload


class _MockSession:
    def __init__(self, payload: Any, status_code: int = 200) -> None:
        self.payload = payload
        self.status_code = status_code
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, json: Any = None, headers: Any = None, timeout: Any = None) -> _MockHTTPResponse:
        self.calls.append({"method": "POST", "url": url, "json": json, "headers": headers, "timeout": timeout})
        return _MockHTTPResponse(self.status_code, self.payload)

    def get(self, url: str, params: Any = None, headers: Any = None, timeout: Any = None) -> _MockHTTPResponse:
        self.calls.append({"method": "GET", "url": url, "params": params, "headers": headers, "timeout": timeout})
        return _MockHTTPResponse(self.status_code, self.payload)


class TestStorageAndSources(unittest.TestCase):
    def test_seen_json_contains_only_sha256_hashes_and_dates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            seen_path = Path(tmp) / "seen.json"
            vac = Vacancy(
                title="Grafik komputerowy",
                company="Secret Company Name Sp. z o.o.",
                location="Lublin",
                url="https://secretcompany.pl/job/1",
                source="tavily",
            )
            assign_vacancy_identity(vac)

            seen: dict[str, str] = {}
            added = mark_seen(seen, [vac.seen_hash, "not-a-valid-hash"], first_seen_date="2026-12-22")
            self.assertEqual(added, 1)
            save_seen(seen, seen_path)

            raw_text = seen_path.read_text(encoding="utf-8")
            self.assertNotIn("Secret Company", raw_text)
            self.assertNotIn("Grafik", raw_text)
            self.assertNotIn("secretcompany.pl", raw_text)

            reloaded = load_seen(seen_path)
            self.assertEqual(reloaded, {vac.seen_hash: "2026-12-22"})

            # Повторная запись не перезаписывает дату первого обнаружения
            added_again = mark_seen(reloaded, [vac.seen_hash], first_seen_date="2026-12-29")
            self.assertEqual(added_again, 0)
            self.assertEqual(reloaded[vac.seen_hash], "2026-12-22")

    def test_48h_duplicate_run_guard_and_force_bypass(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            guard_path = Path(tmp) / "last_run.txt"
            t0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc)
            record_last_run(published_at=t0, path=guard_path)

            # Через 20 часов (< 48ч) — блокируется
            t_20h = t0 + timedelta(hours=20)
            self.assertIsNotNone(get_recent_run_timestamp(t_20h, force_run=False, min_hours=48, path=guard_path))

            # Через 20 часов с force=True — разрешается
            self.assertIsNone(get_recent_run_timestamp(t_20h, force_run=True, min_hours=48, path=guard_path))

            # Через 49 часов (> 48ч) — разрешается
            t_49h = t0 + timedelta(hours=49)
            self.assertIsNone(get_recent_run_timestamp(t_49h, force_run=False, min_hours=48, path=guard_path))

    def test_sanitize_log_text_strips_all_secret_patterns(self) -> None:
        raw = (
            "Failed https://pl.jooble.org/api/SECRET_JOOBLE_KEY "
            "and https://api.adzuna.com/v1/api/jobs/pl/search/1?app_id=ID123&app_key=KEY456 "
            "and https://api.telegram.org/bot9999:AAABBBCCC/sendMessage "
            "with Authorization: Bearer tvly-SUPERSECRET123"
        )
        cleaned = sanitize_log_text(raw)
        self.assertNotIn("SECRET_JOOBLE_KEY", cleaned)
        self.assertNotIn("ID123", cleaned)
        self.assertNotIn("KEY456", cleaned)
        self.assertNotIn("9999:AAABBBCCC", cleaned)
        self.assertNotIn("tvly-SUPERSECRET123", cleaned)

    def test_jooble_marks_updated_not_published_and_handles_missing_key(self) -> None:
        cfg = {
            "sources": {
                "jooble": {
                    "enabled": True,
                    "domain": "pl.jooble.org",
                    "results_per_page": 20,
                    "queries": [{"keywords": "grafik", "location": "Lublin", "radius": "25"}],
                }
            }
        }
        vacs_empty, failed = fetch_jooble_vacancies(api_key="", config=cfg)
        self.assertEqual(vacs_empty, [])
        self.assertFalse(failed)

        mock_sess = _MockSession(
            {
                "totalCount": 1,
                "jobs": [
                    {
                        "title": "<b>Junior Grafik</b>",
                        "company": "Firma PL",
                        "location": "Lublin",
                        "snippet": "Photoshop &amp; Figma",
                        "salary": "5000 PLN",
                        "type": "Full-time",
                        "link": "https://pl.jooble.org/desc/1",
                        "updated": "2026-12-20T09:15:00Z",
                    }
                ],
            }
        )
        vacs, failed2 = fetch_jooble_vacancies(
            api_key="test-key",
            config=cfg,
            session=mock_sess,  # type: ignore[arg-type]
            delay_seconds=0.0,
        )
        self.assertFalse(failed2)
        self.assertEqual(len(vacs), 1)
        self.assertEqual(vacs[0].date_status, "updated")
        self.assertEqual(vacs[0].date_iso, "2026-12-20")
        self.assertEqual(vacs[0].title, "Junior Grafik")
        self.assertEqual(mock_sess.calls[0]["url"], "https://pl.jooble.org/api/test-key")
        self.assertEqual(mock_sess.calls[0]["json"]["radius"], "25")

    def test_adzuna_uses_pl_sort_date_45d_and_ignores_predicted_salary(self) -> None:
        predicted_job = parse_adzuna_job(
            {
                "title": "Grafik komputerowy",
                "company": {"display_name": "Studio X"},
                "location": {"display_name": "Lublin"},
                "description": "Praca z Photoshop i Figma",
                "created": "2026-12-19T12:00:00Z",
                "redirect_url": "https://www.adzuna.pl/land/ad/1",
                "salary_min": 6000,
                "salary_max": 8000,
                "salary_is_predicted": "1",
            }
        )
        assert predicted_job is not None
        self.assertIsNone(predicted_job.salary)
        self.assertEqual(predicted_job.date_status, "published")

        cfg = {
            "sources": {
                "adzuna": {
                    "enabled": True,
                    "country": "pl",
                    "sort_by": "date",
                    "max_days_old": 45,
                    "results_per_page": 50,
                    "queries": [{"what": "grafik", "where": "Lublin", "distance": 25}],
                }
            }
        }
        mock_sess = _MockSession({"results": []})
        fetch_adzuna_vacancies(
            app_id="aid",
            app_key="akey",
            config=cfg,
            session=mock_sess,  # type: ignore[arg-type]
            delay_seconds=0.0,
        )
        self.assertEqual(mock_sess.calls[0]["url"], "https://api.adzuna.com/v1/api/jobs/pl/search/1")
        params = mock_sess.calls[0]["params"]
        self.assertEqual(params["sort_by"], "date")
        self.assertEqual(params["max_days_old"], 45)
        self.assertEqual(params["where"], "Lublin")
        self.assertEqual(params["distance"], 25)

    def test_tavily_runs_all_queries_up_to_cap_and_excludes_domains(self) -> None:
        cfg = {
            "limits": {"max_tavily_requests": 2},
            "sources": {
                "tavily": {
                    "enabled": True,
                    "search_depth": "basic",
                    "topic": "general",
                    "country": "poland",
                    "max_results": 5,
                    "exclude_domains": ["linkedin.com", "pracuj.pl", "indeed.com", "facebook.com"],
                    "queries": ["q1", "q2", "q3_over_cap"],
                }
            },
        }
        mock_sess = _MockSession(
            {
                "results": [
                    {"title": "Good", "url": "https://firma.pl/kariera/grafik", "content": "Oferta"},
                    {"title": "Blocked", "url": "https://pl.linkedin.com/jobs/123", "content": "LI"},
                    {"title": "Blocked2", "url": "https://www.pracuj.pl/praca/123", "content": "Pracuj"},
                ]
            }
        )
        candidates, failed = fetch_tavily_candidates(
            api_key="tvly-test",
            config=cfg,
            session=mock_sess,  # type: ignore[arg-type]
            delay_seconds=0.0,
        )
        self.assertFalse(failed)
        self.assertEqual(len(mock_sess.calls), 2)  # жёсткий лимит 2
        self.assertEqual(mock_sess.calls[0]["headers"]["Authorization"], "Bearer tvly-test")
        self.assertEqual(mock_sess.calls[0]["json"]["search_depth"], "basic")
        self.assertEqual(mock_sess.calls[0]["json"]["country"], "poland")
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0].url, "https://firma.pl/kariera/grafik")

    def test_config_tavily_excludes_jooble_and_adzuna_and_strip_html_unescapes_first(self) -> None:
        config = load_config(settings_path=Path(__file__).parent / "fixtures" / "settings.json")
        excl = config["sources"]["tavily"]["exclude_domains"]
        freelance = config["sources"]["freelance_domains"]
        self.assertIn("jooble.org", excl)
        self.assertIn("adzuna.pl", excl)
        self.assertIn("freelancer.com", freelance)
        self.assertIn("upwork.com", freelance)

        mock_sess = _MockSession(
            {
                "results": [
                    {"title": "Jooble", "url": "https://pl.jooble.org/desc/123", "content": "x"},
                    {"title": "Adzuna", "url": "https://www.adzuna.pl/details/123", "content": "x"},
                    {"title": "Freelancer", "url": "https://www.freelancer.com/projects/design", "content": "x"},
                    {"title": "Company", "url": "https://studio.pl/kariera/grafik", "content": "x"},
                ]
            }
        )
        small_cfg = {
            "limits": {"max_tavily_requests": 1},
            "sources": {
                "freelance_domains": freelance,
                "tavily": {
                    "enabled": True,
                    "search_depth": "basic",
                    "topic": "general",
                    "country": "poland",
                    "max_results": 5,
                    "exclude_domains": excl,
                    "queries": ["kariera grafik Lublin"],
                },
            },
        }
        cands, failed = fetch_tavily_candidates(
            api_key="tvly-test",
            config=small_cfg,
            session=mock_sess,  # type: ignore[arg-type]
            delay_seconds=0.0,
        )
        self.assertFalse(failed)
        self.assertIn("freelancer.com", mock_sess.calls[0]["json"]["exclude_domains"])
        self.assertEqual([c.url for c in cands], ["https://studio.pl/kariera/grafik"])

        # Пункт 8: strip_html сначала декодирует HTML-сущности, потом удаляет теги
        raw_encoded = "&lt;p&gt;Opis &amp; &lt;b&gt;Photoshop&lt;/b&gt;&lt;/p&gt;&lt;script&gt;alert(1)&lt;/script&gt;"
        self.assertEqual(strip_html(raw_encoded), "Opis & Photoshop")


if __name__ == "__main__":
    unittest.main()
