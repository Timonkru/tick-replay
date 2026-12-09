"""
Evaluation of a session: per account, and inside each account per source (hand, algo:<name>,
copy), per setup tag, per symbol and per exit reason. Every mean comes with n, SE and t.

Benchmark: the mirror trade (opposite direction, same time, same stop distance, same exit time
unless stopped earlier, same costs). (you + mirror) / 2 is what a coin flip earns with your
timing and management, (you - mirror) / 2 is what your choice of direction added.
"""
from __future__ import annotations

import math
from collections import defaultdict

from .engine import server_dt

MIN_N = 30      # below this a bucket is flagged as not reliable


def _mean_se_t(xs: list[float]):
    n = len(xs)
    if n == 0:
        return None, None, None
    m = sum(xs) / n
    if n < 2:
        return m, None, None
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    se = math.sqrt(var / n)
    return m, se, (m / se if se > 0 else None)


def merge_partials(trades: list[dict]) -> list[dict]:
    """One row per position: partial closes are summed."""
    by_id: dict = {}
    for tr in trades:
        k = (tr["account"], tr["id"])
        if k not in by_id:
            by_id[k] = dict(tr, parts=1, _mw=0.0, _ms=0.0)
            m = by_id[k]
        else:
            m = by_id[k]
            for f in ("lots", "gross", "commission", "pnl", "spread_cost", "slip_cost"):
                m[f] = round(m[f] + tr[f], 8)
            if m["risk_money"] and tr["risk_money"]:
                m["risk_money"] += tr["risk_money"]
            m["close_ms"], m["exit"], m["reason"] = tr["close_ms"], tr["exit"], tr["reason"]
            m["parts"] += 1
        if tr.get("mirror_R") is not None and tr.get("risk_money"):
            m["_mw"] += tr["risk_money"]
            m["_ms"] += tr["mirror_R"] * tr["risk_money"]
    out = []
    for m in by_id.values():
        m["R"] = round(m["pnl"] / m["risk_money"], 4) if m["risk_money"] else None
        m["mirror_R"] = round(m["_ms"] / m["_mw"], 4) if m["_mw"] else None
        del m["_mw"], m["_ms"]
        out.append(m)
    return sorted(out, key=lambda x: x["close_ms"])


def summarize(trades: list[dict]) -> dict:
    n = len(trades)
    rs = [t["R"] for t in trades if t["R"] is not None]
    pnl = [t["pnl"] for t in trades]
    wins = [p for p in pnl if p > 0]
    losses = [p for p in pnl if p < 0]
    m, se, tt = _mean_se_t(rs)
    by_day = defaultdict(float)
    for t in trades:
        if t["R"] is not None:
            by_day[server_dt(t["close_ms"]).strftime("%Y-%m-%d")] += t["R"]
    dm, dse, dt_ = _mean_se_t(list(by_day.values()))
    pair = [(t["R"], t["mirror_R"]) for t in trades if t["R"] is not None and t.get("mirror_R") is not None]
    edge = _mean_se_t([(a - b) / 2 for a, b in pair])
    coin = _mean_se_t([(a + b) / 2 for a, b in pair])
    top = sorted(rs, reverse=True)[:5]
    return {
        "n": n, "n_R": len(rs), "reliable": len(rs) >= MIN_N,
        "win_rate": len(wins) / n if n else None,
        "pnl": round(sum(pnl), 2),
        "profit_factor": round(sum(wins) / -sum(losses), 2) if losses and wins else None,
        "sum_R": round(sum(rs), 2) if rs else None,
        "avg_R": m, "se_R": se, "t_R": tt,
        "days": len(by_day), "avg_R_day": dm, "se_R_day": dse, "t_R_day": dt_,
        "best_R": max(rs) if rs else None, "worst_R": min(rs) if rs else None,
        "top5_sum_R": round(sum(top), 2) if rs else None,
        "rest_sum_R": round(sum(rs) - sum(top), 2) if rs else None,
        "avg_mfe_R": _mean_se_t([t["mfe_R"] for t in trades if t.get("mfe_R") is not None])[0],
        "avg_mae_R": _mean_se_t([t["mae_R"] for t in trades if t.get("mae_R") is not None])[0],
        "spread_cost": round(sum(t["spread_cost"] for t in trades), 2),
        "slip_cost": round(sum(t["slip_cost"] for t in trades), 2),
        "commission": round(sum(t["commission"] for t in trades), 2),
        "cost_R": round(sum((t["spread_cost"] + t["slip_cost"] + t["commission"]) / t["risk_money"]
                            for t in trades if t["risk_money"]) / len(rs), 4) if rs else None,
        "mirror_n": len(pair),
        "coin_flip_R": coin[0], "direction_edge_R": edge[0], "direction_edge_se": edge[1],
        "direction_edge_t": edge[2],
    }


def _groups(trades: list[dict], key) -> dict:
    g = defaultdict(list)
    for t in trades:
        g[key(t) or "(none)"].append(t)
    return {k: summarize(v) for k, v in sorted(g.items(), key=lambda kv: -len(kv[1]))}


def _max_dd(acct) -> dict:
    """Max drawdown in % of initial balance: on closed balance and on the per-minute equity samples."""
    def dd(series, start):
        hi, worst = start, 0.0
        for v in series:
            hi = max(hi, v)
            worst = max(worst, (hi - v) / acct.initial * 100.0)
        return round(worst, 3)
    return {"balance_dd_pct": dd([t["balance_after"] for t in acct.closed], acct.initial),
            "equity_dd_pct": dd([c[2] for c in acct.curve], acct.initial)}


def report(session) -> dict:
    eng = session.engine
    out = {"session": session.id, "start_ms": session.start_ms, "now": session.now, "blind": session.blind,
           "symbols": session.symbols, "accounts": []}
    for a in eng.accounts.values():
        trades = merge_partials(a.closed)
        ev = [e for e in eng.events if e["account"] == a.id]
        row = {
            "id": a.id, "name": a.name, "kind": a.kind, "currency": a.currency, "initial": a.initial,
            "balance": round(a.balance, 2), "return_pct": round((a.balance / a.initial - 1) * 100, 3),
            "summary": summarize(trades),
            "by_source": _groups(trades, lambda t: t["source"]),
            "by_tag": _groups(trades, lambda t: t["tag"]),
            "by_symbol": _groups(trades, lambda t: t["symbol"]),
            "by_reason": _groups(trades, lambda t: t["reason"]),
            "by_side": _groups(trades, lambda t: "long" if t["side"] > 0 else "short"),
            "drawdown": _max_dd(a),
            "worst_daily_dd_pct": round(a.worst_daily_dd_pct, 3),
            "worst_total_dd_pct": round(a.worst_total_dd_pct, 3),
            "guardian_triggers": sum(1 for e in ev if e["kind"] == "guardian" and "lock released" not in e["text"]),
            "guardian_closes": sum(1 for t in trades if t["reason"] in ("guardian", "guardian_sl")),
            "rejects": sum(1 for e in ev if e["kind"] == "reject"),
            "failed": a.failed, "fail_reason": a.fail_reason, "target_hit": a.target_hit,
            "days": a.day_log + ([{"day": "(open day)", "start": round(a.day_start_balance, 2),
                                   "end": round(a.balance, 2), "locked": a.trigger_reason
                                   if a.daily_triggered else ""}] if a.balance != a.day_start_balance else []),
            "curve": [[t["close_ms"], t["balance_after"]] for t in a.closed],
            "trades": trades,
        }
        if a.prop_rules:
            row["prop_limits"] = a.prop_rules
        out["accounts"].append(row)
    out["caveats"] = [
        "Replay is not live: no fear, no real fills, and you may recognise the day.",
        "Feed is Dukascopy, not FTMO or Pepperstone. Spread floor and slippage are model assumptions.",
        f"Buckets with fewer than {MIN_N} trades with R are not reliable. |t| >= 2 is the convention.",
        "t per trade overstates significance when trades cluster in a day; use the per-day t.",
        "Swap and FX-rate changes are not modelled.",
    ]
    return out


CSV_FIELDS = ["account", "account_kind", "id", "symbol", "side", "lots", "entry", "exit", "open_ms", "close_ms",
              "gross", "commission", "pnl", "risk_money", "R", "mirror_R", "stop_dist", "mfe_R", "mae_R",
              "spread_cost", "slip_cost", "source", "tag", "note", "reason", "parts", "parent"]


def trades_csv(session) -> str:
    import csv
    import io
    buf = io.StringIO()
    w = csv.DictWriter(buf, CSV_FIELDS, extrasaction="ignore")
    w.writeheader()
    for a in session.engine.accounts.values():
        for t in merge_partials(a.closed):
            w.writerow(t)
    return buf.getvalue()


def overview() -> dict:
    """All saved sessions together: what the home screen shows."""
    from .session import IO_LOCK
    with IO_LOCK:
        return _overview()


def _overview() -> dict:
    import json
    import os
    from .session import STATE_DIR
    own, rows, sessions = [], [], []
    if os.path.isdir(STATE_DIR):
        for name in sorted(os.listdir(STATE_DIR)):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(STATE_DIR, name), encoding="utf-8") as f:
                    doc = json.load(f)
            except Exception:
                continue
            kinds = {a["id"]: a["kind"] for a in doc["cfg"]["accounts"]}
            n = 0
            for aid, st in doc["accounts"].items():
                for t in merge_partials(st["closed"]):
                    t["account_kind"] = kinds.get(aid, t.get("account_kind"))
                    rows.append(t)
                    n += 1
                    if t["source"] != "copy":
                        own.append(t)
            sessions.append({"id": name[:-5], "trades": n})
    curve, acc = [], 0.0
    for t in own:
        if t["R"] is not None:
            acc += t["R"]
            curve.append(round(acc, 3))
    return {
        "sessions": len(sessions), "sessions_with_trades": sum(1 for s in sessions if s["trades"]),
        "summary": summarize(own),
        "hand": summarize([t for t in own if t["source"] == "hand"]),
        "algo": summarize([t for t in own if t["source"].startswith("algo")]),
        "by_account_kind": _groups(rows, lambda t: t["account_kind"]),
        "by_source": _groups(rows, lambda t: t["source"]),
        "by_tag": _groups(own, lambda t: t["tag"]),
        "by_symbol": _groups(own, lambda t: t["symbol"]),
        "curve_R": curve,
    }
