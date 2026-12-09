"""
Tick-level matching engine with several accounts on one tick stream.

Each account sees its own bid/ask (broker spread model on top of the source ticks), fills
its own orders with latency and slippage, and enforces its own rule sets:
  * guardian   = logic of the Guardian expert (per-trade close, balance hard cap, equity trail,
                 overall stop, risk multiplier 1.0 -> min at overall-stop drawdown)
  * prop_rules = FTMO challenge limits (max daily loss, max total loss, profit target)
Accounts can mirror their trades to other accounts (copier).

Fill model
  market       fills on the first tick at/after submit + latency, at the account ask/bid
  stop / SL    fills at the first tick price that crossed the level (gap included) plus slip_stop
  limit / TP   fills at the limit price, never better
The engine does no I/O. Time is epoch milliseconds UTC.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .profiles import SYMBOLS

NY = ZoneInfo("America/New_York")
SERVER_OFFSET_H = 7          # broker server time = New York + 7 h (FTMO and Pepperstone)


def server_dt(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, NY).replace(tzinfo=None) + timedelta(hours=SERVER_OFFSET_H)


def next_server_midnight(ms: int) -> int:
    """Epoch ms of the next server midnight (= 17:00 New York) strictly after ms."""
    dt = datetime.fromtimestamp(ms / 1000, NY)
    target = dt.replace(hour=24 - SERVER_OFFSET_H, minute=0, second=0, microsecond=0)
    if dt >= target:
        target = (target + timedelta(days=1)).replace(hour=24 - SERVER_OFFSET_H)
    return int(target.timestamp() * 1000)


@dataclass
class Order:
    id: int
    account: str
    symbol: str
    side: int                 # +1 buy, -1 sell
    kind: str                 # market | stop | limit | close
    lots: float
    ref: float                # reference price for risk and slippage accounting
    active_ms: int
    price: float | None = None
    sl: float | None = None
    tp: float | None = None
    risk_pct: float | None = None
    source: str = "hand"
    tag: str = ""
    note: str = ""
    parent: int | None = None  # master position id (copier)
    pos_id: int | None = None  # for kind == close
    fraction: float = 1.0
    reason: str = "manual"
    oco: int | None = None     # cancel this order id when filled


@dataclass
class Position:
    id: int
    account: str
    symbol: str
    side: int
    lots: float
    entry: float
    open_ms: int
    sl: float | None
    tp: float | None
    initial_sl: float | None
    ref: float
    risk_money: float | None
    risk_pct: float | None
    source: str
    tag: str
    note: str
    commission: float = 0.0
    spread_cost: float = 0.0
    slip_cost: float = 0.0
    mfe: float = 0.0           # best excursion in price units
    mae: float = 0.0           # worst excursion in price units (<= 0)
    parent: int | None = None
    profit: float = 0.0        # floating, account currency, without commission
    nominal: bool = False      # no stop loss at entry: 1 R = account risk percent of balance


class Account:
    def __init__(self, id: str, name: str, kind: str, broker_key: str, broker: dict, balance: float,
                 risk_pct: float = 0.25, guardian: dict | None = None, prop_rules: dict | None = None,
                 copy_to: list[str] | None = None):
        self.id, self.name, self.kind = id, name, kind
        self.broker_key, self.broker = broker_key, broker
        self.currency = broker["currency"]
        self.initial = self.balance = float(balance)
        self.risk_pct = risk_pct
        self.guardian, self.prop_rules = guardian, prop_rules
        self.copy_to = list(copy_to or [])
        self.positions: dict[int, Position] = {}
        self.orders: dict[int, Order] = {}
        self.closed: list[dict] = []
        self.equity = self.balance
        self.day_start_balance = self.balance
        self.equity_high = self.balance        # intraday high (guardian trail)
        self.ath = self.balance                # all-time equity high, never below initial
        self.daily_triggered = False
        self.overall_triggered = False
        self.trigger_reason = ""
        self.failed = False
        self.fail_reason = ""
        self.target_hit = False
        self.worst_daily_dd_pct = 0.0          # deepest equity drop below day start, % of initial
        self.worst_total_dd_pct = 0.0          # deepest equity drop below initial, % of initial
        self.day_log: list[dict] = []
        self.curve: list[list[float]] = []     # [ms, balance, equity], one sample per minute
        self._curve_ms = 0

    # --- guardian ---------------------------------------------------------------------
    def multiplier(self) -> float:
        g = self.guardian
        if not g:
            return 1.0
        if self.daily_triggered:
            return 0.0
        dd = (self.ath - self.equity) / self.ath * 100.0
        if dd <= 0:
            return 1.0
        min_mult = g["min_risk_pct"] / g["risk_per_trade_pct"]
        m = 1.0 - (1.0 - min_mult) * (dd / g["overall_stop_pct"])
        return max(min_mult, min(1.0, m))

    def blocked(self) -> str:
        if self.failed:
            return "account failed: " + self.fail_reason
        g = self.guardian
        if g and not g["alert_only"] and (self.daily_triggered or self.overall_triggered):
            return "Guardian lock: " + self.trigger_reason
        return ""

    def snapshot(self) -> dict:
        g = self.guardian
        out = {
            "id": self.id, "name": self.name, "kind": self.kind, "broker": self.broker_key,
            "currency": self.currency, "initial": self.initial, "balance": round(self.balance, 2),
            "equity": round(self.equity, 2), "day_start": round(self.day_start_balance, 2),
            "risk_pct": self.risk_pct, "multiplier": round(self.multiplier(), 3), "blocked": self.blocked(),
            "failed": self.failed, "target_hit": self.target_hit, "copy_to": self.copy_to,
            "positions": [vars(p) for p in self.positions.values()],
            "orders": [vars(o) for o in self.orders.values() if o.kind != "close"],
            "n_closed": len(self.closed),
        }
        if g:
            n = len(self.positions)
            cap_ref = max(self.day_start_balance, self.balance)
            trail = g["equity_trail_base_pct"] + n * g["risk_per_trade_pct"]
            out["guardian"] = {
                "hard_stop": round(cap_ref * (1 - g["max_daily_loss_pct"] / 100), 2),
                "trail_stop": round(self.equity_high * (1 - trail / 100), 2),
                "overall_stop": round(self.ath * (1 - g["overall_stop_pct"] / 100), 2),
                "triggered": self.trigger_reason if (self.daily_triggered or self.overall_triggered) else "",
            }
        if self.prop_rules:
            r = self.prop_rules
            out["prop"] = {
                "daily_limit": round(self.day_start_balance - self.initial * r["max_daily_loss_pct"] / 100, 2),
                "total_limit": round(self.initial * (1 - r["max_total_loss_pct"] / 100), 2),
                "target": round(self.initial * (1 + r["profit_target_pct"] / 100), 2),
            }
        return out


class Engine:
    def __init__(self, usd_per: dict):
        self.usd_per = usd_per
        self.accounts: dict[str, Account] = {}
        self.q: dict[str, tuple[float, float]] = {}     # source bid/ask per symbol
        self.now = 0
        self.next_roll = 0
        self.events: list[dict] = []
        self.links: dict[int, list[list]] = {}          # master position id -> [[slave, "order"|"pos", id], ...]
        self.on_close = None                            # callback(trade dict)
        self._seq = 0

    # --- helpers ----------------------------------------------------------------------
    def add_account(self, acct: Account) -> Account:
        self.accounts[acct.id] = acct
        return acct

    def _id(self) -> int:
        self._seq += 1
        return self._seq

    def log(self, account: str, kind: str, text: str):
        self.events.append({"t": self.now, "account": account, "kind": kind, "text": text})

    def busy(self) -> bool:
        return any(a.positions or a.orders for a in self.accounts.values())

    def value(self, acct: Account, sym: str) -> float:
        """Account-currency value of a 1.0 price move for 1.0 lot."""
        spec = SYMBOLS[sym]
        return spec.contract * self.usd_per[spec.quote] / self.usd_per[acct.currency]

    def quote(self, acct: Account, sym: str) -> tuple[float, float]:
        return self._aq(acct, sym, *self.q[sym])

    @staticmethod
    def _aq(acct: Account, sym: str, bid: float, ask: float) -> tuple[float, float]:
        br = acct.broker
        mode = br["spread_mode"]
        if mode == "source":
            return bid, ask
        ms = br["min_spread"].get(sym, 0.0)
        if mode == "fixed" or ask - bid < ms:
            mid = (bid + ask) / 2
            return mid - ms / 2, mid + ms / 2
        return bid, ask

    def size(self, acct: Account, sym: str, ref: float, sl: float, risk_pct: float) -> float:
        dist = abs(ref - sl)
        if dist <= 0:
            return 0.0
        money = acct.balance * risk_pct / 100.0 * acct.multiplier()
        step = SYMBOLS[sym].lot_step
        return round(math.floor(money / (dist * self.value(acct, sym)) / step + 1e-9) * step, 8)

    # --- order entry ------------------------------------------------------------------
    def submit(self, account: str, symbol: str, side: int, kind: str = "market", price: float | None = None,
               sl: float | None = None, tp: float | None = None, lots: float | None = None,
               risk_pct: float | None = None, source: str = "hand", tag: str = "", note: str = "",
               parent: int | None = None, latency_ms: int | None = None) -> Order | None:
        acct = self.accounts[account]
        why = acct.blocked()
        if why:
            self.log(account, "reject", f"{symbol} order rejected, {why}")
            return None
        if symbol not in self.q:
            self.log(account, "reject", f"{symbol}: no quote yet")
            return None
        bid, ask = self.quote(acct, symbol)
        ref = price if kind in ("stop", "limit") else (ask if side > 0 else bid)
        if sl is not None and (ref - sl) * side <= 0:
            self.log(account, "reject", f"{symbol}: stop loss on the wrong side of the entry")
            return None
        if lots is None:
            if sl is None or risk_pct is None:
                self.log(account, "reject", f"{symbol}: risk sizing needs a stop loss")
                return None
            lots = self.size(acct, symbol, ref, sl, risk_pct)
        spec = SYMBOLS[symbol]
        if lots < spec.lot_min:
            self.log(account, "reject", f"{symbol}: size below minimum lot (multiplier {acct.multiplier():.2f})")
            return None
        if latency_ms is None:
            key = "copy" if source == "copy" else ("hand" if source == "hand" else "algo")
            latency_ms = acct.broker["latency_ms"][key]
        o = Order(self._id(), account, symbol, side, kind, lots, ref, self.now + latency_ms, price, sl, tp,
                  risk_pct, source, tag, note, parent)
        acct.orders[o.id] = o
        return o

    def cancel(self, account: str, order_id: int):
        o = self.accounts[account].orders.pop(order_id, None)
        if o:
            self.log(account, "cancel", f"{o.symbol} {o.kind} order cancelled")

    def modify(self, account: str, item_id: int, sl=..., tp=..., price=..., lots=...):
        acct = self.accounts[account]
        item = acct.positions.get(item_id) or acct.orders.get(item_id)
        if not item:
            return
        if sl is not ...:
            item.sl = sl
        if tp is not ...:
            item.tp = tp
        if price is not ... and isinstance(item, Order):
            item.price = item.ref = price
        if lots is not ... and lots and isinstance(item, Order) and item.kind != "close":
            spec = SYMBOLS[item.symbol]                      # pending order: new fixed volume, no risk sizing any more
            new = round(math.floor(lots / spec.lot_step + 1e-9) * spec.lot_step, 8)
            if new >= spec.lot_min:
                item.lots, item.risk_pct = new, None
        if isinstance(item, Position):
            for slave, what, cid in self.links.get(item.id, []):
                if sl is not ... or tp is not ...:
                    self.modify(slave, cid, sl=sl, tp=tp)

    def close(self, account: str, pos_id: int, fraction: float = 1.0, reason: str = "manual",
              source: str = "hand"):
        """Market close with latency (hand or algo decision)."""
        acct = self.accounts[account]
        p = acct.positions.get(pos_id)
        if not p:
            return
        key = "copy" if source == "copy" else ("hand" if source == "hand" else "algo")
        o = Order(self._id(), account, p.symbol, -p.side, "close", p.lots, 0.0,
                  self.now + acct.broker["latency_ms"][key], pos_id=pos_id, fraction=fraction, reason=reason)
        acct.orders[o.id] = o

    def close_all(self, account: str, reason: str = "manual", source: str = "hand"):
        acct = self.accounts[account]
        for o in list(acct.orders.values()):
            if o.kind != "close":
                del acct.orders[o.id]
        for pid in list(acct.positions):
            self.close(account, pid, 1.0, reason, source)

    def flush(self, symbol: str):
        """Re-run the last quote of a symbol through the matching logic, e.g. right after an
        order was placed while the clock stands still."""
        if symbol in self.q:
            self.on_tick(symbol, self.now, *self.q[symbol])

    # --- tick processing --------------------------------------------------------------
    def set_quote(self, sym: str, t: int, bid: float, ask: float):
        """Idle path: only remember the latest quote (no orders or positions anywhere)."""
        self.q[sym] = (bid, ask)

    def set_time(self, t: int):
        self.now = t
        if t >= self.next_roll:
            self._roll(t)

    def on_tick(self, sym: str, t: int, bid: float, ask: float):
        self.now = t
        self.q[sym] = (bid, ask)
        if t >= self.next_roll:
            self._roll(t)
        for acct in self.accounts.values():
            if not acct.positions and not acct.orders:
                continue
            b, a = self._aq(acct, sym, bid, ask)
            if acct.orders:
                for o in list(acct.orders.values()):
                    if o.symbol != sym or t < o.active_ms or o.id not in acct.orders:
                        continue
                    if o.kind == "market":
                        slip = acct.broker["slip_market"].get(sym, 0.0)
                        self._fill(acct, o, (a + slip) if o.side > 0 else (b - slip), b, a)
                    elif o.kind == "close":
                        del acct.orders[o.id]
                        p = acct.positions.get(o.pos_id)
                        if p:
                            self._close(acct, p, b if p.side > 0 else a, o.reason, o.fraction)
                    elif o.kind == "stop":
                        if (o.side > 0 and a >= o.price) or (o.side < 0 and b <= o.price):
                            slip = acct.broker["slip_stop"].get(sym, 0.0)
                            self._fill(acct, o, (a + slip) if o.side > 0 else (b - slip), b, a)
                    elif o.kind == "limit":
                        if (o.side > 0 and a <= o.price) or (o.side < 0 and b >= o.price):
                            self._fill(acct, o, o.price, b, a)
            if acct.positions:
                for p in list(acct.positions.values()):
                    if p.symbol != sym:
                        continue
                    px = b if p.side > 0 else a
                    exc = (px - p.entry) * p.side
                    if exc > p.mfe:
                        p.mfe = exc
                    elif exc < p.mae:
                        p.mae = exc
                    if p.sl is not None and (px - p.sl) * p.side <= 0:
                        slip = acct.broker["slip_stop"].get(sym, 0.0)
                        self._close(acct, p, px - slip * p.side, "sl")
                    elif p.tp is not None and (px - p.tp) * p.side >= 0:
                        self._close(acct, p, p.tp, "tp")
                self._risk_check(acct)
            if t - acct._curve_ms >= 60_000:
                acct._curve_ms = t
                acct.curve.append([t, round(acct.balance, 2), round(acct.equity, 2)])

    # --- fills ------------------------------------------------------------------------
    def _fill(self, acct: Account, o: Order, px: float, b: float, a: float):
        del acct.orders[o.id]
        why = acct.blocked()
        if why:                                          # Guardian closes new deals on a locked day
            self.log(acct.id, "reject", f"{o.symbol} fill refused, {why}")
            return
        val = self.value(acct, o.symbol)
        comm = acct.broker["commission_per_lot_side"].get(o.symbol, 0.0) * o.lots
        nominal = o.sl is None
        # without a stop there is no trade risk: R is then measured against the account's risk unit
        risk = acct.balance * acct.risk_pct / 100.0 if nominal else abs(o.ref - o.sl) * o.lots * val
        p = Position(self._id(), acct.id, o.symbol, o.side, o.lots, px, self.now, o.sl, o.tp, o.sl, o.ref, risk,
                     o.risk_pct, o.source, o.tag, o.note, commission=comm, parent=o.parent, nominal=nominal)
        p.spread_cost = (a - b) / 2 * o.lots * val
        p.slip_cost = (px - o.ref) * o.side * o.lots * val if o.kind != "limit" else 0.0
        acct.positions[p.id] = p
        if o.oco is not None:
            acct.orders.pop(o.oco, None)
        self.log(acct.id, "fill", f"{'BUY' if o.side > 0 else 'SELL'} {o.lots:g} {o.symbol} @ {px:.2f} "
                                  f"({o.kind}, {o.source})")
        if o.parent is not None:                         # this is a copy: register on the master link
            for link in self.links.get(o.parent, []):
                if link[0] == acct.id and link[1] == "order" and link[2] == o.id:
                    link[1], link[2] = "pos", p.id
        elif acct.copy_to:
            links = self.links.setdefault(p.id, [])
            master_risk_pct = o.risk_pct
            if master_risk_pct is None and risk:
                master_risk_pct = risk / acct.balance * 100.0
            for sid in acct.copy_to:
                slave = self.accounts[sid]
                lots = None if (master_risk_pct and p.sl is not None) else round(
                    o.lots * slave.balance / acct.balance / SYMBOLS[o.symbol].lot_step) * SYMBOLS[o.symbol].lot_step
                c = self.submit(sid, o.symbol, o.side, "market", sl=p.sl, tp=p.tp, lots=lots,
                                risk_pct=master_risk_pct if lots is None else None, source="copy",
                                tag=o.tag, note=o.note, parent=p.id)
                if c:
                    links.append([sid, "order", c.id])

    def _close(self, acct: Account, p: Position, px: float, reason: str, fraction: float = 1.0):
        spec = SYMBOLS[p.symbol]
        lots = p.lots
        if fraction < 1.0:
            part = round(math.floor(p.lots * fraction / spec.lot_step + 1e-9) * spec.lot_step, 8)
            if spec.lot_min <= part < p.lots:
                lots = part
        share = lots / p.lots
        val = self.value(acct, p.symbol)
        b, a = self.quote(acct, p.symbol)
        gross = (px - p.entry) * p.side * lots * val
        comm = p.commission * share + acct.broker["commission_per_lot_side"].get(p.symbol, 0.0) * lots
        net = gross - comm
        risk = p.risk_money * share if p.risk_money else None
        dist = abs(p.ref - p.initial_sl) if p.initial_sl is not None else None
        slip_exit = (p.sl - px) * p.side * lots * val if reason == "sl" else 0.0
        trade = {
            "id": p.id, "account": acct.id, "account_kind": acct.kind, "symbol": p.symbol, "side": p.side,
            "lots": lots, "entry": p.entry, "exit": px, "open_ms": p.open_ms, "close_ms": self.now,
            "gross": round(gross, 2), "commission": round(comm, 2), "pnl": round(net, 2),
            "risk_money": round(risk, 2) if risk else None, "R": round(net / risk, 4) if risk else None,
            "stop_dist": dist, "source": p.source, "tag": p.tag, "note": p.note, "reason": reason,
            "mfe_R": round(p.mfe / dist, 3) if dist else None, "mae_R": round(p.mae / dist, 3) if dist else None,
            "spread_cost": round(p.spread_cost * share + (a - b) / 2 * lots * val, 2),
            "slip_cost": round(p.slip_cost * share + slip_exit, 2),
            "parent": p.parent, "partial": lots < p.lots, "mirror_R": None, "risk_nominal": p.nominal,
            "balance_after": round(acct.balance + net, 2),
        }
        acct.balance += net
        acct.closed.append(trade)
        if lots < p.lots:
            keep = 1.0 - share
            p.lots = round(p.lots - lots, 8)
            p.commission *= keep
            p.spread_cost *= keep
            p.slip_cost *= keep
            if p.risk_money:
                p.risk_money *= keep
        else:
            del acct.positions[p.id]
        r_txt = f", {trade['R']:+.2f} R" if trade["R"] is not None else ""
        self.log(acct.id, "close", f"{p.symbol} closed @ {px:.2f} ({reason}), {net:+.2f} {acct.currency}{r_txt}")
        full = p.id not in acct.positions
        for slave, what, cid in self.links.get(p.id, []):
            if what == "order":
                if full:                                 # master gone before the copy was filled
                    self.accounts[slave].orders.pop(cid, None)
            else:
                self.close(slave, cid, 1.0 if full else fraction, "copy:" + reason, "copy")
        if full:
            self.links.pop(p.id, None)
        if self.on_close:
            self.on_close(trade)

    # --- rules ------------------------------------------------------------------------
    def _equity(self, acct: Account) -> float:
        eq = acct.balance
        for p in acct.positions.values():
            b, a = self.quote(acct, p.symbol)
            p.profit = ((b if p.side > 0 else a) - p.entry) * p.side * p.lots * self.value(acct, p.symbol)
            eq += p.profit - p.commission
        acct.equity = eq
        return eq

    def _force_flat(self, acct: Account, reason: str, pending: bool = True):
        if pending:
            acct.orders.clear()
        for p in list(acct.positions.values()):
            b, a = self.quote(acct, p.symbol)
            self._close(acct, p, b if p.side > 0 else a, reason)
        self._equity(acct)

    def _risk_check(self, acct: Account):
        eq = self._equity(acct)
        g = acct.guardian
        if g:
            if not g["alert_only"]:                      # per-trade guillotine
                max_loss = acct.balance * g["risk_per_trade_pct"] / 100.0
                hit = [p for p in acct.positions.values() if p.profit < -max_loss]
                for p in hit:
                    b, a = self.quote(acct, p.symbol)
                    self._close(acct, p, b if p.side > 0 else a, "guardian_sl")
                if hit:
                    eq = self._equity(acct)
            if eq > acct.equity_high:
                acct.equity_high = eq
            if eq > acct.ath:
                acct.ath = eq
            if not acct.daily_triggered:
                cap_ref = max(acct.day_start_balance, acct.balance)
                n = len(acct.positions)
                trail = g["equity_trail_base_pct"] + n * g["risk_per_trade_pct"]
                reason = ""
                if eq < cap_ref * (1 - g["max_daily_loss_pct"] / 100.0):
                    reason = "BALANCE CAP"
                elif eq <= acct.equity_high * (1 - trail / 100.0):
                    reason = "EQUITY TRAIL"
                if reason:
                    acct.daily_triggered, acct.trigger_reason = True, reason
                    self.log(acct.id, "guardian", f"Guardian {reason}: equity {eq:.2f}, day locked")
                    if not g["alert_only"]:
                        self._force_flat(acct, "guardian", g["close_pending"])
                    eq = acct.equity
            if not acct.overall_triggered and eq <= acct.ath * (1 - g["overall_stop_pct"] / 100.0):
                acct.overall_triggered, acct.trigger_reason = True, "OVERALL STOP"
                self.log(acct.id, "guardian", f"Guardian OVERALL STOP: equity {eq:.2f}")
                if not g["alert_only"]:
                    self._force_flat(acct, "guardian", g["close_pending"])
                eq = acct.equity
        daily_dd = (acct.day_start_balance - eq) / acct.initial * 100.0
        total_dd = (acct.initial - eq) / acct.initial * 100.0
        if daily_dd > acct.worst_daily_dd_pct:
            acct.worst_daily_dd_pct = daily_dd
        if total_dd > acct.worst_total_dd_pct:
            acct.worst_total_dd_pct = total_dd
        r = acct.prop_rules
        if r and not acct.failed:
            if daily_dd > r["max_daily_loss_pct"]:
                acct.failed, acct.fail_reason = True, "max daily loss"
            elif total_dd > r["max_total_loss_pct"]:
                acct.failed, acct.fail_reason = True, "max total loss"
            if acct.failed:
                self.log(acct.id, "breach", f"PROP RULE BREACH ({acct.fail_reason}): equity {eq:.2f}")
                self._force_flat(acct, "breach")
            elif (not acct.target_hit and not acct.positions
                  and acct.balance >= acct.initial * (1 + r["profit_target_pct"] / 100.0)):
                acct.target_hit = True
                self.log(acct.id, "target", f"Profit target reached: balance {acct.balance:.2f}")

    def _roll(self, t: int):
        first = self.next_roll == 0
        label = (server_dt(t) - timedelta(days=1)).strftime("%Y-%m-%d")
        self.next_roll = next_server_midnight(t)
        if first:
            return
        for acct in self.accounts.values():
            if acct.positions:
                self._equity(acct)
            if acct.balance != acct.day_start_balance or acct.daily_triggered:
                acct.day_log.append({"day": label, "start": round(acct.day_start_balance, 2),
                                     "end": round(acct.balance, 2), "locked": acct.trigger_reason
                                     if acct.daily_triggered else ""})
            acct.day_start_balance = acct.balance
            acct.equity_high = acct.equity
            if acct.daily_triggered:
                acct.daily_triggered = False
                if not acct.overall_triggered:
                    acct.trigger_reason = ""
                self.log(acct.id, "guardian", "New trading day: Guardian lock released")
