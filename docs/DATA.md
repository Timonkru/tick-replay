# Data: what Tick Replay reads and how to connect your own

Tick Replay needs only one thing to run: ticks. Everything else (calendar, order book, tester trades) is optional
and switches itself on when the files are there.

## Where the files live

Defaults are folders inside the repository. To keep your data somewhere else, copy
`config/local.example.json` to `config/local.json` (ignored by git) and edit it. Relative paths are read from the
repository folder.

```json
{
  "ticks": "data/ticks",
  "dom": "data/dom",
  "calendar": "data/calendar/calendar.csv",
  "calendar_rules": "",
  "tester_reports": "data/tester_reports",
  "experts": ["Experts"]
}
```

Environment variables override the file: `TICK_REPLAY_TICKS`, `TICK_REPLAY_DOM`, `TICK_REPLAY_CALENDAR`,
`TICK_REPLAY_CALENDAR_RULES`, `TICK_REPLAY_TESTER_REPORTS`. Restart the server after a change.

## Ticks

One Parquet file per symbol and UTC day:

```
<ticks>/<SYMBOL>/ticks_YYYY-MM-DD.parquet     columns: time_ms (int64, UTC epoch ms), bid (float), ask (float)
```

Files below 20 kB count as empty days (weekend, holiday). A file `ticks_YYYY-MM-DD.missing.json` next to a day marks
hours that failed to download; such a day is not offered until the download is repeated.

### Dukascopy (free)

```bash
python tools/download_ticks.py 2024-01-01 today                # all built-in symbols
python tools/download_ticks.py 2025-06-01 2025-06-30 DAX NQ      # some symbols
```

Newest days first, resumable (existing days are skipped). Dukascopy is a CFD feed of its own, not your broker's:
price level, spread and tick density differ. The engine therefore puts its own spread floor on top (see
[MODEL.md](MODEL.md)). Roughly 1 to 3 GB per symbol and three years.

### Your broker or any other source

```bash
python tools/import_ticks.py DAX ticks.csv --tz mt5             # MT5 tick export, server time
python tools/import_ticks.py EURUSD eurusd.csv --tz UTC          # generic: time,bid,ask
```

* **MT5:** Symbols (Ctrl+U) > Ticks > choose the range > Request > Export. The file has `<DATE> <TIME> <BID> <ASK>`
  in server time. `--tz mt5` converts server time with the usual rule "New York time + 7 hours" (UTC+2 in winter,
  UTC+3 in summer). If your broker uses a fixed offset, pass a time zone instead, for example `--tz Etc/GMT-2`
  (note the inverted sign of the Etc zones).
* **Generic CSV:** header with `time`, `bid`, `ask`; time as ISO date-time (`2025-06-02T09:00:00.125`) or epoch
  milliseconds; separator comma, semicolon or tab.

Existing days of that symbol are replaced.

## Symbols

Built in: `DAX`, `FTSE`, `DOW`, `NQ`, `XAUUSD`. Add more in `config/profiles.json` (copy
`config/profiles.example.json`):

```json
{
  "usd_per": {"JPY": 0.0066},
  "symbols": {
    "EURUSD": {"quote": "USD", "contract": 100000, "digits": 5, "tz": "Europe/London",
               "dukascopy": "INSTRUMENT_FX_MAJORS_EUR_USD"}
  },
  "brokers": {"pepperstone": {"min_spread": {"EURUSD": 0.00002}, "slip_stop": {"EURUSD": 0.00001}}}
}
```

| Key | Meaning |
|---|---|
| `quote` | currency of the price; it needs a rate in `usd_per` (USD, EUR, GBP are built in) |
| `contract` | money per 1.0 price move per 1.0 lot, in the quote currency (index CFD 1, gold 100, EURUSD 100000) |
| `digits` | decimals of the price |
| `tz` | home time zone of the market (used by examples and the event-day picker) |
| `lot_min`, `lot_step` | volume rules, default 0.01 |
| `dukascopy` | name of the constant in `dukascopy_python.instruments`, only for the downloader |

Exchange rates are constant for the whole replay (an assumption; set your own in `usd_per`).

## Economic calendar (optional)

Shown in the Calendar tab, as marks on the time axis and as the countdown in the toolbar, and used for event days
(FOMC, NFP, ...). Values appear only once the replay clock has passed the release.

**From MT5:** copy `tools/ExportCalendar.mq5` to `MQL5/Scripts`, compile it in MetaEditor, run it on any chart with
the date range you want, then copy `MQL5/Files/calendar_export.csv` to `data/calendar/calendar.csv`.

**Format** (semicolon separated, times in UTC, values may be empty):

```
time;country;currency;event;importance;actual;forecast;previous
2025.04.04 12:30;US;USD;Nonfarm Payrolls;HIGH;228.000;139.000;151.000
```

`importance` is `HIGH`, `MODERATE`, `LOW` or `NONE`. Event days look for these names: FOMC = "Fed Interest Rate
Decision", NFP = "Nonfarm Payrolls", US CPI = "CPI m/m", "Core CPI m/m" or "CPI", Core PCE = "Core PCE Price Index m/m",
US Retail Sales = "Retail Sales m/m", ISM = "ISM Manufacturing PMI", ECB = "ECB Interest Rate Decision", BoE =
"BoE Interest Rate Decision" (see `EVENT_TYPES` in `replay/news.py`).

**Second file (optional, `calendar_rules`):** a longer list with only the big releases, used for days outside the
span of the first file. Comma separated with the columns `event, time_utc, region, importance, actual, forecast,
previous, ticker`; `event` is a code (`FOMC`, `NFP`, `CPI`, `ECB`, `BOE`, `PCE`, `RETAIL`, `ISM_MFG`, ...),
`time_utc` like `2024-03-08 13:30:00`, `region` `US`, `EZ`, `UK`, `DE` or `JP`.

## Order book (optional)

The DOM column shows a real futures order book when a cache file exists for that symbol and day:

```
<dom>/<SYMBOL>/dom_YYYY-MM-DD.npz
```

| Array | Shape | Content |
|---|---|---|
| `t_ms` | (n,) int64 | one snapshot per second, UTC ms |
| `bid_px`, `ask_px` | (n, 10) float | best 10 price levels per side |
| `bid_sz`, `ask_sz` | (n, 10) int | size at those levels |
| `buy`, `sell` | (n,) int | aggressor volume traded in that second |
| `tick` | scalar | tick size of the future |
| `source` | scalar str | name shown in the app, e.g. `FDAX` |
| `depth_bid`, `depth_ask` | (n, 400) int, optional | size at each tick outward from the best price |
| `tr_t`, `tr_px`, `tr_sz`, `tr_side` | (m,), optional | every trade: time ms, price, size, +1 buy / -1 sell aggressor |

Without the optional arrays the ladder shows only the best 10 levels and no volume. The book is pinned to the CFD
price (the difference is shown as basis). Sources are market-by-order or market-by-price files of the future, for
example from Databento; building the cache is up to you.

## MT5 tester trades (optional)

The built-in expert `trade_list` replays the trades of another system on the replay ticks. Files in
`<tester_reports>/*.trades.csv` appear in the Navigator under "MT5 tester runs". Two layouts:

* **Tester layout:** `t_in, t_out` (server time `2025.06.02 10:15:00`), `side` (`L`/`S` or `buy`/`sell`),
  `price_in, price_out, R` (R of the trade, used to rebuild the stop distance), `comment`; the symbol comes from the
  file name (`run_GER40_1.trades.csv` = DAX) or the `symbol` input.
* **Generic:** `open_time, close_time` (ISO, UTC), `symbol, side, entry, sl, tp, risk_pct, name`.

Prices of the source are used only as distances; fills happen on the replay feed.

## Trade journal (optional)

The Trade journal analyzer (home page, toolbar) reads CSV exports of real accounts: FTMO (English or German
columns), the MT5 history table, cTrader, the tester layout above and the export of this app. Imported files are
kept in `state/journals/`.

## What stays on your machine

`state/` (sessions, profile, imported journals), `data/`, `config/local.json`, `config/profiles.json`, `Presets/`
and your own experts are excluded from git by `.gitignore`.
