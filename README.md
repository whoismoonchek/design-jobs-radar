![Design Jobs Radar](docs/images/banner.png)

English | [Русский](README.ru.md)

**Design Jobs Radar looks for graphic design jobs in Poland once a week and sends the good ones to your Telegram.** It checks job sites and company websites, removes old and unsuitable offers, compares the rest with your skills and tells you what you're missing.

It's made for people starting out: internships, junior roles and jobs that ask for a couple of years of experience at most.

<img src="docs/images/example-en.png" width="420" alt="Example message: job title, company, city, salary, requirements, what you're missing and a match score">

*An example with a made-up job.*

## What it does for you

- **Searches wider than one site.** Job search engines and the career pages of companies themselves.
- **Shows fresh offers.** Offers older than 45 days are dropped, and links are checked before sending.
- **Compares jobs with you.** Each card has a score and an honest list of gaps.
- **Doesn't repeat itself.** It remembers the jobs it has already sent you.
- **Speaks your language.** English, Polish, Ukrainian or Russian, whatever language the offer is in.

## Start in 6 steps

No coding: everything happens in the browser. You need a GitHub account and Telegram.

**1. Make your own copy.** Press [Use this template](https://github.com/whoismoonchek/design-jobs-radar/generate), give the copy any name and choose **Private** if you don't want others to see your settings.

**2. Create your Telegram bot.** Open [@BotFather](https://t.me/BotFather), send `/newbot` and answer the questions. You get a long **token**. Then open your new bot and press **Start**, otherwise it can't write to you.

**3. Find your chat number.** Send your bot any message, then open this address in the browser with your token in place of `TOKEN`:

`https://api.telegram.org/botTOKEN/getUpdates`

Look for `"chat":{"id":123456789`. That number is your **chat ID**.

**4. Get two free keys.**

- **Gemini** at [aistudio.google.com/apikey](https://aistudio.google.com/apikey): the AI that reads job offers and compares them with you.
- **Tavily** at [app.tavily.com](https://app.tavily.com): searches for jobs on company websites. The free plan is enough for weekly runs.

**5. Add the keys to your copy.** Go to **Settings → Secrets and variables → Actions → New repository secret** and add:

| Name | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | the token from step 2 |
| `TELEGRAM_CHAT_ID` | the number from step 3 |
| `GEMINI_API_KEY` | the Gemini key from step 4 |
| `TAVILY_API_KEY` | the Tavily key from step 4 |

Keep keys only here. Never paste them into files or chats.

**6. Tell the bot about yourself.** Open `settings.json` in your copy, press the pencil ✏️, replace everything with this example, change it to fit you and press **Commit changes**:

```json
{
  "language": "en",

  "city": "Warszawa",
  "radius_km": 25,
  "nearby_towns": ["Pruszków", "Piaseczno"],

  "max_experience_years": 2,

  "skills": ["Photoshop", "Illustrator", "social media graphics"],
  "skills_i_dont_have": ["InDesign"],
  "experience": "1 year of freelance",
  "my_languages": { "polish": "B2", "english": "B1" }
}
```

### Check and run

1. Open **Actions → Check my setup → Run workflow**. You get a hello message in Telegram, and the run page shows what works and what to fix.
2. Open **Actions → Design Jobs Radar → Run workflow** for the first real run. After that it runs by itself every Saturday.

### Add job sites

Tavily finds jobs on company websites and is enough to start. These two search engines add offers from job sites. Add their keys the same way as in step 5.

| Source | Secret name | Where to get the key |
|---|---|---|
| Adzuna | `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` | [developer.adzuna.com](https://developer.adzuna.com) |
| Jooble | `JOOBLE_API_KEY` | [pl.jooble.org/api/about](https://pl.jooble.org/api/about), use this Polish page: keys differ by country |

## Make it yours

Everything personal is in `settings.json`:

| Setting | What it means |
|---|---|
| `language` | Language of the messages: `en`, `pl`, `uk` or `ru` |
| `city` | Your city in Poland. Here you get office, hybrid and remote jobs, from the rest of Poland only remote ones |
| `radius_km` | How far from the city you're ready to travel |
| `nearby_towns` | Towns around you to include. Some offers give only a town name, and this list helps not to miss them |
| `max_experience_years` | Offers asking for more years than this are skipped |
| `skills`, `skills_i_dont_have`, `experience`, `my_languages` | What each job is compared with. Write in any language |

Search phrases, limits and site lists are in `config.json`. You can leave it alone.

## If something goes wrong

**Nothing came to Telegram**

Run **Check my setup**. It names the exact key that needs fixing.

**The run is red ❌**

Open it and read the last lines. One common reason is the daily Gemini limit: try again tomorrow.

**The bot starts later than planned**

GitHub can delay scheduled runs when it's busy. For an exact time see [Schedule](docs/HOW_IT_WORKS.md#schedule).

**Too few jobs**

Add the job sites from the table above, a bigger `radius_km` or more `nearby_towns`. Quiet weeks also happen.

**Can I use it outside Poland or for UX jobs?**

Not yet. The search and filters are built for graphic design jobs in Poland.

Curious what happens inside? Read [How it works](docs/HOW_IT_WORKS.md).

## Part of Design Radar

[Design Radar](https://github.com/whoismoonchek/design-radar) is a small family of Telegram bots for designers. They are set up the same way, so after one you already know the others.

Next one to try: [Design Trends Radar](https://github.com/whoismoonchek/design-trends-radar). It sums up the design week and helps you talk about it at an interview. You can use the same Telegram bot for both. Make a separate Gemini key in a new Google AI Studio project, so they don't share one daily limit.

## License

[MIT](LICENSE): use it, change it, share it.
