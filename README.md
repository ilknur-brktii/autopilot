# Autopilot

Config-driven automations for the boring, repetitive stuff. Describe a job in a few lines of YAML: where the data comes from, how to filter it, and where the result should go. Autopilot fetches it, remembers what it has already seen, and only tells you about what is new or changed.

Runs anywhere Python runs, and for free on a schedule with GitHub Actions. No server, no computer left on.

```mermaid
flowchart LR
  S["Source<br/>html · rss · http_json · csv"] --> T["Transforms<br/>parse_number · filter · sort · dedupe"]
  T --> D{"diff<br/>new or changed?"}
  D <--> DB[("state.db<br/>what was seen")]
  D --> K["Sinks<br/>Telegram · Email · Google Sheets · CSV · JSON"]
```

## What people use it for

- **Price drop alerts.** Watch product pages and get a Telegram message when a price falls below your target.
- **Job and lead alerts.** Follow RSS feeds or listing pages and get pinged only for new posts that match your keywords.
- **Daily reports.** Pull numbers from an API every morning, append them to a Google Sheet and email a summary.
- **Competitor monitoring.** Track a competitor's catalogue and log every new product or price change to a spreadsheet.

## Quick start

```bash
git clone https://github.com/ilknur-brktii/autopilot.git
cd autopilot
pip install .
autopilot run examples/price-watch.yml --dry-run
```

`--dry-run` fetches and processes everything but prints the messages instead of sending them, and does not touch the saved state. Perfect for tuning selectors and templates.

## A job in 20 lines

```yaml
jobs:
  - name: book-price-watch
    source:
      type: html
      url: https://books.toscrape.com/catalogue/category/books/travel_2/index.html
      items: article.product_pod          # one item per matching element
      fields:
        title: h3 a@title                 # selector@attribute
        price: .price_color               # selector -> text
        link: h3 a@href
    transforms:
      - {type: parse_number, fields: [price]}        # "£45.17" -> 45.17, "1.299,90 TL" -> 1299.9
      - {type: diff, key: link, watch: [price]}      # only new items or price changes
    sinks:
      - type: telegram
        token: ${TELEGRAM_BOT_TOKEN}
        chat_id: ${TELEGRAM_CHAT_ID}
        template: "{title}: {previous_price} -> {price}\n{link}"
```

Secrets never live in the file. `${NAME}` is read from the environment, and `${NAME:-default}` provides a fallback. Values read this way are redacted from logs, error messages and the run history. Because `${...}` is reserved for environment variables, write `{price} USD` rather than `${price}` in templates.

## Building blocks

| Type | Name | What it does |
|---|---|---|
| source | `html` | CSS selectors over a web page. `selector@attr` reads attributes. Relative links become absolute. |
| source | `rss` | RSS 2.0 and Atom feeds. |
| source | `http_json` | Any JSON API. `items_path: data.results` finds the list, `fields` picks and renames with dotted paths. |
| source | `csv` | Local file or URL. |
| source | `static` | Inline items, handy for testing templates. |
| transform | `parse_number` | Turns price strings into numbers. Understands `1.299,90`, `1,299.90`, currency symbols. |
| transform | `filter` | `eq ne lt le gt ge contains not_contains matches exists`. All conditions must match. |
| transform | `diff` | Keeps new and/or changed items. Adds `previous_<field>` for changes. |
| transform | `sort` `limit` `dedupe` `select` `rename` `set` | The usual list operations. |
| sink | `telegram` | Batched message, auto-split at Telegram's length limit. |
| sink | `email` | SMTP with STARTTLS. Use an app password. |
| sink | `sheets` | Appends rows to Google Sheets with a service account (`pip install ".[sheets]"`). |
| sink | `csv` `json` `console` | Local outputs. |

Templates can use any item field plus `{job}`, `{count}`, `{new_count}`, `{changed_count}`, `{date}` and `{time}`.

## Run it on a schedule for free

The included [`.github/workflows/autopilot.yml`](.github/workflows/autopilot.yml) runs your config every 3 hours on GitHub's servers and keeps the state database between runs with the Actions cache.

1. Fork or push this repo to GitHub.
2. Add your secrets under **Settings → Secrets and variables → Actions** (for example `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`).
3. Set `CONFIG` in the workflow file and press **Run workflow** once to test it.
4. When it works, uncomment the `schedule` lines. The schedule ships disabled so a fresh fork does not fail every few hours before secrets are set.

Good to know about GitHub's free tier:
- The state database lives in the Actions cache. GitHub removes cache entries that are not used for 7 days, so schedules should run at least weekly or the next run will treat everything as new once.
- GitHub pauses scheduled workflows in repositories with no activity for 60 days. Any commit re-enables them.
- Scheduled runs can start a few minutes late during busy periods.

To get a Telegram bot token, talk to [@BotFather](https://t.me/BotFather). Send your bot a message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` to find your chat id.

## Reliability by design

- **Nothing is lost when delivery fails.** State is committed only after every sink succeeds. If Telegram is down, the same items are still "new" next run.
- **Dry runs are side-effect free.** No messages, no files, no state changes.
- **Retries with backoff** on timeouts, 429 and 5xx responses, honouring `Retry-After`.
- **Polite by default.** Pages disallowed by `robots.txt` are skipped (`respect_robots: false` turns this off for sites you own). APIs are exempt.
- **Run history.** `autopilot history` shows what ran, when, and how many items were new.

## Add your own block

```python
from autopilot.registry import sink

@sink("discord")
def discord(items, cfg, ctx):
    ...
    return f"sent {len(items)} item(s)"
```

Sources return a list of dicts, transforms take and return a list, sinks deliver and return a short status string.

## CLI

```
autopilot run CONFIG [--job NAME] [--dry-run] [--state PATH]
autopilot validate CONFIG
autopilot history [-n 15]
autopilot plugins
```

## Responsible scraping

Only collect data you are allowed to collect. Check each site's terms, keep request rates low, and do not scrape personal data or content behind logins without permission.

## Development

```bash
pip install -e ".[dev]"
pytest
```

The test suite spins up a local HTTP server, so it runs offline.

## Need a custom automation?

I build Python automations, scrapers, bots and API integrations. Reach out on [Fiverr](https://www.fiverr.com/lknurbereket).

## License

MIT
