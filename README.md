# Tick Replay

A local backtest and replay trainer that looks and trades like a MetaTrader 5 terminal, but runs on recorded
ticks. Not a bar replay: the forming candle builds up tick by tick, orders fill on the next tick, and you trade
hand, prop and algorithmic accounts side by side on the same price stream.

- **Trade like in MT5:** one-click SELL / BUY on every chart, pending orders by right-click on a price, drag stop
  and target out of a position, the small x on a line deletes it, terminal with Trade, History, Experts, Calendar
  and Journal tabs.
- **Accounts as you run them:** hand, prop (FTMO-style daily and total loss limits) and algo accounts, a copier
  from one account to another, an optional Guardian expert that guards the risk of an account.
- **Experts in Python:** written like an MQL5 expert advisor (`OnInit`, `OnTick`, `Buy`, `iMA`, ...), attached by
  drag and drop from the Navigator. More experts: [tick-replay-experts](https://github.com/Timonkru/tick-replay-experts).
- **Charts:** up to four, light MT5 look or dark, timeframes S5 to H4, indicators (MA, Bollinger, SAR, Price Channel,
  RSI, Stochastic, MACD, ATR), objects (lines, rectangle, Fibonacci retracement and extension, text), a lot size
  ruler, trade arrows, economic calendar marks.
- **Replay control:** play, pause, speed up to 900x, step, jump to a time, next day, blind mode (random day, date
  hidden), event days (FOMC, NFP, CPI, ECB, ... from your calendar).
- **Evaluation in R** with a mirror benchmark for every trade (the same trade in the opposite direction), so luck
  and skill can be told apart; trade journal analyzer for CSV exports of real accounts.

Everything runs on your machine: a small Python server and a page in your browser. No account, no cloud.

> Tick Replay is an independent project. It is not affiliated with MetaQuotes; MetaTrader is their trademark.
> Results in a replay are not live results: there is no pressure, and days can be recognised.

## Quick start

Requires Python 3.11 or newer.

```bash
git clone https://github.com/Timonkru/tick-replay.git
cd tick-replay
python -m pip install -r requirements.txt

# free tick data from Dukascopy: DAX and Gold for January 2025 (a few minutes)
python tools/download_ticks.py 2025-01-01 2025-01-31 DAX XAUUSD

python serve.py            # opens http://127.0.0.1:8095
```

On the home page pick the markets and a day (or a random one), press **Start session**, then **Play**.
The [user guide](docs/USER_GUIDE.md) explains every part of the screen; the **Help** button in the app has the short
version.

## Your own data

Nothing in the code points to a fixed data folder. By default everything lives under `data/`; to use data stored
elsewhere copy `config/local.example.json` to `config/local.json` and change the paths.

| What | How to connect it |
|---|---|
| Ticks from Dukascopy | `python tools/download_ticks.py <from> <to> [SYMBOL ...]` |
| Ticks from your broker | export ticks in MT5 (Symbols > Ticks > Export) and run `python tools/import_ticks.py DAX file.csv --tz mt5` |
| Ticks from anywhere else | CSV with `time, bid, ask`: `python tools/import_ticks.py SYMBOL file.csv --tz Europe/Berlin` |
| More symbols (EURUSD, JPN225, BTC, ...) | add them to `config/profiles.json`, see `config/profiles.example.json` |
| Economic calendar | run `tools/ExportCalendar.mq5` as a script in MT5, copy the file to `data/calendar/calendar.csv` |
| Order book (optional) | a cache file per day, format in [docs/DATA.md](docs/DATA.md) |
| Your broker's spread and slippage | `config/profiles.json`, keys `brokers.<name>.min_spread` and `slip_stop` |

Details and file formats: [docs/DATA.md](docs/DATA.md).

## Experts

An expert is a Python file in `Experts/` (subfolders allowed), built like an MQL5 expert advisor:

```python
from replay.expert import Expert

class Breakout(Expert):
    INPUTS = {"RiskPercent": 0.25, "StopDistance": 30.0}

    def OnTick(self):
        if self.IsNewBar() and not self.Positions() and self.iClose(1) > self.iHigh(2):
            sl = self.Ask() - self.StopDistance
            self.Buy(self.LotsForRisk(self.RiskPercent, sl), sl=sl, comment="breakout")
```

Drop the file onto a chart, set the inputs, attach. The full API and the differences to MT5 are in
[docs/EXPERTS.md](docs/EXPERTS.md). Ready-made experts to start from:
[tick-replay-experts](https://github.com/Timonkru/tick-replay-experts) (clone it into `Experts/`).
MQL5 files (`.ex5`, `.mq5`) cannot run here; the `trade_list` expert replays the trades of an MT5 tester run instead.

## How fills and costs are modelled

Spread = the wider of the recorded spread and a broker floor; market orders fill on the first tick after a
latency; stop entries and stop losses at the first price through the level plus slippage; limits and targets exactly
at their price, never better; no queue, your size never moves the book. All numbers are assumptions you can change.
See [docs/MODEL.md](docs/MODEL.md) before you trust a result.

## Development

```bash
python -m pytest tests -q
```

Tests that need real tick days are skipped when the data is not there. Layout: `replay/` (engine, session, server,
experts, statistics), `static/` (the page: `app.js`, `chart.js`, `index.html`), `tools/` (data import), `Experts/`.

## License

MIT, see [LICENSE](LICENSE).
