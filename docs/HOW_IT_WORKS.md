English | [Русский](HOW_IT_WORKS.ru.md). Back to the [guide](../README.md)

# How it works

Details for the curious. You don't need them to use the bot.

## The path of one job offer

```mermaid
flowchart LR
    A[Jooble] --> D[Quick filter]
    B[Adzuna] --> D
    C[Company websites<br/>via Tavily] --> D
    D --> E[Gemini compares<br/>it with your profile]
    E --> F[Link check]
    F --> G[Telegram]
```

1. **Too early?** If the last run was less than 48 hours ago, the bot stops. This protects from duplicates. The `force` box in GitHub Actions skips this rule.
2. **Search.** Jooble and Adzuna give ready lists. Tavily finds career pages of companies. If one source is down or has no key, the bot goes on with the others.
3. **Reading company pages.** Up to 100 pages per run, one at a time per site, respecting `robots.txt`. Freelance marketplaces, articles, courses and lists of jobs are skipped.
4. **Quick filter, without AI.** Out go closed and old offers (over 45 days), other cities without remote work, UX/UI, web, architecture and CAD roles, senior and lead positions. The bot also knows that in Polish *grafik* means both a designer and a work schedule. Copies of one job are merged, and the company's own page wins.
5. **AI comparison.** Gemini gets the remaining jobs in batches of 10 with your profile from the settings. It translates, sums up, lists the gaps and gives a score. Only 6 and higher goes on. If a model is unavailable, the bot tries the next one from `config.json`.
6. **Link check and delivery.** The links are opened once more. The best 25 jobs come as cards, the rest as one short list. If Gemini is down completely, you get a list without scores.
7. **Memory.** `data/seen.json` keeps only hashes and dates: no job titles, no company names. If sending fails, the job isn't marked as seen and comes next time.

## What each file is for

| File | Purpose |
|---|---|
| `settings.json` | Example settings: language, city, skills. Put yours here in a private copy, or into the `SETTINGS_JSON` secret |
| `cities.json` | Cities of Poland: coordinates and suburbs |
| `config.json` | Fine tuning: roles, limits, search phrases, site lists |
| `settings.py` | Finds your settings (the secret, `settings.local.json` or `settings.json`), puts them on top of `config.json` and explains typos |
| `i18n.py` | All message texts in four languages |
| `check.py` | The "Check my setup" button |
| `main.py` | Runs all steps in order |
| `sources/` | Jooble, Adzuna and Tavily |
| `page_parser.py` | Opens and reads company pages |
| `filters.py` | The quick filter and merging of copies |
| `ai.py` | Talks to Gemini |
| `telegram.py` | Builds and sends the messages |
| `storage.py`, `data/` | The memory. In a new copy of the project it starts empty |
| `tests/` | Tests that don't use any API |

Comments inside the code are in Russian.

## Schedule

GitHub starts the bot on Saturdays at 10:41 UTC. To change it, edit `cron` in `.github/workflows/jobs_radar.yml`: for example, `41 10 */3 * *` is about every three days.

GitHub can start scheduled runs late. If you need an exact time, let the free [cron-job.org](https://cron-job.org) press the run button for you through GitHub's `workflow_dispatch`. If both fire, the second run stops by itself.

## Run it on your computer

```bash
python -m venv .venv
source .venv/bin/activate               # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env                    # put your keys into .env
cp settings.json settings.local.json    # put your settings there and remove the "example" line

python check.py                         # check the keys
python main.py --force                  # a real run
python -m unittest discover -s tests    # tests, no limits spent
```

Optional: secrets `GIT_AUTHOR_NAME` and `GIT_AUTHOR_EMAIL` set the author of automatic commits, and the repository variable `GEMINI_MODEL` changes the first AI model to try.
