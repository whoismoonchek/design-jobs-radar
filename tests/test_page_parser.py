"""Офлайн-тесты парсера страниц компаний: JSON-LD JobPosting, trafilatura, статьи/курсы/портфолио,
переход по ссылкам со страниц-списков, robots.txt, 404/410 vs 403/таймаут и лимит страниц.
"""

from __future__ import annotations

import json
import unittest
from typing import Any

import requests

from models import SourceCandidate
from page_parser import DomainPoliteFetcher, crawl_company_pages, parse_html_page


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        text: str = "",
        url: str = "",
        content_type: str = "text/html; charset=utf-8",
    ) -> None:
        self.status_code = status_code
        self.text = text
        self.url = url
        self.headers = {"Content-Type": content_type}


class _FakeSession:
    def __init__(self, routes: dict[str, Any]) -> None:
        self.routes = routes
        self.requested_urls: list[str] = []

    def get(self, url: str, headers: Any = None, timeout: Any = None, allow_redirects: bool = True) -> _FakeResponse:
        self.requested_urls.append(url)
        handler = self.routes.get(url)
        if handler is None:
            return _FakeResponse(status_code=404, text="Not found", url=url)
        if isinstance(handler, Exception):
            raise handler
        return handler


class TestPageParser(unittest.TestCase):
    def test_parse_jsonld_job_posting_extracts_all_fields(self) -> None:
        html_doc = """
        <!doctype html>
        <html>
        <head>
          <title>Junior Graphic Designer - PixelCraft</title>
          <script type="application/ld+json">
          {
            "@context": "https://schema.org",
            "@graph": [
              {
                "@type": "JobPosting",
                "title": "Junior Graphic Designer",
                "datePosted": "2026-12-19",
                "validThrough": "2027-01-15",
                "employmentType": "FULL_TIME",
                "jobLocationType": "TELECOMMUTE",
                "hiringOrganization": {"@type": "Organization", "name": "PixelCraft Sp. z o.o."},
                "jobLocation": {
                  "@type": "Place",
                  "address": {
                    "@type": "PostalAddress",
                    "addressLocality": "Wrocław",
                    "addressCountry": "PL"
                  }
                },
                "baseSalary": {
                  "@type": "MonetaryAmount",
                  "currency": "PLN",
                  "value": {"minValue": 5000, "maxValue": 6500, "unitText": "MONTH"}
                },
                "description": "<p>Tworzenie grafik do social media, miniatur YouTube i banerów w Photoshop i Figma.</p>"
              }
            ]
          }
          </script>
        </head>
        <body><h1>Junior Graphic Designer</h1><p>Aplikuj już dziś!</p></body>
        </html>
        """
        res = parse_html_page("https://pixelcraft.pl/kariera/junior-graphic-designer", html_doc)
        self.assertEqual(res.page_status, "ok")
        self.assertFalse(res.is_closed)
        self.assertIsNotNone(res.vacancy)
        vac = res.vacancy
        assert vac is not None
        self.assertEqual(vac.title, "Junior Graphic Designer")
        self.assertEqual(vac.company, "PixelCraft Sp. z o.o.")
        self.assertEqual(vac.date_iso, "2026-12-19")
        self.assertEqual(vac.date_status, "published")
        self.assertEqual(vac.valid_through_iso, "2027-01-15")
        self.assertEqual(vac.work_format, "remote")
        self.assertEqual(vac.salary, "5000 - 6500 PLN/month")
        self.assertIn("Wrocław", vac.location)
        self.assertTrue(vac.is_company_site)

    def test_rejects_article_course_and_portfolio_pages(self) -> None:
        article_html = """
        <html><head><title>Jak zostać grafikiem w 2026 roku</title>
        <script type="application/ld+json">{"@type": "BlogPosting", "headline": "Jak zostać grafikiem"}</script>
        </head><body><h1>Jak zostać grafikiem</h1><p>Poradnik dla początkujących...</p></body></html>
        """
        res_art = parse_html_page("https://blog.example.pl/blog/jak-zostac-grafikiem", article_html)
        self.assertEqual(res_art.page_status, "non_vacancy")
        self.assertEqual(res_art.classification, "article")
        self.assertIsNone(res_art.vacancy)

        course_html = """
        <html><head><title>Kurs grafiki komputerowej online</title></head>
        <body><h1>Kurs grafiki</h1><p>Zapisz się na kurs Photoshop i zdobądź certyfikat ukończenia! Cena kursu 999 zł.</p></body></html>
        """
        res_course = parse_html_page("https://academy.pl/kursy/grafika", course_html)
        self.assertEqual(res_course.page_status, "non_vacancy")
        self.assertEqual(res_course.classification, "course")

        portfolio_html = """
        <html><head><title>Moje portfolio - Grafik freelancer</title></head>
        <body><h1>Moje portfolio</h1><p>Zamów projekt logo i banerów. Poproś o wycenę projektu.</p></body></html>
        """
        res_port = parse_html_page("https://studio.pl/portfolio", portfolio_html)
        self.assertEqual(res_port.page_status, "non_vacancy")
        self.assertEqual(res_port.classification, "portfolio")

    def test_closed_text_detected_even_with_jsonld(self) -> None:
        closed_html = """
        <html><head>
          <title>Grafik - Oferta nieaktualna</title>
          <script type="application/ld+json">{"@type": "JobPosting", "title": "Grafik", "datePosted": "2026-12-20"}</script>
        </head><body><div class="banner">Ta oferta jest już nieaktualna. Rekrutacja zakończona.</div></body></html>
        """
        res = parse_html_page("https://firma.pl/kariera/grafik", closed_html)
        self.assertEqual(res.page_status, "closed")
        self.assertTrue(res.is_closed)
        self.assertIsNone(res.vacancy)

    def test_listing_page_not_counted_as_vacancy_and_follows_same_domain_links(self) -> None:
        listing_html = """
        <html><head><title>Kariera - Studio Alfa</title></head>
        <body>
          <h1>Kariera</h1>
          <a href="/kariera/junior-grafik-wroclaw">Junior Grafik Wrocław</a>
          <a href="https://external-site.pl/kariera/grafik">External Link</a>
          <a href="/blog/aktualnosci">Blog</a>
          <a href="/kariera/brochure.pdf">PDF</a>
        </body></html>
        """
        child_html = """
        <html><head><title>Junior Grafik Wrocław</title>
        <meta property="og:site_name" content="Studio Alfa">
        </head><body>
          <h1>Junior Grafik Wrocław</h1>
          <p>Poszukujemy Junior Grafika do naszego biura we Wrocławiu. Zakres obowiązków: banery, social media,
          miniatury YouTube. Wymagania: Photoshop, Figma, kreatywność. Oferujemy umowę o pracę i rozwój. Aplikuj i wyślij CV!</p>
        </body></html>
        """
        fake_session = _FakeSession(
            {
                "https://studioalfa.pl/robots.txt": _FakeResponse(404, "", "https://studioalfa.pl/robots.txt"),
                "https://studioalfa.pl/kariera": _FakeResponse(200, listing_html, "https://studioalfa.pl/kariera"),
                "https://studioalfa.pl/kariera/junior-grafik-wroclaw": _FakeResponse(
                    200, child_html, "https://studioalfa.pl/kariera/junior-grafik-wroclaw"
                ),
            }
        )
        fetcher = DomainPoliteFetcher(
            max_pages=10,
            timeout_seconds=15,
            same_domain_delay=0.0,
            session=fake_session,  # type: ignore[arg-type]
        )
        cfg = {"limits": {"max_company_pages": 10, "page_concurrency": 2, "same_domain_delay_seconds": 0.0}}
        vacancies, stats = crawl_company_pages(
            candidates=[SourceCandidate(url="https://studioalfa.pl/kariera", title="Kariera")],
            config=cfg,
            fetcher=fetcher,
        )
        self.assertEqual(stats.listing_pages, 1)
        self.assertEqual(stats.listing_links_followed, 1)
        self.assertEqual(len(vacancies), 1)
        self.assertEqual(vacancies[0].url, "https://studioalfa.pl/kariera/junior-grafik-wroclaw")
        self.assertEqual(vacancies[0].date_status, "unknown")
        # Внешний домен не запрашивался
        self.assertNotIn("https://external-site.pl/kariera/grafik", fake_session.requested_urls)

    def test_http_404_410_closed_while_403_and_timeout_not_closed(self) -> None:
        fake_session = _FakeSession(
            {
                "https://a.pl/robots.txt": _FakeResponse(404),
                "https://a.pl/gone-404": _FakeResponse(404, "Not found", "https://a.pl/gone-404"),
                "https://a.pl/gone-410": _FakeResponse(410, "Gone", "https://a.pl/gone-410"),
                "https://a.pl/waf-403": _FakeResponse(403, "Forbidden", "https://a.pl/waf-403"),
                "https://a.pl/slow": requests.Timeout("timed out"),
            }
        )
        fetcher = DomainPoliteFetcher(
            max_pages=10,
            timeout_seconds=15,
            same_domain_delay=0.0,
            session=fake_session,  # type: ignore[arg-type]
        )

        r404 = fetcher.fetch_and_parse("https://a.pl/gone-404")
        r410 = fetcher.fetch_and_parse("https://a.pl/gone-410")
        r403 = fetcher.fetch_and_parse("https://a.pl/waf-403")
        r_to = fetcher.fetch_and_parse("https://a.pl/slow")

        assert r404 and r410 and r403 and r_to
        self.assertTrue(r404.is_closed)
        self.assertEqual(r404.page_status, "closed")
        self.assertTrue(r410.is_closed)
        self.assertEqual(r410.page_status, "closed")
        self.assertFalse(r403.is_closed)
        self.assertEqual(r403.page_status, "blocked_or_timeout")
        self.assertFalse(r_to.is_closed)
        self.assertEqual(r_to.page_status, "blocked_or_timeout")

    def test_robots_txt_disallow_respected(self) -> None:
        robots_txt = "User-agent: *\nDisallow: /private-jobs/\n"
        fake_session = _FakeSession(
            {
                "https://corp.pl/robots.txt": _FakeResponse(200, robots_txt, "https://corp.pl/robots.txt", "text/plain"),
                "https://corp.pl/private-jobs/grafik": _FakeResponse(200, "<html>secret</html>"),
            }
        )
        fetcher = DomainPoliteFetcher(
            max_pages=10,
            timeout_seconds=15,
            same_domain_delay=0.0,
            session=fake_session,  # type: ignore[arg-type]
        )
        res = fetcher.fetch_and_parse("https://corp.pl/private-jobs/grafik")
        assert res is not None
        self.assertEqual(res.page_status, "robots_disallowed")
        self.assertFalse(res.is_closed)
        self.assertNotIn("https://corp.pl/private-jobs/grafik", fake_session.requested_urls)

    def test_max_pages_budget_strictly_enforced(self) -> None:
        routes: dict[str, Any] = {"https://limit.pl/robots.txt": _FakeResponse(404)}
        candidates: list[SourceCandidate] = []
        for i in range(10):
            url = f"https://limit.pl/job/{i}"
            routes[url] = _FakeResponse(404, "", url)
            candidates.append(SourceCandidate(url=url))

        fake_session = _FakeSession(routes)
        fetcher = DomainPoliteFetcher(
            max_pages=3,
            timeout_seconds=15,
            same_domain_delay=0.0,
            session=fake_session,  # type: ignore[arg-type]
        )
        cfg = {"limits": {"max_company_pages": 3, "page_concurrency": 3, "same_domain_delay_seconds": 0.0}}
        _, stats = crawl_company_pages(candidates=candidates, config=cfg, fetcher=fetcher)
        self.assertEqual(stats.pages_fetched, 3)

    def test_same_domain_requests_are_strictly_sequential(self) -> None:
        import threading
        import time

        active_same_domain = 0
        overlap_detected = False
        lock = threading.Lock()

        class _ConcurrencyCheckSession:
            def get(self, url: str, headers: Any = None, timeout: Any = None, allow_redirects: bool = True) -> _FakeResponse:
                nonlocal active_same_domain, overlap_detected
                if url.endswith("/robots.txt"):
                    return _FakeResponse(404, "", url)
                with lock:
                    active_same_domain += 1
                    if active_same_domain > 1:
                        overlap_detected = True
                time.sleep(0.03)
                with lock:
                    active_same_domain -= 1
                return _FakeResponse(404, "", url)

        fetcher = DomainPoliteFetcher(
            max_pages=10,
            timeout_seconds=15,
            same_domain_delay=0.01,
            session=_ConcurrencyCheckSession(),  # type: ignore[arg-type]
        )
        candidates = [SourceCandidate(url=f"https://samedomain.pl/job/{i}") for i in range(4)]
        cfg = {"limits": {"max_company_pages": 10, "page_concurrency": 5, "same_domain_delay_seconds": 0.01}}
        _, stats = crawl_company_pages(candidates=candidates, config=cfg, fetcher=fetcher)
        self.assertEqual(stats.pages_fetched, 4)
        self.assertFalse(overlap_detected)


if __name__ == "__main__":
    unittest.main()
