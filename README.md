# Sector Radar

A personal tool for tracking where money is flowing across markets, sectors, sub-sectors, themes and companies. Decision support only, not investment advice.

The full setup guide is the "Sector Radar: lowest-cost setup guide" document. This file is a quick reference.

## What is in this repository

| Path | What it is |
| --- | --- |
| `index.html` | The Sector Radar app |
| `config.json` | Settings you can edit on GitHub: markets, how many companies, themes, investors, exclusions, order books |
| `radar/run.py` | The data jobs (daily, weekly, quarterly, build) |
| `radar/lib.py` | Every data source the jobs read |
| `radar/alerts.js` | Telegram alerts, using the app's own rules |
| `.github/workflows/` | The schedules: `daily.yml`, `weekly.yml`, `quarterly.yml` |
| `cache/` | Created by the jobs: the latest fetched data between runs |

The website (app, `data.json`, `status.html` run report) is published to the `gh-pages` branch, rebuilt each run without history. A slim daily snapshot is added to a monthly release (`snapshots-YYYY-MM`) to build history for backtests.

## Schedule (IST)

| Workflow | When | Run time |
| --- | --- | --- |
| Weekly data | Sunday 07:00 | 2–4 hours (company fundamentals, discovery radar, news) |
| Daily data | Monday–Saturday 07:00 | 15–30 minutes |
| Quarterly data | 20 Feb, May, Aug, Nov | 30–60 minutes (13F smart money) |

Run **Weekly data** first on a new setup: it builds the company list. A Daily run on an empty repository builds the list itself and takes longer.

## Secrets (Settings → Secrets and variables → Actions)

| Name | What | Needed |
| --- | --- | --- |
| `SEC_EMAIL` | Your email; SEC requires a contact on automated requests | Smart money, discovery radar |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Your Telegram bot | Alerts |
| `ALERT_TICKERS` | Your holdings as Yahoo symbols, comma separated (e.g. `AAPL, TCS.NS, 8035.T`) | Holding alerts |
| `ALERT_RULES` | Optional: your rules from the app, as JSON | Alerts using your own thresholds |
| `EDINET_KEY` | Free EDINET API key | Japan large holdings |
| `PATENTS_KEY` | Free PatentsView API key | Patent counts in the discovery radar |

## Common settings in `config.json`

- `exclude`: tickers never tracked or suggested. Add your employer's stock here, as a Yahoo symbol.
- `universe_size`: companies per market (default 150 US, 150 India, 120 Japan, 30 elsewhere). More companies = larger data file and longer weekly runs.
- `universe`: hand-picked companies always included, per market and sector.
- `themes_chains` and `watch`: themes, their value-chain layers, companies and discovery keywords. Set `"trials": true` on health themes to count clinical trials.
- `news`: switch GDELT feeds or company headlines off, or change which markets get sector news.
- `flow_sources`: switch the JPX, MOF, NSE and NSDL readers off if they keep failing.
- `order_books`: order book and revenue per company, from results presentations.

## Testing offline

`RADAR_MOCK=1 python radar/run.py daily build` runs every step with generated data and writes `site/`.

## Notes

- Free sources change their formats and limits. A few skipped items per run are normal; the run report (`status.html` on your site) lists them.
- Yahoo Finance access is unofficial. NSE often blocks cloud servers, so India FII/DII and deal data may be missing.
- The published data includes third-party data. Keep the link to yourself.
