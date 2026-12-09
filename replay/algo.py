"""
Algo layer: "experts" that trade on the same tick stream as the hand and prop accounts.
An expert is attached to one or more accounts, like an EA on a chart in MT5, at session
start or while the session runs.

Writing your own: put a Python file into tick-replay/Experts/ (subfolders allowed). Two styles work:
  * MT5 style (recommended): class derived from replay.expert.Expert with INPUTS, OnInit, OnTick,
    OnTimer, OnDeinit and the MT5 vocabulary (Buy, Sell, PositionClose, iHigh, ...). See replay/expert.py.
  * low level: class derived from Strategy with on_bar / on_minute / on_tick / on_wake and self.submit().

MQL5 code cannot run here: an .ex5 only runs inside MetaTrader. The route for MT5 EAs is the
trade list (expert "trade_list"): the EA runs in the MT5 tester, its ticket-exact trades are
replayed on this tick stream, sized and risk-managed by the accounts here.
"""
from __future__ import annotations

import csv
import importlib.util
import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import profiles
from .profiles import SYMBOLS

HERE = os.path.dirname(os.path.abspath(__file__))
from .paths import EXPERT_DIRS                 # noqa: E402
EXPERT_DIR = EXPERT_DIRS[0]                    # dropped files go here
PRESET_DIR = os.path.abspath(os.path.join(HERE, "..", "Presets"))
PLUGIN_DIR = EXPERT_DIR
NY = ZoneInfo("America/New_York")
MT5_SYMBOLS = {"GER40": "DAX", "DE40": "DAX", "DAX": "DAX", "UK100": "FTSE", "FTSE": "FTSE", "US30": "DOW",
               "DOW": "DOW", "NAS100": "NQ", "US100": "NQ", "USTEC": "NQ", "NQ": "NQ", "XAUUSD": "XAUUSD",
               "GOLD": "XAUUSD"}


def map_symbol(name: str) -> str | None:
    key = re.split(r"[._]", name.upper())[0]
    return MT5_SYMBOLS.get(key)


def server_to_ms(text: str) -> int:
    """MT5 server time (New York + 7 h) -> epoch ms UTC."""
    dt = datetime.fromisoformat(text.strip().replace(".", "-", 2)) - timedelta(hours=7)
    return int(dt.replace(tzinfo=NY).timestamp() * 1000)


class Strategy:
    name = "base"
    title = ""
    PARAMS: dict = {}            # parameter name -> default, shown in the attach dialog
    WANTS_TICKS = False

    def __init__(self, session, accounts: list[str], params: dict):
        self.s = session
        self.engine = session.engine
        self.accounts = accounts
        self.p = dict(self.PARAMS, **{k: v for k, v in params.items() if v not in ("", None)})
        self.symbols: list[str] = []
        self.wake_ms: int | None = None
        self.source = "algo:" + (self.p.get("label") or self.name)

    def on_bar(self, sym: str, bar: tuple):
        pass

    def on_minute(self, ms: int):
        pass

    def on_tick(self, sym: str, t: int, bid: float, ask: float):
        pass

    def on_wake(self, ms: int):
        pass

    def submit(self, sym: str, side: int, **kw) -> list:
        out = []
        if not getattr(self.s, "algo_enabled", True):
            self.engine.log(",".join(self.accounts), "expert", f"{self.name}: trade request refused, Algo Trading is switched off")
            return out
        for acc in self.accounts:
            k = dict(kw)
            if "lots" not in k:
                k.setdefault("risk_pct", float(self.p.get("risk_pct") or self.engine.accounts[acc].risk_pct))
            out.append((acc, self.engine.submit(acc, sym, side, source=self.source, **k)))
        return out

    def flatten(self, sym: str | None = None, reason: str = "time_exit"):
        for acc in self.accounts:
            a = self.engine.accounts[acc]
            for o in list(a.orders.values()):
                if o.source == self.source and (sym is None or o.symbol == sym) and o.kind != "close":
                    del a.orders[o.id]
            for p in list(a.positions.values()):
                if p.source == self.source and (sym is None or p.symbol == sym):
                    self.engine.close(acc, p.id, 1.0, reason, "algo")


class RefCandleBreak(Strategy):
    """Break of a reference candle: buy stop above its high, sell stop below its low, stop loss at
    the other side, first break only, flat at exit_time. Times are local to the symbol.
    DEMO ONLY: a teaching example, not a tested strategy."""
    name = "ref_candle_break"
    title = "Reference candle break (demo)"
    PARAMS = {"symbol": "DAX", "ref_time": "09:00", "ref_minutes": 15, "exit_time": "17:30", "risk_pct": "",
              "buffer": 0.0, "first_break_only": True}

    def __init__(self, session, accounts, params):
        super().__init__(session, accounts, params)
        self.sym = self.p["symbol"]
        self.symbols = [self.sym]
        self.tz = ZoneInfo(self.p.get("tz") or SYMBOLS[self.sym].tz)
        h, m = map(int, str(self.p["ref_time"]).split(":"))
        self.ref_start = h * 60 + m
        self.ref_end = self.ref_start + int(self.p["ref_minutes"])
        h, m = map(int, str(self.p["exit_time"]).split(":"))
        self.exit_min = h * 60 + m
        self.buffer = float(self.p["buffer"])
        self.day = None
        self.hi = self.lo = None
        self.armed = False

    def _local(self, ms: int):
        dt = datetime.fromtimestamp(ms / 1000, self.tz)
        return dt.date(), dt.hour * 60 + dt.minute

    def on_bar(self, sym, bar):
        day, minute = self._local(int(bar[0]))
        if day != self.day:
            self.day, self.hi, self.lo, self.armed = day, None, None, False
        if self.ref_start <= minute < self.ref_end:
            self.hi = bar[2] if self.hi is None else max(self.hi, bar[2])
            self.lo = bar[3] if self.lo is None else min(self.lo, bar[3])

    def on_minute(self, ms):
        day, minute = self._local(ms)
        if day != self.day:
            return
        if minute == self.ref_end and not self.armed and self.hi is not None and self.hi > self.lo:
            self.armed = True
            spread = self.engine.q[self.sym][1] - self.engine.q[self.sym][0]
            up, dn = self.hi + spread + self.buffer, self.lo - self.buffer
            longs = self.submit(self.sym, +1, kind="stop", price=up, sl=dn, tag="ref_break")
            shorts = self.submit(self.sym, -1, kind="stop", price=dn, sl=up, tag="ref_break")
            if self.p["first_break_only"] not in (False, "false", "0", 0):
                for (_, lo_), (_, so_) in zip(longs, shorts):
                    if lo_ and so_:
                        lo_.oco, so_.oco = so_.id, lo_.id
        elif minute == self.exit_min:
            self.flatten(self.sym)


class TradeListPlayer(Strategy):
    """Replays the trades of an MT5 EA (or any other system) on this tick stream.
    Accepted files:
      * <tester_reports>/<run>_<SYMBOL>.trades.csv: t_in, t_out (MT5 server time), side, price_in, price_out, R,
        comment (ticket-exact tester trades, see docs/DATA.md).
        The symbol comes from the file name (cont_GER40_10 -> DAX) or from the 'symbol' parameter.
      * generic CSV: open_time, close_time (ISO, UTC), symbol, side (buy/sell), entry, sl, tp, risk_pct, name
    Entries are market orders at the recorded time, exits at the recorded exit time. Prices of the
    source are used only as stop/target distances, because this feed is not the source feed."""
    name = "trade_list"
    title = "Trade list (MT5 tester trades or CSV)"
    PARAMS = {"path": "", "symbol": "", "risk_pct": "", "label": "", "use_stop": True}

    def __init__(self, session, accounts, params):
        super().__init__(session, accounts, params)
        path = str(self.p["path"]).strip().strip('"')
        if not self.p.get("label"):
            self.source = "algo:" + os.path.basename(path).split(".")[0]
        self.rows = []
        with open(path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                row = self._tester(r, path) if "t_in" in r else self._generic(r)
                if row and row["symbol"] in SYMBOLS:
                    row.update(done=False, closed=False)
                    self.rows.append(row)
        self.rows.sort(key=lambda r: r["open"])
        self.symbols = sorted({r["symbol"] for r in self.rows})
        self._next()

    def _tester(self, r: dict, path: str):
        sym = self.p.get("symbol") or r.get("symbol") or ""
        if not sym:
            m = re.search(r"_([A-Z0-9]+)(?:_\d+)?\.trades", os.path.basename(path))
            sym = m.group(1) if m else ""
        side = 1 if r["side"].upper().startswith(("L", "B")) else -1
        p_in, p_out = float(r["price_in"]), float(r["price_out"])
        rr = float(r["R"]) if r.get("R") not in ("", None) else 0.0
        dist = abs((p_out - p_in) * side / rr) if abs(rr) > 0.02 else None    # stop distance implied by R
        return {"open": server_to_ms(r["t_in"]), "close": server_to_ms(r["t_out"]), "symbol": map_symbol(sym),
                "side": side, "sl_dist": dist, "tp_dist": None, "risk_pct": None, "tag": r.get("comment", "")}

    @staticmethod
    def _generic(r: dict):
        to_ms = lambda s: int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp() * 1000)
        entry = float(r["entry"]) if r.get("entry") else None
        return {
            "open": to_ms(r["open_time"]), "close": to_ms(r["close_time"]) if r.get("close_time") else None,
            "symbol": map_symbol(r["symbol"]) or r["symbol"], "side": 1 if r["side"].lower().startswith("b") else -1,
            "sl_dist": abs(entry - float(r["sl"])) if entry and r.get("sl") else None,
            "tp_dist": abs(float(r["tp"]) - entry) if entry and r.get("tp") else None,
            "risk_pct": float(r["risk_pct"]) if r.get("risk_pct") else None, "tag": r.get("name", ""),
        }

    def _next(self):
        now = self.s.now
        times = [r["open"] for r in self.rows if not r["done"] and r["open"] > now]
        times += [r["close"] for r in self.rows if r["done"] and not r["closed"] and r["close"] and r["close"] > now]
        self.wake_ms = min(times) if times else None

    def on_wake(self, ms):
        use_stop = self.p["use_stop"] not in (False, "false", "0", 0)
        for r in self.rows:
            if not r["done"] and r["open"] <= ms:
                r["done"] = True
                if r["open"] < ms - 60_000 or r["symbol"] not in self.engine.q:
                    r["closed"] = True                   # attached after this trade started: skip it
                    continue
                bid, ask = self.engine.q[r["symbol"]]
                ref = ask if r["side"] > 0 else bid
                kw = {"tag": r["tag"], "latency_ms": 0}
                if r["sl_dist"]:
                    kw["sl"] = ref - r["side"] * r["sl_dist"]
                else:
                    kw["lots"] = SYMBOLS[r["symbol"]].lot_min
                if r["tp_dist"]:
                    kw["tp"] = ref + r["side"] * r["tp_dist"]
                if r["risk_pct"]:
                    kw["risk_pct"] = r["risk_pct"]
                r["ids"] = [(acc, o.id) for acc, o in self.submit(r["symbol"], r["side"], **kw) if o]
                if not use_stop and r["sl_dist"]:        # size by the stop, but let only the list exit decide
                    for acc, oid in r["ids"]:
                        self.engine.accounts[acc].orders[oid].sl = None
            elif r["done"] and not r["closed"] and r["close"] and r["close"] <= ms:
                r["closed"] = True
                for acc in self.accounts:
                    for p in list(self.engine.accounts[acc].positions.values()):
                        if p.source == self.source and p.tag == r["tag"] and p.symbol == r["symbol"] \
                                and abs(p.open_ms - r["open"]) < 5_000:
                            self.engine.close(acc, p.id, 1.0, "list_exit", "algo")
        self._next()


GUARDIAN_INPUTS = (                     # MT5-style input name -> engine key
    ("InpMaxDailyLoss", "max_daily_loss_pct"), ("InpEquityTrailBase", "equity_trail_base_pct"),
    ("InpRiskPerTrade", "risk_per_trade_pct"), ("InpOverallStop", "overall_stop_pct"),
    ("InpMinRiskPct", "min_risk_pct"), ("InpClosePending", "close_pending"), ("InpAlertOnly", "alert_only"))


class Guardian(Strategy):
    """Risk guard of the account it is attached to, as a prop trader runs it next to the trading EAs: closes a
    trade at the per-trade loss, locks the day at the balance cap or the equity trail, stops everything at the
    overall stop and scales the risk of new trades down with the drawdown. It never opens a trade. Removing it
    removes the protection."""
    name = "Guardian"
    title = "Guardian"
    SINGLE_ACCOUNT = True
    PARAMS = {mt5: profiles.load()["guardian"][key] for mt5, key in GUARDIAN_INPUTS}

    def __init__(self, session, accounts, params):
        super().__init__(session, accounts, params)
        self.source = "algo:Guardian"
        cfg = {}
        for mt5, key in GUARDIAN_INPUTS:
            v = self.p[mt5]
            cfg[key] = (str(v).lower() in ("1", "true", "yes", "on")) if isinstance(self.PARAMS[mt5], bool) else float(v)
        for acc in self.accounts:
            a = self.engine.accounts[acc]
            a.guardian = dict(cfg)
            a.equity_high, a.ath = max(a.equity_high, a.equity), max(a.ath, a.equity)

    def on_detach(self):
        for acc in self.accounts:
            a = self.engine.accounts.get(acc)
            if a is not None:
                a.guardian = None


REGISTRY: dict = {}
PLUGIN_ERRORS: list[str] = []
BUILTIN = "Built-in"


def load_plugins() -> dict:
    """(Re)build the registry: built-in experts plus every Strategy / Expert subclass found in
    Experts/**/*.py (the data folder, like MQL5/Experts). Files starting with "_" are skipped."""
    REGISTRY.clear()
    PLUGIN_ERRORS.clear()
    for c in (RefCandleBreak, TradeListPlayer):
        c.folder, c.file = BUILTIN, ""
        REGISTRY[c.name] = c
    Guardian.folder, Guardian.file = "Tools", ""
    REGISTRY[Guardian.name] = Guardian
    for base in EXPERT_DIRS:
        _scan(base, base != EXPERT_DIR)
    return REGISTRY


REGISTRY_ALIASES: dict = {}


def _scan(base: str, prefixed: bool):
    for root, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if not d.startswith(("_", ".")))
        for fn in sorted(files):
            if not fn.endswith(".py") or fn.startswith("_"):
                continue
            path = os.path.join(root, fn)
            rel = os.path.relpath(path, base).replace(os.sep, "/")
            if prefixed:
                rel = os.path.basename(base) + "/" + rel
            try:
                spec = importlib.util.spec_from_file_location("replay_expert_" + re.sub(r"\W", "_", rel[:-3]), path)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                for obj in vars(mod).values():
                    if isinstance(obj, type) and issubclass(obj, Strategy) and obj is not Strategy \
                            and obj.__module__ == mod.__name__:
                        if "name" not in vars(obj):               # MT5 style: the file name is the expert's name
                            obj.name = fn[:-3]
                        if getattr(obj, "MT5_STYLE", False):
                            obj.PARAMS = dict(obj.INPUTS)
                        obj.folder, obj.file = os.path.dirname(rel), rel
                        REGISTRY[obj.name] = obj
            except Exception as e:  # a broken file must not stop the server
                PLUGIN_ERRORS.append(f"{rel}: {e!r}")
    return REGISTRY


def describe() -> list[dict]:
    return [{"name": k, "title": c.title or k, "params": c.PARAMS, "doc": (c.__doc__ or "").strip(),
             "ticks": c.WANTS_TICKS, "folder": c.folder, "file": c.file,
             "mt5": bool(getattr(c, "MT5_STYLE", False))} for k, c in REGISTRY.items() if k not in REGISTRY_ALIASES]


load_plugins()
