![design-jobs-radar](docs/images/banner.webp)

[English](README.md) | Русский

**design-jobs-radar раз в неделю ищет вакансии графического дизайнера в Польше и присылает подходящие в Telegram.** Он проверяет сайты вакансий и сайты самих компаний, убирает старое и неподходящее, сравнивает остальное с твоими навыками и говорит, чего не хватает.

Он сделан для тех, кто начинает: стажировки, junior и вакансии, где просят максимум пару лет опыта.

<img src="docs/images/example-ru.png" width="420" alt="Пример сообщения: должность, компания, город, зарплата, требования, чего не хватает и оценка">

*Пример с вымышленной вакансией.*

## Что умеет

- **Ищет не на одном сайте.** Поисковики вакансий и страницы карьеры самих компаний.
- **Присылает свежее.** Объявления старше 45 дней отсеиваются, а ссылки проверяются перед отправкой.
- **Сравнивает вакансию с тобой.** В карточке есть оценка и честный список пробелов.
- **Не повторяется.** Помнит, какие вакансии уже присылал.
- **Говорит на твоём языке.** Русский, украинский, польский или английский, на каком бы языке ни была вакансия.

## Как начать

Программировать не нужно, всё делается в браузере. Понадобятся аккаунт GitHub и Telegram.

**1. Сделай свою копию.** Нажми [Use this template](https://github.com/whoismoonchek/design-jobs-radar/generate), придумай название и выбери **Private**, если не хочешь показывать свои настройки.

**2. Создай бота в Telegram.** Открой [@BotFather](https://t.me/BotFather), отправь `/newbot` и ответь на вопросы. В конце придёт длинный **токен**. Потом открой своего бота и нажми **Start**, иначе он не сможет тебе писать.

**3. Узнай номер чата.** Напиши своему боту что угодно, затем открой в браузере этот адрес, подставив токен вместо `TOKEN`:

`https://api.telegram.org/botTOKEN/getUpdates`

Найди `"chat":{"id":123456789`. Это число и есть **ID чата**.

**4. Получи два бесплатных ключа.**

- **Gemini** на [aistudio.google.com/apikey](https://aistudio.google.com/apikey): ИИ, который читает вакансии и сравнивает их с тобой.
- **Tavily** на [app.tavily.com](https://app.tavily.com): ищет вакансии на сайтах компаний. Бесплатного плана хватает на запуск раз в неделю.

**5. Добавь ключи в свою копию.** Открой **Settings → Secrets and variables → Actions → New repository secret** и создай:

| Название | Что вставить |
|---|---|
| `TELEGRAM_BOT_TOKEN` | токен из шага 2 |
| `TELEGRAM_CHAT_ID` | число из шага 3 |
| `GEMINI_API_KEY` | ключ Gemini из шага 4 |
| `TAVILY_API_KEY` | ключ Tavily из шага 4 |

Храни ключи только здесь. Не вставляй их в файлы и чаты.

**6. Расскажи боту о себе.** Скопируй этот пример в любой текстовый редактор и поменяй под себя:

```json
{
  "language": "ru",

  "city": "Warszawa",
  "radius_km": 25,
  "nearby_towns": ["Grodzisk Mazowiecki"],

  "max_experience_years": 2,

  "skills": ["Photoshop", "Illustrator", "графика для соцсетей"],
  "skills_i_dont_have": ["InDesign"],
  "experience": "1 год фриланса",
  "my_languages": { "polish": "B2", "english": "B1" }
}
```

Потом сохрани его одним из двух способов:

- **Если копия Private:** открой в ней `settings.json`, нажми карандаш ✏️, замени всё своим текстом и нажми **Commit changes**.
- **Если копия Public:** добавь ещё один секрет, как в шаге 5. Название: `SETTINGS_JSON`, значение: весь твой текст. Секреты никто не видит, а `settings.json` не трогай.

### Проверка и запуск

1. Открой **Actions → Check my setup → Run workflow**. В Telegram придёт приветствие, а на странице запуска будет видно, что работает и что поправить.
2. Открой **Actions → Design Jobs Radar → Run workflow**, это первый настоящий запуск. Дальше он запускается сам каждую субботу.

### Добавь сайты вакансий

Tavily ищет вакансии на сайтах компаний, для начала его хватит. Эти два поисковика добавят объявления с сайтов вакансий. Их ключи добавляются так же, как в шаге 5.

| Источник | Название секрета | Где взять ключ |
|---|---|---|
| Adzuna | `ADZUNA_APP_ID` и `ADZUNA_APP_KEY` | [developer.adzuna.com](https://developer.adzuna.com) |
| Jooble | `JOOBLE_API_KEY` | [pl.jooble.org/api/about](https://pl.jooble.org/api/about), именно эта польская страница: у каждой страны свой ключ |

## Настрой под себя

Твои настройки из шага 6:

| Настройка | Что значит |
|---|---|
| `language` | Язык сообщений: `ru`, `uk`, `pl` или `en` |
| `city` | Твой город в Польше. Здесь подходят офис, гибрид и удалёнка, из остальной Польши — только удалёнка |
| `radius_km` | Как далеко от города ты готов ездить |
| `nearby_towns` | Ещё городки рядом, которые подходят. Пригороды больших городов бот уже знает |
| `max_experience_years` | Вакансии, где просят больше лет опыта, бот пропустит |
| `skills`, `skills_i_dont_have`, `experience`, `my_languages` | С чем сравнивать вакансии. Можно писать на любом языке |

Поисковые фразы, лимиты и списки сайтов лежат в `config.json`. Его можно не трогать.

## Приватность

- Город, навыки и опыт лежат в секрете GitHub или в твоей закрытой копии. В этом репозитории только пример.
- Бот помнит вакансии в виде шифра и даты: без названий и компаний.
- Чтобы сравнить вакансии с тобой, бот отправляет настройки из шага 6 в Google Gemini. Поисковики вакансий получают только город, радиус и общие фразы вроде «junior graphic designer». Имя, почту и телефон в настройки не пиши, они не нужны.

## Если что-то не так

**В Telegram ничего не пришло**

Запусти **Check my setup**. Он назовёт ключ, который нужно поправить.

**Запуск красный ❌**

Открой его и прочитай последние строки. Частая причина — закончился дневной лимит Gemini: попробуй завтра.

**Бот запускается позже расписания**

GitHub может задерживать запуски, когда перегружен. Как настроить точное время, написано в разделе [Расписание](docs/HOW_IT_WORKS.ru.md#расписание).

**Нужно поменять настройки в секрете**

GitHub не показывает сохранённые секреты. Держи свой текст в файле у себя, поправь его и вставь заново.

**Приходит мало вакансий**

Добавь сайты вакансий из таблицы выше, увеличь `radius_km` или допиши `nearby_towns`. А ещё бывают просто тихие недели.

**Можно искать не в Польше или вакансии UX?**

Пока нет. Поиск и фильтры сделаны под графический дизайн в Польше.

Интересно, что происходит внутри? Читай [Как это работает](docs/HOW_IT_WORKS.ru.md).

## Кто это сделал

Я [whoismoonchek](https://github.com/whoismoonchek), графический дизайнер. Сделал этого бота с помощью ИИ для себя, а потом переделал так, чтобы им мог пользоваться каждый.

## Другие мои инструменты

Небольшие бесплатные инструменты для дизайнеров. Все они есть в [моём профиле](https://github.com/whoismoonchek).

| | Проект | Что делает |
|---|---|---|
| <img src="https://raw.githubusercontent.com/whoismoonchek/whoismoonchek/main/assets/icons/design-jobs-radar.png" width="40" alt=""> | **[design-jobs-radar](https://github.com/whoismoonchek/design-jobs-radar/blob/main/README.ru.md)** | Telegram-бот: ищет свежие вакансии графического дизайнера в Польше и сравнивает их с твоими навыками |
| <img src="https://raw.githubusercontent.com/whoismoonchek/whoismoonchek/main/assets/icons/design-trends-radar.png" width="40" alt=""> | **[design-trends-radar](https://github.com/whoismoonchek/design-trends-radar/blob/main/README.ru.md)** | Telegram-бот: собирает главное за неделю в дизайне |
| <img src="https://raw.githubusercontent.com/whoismoonchek/whoismoonchek/main/assets/icons/design-channel-finder.png" width="40" alt=""> | **[design-channel-finder](https://github.com/whoismoonchek/design-channel-finder/blob/main/README.ru.md)** | Программа для Windows: находит YouTube-каналы, которым может пригодиться дизайнер, и их рабочую почту |
| <img src="https://raw.githubusercontent.com/whoismoonchek/whoismoonchek/main/assets/icons/clienttime.png" width="40" alt=""> | **[clienttime](https://github.com/whoismoonchek/clienttime/blob/main/README.ru.md)** | Программа для Windows: показывает, сколько времени у каждого клиента |
| <img src="https://raw.githubusercontent.com/whoismoonchek/whoismoonchek/main/assets/icons/chat-folders-for-gemini.png" width="40" alt=""> | **[chat-folders-for-gemini](https://github.com/whoismoonchek/chat-folders-for-gemini/blob/main/README.ru.md)** | Расширение для Firefox: папки для чатов Gemini |

[Лицензия MIT](LICENSE)
