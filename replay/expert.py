"""
MT5-style experts for the replay.

An expert is a Python file in tick-replay/Experts/ (subfolders allowed, like MQL5/Experts). It holds one
class derived from Expert. The structure follows an MQL5 expert advisor:

    from replay.expert import Expert

    class MyExpert(Expert):
        INPUTS = {"Lots": 0.10, "StopPoints": 30.0}      # like `input double Lots = 0.10;`

        def OnInit(self):      ...                        # once, when attached
        def OnTick(self):      ...                        # every tick of the chart symbol
        def OnTimer(self):     ...                        # after EventSetTimer(seconds)
        def OnDeinit(self, reason): ...                   # when removed

Inside the class the usual MT5 vocabulary is available as methods: Symbol(), Period(), Bid(), Ask(),
Point(), TimeCurrent(), iOpen/iHigh/iLow/iClose/iTime(shift), CopyRates(count), iMA(period, shift),
IsNewBar(), AccountBalance(), AccountEquity(), Positions(), Orders(), Buy(), Sell(), BuyStop(), SellStop(),
BuyLimit(), SellLimit(), PositionClose(), PositionModify(), OrderDelete(), OrderModify(), CloseAll(),
LotsForRisk(), EventSetTimer(), EventKillTimer(), Print().

Differences to MT5 that matter:
  * Python, not MQL5. An .ex5 or .mq5 cannot run here.
  * Bars are bid bars built from the replay ticks. Prices are in price units, not in points:
    a stop 30 DAX points away is `self.Ask() - 30`.
  * One instance trades one account. Attached to several accounts, each gets its own instance.
  * Only the expert's own positions and orders are visible to it (like filtering by magic number).
  * An exception inside the expert stops that expert and is printed to the Experts tab.
"""
from __future__ import annotations

import traceback
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import data
from .algo import Strategy
from .profiles import SYMBOLS

NY = ZoneInfo("America/New_York")
TF_NAMES = {5: "S5", 15: "S15", 30: "S30", 60: "M1", 120: "M2", 300: "M5", 600: "M10", 900: "M15", 1800: "M30",
            3600: "H1"}


def _coerce(value, default):
    if isinstance(default, bool):
        return value if isinstance(value, bool) else str(value).strip().lower() in ("1", "true", "yes", "on")
    if isinstance(default, int):
        return int(float(value))
    if isinstance(default, float):
        return float(value)
    return value


class Expert(Strategy):
    INPUTS: dict = {}
    WANTS_TICKS = True
    SINGLE_ACCOUNT = True
    MT5_STYLE = True

    def __init__(self, session, accounts, params):
        self.PARAMS = dict(self.INPUTS)
        super().__init__(session, accounts, params)
        self.account_id = accounts[0]
        self._sym = str(params.get("_symbol") or session.symbols[0])
        self._tf = int(params.get("_period") or 60)
        self.symbols = [self._sym]
        self.source = "algo:" + (self.p.get("label") or self.name)
        for k, dv in self.INPUTS.items():
            setattr(self, k, _coerce(self.p.get(k, dv), dv))
        self.failed = False
        self._timer_s = None
        self._cache = {}                 # tf -> [bar_start_ms, ndarray]
        self._last_bar = None
        self._new_bar = False
        self._call(self.OnInit)
        self.Print(f"initialized on {self._sym}, {TF_NAMES.get(self._tf, self._tf)}")

    # ------------------------------------------------------------------ events to override
    def OnInit(self):
        pass

    def OnDeinit(self, reason: str):
        pass

    def OnTick(self):
        pass

    def OnTimer(self):
        pass

    # ------------------------------------------------------------------ wiring
    def _call(self, fn, *args):
        if self.failed:
            return
        try:
            fn(*args)
        except Exception:
            self.failed = True
            last = traceback.format_exc().strip().splitlines()
            self.Print("stopped by an error: " + last[-1] + " (" + (last[-3].strip() if len(last) > 2 else "") + ")")

    def on_tick(self, sym, t, bid, ask):
        if sym != self._sym or self.failed:
            return
        for tf, c in self._cache.items():          # keep the forming bar of every cached time frame current
            if t // (tf * 1000) * tf * 1000 == c[0] and len(c[1]):
                row = c[1][-1]
                if bid > row[2]:
                    row[2] = bid
                if bid < row[3]:
                    row[3] = bid
                row[4] = bid
        b0 = t // (self._tf * 1000)
        self._new_bar = self._last_bar is not None and b0 != self._last_bar
        self._last_bar = b0
        self._call(self.OnTick)

    def on_wake(self, ms):
        if self._timer_s:
            self.wake_ms = ms + int(self._timer_s * 1000)
            self._call(self.OnTimer)
        else:
            self.wake_ms = None

    def on_detach(self):
        self._call(self.OnDeinit, "removed")
        self.Print("removed")

    # ------------------------------------------------------------------ environment
    def Symbol(self) -> str:
        return self._sym

    def Period(self) -> int:
        """Chart time frame in seconds (60 = M1, 300 = M5)."""
        return self._tf

    def Digits(self) -> int:
        return SYMBOLS[self._sym].digits

    def Point(self) -> float:
        return 10.0 ** -SYMBOLS[self._sym].digits

    def Bid(self) -> float:
        return self.engine.quote(self.engine.accounts[self.account_id], self._sym)[0]

    def Ask(self) -> float:
        return self.engine.quote(self.engine.accounts[self.account_id], self._sym)[1]

    def TimeGMT(self) -> datetime:
        return datetime.fromtimestamp(self.s.now / 1000, timezone.utc)

    def TimeCurrent(self) -> datetime:
        """Broker server time as in MT5 (New York + 7 hours)."""
        return datetime.fromtimestamp(self.s.now / 1000, NY).replace(tzinfo=None) + timedelta(hours=7)

    def TimeLocal(self, tz: str | None = None) -> datetime:
        return datetime.fromtimestamp(self.s.now / 1000, ZoneInfo(tz or SYMBOLS[self._sym].tz))

    def AccountBalance(self) -> float:
        return self.engine.accounts[self.account_id].balance

    def AccountEquity(self) -> float:
        a = self.engine.accounts[self.account_id]
        return self.engine._equity(a)

    def Print(self, *args):
        self.engine.log(self.account_id, "expert", f"{self.name} ({self._sym}): " + " ".join(str(a) for a in args))

    Alert = Print

    # ------------------------------------------------------------------ bars
    def CopyRates(self, count: int = 100, period: int | None = None):
        """The last `count` bars, oldest first, the last one is the forming bar: rows of
        (time_ms, open, high, low, close)."""
        tf = int(period or self._tf)
        b0 = self.s.now // (tf * 1000) * tf * 1000
        c = self._cache.get(tf)
        if c is None or c[0] != b0 or len(c[1]) < min(count, 50):
            c = self._cache[tf] = [b0, data.bars_until(self._sym, self.s.now, tf, max(count, 300)).copy()]
        return c[1][-count:]

    def _bar(self, shift: int, period, col: int):
        r = self.CopyRates(max(shift + 1, 300), period)
        return float(r[-1 - shift][col]) if len(r) > shift else None

    def iTime(self, shift=0, period=None):
        v = self._bar(shift, period, 0)
        return None if v is None else int(v)

    def iOpen(self, shift=0, period=None):
        return self._bar(shift, period, 1)

    def iHigh(self, shift=0, period=None):
        return self._bar(shift, period, 2)

    def iLow(self, shift=0, period=None):
        return self._bar(shift, period, 3)

    def iClose(self, shift=0, period=None):
        return self._bar(shift, period, 4)

    def iMA(self, ma_period: int, shift: int = 0, period=None):
        """Simple moving average of closes, ending `shift` bars back."""
        r = self.CopyRates(ma_period + shift + 1, period)
        if len(r) < ma_period + shift:
            return None
        end = len(r) - shift
        return float(r[end - ma_period:end, 4].mean())

    def IsNewBar(self) -> bool:
        """True on the first tick of a new bar of the chart time frame."""
        return self._new_bar

    # ------------------------------------------------------------------ own positions and orders
    def Positions(self) -> list:
        a = self.engine.accounts[self.account_id]
        return [p for p in a.positions.values() if p.source == self.source and p.symbol == self._sym]

    def Orders(self) -> list:
        a = self.engine.accounts[self.account_id]
        return [o for o in a.orders.values() if o.source == self.source and o.symbol == self._sym and o.kind != "close"]

    def PositionsTotal(self) -> int:
        return len(self.Positions())

    def OrdersTotal(self) -> int:
        return len(self.Orders())

    # ------------------------------------------------------------------ trading
    def LotsForRisk(self, risk_pct: float, sl: float, entry: float | None = None) -> float:
        """Lot size that loses risk_pct of the balance at `sl` (uses the Guardian multiplier, like FTMOCalcLots)."""
        a = self.engine.accounts[self.account_id]
        ref = entry if entry is not None else (self.Ask() if sl < self.Bid() else self.Bid())
        return self.engine.size(a, self._sym, ref, sl, risk_pct)

    def _send(self, side, kind, lots, price, sl, tp, comment):
        if self.failed:
            return None
        if not getattr(self.s, "algo_enabled", True):
            self.Print("trade request refused: Algo Trading is switched off")
            return None
        o = self.engine.submit(self.account_id, self._sym, side, kind, price, sl, tp, lots, None, self.source,
                               comment or self.name)
        return o.id if o else None

    def Buy(self, lots, sl=None, tp=None, comment=""):
        return self._send(+1, "market", lots, None, sl, tp, comment)

    def Sell(self, lots, sl=None, tp=None, comment=""):
        return self._send(-1, "market", lots, None, sl, tp, comment)

    def BuyStop(self, lots, price, sl=None, tp=None, comment=""):
        return self._send(+1, "stop", lots, price, sl, tp, comment)

    def SellStop(self, lots, price, sl=None, tp=None, comment=""):
        return self._send(-1, "stop", lots, price, sl, tp, comment)

    def BuyLimit(self, lots, price, sl=None, tp=None, comment=""):
        return self._send(+1, "limit", lots, price, sl, tp, comment)

    def SellLimit(self, lots, price, sl=None, tp=None, comment=""):
        return self._send(-1, "limit", lots, price, sl, tp, comment)

    def PositionClose(self, ticket: int, fraction: float = 1.0):
        if not getattr(self.s, "algo_enabled", True):          # as in MT5: no trade requests at all while off
            self.Print("close request refused: Algo Trading is switched off")
            return
        self.engine.close(self.account_id, ticket, fraction, "expert", "algo")

    def PositionModify(self, ticket: int, sl=..., tp=...):
        kw = {k: v for k, v in (("sl", sl), ("tp", tp)) if v is not ...}
        self.engine.modify(self.account_id, ticket, **kw)

    def OrderModify(self, ticket: int, price=..., sl=..., tp=...):
        kw = {k: v for k, v in (("price", price), ("sl", sl), ("tp", tp)) if v is not ...}
        self.engine.modify(self.account_id, ticket, **kw)

    def OrderDelete(self, ticket: int):
        self.engine.cancel(self.account_id, ticket)

    def CloseAll(self):
        for o in self.Orders():
            self.engine.cancel(self.account_id, o.id)
        for p in self.Positions():
            self.PositionClose(p.id)

    # ------------------------------------------------------------------ timer
    def EventSetTimer(self, seconds: float):
        self._timer_s = max(1.0, float(seconds))
        self.wake_ms = self.s.now + int(self._timer_s * 1000)

    def EventKillTimer(self):
        self._timer_s = None
        self.wake_ms = None
