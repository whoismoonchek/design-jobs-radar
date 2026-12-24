"""Точка входа design-jobs-radar: связывает сбор вакансий, парсинг страниц компаний, фильтры, Gemini и Telegram.
Не зависит от дня недели, защищён от повторных запусков за 48 часов и ведёт публичные логи без секретов и названий.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from ai import DEFAULT_GEMINI_MODEL, evaluate_vacancies
from filters import filter_vacancies
from i18n import set_language, t
from models import Vacancy
from page_parser import crawl_company_pages, verify_vacancies_before_send
from settings import SettingsError, load_config
from sources.adzuna import fetch_adzuna_vacancies
from sources.jooble import fetch_jooble_vacancies
from sources.tavily import fetch_tavily_candidates
from storage import (
    DEFAULT_LAST_RUN_PATH,
    DEFAULT_MIN_HOURS_BETWEEN_RUNS,
    DEFAULT_SEEN_PATH,
    forget_previous_owner,
    get_recent_run_timestamp,
    load_seen,
    mark_seen,
    record_last_run,
    save_seen,
)
from telegram import deliver_unrated_vacancies, deliver_vacancies

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("design_jobs_radar")
for _noisy_logger in ("trafilatura", "httpx2", "httpx", "google_genai"):
    logging.getLogger(_noisy_logger).setLevel(logging.ERROR)
logging.getLogger("urllib3").setLevel(logging.WARNING)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Разбирает аргументы командной строки."""
    parser = argparse.ArgumentParser(
        description="Design Jobs Radar: fresh graphic design jobs in Poland, straight to Telegram",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Run even if the last run was less than 48 hours ago (same as FORCE_RUN=1).",
    )
    return parser.parse_args(argv)


def _prioritize_for_ai(vacancies: list[Vacancy]) -> list[Vacancy]:
    """Сортирует кандидатов перед отправкой в Gemini: сначала сайты компаний и вакансии с известной датой."""
    date_rank = {"published": 2, "updated": 1, "unknown": 0}
    return sorted(
        vacancies,
        key=lambda v: (
            1 if v.is_company_site else 0,
            date_rank.get(v.date_status, 0),
            v.date_iso or "",
            len(v.description or ""),
        ),
        reverse=True,
    )


def run_pipeline(
    config: dict[str, Any],
    force_run: bool = False,
    seen_path: Path = DEFAULT_SEEN_PATH,
    last_run_path: Path = DEFAULT_LAST_RUN_PATH,
    now_utc: datetime | None = None,
) -> int:
    """Выполняет полный цикл поиска и отправки вакансий. Возвращает код выхода процесса (0 или 1)."""
    current_utc = now_utc or datetime.now(timezone.utc)
    limits = config.get("limits") or {}
    min_hours = int(limits.get("min_hours_between_runs") or DEFAULT_MIN_HOURS_BETWEEN_RUNS)

    recent_ts = get_recent_run_timestamp(
        now_utc=current_utc,
        force_run=force_run,
        min_hours=min_hours,
        path=last_run_path,
    )
    if recent_ts is not None:
        logger.info("Last successful run was at %s (< %dh ago); skipping.", recent_ts, min_hours)
        return 0

    gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
    gemini_model = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    telegram_bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    telegram_chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
    jooble_api_key = os.getenv("JOOBLE_API_KEY", "").strip()
    adzuna_app_id = os.getenv("ADZUNA_APP_ID", "").strip()
    adzuna_app_key = os.getenv("ADZUNA_APP_KEY", "").strip()
    tavily_api_key = os.getenv("TAVILY_API_KEY", "").strip()

    missing_required = [
        name
        for name, val in (
            ("GEMINI_API_KEY", gemini_api_key),
            ("TELEGRAM_BOT_TOKEN", telegram_bot_token),
            ("TELEGRAM_CHAT_ID", telegram_chat_id),
        )
        if not val
    ]
    if missing_required:
        logger.error("Missing required environment variables: %s", ", ".join(missing_required))
        return 1

    seen = load_seen(seen_path)
    today_iso = current_utc.strftime("%Y-%m-%d")
    logger.info("Starting Design Jobs Radar (seen_hashes=%d, model=%s).", len(seen), gemini_model)

    all_vacancies: list[Vacancy] = []
    failed_sources: list[str] = []

    # 1. Jooble
    try:
        jooble_vacs, jooble_failed = fetch_jooble_vacancies(api_key=jooble_api_key, config=config)
        all_vacancies.extend(jooble_vacs)
        if jooble_failed:
            failed_sources.append("Jooble")
    except Exception as exc:
        logger.warning("Jooble crashed unexpectedly (%s); continuing.", type(exc).__name__)
        failed_sources.append("Jooble")

    # 2. Adzuna
    try:
        adzuna_vacs, adzuna_failed = fetch_adzuna_vacancies(
            app_id=adzuna_app_id,
            app_key=adzuna_app_key,
            config=config,
        )
        all_vacancies.extend(adzuna_vacs)
        if adzuna_failed:
            failed_sources.append("Adzuna")
    except Exception as exc:
        logger.warning("Adzuna crashed unexpectedly (%s); continuing.", type(exc).__name__)
        failed_sources.append("Adzuna")

    # 3. Tavily + парсинг страниц компаний
    tavily_candidates = []
    try:
        tavily_candidates, tavily_failed = fetch_tavily_candidates(api_key=tavily_api_key, config=config)
        if tavily_failed:
            failed_sources.append("Tavily")
    except Exception as exc:
        logger.warning("Tavily crashed unexpectedly (%s); continuing.", type(exc).__name__)
        failed_sources.append("Tavily")

    if tavily_candidates:
        try:
            company_vacs, _ = crawl_company_pages(candidates=tavily_candidates, config=config)
            all_vacancies.extend(company_vacs)
        except Exception as exc:
            logger.warning("Company page crawler crashed unexpectedly (%s); continuing.", type(exc).__name__)
            if "Tavily" not in failed_sources:
                failed_sources.append(t("company_sites"))

    logger.info(
        "Collection complete: total_raw=%d, failed_sources=%d.",
        len(all_vacancies),
        len(failed_sources),
    )

    # 4. Дешёвая фильтрация кодом и дедупликация (отсеянное кодом в seen.json не пишем — проверка бесплатная)
    filter_result = filter_vacancies(
        vacancies=all_vacancies,
        seen=seen,
        config=config,
        today_utc=current_utc,
    )

    # 5. Пакетная оценка через Gemini
    suitable_vacancies: list[Vacancy] = []
    ai_failed = False
    deferred_count = 0

    if filter_result.kept:
        prioritized = _prioritize_for_ai(filter_result.kept)
        ai_result = evaluate_vacancies(
            vacancies=prioritized,
            api_key=gemini_api_key,
            model=gemini_model,
            config=config,
        )
        ai_failed = ai_result.failed
        deferred_count = int(getattr(ai_result, "unevaluated_count", 0) or 0)
        suitable_vacancies = ai_result.suitable

        # В seen записываем только вакансии, которые Gemini реально оценил и окончательно отклонил.
        if ai_result.rejected_hashes:
            added_ai_rejected = mark_seen(seen, ai_result.rejected_hashes, first_seen_date=today_iso)
            if added_ai_rejected:
                save_seen(seen, seen_path)

        all_unavailable = bool(getattr(ai_result, "all_models_unavailable", False)) or (
            ai_failed and ai_result.evaluated_count == 0 and not suitable_vacancies
        )
        if all_unavailable:
            logger.error(
                "All Gemini models unavailable; sending unrated list (up to 30) without writing seen.json or last_run.txt."
            )
            max_unrated = max(1, int(limits.get("max_unrated_list_items") or 30))
            live_unrated, closed_unrated_hashes = verify_vacancies_before_send(
                vacancies=prioritized[:max_unrated],
                config=config,
            )
            if closed_unrated_hashes and mark_seen(seen, closed_unrated_hashes, first_seen_date=today_iso):
                save_seen(seen, seen_path)
            deliver_unrated_vacancies(
                vacancies=live_unrated + prioritized[max_unrated:],
                bot_token=telegram_bot_token,
                chat_id=telegram_chat_id,
                config=config,
                failed_sources=failed_sources,
            )
            return 1

    # 5.5 Повторная проверка ссылок перед отправкой в Telegram (404/410 и фразы закрытия убираются и пишутся в seen)
    if suitable_vacancies:
        suitable_vacancies, closed_before_send = verify_vacancies_before_send(
            vacancies=suitable_vacancies,
            config=config,
        )
        if closed_before_send and mark_seen(seen, closed_before_send, first_seen_date=today_iso):
            save_seen(seen, seen_path)

    # 6. Отправка в Telegram с записью в seen строго после успешной отправки каждой карточки/группы
    def _on_vacancies_sent(sent_batch: list[Vacancy]) -> None:
        hashes = [v.seen_hash for v in sent_batch if v.seen_hash]
        if hashes and mark_seen(seen, hashes, first_seen_date=today_iso):
            save_seen(seen, seen_path)

    delivery = deliver_vacancies(
        vacancies=suitable_vacancies,
        bot_token=telegram_bot_token,
        chat_id=telegram_chat_id,
        config=config,
        failed_sources=failed_sources,
        deferred_count=deferred_count,
        on_sent=_on_vacancies_sent,
    )

    if not delivery.all_succeeded:
        logger.error("Telegram delivery did not fully succeed; unsent vacancies remain unseen.")
        return 1

    if ai_failed:
        logger.warning(
            "Run partially completed (Gemini evaluated part, deferred=%d); last_run.txt not updated.",
            deferred_count,
        )
        return 1

    ts = record_last_run(published_at=current_utc, path=last_run_path)
    logger.info("Design Jobs Radar finished successfully (last_run=%s, total_seen=%d).", ts, len(seen))
    return 0


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(argv)
    load_dotenv(BASE_DIR / ".env")

    if not CONFIG_PATH.exists():
        logger.error("Config file not found: %s", CONFIG_PATH.name)
        sys.exit(1)

    try:
        config = load_config(CONFIG_PATH)
    except SettingsError as exc:
        logger.error("%s", exc)
        sys.exit(1)
    set_language(config.get("language"))

    if forget_previous_owner(os.getenv("GITHUB_REPOSITORY", "")):
        logger.info("This is a fresh copy of the project: starting with an empty memory.")

    force_run = args.force or os.getenv("FORCE_RUN", "").strip() == "1"
    exit_code = run_pipeline(config=config, force_run=force_run)
    if exit_code != 0:
        sys.exit(exit_code)


if __name__ == "__main__":
    main()
