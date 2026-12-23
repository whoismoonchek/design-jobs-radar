"""Офлайн-тесты парсера страниц компаний: JSON-LD JobPosting, trafilatura, статьи/курсы/портфолио,
переход по ссылкам со страниц-списков, robots.txt, 404/410 vs 403/таймаут и лимит страниц.
"""

from __future__ import annotations

import json
import unittest
from typing import Any

import requests

from models import SourceCandidate, Vacancy
from page_parser import (
    DomainPoliteFetcher,
    crawl_company_pages,
    decode_response_html,
    is_job_board_url,
    order_wave1_candidates_round_robin,
    parse_html_page,
    verify_vacancies_before_send,
)


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        text: str = "",
        url: str = "",
        content_type: str = "text/html; charset=utf-8",
        content: bytes | None = None,
        apparent_encoding: str | None = None,
    ) -> None:
        self.status_code = status_code
        self.text = text
        self.url = url
        self.headers = {"Content-Type": content_type}
        if content is not None:
            self.content = content
        self.apparent_encoding = apparent_encoding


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
        cfg = {
            "limits": {
                "max_company_pages": 10,
                "max_pages_per_domain_wave1": 4,
                "page_concurrency": 5,
                "same_domain_delay_seconds": 0.01,
            }
        }
        _, stats = crawl_company_pages(candidates=candidates, config=cfg, fetcher=fetcher)
        self.assertEqual(stats.pages_fetched, 4)
        self.assertFalse(overlap_detected)

    # --- Пункт 2: 41 запрос по 10 ссылок -> обойдены все 41 запрос и открыты вакансии внутри "Kariera" ---

    def test_round_robin_41_queries_covers_all_queries_and_opens_kariera_vacancies(self) -> None:
        routes: dict[str, Any] = {}
        candidates: list[SourceCandidate] = []
        child_html_template = """
        <html><head><title>Junior Grafik {idx}</title><meta property="og:site_name" content="Firma {idx}"></head>
        <body><h1>Junior Grafik {idx}</h1>
        <p>Poszukujemy Junior Grafika do naszego zespołu we Wrocławiu. Wymagania: Photoshop, Figma, tworzenie banerów
        i grafik social media. Oferujemy umowę o pracę oraz szkolenia. Aplikuj i wyślij CV już dziś!</p></body></html>
        """

        # 41 запрос по 10 ссылок (= 410 кандидатов): первые ссылки первых 10 запросов — страницы Kariera с 5 вакансиями.
        for q_idx in range(41):
            q_name = f"query_{q_idx}"
            for r_idx in range(10):
                domain = f"co-{q_idx}-{r_idx}.pl"
                routes[f"https://{domain}/robots.txt"] = _FakeResponse(404)
                if r_idx == 0 and q_idx < 10:
                    url = f"https://{domain}/kariera"
                    links_html = "\n".join(
                        f'<a href="/kariera/junior-grafik-{k}">Junior Grafik {k}</a>' for k in range(5)
                    )
                    routes[url] = _FakeResponse(
                        200,
                        f"<html><head><title>Kariera</title></head><body><h1>Kariera</h1>{links_html}</body></html>",
                        url,
                    )
                    for k in range(5):
                        child_url = f"https://{domain}/kariera/junior-grafik-{k}"
                        routes[child_url] = _FakeResponse(
                            200,
                            child_html_template.format(idx=f"{q_idx}_{k}"),
                            child_url,
                        )
                else:
                    url = f"https://{domain}/oferta/grafik"
                    routes[url] = _FakeResponse(
                        200,
                        child_html_template.format(idx=f"w1_{q_idx}_{r_idx}"),
                        url,
                    )
                candidates.append(SourceCandidate(url=url, title=f"Result {q_idx}-{r_idx}", query=q_name))

        fake_session = _FakeSession(routes)
        fetcher = DomainPoliteFetcher(
            max_pages=100,
            timeout_seconds=15,
            same_domain_delay=0.0,
            session=fake_session,  # type: ignore[arg-type]
        )
        cfg = {
            "limits": {
                "max_company_pages": 100,
                "wave1_max_pages": 60,
                "wave2_min_pages": 40,
                "max_pages_per_domain_wave1": 3,
                "page_concurrency": 5,
                "same_domain_delay_seconds": 0.0,
            }
        }
        vacancies, stats = crawl_company_pages(candidates=candidates, config=cfg, fetcher=fetcher)
        self.assertEqual(stats.pages_fetched, 100)
        self.assertEqual(stats.listing_pages, 10)
        # Все 41 запросов посещены (первый результат каждого запроса обязательно открыт в первой волне)
        fetched_non_robots = [u for u in fake_session.requested_urls if not u.endswith("/robots.txt")]
        for q_idx in range(41):
            expected_first = f"https://co-{q_idx}-0.pl/" + ("kariera" if q_idx < 10 else "oferta/grafik")
            self.assertIn(expected_first, fetched_non_robots)
        # Вакансии внутри страниц "Kariera" открыты (ровно 40 во второй волне по кругу между 10 доменами)
        self.assertEqual(stats.listing_links_followed, 40)
        kariera_children = [v for v in vacancies if "/kariera/junior-grafik-" in v.url]
        self.assertEqual(len(kariera_children), 40)
        # Круговой обход между доменами: у каждого из 10 доменов открыто ровно по 4 вакансии из 5
        domains_hit = {v.url.split("/")[2] for v in kariera_children}
        self.assertEqual(len(domains_hit), 10)

    def test_unused_wave2_budget_transfers_back_to_wave1_and_domain_cap_is_3(self) -> None:
        # 5 ссылок с одного домена в первой волне -> не больше 3
        same_domain_cands = [
            SourceCandidate(url=f"https://bigco.pl/offer/{i}", query=f"q{i}") for i in range(5)
        ]
        ordered = order_wave1_candidates_round_robin(same_domain_cands, max_per_domain=3)
        self.assertEqual(len(ordered), 3)

        # 80 кандидатов без страниц Kariera (волна 2 не потратила ничего) -> остаток 40 отдаётся волне 1 (= 80 всего)
        routes: dict[str, Any] = {}
        cands: list[SourceCandidate] = []
        for i in range(80):
            url = f"https://firm{i}.pl/offer"
            routes[f"https://firm{i}.pl/robots.txt"] = _FakeResponse(404)
            routes[url] = _FakeResponse(404, "", url)
            cands.append(SourceCandidate(url=url, query=f"q{i % 10}"))
        fake_session = _FakeSession(routes)
        fetcher = DomainPoliteFetcher(max_pages=100, same_domain_delay=0.0, session=fake_session)  # type: ignore[arg-type]
        cfg = {"limits": {"max_company_pages": 100, "wave1_max_pages": 60, "wave2_min_pages": 40, "same_domain_delay_seconds": 0.0}}
        _, stats = crawl_company_pages(candidates=cands, config=cfg, fetcher=fetcher)
        self.assertEqual(stats.pages_fetched, 80)

    # --- Пункт 3: польские буквы без charset в заголовке Content-Type ---

    def test_polish_diacritics_decoded_correctly_without_header_charset(self) -> None:
        polish_html = (
            "<html><head><title>Staż Grafik Wrocław — dołącz do nas</title></head>"
            "<body><h1>Ogłoszenie: Młodszy Grafik Komputerowy (Wrocław)</h1>"
            "<p>Poszukujemy grafika z umiejętnościami Photoshop, Figma. Zakres obowiązków: banery, "
            "grafiki social media, skład DTP. Oferujemy umowę o pracę i rozwój. Aplikuj i wyślij CV!</p></body></html>"
        )
        utf8_bytes = polish_html.encode("utf-8")
        broken_latin1_text = utf8_bytes.decode("iso-8859-1")  # то, что requests вернул бы без charset

        # 1) Без charset в заголовке и без meta -> по умолчанию UTF-8 (apparent_encoding=None)
        resp_default = _FakeResponse(
            status_code=200,
            text=broken_latin1_text,
            url="https://polskafirma.pl/kariera/grafik",
            content_type="text/html",
            content=utf8_bytes,
            apparent_encoding=None,
        )
        decoded_default = decode_response_html(resp_default)
        self.assertIn("Wrocław", decoded_default)
        self.assertIn("Ogłoszenie", decoded_default)
        self.assertIn("dołącz", decoded_default)

        # 2) Через DomainPoliteFetcher с Content-Type: text/html (без charset) и meta charset=windows-1250
        cp1250_html = (
            '<html><head><meta charset="windows-1250"><title>Młodszy Grafik Wrocław</title></head>'
            "<body><h1>Młodszy Grafik Wrocław</h1>"
            "<p>Poszukujemy grafika komputerowego (Photoshop, Figma). Zakres obowiązków: plakaty, banery, "
            "materiały promocyjne. Oferujemy umowę o pracę. Aplikuj i wyślij CV!</p></body></html>"
        )
        cp1250_bytes = cp1250_html.encode("windows-1250")
        fake_session = _FakeSession(
            {
                "https://cp1250.pl/robots.txt": _FakeResponse(404),
                "https://cp1250.pl/kariera/grafik": _FakeResponse(
                    status_code=200,
                    text=cp1250_bytes.decode("iso-8859-1"),
                    url="https://cp1250.pl/kariera/grafik",
                    content_type="text/html",
                    content=cp1250_bytes,
                    apparent_encoding=None,
                ),
            }
        )
        fetcher = DomainPoliteFetcher(max_pages=5, same_domain_delay=0.0, session=fake_session)  # type: ignore[arg-type]
        res = fetcher.fetch_and_parse("https://cp1250.pl/kariera/grafik")
        assert res is not None and res.vacancy is not None
        self.assertEqual(res.vacancy.title, "Młodszy Grafik Wrocław")
        self.assertIn("obowiązków", res.vacancy.description)

    # --- Пункт 5: сайты вакансий не считаются сайтами компаний + лимит 20 в первой волне ---

    def test_job_boards_marked_non_company_and_capped_at_20_in_wave1(self) -> None:
        self.assertTrue(is_job_board_url("https://rocketjobs.pl/oferta/grafik"))
        self.assertTrue(is_job_board_url("https://wroclaw.olx.pl/d/oferta/grafik"))
        self.assertTrue(is_job_board_url("https://pl.talent.com/view?id=1"))
        self.assertTrue(is_job_board_url("https://www.glassdoor.com/job-listing/1"))
        self.assertFalse(is_job_board_url("https://studioalfa.pl/kariera/grafik"))

        html_doc = """
        <html><head><title>Grafik</title>
        <script type="application/ld+json">
        {"@type": "JobPosting", "title": "Grafik", "datePosted": "2026-12-20",
         "hiringOrganization": {"name": "Agencja"}, "description": "Photoshop, Figma"}
        </script></head><body><h1>Grafik</h1></body></html>
        """
        res_board = parse_html_page("https://wroclaw.olx.pl/oferta/grafik-1", html_doc)
        assert res_board.vacancy is not None
        self.assertFalse(res_board.vacancy.is_company_site)

        res_company = parse_html_page("https://agencja.pl/kariera/grafik", html_doc)
        assert res_company.vacancy is not None
        self.assertTrue(res_company.vacancy.is_company_site)

        # 33 кандидата с разных сайтов вакансий (11 доменов × 3) + 25 с сайтов компаний -> максимум 20 с сайтов вакансий
        boards = [
            "rocketjobs.pl", "justjoin.it", "nofluffjobs.com", "olx.pl", "gowork.pl",
            "aplikuj.pl", "praca.pl", "infopraca.pl", "careerjet.pl", "talent.com", "glassdoor.com",
        ]
        cands: list[SourceCandidate] = []
        for idx, b in enumerate(boards):
            for k in range(3):
                cands.append(SourceCandidate(url=f"https://sub.{b}/offer/{k}", query=f"qb_{idx}"))
        for i in range(25):
            cands.append(SourceCandidate(url=f"https://realcompany{i}.pl/kariera/grafik", query=f"qc_{i}"))

        ordered = order_wave1_candidates_round_robin(
            cands,
            max_per_domain=3,
            max_job_board_pages=20,
        )
        board_selected = [c for c in ordered if is_job_board_url(c.url)]
        company_selected = [c for c in ordered if not is_job_board_url(c.url)]
        self.assertEqual(len(board_selected), 20)
        self.assertEqual(len(company_selected), 25)

    # --- Пункт 2: агрегаторы без JSON-LD JobPosting и подборки по title/h1 ---

    def test_remote_rocketship_roundup_without_jsonld_rejected_and_links_not_followed(self) -> None:
        self.assertTrue(is_job_board_url("https://www.remoterocketship.com/jobs/graphic-design/poland"))
        self.assertTrue(is_job_board_url("https://himalayas.app/jobs/graphic-designer"))
        self.assertTrue(is_job_board_url("https://jobsora.com/pl/praca-grafik"))

        rr_html = """
        <html><head><title>Remote Graphic Design Jobs in Poland</title></head>
        <body>
          <h1>Remote Graphic Design Jobs in Poland</h1>
          <p>Browse 45 remote graphic design jobs in Poland. Apply now! Requirements: Photoshop, Figma. We offer remote work.</p>
          <a href="/company/foo/jobs/junior-graphic-designer">Junior Graphic Designer</a>
        </body></html>
        """
        res = parse_html_page("https://www.remoterocketship.com/jobs/graphic-design/poland", rr_html)
        self.assertEqual(res.classification, "listing")
        self.assertEqual(res.page_status, "non_vacancy")
        self.assertIsNone(res.vacancy)
        self.assertEqual(res.discovered_links, [])

        # На любом сайте (даже не в job_board_domains) title/h1 с "jobs found" / "ofert pracy" / числом вакансий -> подборка
        for heading in ("120 jobs found", "Total jobs: 35", "48 ofert pracy — Grafik", "Oferty pracy Wrocław"):
            any_site_html = f"""
            <html><head><title>{heading}</title></head>
            <body><h1>{heading}</h1>
            <p>Poszukujemy grafika, wymagania Photoshop, aplikuj i wyślij CV, oferujemy umowę o pracę.</p></body></html>
            """
            res_any = parse_html_page("https://somecompany.pl/praca/lista", any_site_html)
            self.assertEqual(res_any.classification, "listing", msg=f"Should be listing for heading '{heading}'")
            self.assertIsNone(res_any.vacancy)

        # Сайт из job_board_domains без JSON-LD, даже без заголовка-подборки -> всё равно НЕ вакансия и без перехода по ссылкам
        plain_board_html = """
        <html><head><title>Junior Graphic Designer</title></head>
        <body><h1>Junior Graphic Designer</h1>
        <p>We are looking for a Junior Graphic Designer. Requirements: Photoshop, Figma. What we offer: remote work. Apply now!</p>
        <a href="/jobs/another-graphic-designer">Another Graphic Designer</a></body></html>
        """
        res_board_no_ld = parse_html_page("https://himalayas.app/jobs/junior-graphic-designer", plain_board_html)
        self.assertEqual(res_board_no_ld.classification, "listing")
        self.assertIsNone(res_board_no_ld.vacancy)
        self.assertEqual(res_board_no_ld.discovered_links, [])

    # --- Пункт 3: проверка ссылок перед отправкой (закрытая фраза, 404/410 vs 403/таймаут/robots) ---

    def test_verify_vacancies_before_send_removes_closed_and_keeps_403_timeout_robots(self) -> None:
        robots_disallow = "User-agent: *\nDisallow: /blocked-by-robots/\n"
        closed_html = "<html><body><h1>Uwaga</h1><p>Oferta pracy nie jest już dostępna.</p></body></html>"
        alive_html = "<html><body><h1>Junior Grafik</h1><p>Aplikuj już dziś!</p></body></html>"

        fake_session = _FakeSession(
            {
                "https://closed.pl/robots.txt": _FakeResponse(404),
                "https://closed.pl/job/1": _FakeResponse(
                    200,
                    closed_html,
                    "https://closed.pl/job/1",
                    content_type="text/html",
                    content=closed_html.encode("utf-8"),
                ),
                "https://gone.pl/robots.txt": _FakeResponse(404),
                "https://gone.pl/job/2": _FakeResponse(410, "Gone", "https://gone.pl/job/2"),
                "https://waf.pl/robots.txt": _FakeResponse(404),
                "https://waf.pl/job/3": _FakeResponse(403, "Forbidden", "https://waf.pl/job/3"),
                "https://slow.pl/robots.txt": _FakeResponse(404),
                "https://slow.pl/job/4": requests.Timeout("timed out"),
                "https://robots.pl/robots.txt": _FakeResponse(200, robots_disallow, "https://robots.pl/robots.txt", "text/plain"),
                "https://ok.pl/robots.txt": _FakeResponse(404),
                "https://ok.pl/job/6": _FakeResponse(200, alive_html, "https://ok.pl/job/6", content=alive_html.encode("utf-8")),
            }
        )
        fetcher = DomainPoliteFetcher(max_pages=50, timeout_seconds=10, same_domain_delay=0.0, session=fake_session)  # type: ignore[arg-type]

        v_closed = Vacancy(title="G1", company="C1", location="Wrocław", url="https://closed.pl/job/1", source="jooble", seen_hash="a" * 64)
        v_gone = Vacancy(title="G2", company="C2", location="Wrocław", url="https://gone.pl/job/2", source="jooble", seen_hash="b" * 64)
        v_403 = Vacancy(title="G3", company="C3", location="Wrocław", url="https://waf.pl/job/3", source="jooble", seen_hash="c" * 64)
        v_timeout = Vacancy(title="G4", company="C4", location="Wrocław", url="https://slow.pl/job/4", source="jooble", seen_hash="d" * 64)
        v_robots = Vacancy(title="G5", company="C5", location="Wrocław", url="https://robots.pl/blocked-by-robots/job/5", source="jooble", seen_hash="e" * 64)
        v_ok = Vacancy(title="G6", company="C6", location="Wrocław", url="https://ok.pl/job/6", source="jooble", seen_hash="f" * 64)

        alive, closed_hashes = verify_vacancies_before_send(
            vacancies=[v_closed, v_gone, v_403, v_timeout, v_robots, v_ok],
            config={"limits": {"max_presend_checks": 50, "presend_timeout_seconds": 10, "same_domain_delay_seconds": 0.0}},
            fetcher=fetcher,
        )
        self.assertEqual([v.url for v in alive], [v_403.url, v_timeout.url, v_robots.url, v_ok.url])
        self.assertEqual(closed_hashes, {"a" * 64, "b" * 64})
        self.assertNotIn("https://robots.pl/blocked-by-robots/job/5", fake_session.requested_urls)

    # --- Пункт 8: домен компании при отсутствии названия vs пусто для агрегаторов ---

    def test_missing_company_uses_full_domain_for_company_site_and_empty_for_job_board(self) -> None:
        html_no_org = """
        <html><head><title>Grafik komputerowy</title>
        <script type="application/ld+json">
        {"@type": "JobPosting", "title": "Grafik komputerowy", "datePosted": "2026-12-20",
         "description": "Photoshop, Figma, banery."}
        </script></head><body><h1>Grafik komputerowy</h1></body></html>
        """
        res_company = parse_html_page("https://www.besta.wroc.pl/kariera/grafik", html_no_org)
        assert res_company.vacancy is not None
        self.assertTrue(res_company.vacancy.is_company_site)
        self.assertEqual(res_company.vacancy.company, "besta.wroc.pl")

        res_board = parse_html_page("https://rocketjobs.pl/oferta/grafik-1", html_no_org)
        assert res_board.vacancy is not None
        self.assertFalse(res_board.vacancy.is_company_site)
        self.assertEqual(res_board.vacancy.company, "")

    def test_singular_oferta_pracy_is_vacancy_while_plural_oferty_ofert_is_roundup(self) -> None:
        vacancy_titles = (
            "Oferta pracy Grafik komputerowy, Firma, Wrocław",
            "Oferta pracy: Junior Grafik",
        )
        for title in vacancy_titles:
            company_html = f"""
            <html><head><title>{title}</title></head>
            <body>
              <h1>{title}</h1>
              <p>Poszukujemy grafika komputerowego do naszego zespołu we Wrocławiu. Wymagania: Photoshop, Figma,
              tworzenie banerów i grafik social media. Oferujemy umowę o pracę oraz wsparcie zespołu. Aplikuj i wyślij CV!</p>
            </body></html>
            """
            res = parse_html_page("https://firma-test.pl/kariera/grafik", company_html)
            self.assertEqual(res.classification, "vacancy", msg=f"Expected vacancy for '{title}'")
            self.assertEqual(res.page_status, "ok")
            self.assertIsNotNone(res.vacancy)

            # Также проверяем страницу на сайте вакансий с JSON-LD JobPosting и тем же заголовком
            board_html = f"""
            <html><head><title>{title}</title>
            <script type="application/ld+json">
            {{"@type": "JobPosting", "title": "Grafik komputerowy", "datePosted": "2026-12-20",
              "hiringOrganization": {{"name": "Firma"}}, "description": "Photoshop, Figma, banery."}}
            </script></head><body><h1>{title}</h1></body></html>
            """
            res_board = parse_html_page("https://praca.pl/oferta/grafik-123", board_html)
            self.assertEqual(res_board.classification, "vacancy", msg=f"Expected vacancy on board for '{title}'")
            self.assertIsNotNone(res_board.vacancy)

        roundup_titles = (
            "Kariera – oferty pracy",
            "12 ofert pracy",
            "12 ofert",
        )
        for heading in roundup_titles:
            roundup_html = f"""
            <html><head><title>{heading}</title></head>
            <body>
              <h1>{heading}</h1>
              <p>Poszukujemy grafika komputerowego. Wymagania: Photoshop, Figma. Oferujemy umowę o pracę. Aplikuj i wyślij CV!</p>
            </body></html>
            """
            res_roundup = parse_html_page("https://firma-test.pl/praca/wszystkie", roundup_html)
            self.assertEqual(res_roundup.classification, "listing", msg=f"Expected listing for '{heading}'")
            self.assertIsNone(res_roundup.vacancy)


if __name__ == "__main__":
    unittest.main()
