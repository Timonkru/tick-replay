# Writing experts

An expert trades on the replay ticks like an expert advisor in MetaTrader 5. It is a Python file in `Experts/`
(subfolders allowed, like `MQL5/Experts`). Ready-made experts: [tick-replay-experts](https://github.com/Timonkru/tick-replay-experts).

## Install and attach

1. Put the `.py` file into `Experts/`, or drag it from your file manager onto a chart (it is saved and the inputs
   dialog opens) or onto the Navigator (saved only). More folders can be listed under `experts` in
   `config/local.json`.
2. Navigator > **Refresh** reads the folder again; load errors are shown right below it.
3. Double-click the expert or drag it onto a chart. The **inputs dialog** opens: values, account, presets.
4. The expert runs on the market and time frame of that chart. Its name appears in the chart caption: click it to
   change the inputs (the expert restarts), x removes it. Open positions stay when an expert is removed, as in MT5.
5. **Algo Trading** in the toolbar: off = experts keep running, but every trade request is refused.
6. `Print()` output and errors appear in the terminal tab **Experts**.

Presets are JSON files in `Presets/<expert>/<name>.json` (the counterpart of `.set` files).

## Skeleton

```python
from replay.expert import Expert


class MyExpert(Expert):
    title = "My expert"                         # name in the Navigator (default: file name)
    INPUTS = {                                  # like `input double RiskPercent = 0.25;`
        "RiskPercent": 0.25,
        "StopDistance": 30.0,
        "OnlyLong": False,
    }

    def OnInit(self):                           # once, when attached
        self.EventSetTimer(60)

    def OnTick(self):                           # every tick of the chart symbol
        if not self.IsNewBar():
            return
        ...

    def OnTimer(self):                          # every EventSetTimer seconds
        ...

    def OnDeinit(self, reason):                 # when removed
        ...
```

Inputs become attributes (`self.RiskPercent`). The type of the default decides the type of the value: int, float,
bool or str.

## API

| Group | Methods |
|---|---|
| Environment | `Symbol()`, `Period()` (seconds, 60 = M1), `Digits()`, `Point()`, `Bid()`, `Ask()` (the account's own quote incl. spread) |
| Time | `TimeGMT()`, `TimeCurrent()` (server time = New York + 7 h, as most MT5 brokers), `TimeLocal(tz=None)` (home zone of the symbol) |
| Account | `AccountBalance()`, `AccountEquity()` |
| Bars | `CopyRates(count, period=None)` rows of (time_ms, open, high, low, close), oldest first, last = forming bar; `iTime/iOpen/iHigh/iLow/iClose(shift, period=None)`; `iMA(ma_period, shift=0, period=None)` (simple); `IsNewBar()` |
| Own trades | `Positions()`, `Orders()`, `PositionsTotal()`, `OrdersTotal()`; a position has `id, side (+1/-1), lots, entry, sl, tp, profit, open_ms` |
| Size | `LotsForRisk(risk_pct, sl, entry=None)` lots that lose `risk_pct` of the balance at `sl` |
| Orders | `Buy/Sell(lots, sl=None, tp=None, comment="")`, `BuyStop/SellStop/BuyLimit/SellLimit(lots, price, sl, tp, comment)`; return the ticket |
| Change | `PositionClose(ticket, fraction=1.0)`, `PositionModify(ticket, sl=..., tp=...)`, `OrderModify(ticket, price=..., sl=..., tp=...)`, `OrderDelete(ticket)`, `CloseAll()` |
| Timer, output | `EventSetTimer(seconds)`, `EventKillTimer()`, `Print(...)`, `Alert(...)` |

`comment` becomes the **setup** of the trade in all statistics (Stats, Record "by setup"); without a comment the
expert's name is used.

## Differences to MT5 that matter

* Python, not MQL5: `.ex5` and `.mq5` files cannot run here. To compare an MQL5 EA, rebuild its logic in Python or
  replay its tester trades with the built-in `trade_list` expert (see [DATA.md](DATA.md)).
* Bars are bid bars built from the replay ticks. Prices are in price units, not points: a stop 30 DAX points away
  is `self.Ask() - 30`.
* One instance trades one account. Attached to several accounts, each gets its own instance.
* An expert sees only its own positions and orders (like a magic number filter).
* An exception stops that expert; the error line is printed in the Experts tab.
* After resuming a saved session the expert starts again with `OnInit`; its inner state is not saved.

## Low-level experts

`replay.algo.Strategy` is the base below `Expert`: `on_bar(sym, bar)` for every finished M1 bar, `on_minute(ms)`,
`on_tick(sym, t, bid, ask)` with `WANTS_TICKS = True`, `on_wake(ms)` after setting `self.wake_ms`, and
`self.submit(sym, side, kind=..., price=..., sl=..., tp=..., risk_pct=..., tag=...)`. It can trade several accounts
at once. Example: `Experts/Examples/Always At Time.py`.

## Built-in experts

| Expert | Folder | What it does |
|---|---|---|
| Guardian | Tools | risk guard of an account, never opens a trade (see [MODEL.md](MODEL.md)) |
| Reference candle break | Built-in | demo: stop orders around a reference candle, flat at an exit time |
| trade_list | Built-in | replays the trades of a tester run or a CSV list on the replay ticks |

The examples are teaching material, not tested strategies.
