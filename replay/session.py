"""
A replay session: drives the merged tick stream of several symbols through the engine,
feeds strategies, computes the mirror benchmark for every closed trade and persists itself.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import timedelta

import numpy as np

from . import data
from . import algo
from .engine import Account, Engine, Order, Position
from . import dom

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.abspath(os.path.join(HERE, "..", "state", "sessions"))
IO_LOCK = threading.RLock()      # one reader or writer of the session files at a time (Windows cannot replace an open file)


class Session:
    def __init__(self, cfg: dict, profiles: dict):
        self.cfg, self.profiles = cfg, profiles
        self.id = cfg["id"]
        self.symbols: list[str] = cfg["symbols"]
        self.blind = bool(cfg.get("blind"))
        self.tz = cfg.get("tz") or "Europe/Berlin"
        self.engine = Engine(profiles["usd_per"])
        self.engine.on_close = self._closed
        for a in cfg["accounts"]:
            broker = profiles["brokers"][a["broker"]]
            self.engine.add_account(Account(
                a["id"], a["name"], a["kind"], a["broker"], broker, a["balance"], a.get("risk_pct", 0.25),
                dict(profiles["guardian"], **a.get("guardian_cfg", {})) if a.get("guardian") else None,
                dict(profiles["prop_rules"]) if a.get("prop_rules") else None, a.get("copy_to")))
        self.now = int(cfg["start_ms"])
        self.start_ms = self.now
        self.ended = False
        self.chart_sym = self.symbols[0]
        self._buf: list[tuple] = []
        self._ev_sent = 0
        self._saved_at = 0.0
        self._load(data.ms_to_day(self.now))
        self.cursor = int(np.searchsorted(self.T, self.now, "right"))
        for sym, (t, b, a) in self.sym.items():           # prime quotes with the last tick before the start
            i = int(np.searchsorted(t, self.now, "right")) - 1
            if i >= 0:
                self.engine.set_quote(sym, int(t[i]), float(b[i]), float(a[i]))
        self.engine.set_time(self.now)
        self.strategies = []
        self.tick_hooks = []
        self.algo_enabled = bool(cfg.get("algo_enabled", True))
        self.dom_step: dict[str, int] = {}          # symbol -> ticks per ladder row, set by the chart time frame
        for sc in cfg.setdefault("strategies", []):
            self._attach(sc)

    # --- experts ------------------------------------------------------------------------
    def _attach(self, sc: dict):
        inst = algo.REGISTRY[sc["type"]](self, [a for a in sc["accounts"] if a in self.engine.accounts],
                                         sc.get("params", {}))
        self.strategies.append(inst)
        self.tick_hooks = [s for s in self.strategies if s.WANTS_TICKS]
        if not self._m1:
            self._build_m1()
        return inst

    def attach(self, type_: str, accounts: list[str], params: dict):
        """Attach an expert while the session runs (like dropping an EA on a chart). An MT5-style expert
        trades one account, so several accounts get one instance each."""
        single = getattr(algo.REGISTRY[type_], "SINGLE_ACCOUNT", False)
        for group in ([[a] for a in accounts] if single else [accounts]):
            sc = {"type": type_, "accounts": group, "params": dict(params)}
            inst = self._attach(sc)
            self.cfg["strategies"].append(sc)
            self.engine.log(",".join(inst.accounts), "expert", f"expert attached: {inst.source}")
        self.save()

    def detach(self, index: int):
        """Remove an expert. Its open positions and orders stay, as in MT5."""
        if 0 <= index < len(self.strategies):
            inst = self.strategies.pop(index)
            if hasattr(inst, "on_detach"):
                inst.on_detach()
            self.cfg["strategies"].pop(index)
            self.tick_hooks = [s for s in self.strategies if s.WANTS_TICKS]
            self.engine.log(",".join(inst.accounts), "expert", f"expert removed: {inst.source}")
            self.save()

    def experts(self) -> list[dict]:
        return [{"index": i, "type": s.name, "source": s.source, "accounts": s.accounts, "params": s.p,
                 "symbols": s.symbols, "failed": bool(getattr(s, "failed", False))}
                for i, s in enumerate(self.strategies)]

    # --- markets and accounts while the session runs ---------------------------------------
    def add_symbol(self, sym: str) -> bool:
        """Add a market to the running session (like showing a symbol in Market Watch)."""
        if sym in self.symbols:
            return False
        self.symbols.append(sym)                    # same list object as cfg["symbols"]
        self._load(self.day)
        self.cursor = int(np.searchsorted(self.T, self.now, "right"))
        t, b, a = self.sym[sym]
        i = int(np.searchsorted(t, self.now, "right")) - 1
        if i >= 0:
            self.engine.set_quote(sym, int(t[i]), float(b[i]), float(a[i]))
        self.engine.log("", "info", f"{sym} added to the session")
        self.save()
        return True

    def add_account(self, spec: dict) -> str:
        used = {a["id"] for a in self.cfg["accounts"]}
        k = len(used) + 1
        while f"a{k}" in used:
            k += 1
        broker = self.profiles["brokers"][spec["broker"]]
        a = {"id": f"a{k}", "name": (spec.get("name") or f"Account {k}").strip(),
             "kind": spec.get("kind") if spec.get("kind") in ("hand", "prop", "algo") else "hand", "broker": spec["broker"],
             "balance": float(spec.get("balance") or 0) or 10000.0, "risk_pct": 0.25, "guardian": False,
             "prop_rules": bool(spec.get("prop_rules")), "copy_to": [x for x in spec.get("copy_to", []) if x in used]}
        self.engine.add_account(Account(a["id"], a["name"], a["kind"], a["broker"], broker, a["balance"], a["risk_pct"],
                                        None, dict(self.profiles["prop_rules"]) if a["prop_rules"] else None, a["copy_to"]))
        self.cfg["accounts"].append(a)
        self.engine.log(a["id"], "info", f"account {a['name']} added")
        self.save()
        return a["id"]

    def set_copy(self, account: str, to: list[str]):
        acc = self.engine.accounts.get(account)
        if acc is None:
            return
        acc.copy_to = [x for x in to if x in self.engine.accounts and x != account]
        for a in self.cfg["accounts"]:
            if a["id"] == account:
                a["copy_to"] = list(acc.copy_to)
        self.save()

    # --- feed -------------------------------------------------------------------------
    def _load(self, d):
        self.day = d
        self.day_end = data.day_start_ms(d) + data.DAY_MS
        self.sym = {s: data.load_day(s, d) for s in self.symbols}
        ts = [v[0] for v in self.sym.values()]
        T = np.concatenate(ts) if ts else np.zeros(0, np.int64)
        S = np.concatenate([np.full(len(v[0]), i, np.int8) for i, v in enumerate(self.sym.values())])
        order = np.argsort(T, kind="stable")
        self.T, self.S = T[order], S[order]
        self.B = np.concatenate([v[1] for v in self.sym.values()])[order]
        self.A = np.concatenate([v[2] for v in self.sym.values()])[order]
        self.cursor = 0
        self._m1 = {}
        if getattr(self, "strategies", None):
            self._build_m1()

    def _build_m1(self):
        self._m1 = {}
        for s, (t, b, _) in self.sym.items():
            bars = data.bars_from_ticks(t, b, 60_000)
            self._m1[s] = {int(r[0]): tuple(r) for r in bars}

    def next_day(self) -> bool:
        d = self.day
        for _ in range(12):
            d += timedelta(days=1)
            if any(len(data.load_day(s, d)[0]) for s in self.symbols):
                self._load(d)
                return True
        self.ended = True
        return False

    def next_tick_ms(self) -> int | None:
        return int(self.T[self.cursor]) if self.cursor < len(self.T) else None

    def advance(self, to_ms: int, skip_gaps: bool = True):
        """Process every tick up to to_ms. Dead time longer than 5 minutes is skipped."""
        while not self.ended:
            self._advance_in_day(min(to_ms, self.day_end - 1))
            if to_ms < self.day_end:
                break
            if not self.next_day():
                break
            first = int(self.T[0])
            if first > to_ms:
                to_ms = first
        if skip_gaps and not self.ended:
            nxt = self.next_tick_ms()
            if nxt is not None and nxt - self.now > 300_000:
                self._advance_in_day(nxt - 1000)
        if time.time() - self._saved_at > 60 and self.engine.busy():
            self.save()

    def _advance_in_day(self, to_ms: int):
        if to_ms <= self.now:
            return
        if self.strategies:
            while True:
                m = (self.now // 60_000 + 1) * 60_000
                w = min((s.wake_ms for s in self.strategies if s.wake_ms and s.wake_ms > self.now), default=math.inf)
                nxt = min(m, w)
                if nxt > to_ms:
                    break
                self._run(nxt - 1 if nxt == m else nxt)
                self.now = nxt
                self.engine.set_time(nxt)
                if nxt == m:
                    for s in self.strategies:
                        for sym in s.symbols:
                            bar = self._m1.get(sym, {}).get(m - 60_000)
                            if bar:
                                s.on_bar(sym, bar)
                        s.on_minute(m)
                for s in self.strategies:
                    if s.wake_ms and s.wake_ms <= nxt:
                        s.on_wake(nxt)
        self._run(to_ms)
        self.now = to_ms
        self.engine.set_time(to_ms)

    def _run(self, to_ms: int):
        i0 = self.cursor
        i1 = int(np.searchsorted(self.T, to_ms, "right"))
        if i1 <= i0:
            return
        S = self.S[i0:i1]
        for k in range(len(self.symbols)):
            mask = S == k
            if mask.any():
                self._buf.append((k, self.T[i0:i1][mask], self.B[i0:i1][mask], self.A[i0:i1][mask]))
        eng = self.engine
        if self.tick_hooks:
            names, hooks = self.symbols, self.tick_hooks
            for t, s, b, a in zip(self.T[i0:i1].tolist(), S.tolist(), self.B[i0:i1].tolist(),
                                  self.A[i0:i1].tolist()):
                eng.on_tick(names[s], t, b, a)
                for h in hooks:
                    if names[s] in h.symbols or not h.symbols:
                        h.on_tick(names[s], t, b, a)
        elif eng.busy():
            names = self.symbols
            on_tick = eng.on_tick
            for t, s, b, a in zip(self.T[i0:i1].tolist(), S.tolist(), self.B[i0:i1].tolist(),
                                  self.A[i0:i1].tolist()):
                on_tick(names[s], t, b, a)
        else:
            for k, name in enumerate(self.symbols):
                idx = np.flatnonzero(S == k)
                if len(idx):
                    j = i0 + int(idx[-1])
                    eng.set_quote(name, int(self.T[j]), float(self.B[j]), float(self.A[j]))
        self.cursor = i1

    # --- output for the client ----------------------------------------------------------
    def take_ticks(self, cap: int = 400) -> dict:
        """Ticks of every symbol since the last call ({symbol: [t, bid, ask]}), thinned to OHLC points
        when there are too many."""
        buf, self._buf = self._buf, []
        out = {}
        for k, name in enumerate(self.symbols):
            parts = [x for x in buf if x[0] == k]
            if not parts:
                continue
            t = np.concatenate([x[1] for x in parts])
            b = np.concatenate([x[2] for x in parts])
            a = np.concatenate([x[3] for x in parts])
            n = len(t)
            if n > cap:
                keep = []
                for g in np.array_split(np.arange(n), cap // 4):
                    if len(g):
                        seg = b[g]
                        keep.extend(sorted({int(g[0]), int(g[0] + seg.argmax()), int(g[0] + seg.argmin()), int(g[-1])}))
                t, b, a = t[keep], b[keep], a[keep]
            out[name] = [t.tolist(), np.round(b, 3).tolist(), np.round(a, 3).tolist()]
        return out

    def take_events(self) -> list:
        ev = self.engine.events[self._ev_sent:]
        self._ev_sent = len(self.engine.events)
        return ev

    def set_chart(self, sym: str):
        if sym in self.symbols:
            self.chart_sym = sym
            self._buf = []

    def state(self) -> dict:
        eng = self.engine
        for a in eng.accounts.values():
            if a.positions:
                eng._equity(a)
        return {
            "now": self.now, "ended": self.ended, "chart": self.chart_sym, "blind": self.blind, "tz": self.tz,
            "symbols": self.symbols,
            "experts": self.experts(), "algo": self.algo_enabled,
            "quotes": {s: [round(q[0], 3), round(q[1], 3)] for s, q in eng.q.items()},
            "accounts": [a.snapshot() for a in eng.accounts.values()],
            "closed": sum(len(a.closed) for a in eng.accounts.values()),
            "dom": {s: d for s in self.symbols if s in eng.q
                    for d in [dom.snapshot(s, self.now, (eng.q[s][0] + eng.q[s][1]) / 2.0,
                                           self.dom_step.get(s, 1))] if d},
        }

    # --- benchmark ----------------------------------------------------------------------
    def _closed(self, tr: dict):
        tr["mirror_R"] = self._mirror(tr)
        self.save()

    def _mirror(self, tr: dict):
        """R of the opposite trade: same time, same stop distance, same exit time unless its stop
        is hit first, same account spread and costs. (you + mirror) / 2 = result of a random direction
        with your timing; (you - mirror) / 2 = what your direction added."""
        dist = tr.get("stop_dist")
        if not dist or tr["symbol"] not in self.sym:
            return None
        t, b, a = self.sym[tr["symbol"]]
        if len(t) == 0 or tr["open_ms"] < t[0]:
            return None
        i0 = int(np.searchsorted(t, tr["open_ms"], "left"))
        i1 = int(np.searchsorted(t, tr["close_ms"], "right"))
        if i1 - i0 < 1:
            return None
        acct = self.engine.accounts[tr["account"]]
        bid, ask = b[i0:i1].copy(), a[i0:i1].copy()
        br = acct.broker
        if br["spread_mode"] != "source":
            ms = br["min_spread"].get(tr["symbol"], 0.0)
            widen = np.ones(len(bid), bool) if br["spread_mode"] == "fixed" else (ask - bid) < ms
            mid = (bid + ask) / 2
            bid[widen], ask[widen] = mid[widen] - ms / 2, mid[widen] + ms / 2
        side = -tr["side"]
        entry = ask[0] if side > 0 else bid[0]
        px = bid if side > 0 else ask
        stop = entry - side * dist
        hit = np.flatnonzero((px - stop) * side <= 0)
        slip = br["slip_stop"].get(tr["symbol"], 0.0)
        exit_px = (px[hit[0]] - slip * side) if len(hit) else px[-1]
        r = (exit_px - entry) * side / dist
        if tr.get("risk_money"):
            r -= tr["commission"] / tr["risk_money"]
        return round(float(r), 4)

    # --- persistence --------------------------------------------------------------------
    def save(self):
        os.makedirs(STATE_DIR, exist_ok=True)
        eng = self.engine
        doc = {"cfg": self.cfg, "now": self.now, "events": eng.events[-2000:], "seq": eng._seq,
               "next_roll": eng.next_roll, "links": {str(k): v for k, v in eng.links.items()}, "accounts": {}}
        for a in eng.accounts.values():
            doc["accounts"][a.id] = {
                "balance": a.balance, "equity": a.equity, "day_start_balance": a.day_start_balance,
                "equity_high": a.equity_high, "ath": a.ath, "daily_triggered": a.daily_triggered,
                "overall_triggered": a.overall_triggered, "trigger_reason": a.trigger_reason,
                "failed": a.failed, "fail_reason": a.fail_reason, "target_hit": a.target_hit,
                "worst_daily_dd_pct": a.worst_daily_dd_pct, "worst_total_dd_pct": a.worst_total_dd_pct,
                "day_log": a.day_log, "curve": a.curve[-20000:], "closed": a.closed,
                "positions": [vars(p) for p in a.positions.values()],
                "orders": [vars(o) for o in a.orders.values()],
            }
        path = os.path.join(STATE_DIR, self.id + ".json")
        with IO_LOCK:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(doc, f)
            os.replace(path + ".tmp", path)
        self._saved_at = time.time()

    @classmethod
    def resume(cls, session_id: str, profiles: dict) -> "Session":
        with open(os.path.join(STATE_DIR, session_id + ".json"), encoding="utf-8") as f:
            doc = json.load(f)
        cfg = dict(doc["cfg"], start_ms=doc["now"])
        s = cls(cfg, profiles)
        s.start_ms = doc["cfg"]["start_ms"]
        s.cfg = doc["cfg"]
        eng = s.engine
        eng.events, eng._seq = doc["events"], doc["seq"]
        eng.next_roll = doc["next_roll"]
        eng.links = {int(k): v for k, v in doc["links"].items()}
        s._ev_sent = len(eng.events)
        for aid, st in doc["accounts"].items():
            a = eng.accounts[aid]
            for k in ("balance", "equity", "day_start_balance", "equity_high", "ath", "daily_triggered",
                      "overall_triggered", "trigger_reason", "failed", "fail_reason", "target_hit",
                      "worst_daily_dd_pct", "worst_total_dd_pct", "day_log", "curve", "closed"):
                setattr(a, k, st[k])
            a.positions = {p["id"]: Position(**p) for p in st["positions"]}
            a.orders = {o["id"]: Order(**o) for o in st["orders"]}
        return s


def list_saved() -> list[dict]:
    with IO_LOCK:
        return _list_saved()


def _list_saved() -> list[dict]:
    out = []
    if os.path.isdir(STATE_DIR):
        for name in sorted(os.listdir(STATE_DIR), reverse=True):
            if name.endswith(".json"):
                try:
                    with open(os.path.join(STATE_DIR, name), encoding="utf-8") as f:
                        doc = json.load(f)
                    out.append({"id": name[:-5], "symbols": doc["cfg"]["symbols"], "now": doc["now"],
                                "tz": doc["cfg"].get("tz") or "Europe/Berlin",
                                "pnl": {a["name"]: round(doc["accounts"][a["id"]]["balance"] - a["balance"], 2)
                                        for a in doc["cfg"]["accounts"]},
                                "sum_R": round(sum(t["R"] or 0 for a in doc["accounts"].values()
                                                   for t in a["closed"] if t["source"] != "copy"), 2),
                                "start_ms": doc["cfg"]["start_ms"], "blind": bool(doc["cfg"].get("blind")),
                                "accounts": [a["name"] for a in doc["cfg"]["accounts"]],
                                "trades": sum(len(a["closed"]) for a in doc["accounts"].values())})
                except Exception:
                    continue
    return out
