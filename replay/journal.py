"""
Trade journal analyzer inside the replay.

Port of the command line trade_journal_analyzer.py: reads a trade history from a CSV export and
returns win rate, profit factor, drawdown, streaks, equity curve and the breakdown by weekday and symbol.
Added here: the same analysis for trades made in the replay, the mean trade with n, SE and t, and the
breakdown by side and by hour of the entry.

CSV formats that are read: the FTMO export (Ticket, Öffnen, Typ, Lots, Symbol, Preis, ..., Schließung, Preis,
Swap, Kommission, Gewinn), MT5 history tables (Time and Price appear twice: open and close), cTrader, the MT5
MT5 tester trade lists (*.trades.csv) and the export of this app. Times are taken as written in
the file (no time zone shift); for replay trades that is broker server time, as an MT5 export would show.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import re
from collections import defaultdict
from datetime import datetime, timezone

from .engine import server_dt
from .stats import MIN_N, merge_partials

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.abspath(os.path.join(HERE, "..", "state"))
JOURNAL_DIR = os.path.join(STATE, "journals")
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

ALIASES = {
    "ticket": ["ticket", "order", "id", "position", "pos", "deal"],
    "symbol": ["symbol", "instrument"],
    "type": ["type", "typ", "direction", "side"],
    "open_time": ["open time", "opening time", "entry time", "öffnen", "open_ms", "t_in", "time"],
    "close_time": ["close time", "closing time", "exit time", "schließung", "close_ms", "t_out"],
    "open_price": ["open price", "entry price", "opening", "price_in", "entry", "price", "preis"],
    "close_price": ["close price", "exit price", "closing", "price_out", "exit"],
    "volume": ["volume", "lots", "quantity", "vol", "size"],
    "profit": ["profit", "gross", "net profit", "p/l", "gewinn", "pnl"],
    "net": ["pnl"],
    "commission": ["commission", "comm", "kommission"],
    "swap": ["swap"],
    "comment": ["comment", "notes", "note", "tag"],
}
DATE_FORMATS = ["%Y.%m.%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y.%m.%d %H:%M", "%Y-%m-%d %H:%M", "%d.%m.%Y %H:%M:%S",
                "%d.%m.%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%m/%d/%Y %H:%M:%S", "%Y-%m-%dT%H:%M:%S"]


def _wall_ms(dt: datetime) -> int:
    """A naive wall-clock time as epoch ms (read back with time zone UTC, so it shows as written)."""
    return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _parse_time(s: str) -> int:
    s = s.strip()
    if s.isdigit() and len(s) >= 12:                      # epoch ms (export of this app): show as server time
        return _wall_ms(server_dt(int(s)))
    s = re.sub(r"(:\d\d)[.,]\d+$", lambda m: m.group(1), s)      # drop fractional seconds
    for fmt in DATE_FORMATS:
        try:
            return _wall_ms(datetime.strptime(s, fmt))
        except ValueError:
            continue
    raise ValueError(f"cannot read the date {s!r}")


def _parse_num(s: str) -> float:
    s = (s or "").strip().replace(" ", "").replace(" ", "")
    if not s:
        return 0.0
    if "," in s and "." in s:                              # 1.234,56 or 1,234.56: the last one is the decimal mark
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    return float(s)


def _side(v: str):
    v = v.strip().lower()
    if v in ("buy", "long", "l", "1", "+1", "1.0"):
        return 1
    if v in ("sell", "short", "s", "-1", "-1.0"):
        return -1
    return None


def parse_csv(text: str) -> tuple[list[dict], dict]:
    """Trades from a CSV text. Returns (trades sorted by close time, info about what was read)."""
    text = text.lstrip("﻿")
    first = text.split("\n", 1)[0]
    delim = "\t" if "\t" in first else ";" if ";" in first else ","
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    if not rows:
        raise ValueError("the file is empty")
    head = [h.strip().lower() for h in rows[0]]
    col: dict[str, int] = {}
    for field, names in ALIASES.items():
        for nm in names:
            hits = [i for i, h in enumerate(head) if h == nm]
            if not hits:
                continue
            if field in ("open_time", "open_price"):
                col[field] = hits[0]
                if len(hits) > 1:                          # Time / Price twice in a row of headers: open, then close
                    col.setdefault("close_time" if field == "open_time" else "close_price", hits[1])
            else:
                col.setdefault(field, hits[0])
            break
    missing = [f for f in ("type", "open_time", "close_time", "profit") if f not in col]
    if missing:
        raise ValueError("columns not found: " + ", ".join(missing) + ". Headers in the file: " + ", ".join(rows[0]))
    own_net = "net" in col and "gross" in head              # export of this app: pnl is already net of commission
    trades, skipped = [], 0
    for r in rows[1:]:
        def cell(f):
            i = col.get(f)
            return r[i].strip() if i is not None and i < len(r) else ""
        try:
            side = _side(cell("type"))
            if side is None:
                if any(c.strip() for c in r):
                    skipped += 1
                continue
            profit, comm, swap = _parse_num(cell("profit")), _parse_num(cell("commission")), _parse_num(cell("swap"))
            net = _parse_num(cell("net")) if own_net else profit + comm + swap
            trades.append({
                "ticket": cell("ticket"), "symbol": cell("symbol"), "side": side,
                "open_ms": _parse_time(cell("open_time")), "close_ms": _parse_time(cell("close_time")),
                "open_price": _parse_num(cell("open_price")), "close_price": _parse_num(cell("close_price")),
                "volume": _parse_num(cell("volume")), "net": round(net, 2), "comment": cell("comment"),
            })
        except (ValueError, IndexError):
            skipped += 1
    trades.sort(key=lambda t: t["close_ms"])
    return trades, {"rows": len(rows) - 1, "skipped": skipped, "columns": {k: rows[0][i] for k, i in col.items()}}


def _group(pnls: list[float]) -> dict:
    n = len(pnls)
    m = sum(pnls) / n
    se = math.sqrt(sum((p - m) ** 2 for p in pnls) / (n - 1) / n) if n > 1 else None
    return {"n": n, "net": round(sum(pnls), 2), "avg": round(m, 2),
            "win_rate": sum(1 for p in pnls if p > 0) / n * 100,
            "se": None if se is None else round(se, 2), "t": round(m / se, 2) if se else None, "reliable": n >= MIN_N}


def _by(trades: list[dict], key, order=None) -> dict:
    g = defaultdict(list)
    for t in trades:
        g[key(t)].append(t["net"])
    keys = [k for k in order if k in g] if order else sorted(g, key=lambda k: -sum(g[k]))
    return {str(k): _group(g[k]) for k in keys}


def analyze(trades: list[dict], initial: float = 10000.0) -> dict:
    """Statistics as in the original analyzer, in the money of the account."""
    if not trades:
        return {"n": 0}
    net = [t["net"] for t in trades]
    winners = [p for p in net if p > 0]
    losers = [p for p in net if p <= 0]                    # as in the original: a flat trade counts as not won
    gross_profit, gross_loss = sum(winners), abs(sum(losers))
    equity = [initial]
    for p in net:
        equity.append(round(equity[-1] + p, 2))
    peak, max_dd, max_dd_pct = initial, 0.0, 0.0
    for eq in equity:
        peak = max(peak, eq)
        if peak - eq > max_dd:
            max_dd, max_dd_pct = peak - eq, (peak - eq) / peak * 100 if peak > 0 else 0.0
    win_streak = lose_streak = cur = 0
    for p in net:
        cur = (cur + 1 if cur > 0 else 1) if p > 0 else (cur - 1 if cur < 0 else -1)
        win_streak, lose_streak = max(win_streak, cur), max(lose_streak, -cur)
    g = _group(net)
    dur = [(t["close_ms"] - t["open_ms"]) / 60000 for t in trades]
    utc = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc)   # noqa: E731
    return {
        "n": len(trades), "winners": len(winners), "losers": len(losers), "win_rate": g["win_rate"],
        "gross_profit": round(gross_profit, 2), "gross_loss": round(gross_loss, 2), "net_profit": g["net"],
        "profit_factor": round(gross_profit / gross_loss, 2) if gross_loss > 0 else None,
        "avg_win": round(gross_profit / len(winners), 2) if winners else 0.0,
        "avg_loss": round(-gross_loss / len(losers), 2) if losers else 0.0,
        "largest_win": max(winners) if winners else 0.0, "largest_loss": min(losers) if losers else 0.0,
        "max_drawdown": round(max_dd, 2), "max_drawdown_pct": round(max_dd_pct, 2),
        "max_win_streak": win_streak, "max_lose_streak": lose_streak,
        "avg_duration_min": round(sum(dur) / len(dur), 1),
        "avg_trade": g["avg"], "se_trade": g["se"], "t_trade": g["t"], "reliable": g["reliable"],
        "initial": initial, "start_ms": min(t["close_ms"] for t in trades), "end_ms": max(t["close_ms"] for t in trades),
        "equity": equity, "pnl": net,
        "by_weekday": _by(trades, lambda t: WEEKDAYS[utc(t["close_ms"]).weekday()], WEEKDAYS),
        "by_symbol": _by(trades, lambda t: t["symbol"] or "(none)"),
        "by_side": _by(trades, lambda t: "long" if t["side"] > 0 else "short", ["long", "short"]),
        "by_hour": _by(trades, lambda t: utc(t["open_ms"]).hour, list(range(24))),
        "trades": trades[-300:],
    }


# ---------------------------------------------------------------------------------------------- imported files
def _safe(name: str) -> str:
    name = os.path.basename(str(name).replace("\\", "/"))
    name = "".join(ch if ch.isalnum() or ch in " -_.()" else "_" for ch in name).strip().lstrip(".")
    if not name.lower().endswith((".csv", ".txt", ".tsv")):
        raise ValueError("a journal is a CSV file (export of the trade history)")
    return name


def list_files() -> list[str]:
    return sorted(f for f in os.listdir(JOURNAL_DIR)) if os.path.isdir(JOURNAL_DIR) else []


def save_file(name: str, text: str) -> str:
    name = _safe(name)
    trades, _ = parse_csv(text)
    if not trades:
        raise ValueError("no trades found in this file (rows need Buy/Sell, open and close time, profit)")
    os.makedirs(JOURNAL_DIR, exist_ok=True)
    with open(os.path.join(JOURNAL_DIR, name), "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return name


def read_file(name: str) -> tuple[list[dict], dict]:
    with open(os.path.join(JOURNAL_DIR, _safe(name)), encoding="utf-8") as f:
        return parse_csv(f.read())


def remove_file(name: str):
    """Move an imported journal to state/trash (nothing is erased)."""
    name = _safe(name)
    src = os.path.join(JOURNAL_DIR, name)
    if os.path.exists(src):
        os.makedirs(os.path.join(STATE, "trash"), exist_ok=True)
        os.replace(src, os.path.join(STATE, "trash", name))


# ---------------------------------------------------------------------------------------------- replay trades
def _from_replay(t: dict, blind: bool) -> dict:
    return {"ticket": str(t["id"]), "symbol": t["symbol"], "side": t["side"],
            "open_ms": _wall_ms(server_dt(t["open_ms"])), "close_ms": _wall_ms(server_dt(t["close_ms"])),
            "open_price": t["entry"], "close_price": t["exit"], "volume": t["lots"], "net": round(t["pnl"], 2),
            "comment": " ".join(x for x in (t.get("source", ""), t.get("tag", "")) if x), "blind": blind}


def _saved_docs() -> list[dict]:
    from .session import IO_LOCK, STATE_DIR
    out = []
    with IO_LOCK:
        if os.path.isdir(STATE_DIR):
            for name in sorted(os.listdir(STATE_DIR)):
                if name.endswith(".json"):
                    try:
                        with open(os.path.join(STATE_DIR, name), encoding="utf-8") as f:
                            out.append(json.load(f))
                    except Exception:
                        continue
    return out


def replay_accounts() -> list[dict]:
    """Account names that have closed trades in the saved sessions."""
    out: dict[str, int] = {}
    for doc in _saved_docs():
        for a in doc["cfg"]["accounts"]:
            n = len(merge_partials(doc["accounts"][a["id"]]["closed"]))
            if n:
                out[a["name"]] = out.get(a["name"], 0) + n
    return [{"name": k, "trades": v} for k, v in out.items()]


def replay_trades(account_name: str) -> tuple[list[dict], float]:
    """All closed trades of the accounts with this name over all saved sessions, and its starting balance."""
    trades, initial = [], 10000.0
    for doc in _saved_docs():
        for a in doc["cfg"]["accounts"]:
            if a["name"] == account_name:
                initial = float(a["balance"])
                blind = bool(doc["cfg"].get("blind"))
                trades += [_from_replay(t, blind) for t in merge_partials(doc["accounts"][a["id"]]["closed"])]
    return trades, initial


def session_trades(session, account_id: str) -> tuple[list[dict], float]:
    a = session.engine.accounts[account_id]
    return [_from_replay(t, session.blind) for t in merge_partials(a.closed)], a.initial
