"""
Tick store access. One parquet per UTC day and symbol (time_ms UTC, bid, ask) in <ticks>/<SYMBOL>/, written by
tools/download_ticks.py (Dukascopy) or tools/import_ticks.py (your own CSV). The folder is set in replay/paths.py.
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from functools import lru_cache

import numpy as np
import pyarrow.parquet as pq

HERE = os.path.dirname(os.path.abspath(__file__))
from .paths import TICKS as ROOT              # noqa: E402
DAY_MS = 86_400_000
MIN_BYTES = 20_000          # smaller files are empty days (weekend, holiday)


def day_start_ms(d: date) -> int:
    return (d - date(1970, 1, 1)).days * DAY_MS


def ms_to_day(ms: int) -> date:
    return date(1970, 1, 1) + timedelta(days=ms // DAY_MS)


def _path(symbol: str, d: date) -> str:
    return os.path.join(ROOT, symbol, f"ticks_{d.isoformat()}.parquet")


def available_days(symbol: str) -> list[date]:
    folder = os.path.join(ROOT, symbol)
    out = []
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.startswith("ticks_") and name.endswith(".parquet"):
                p = os.path.join(folder, name)
                if os.path.getsize(p) >= MIN_BYTES and not os.path.exists(p[:-8] + ".missing.json"):
                    out.append(date.fromisoformat(name[6:16]))
    return sorted(out)


@lru_cache(maxsize=24)
def load_day(symbol: str, d: date):
    """Return (time_ms int64, bid float64, ask float64) for one UTC day, empty arrays if missing."""
    p = _path(symbol, d)
    if not os.path.exists(p) or os.path.getsize(p) < MIN_BYTES:
        z = np.zeros(0)
        return np.zeros(0, np.int64), z, z
    t = pq.read_table(p, columns=["time_ms", "bid", "ask"])
    return (t["time_ms"].to_numpy().astype(np.int64), t["bid"].to_numpy().astype(np.float64),
            t["ask"].to_numpy().astype(np.float64))


def bars_from_ticks(t: np.ndarray, px: np.ndarray, tf_ms: int) -> np.ndarray:
    """OHLC bars [start_ms, o, h, l, c] from a price series, aligned to the epoch."""
    if len(t) == 0:
        return np.zeros((0, 5))
    bucket = t // tf_ms
    starts = np.flatnonzero(np.r_[True, bucket[1:] != bucket[:-1]])
    out = np.empty((len(starts), 5))
    out[:, 0] = bucket[starts] * tf_ms
    out[:, 1] = px[starts]
    out[:, 2] = np.maximum.reduceat(px, starts)
    out[:, 3] = np.minimum.reduceat(px, starts)
    out[:, 4] = px[np.r_[starts[1:] - 1, len(px) - 1]]
    return out


@lru_cache(maxsize=64)
def _base_bars(symbol: str, d: date) -> np.ndarray:
    """5-second bid bars of a full day, base for every chart timeframe."""
    t, bid, _ = load_day(symbol, d)
    return bars_from_ticks(t, bid, 5000)


def _aggregate(base: np.ndarray, tf_ms: int) -> np.ndarray:
    if len(base) == 0 or tf_ms == 5000:
        return base
    bucket = (base[:, 0] // tf_ms).astype(np.int64)
    starts = np.flatnonzero(np.r_[True, bucket[1:] != bucket[:-1]])
    out = np.empty((len(starts), 5))
    out[:, 0] = bucket[starts] * tf_ms
    out[:, 1] = base[starts, 1]
    out[:, 2] = np.maximum.reduceat(base[:, 2], starts)
    out[:, 3] = np.minimum.reduceat(base[:, 3], starts)
    out[:, 4] = base[np.r_[starts[1:] - 1, len(base) - 1], 4]
    return out


def bars_until(symbol: str, end_ms: int, tf_sec: int, n: int = 600, max_days: int = 40) -> np.ndarray:
    """Up to n bars ending at end_ms (exclusive of later ticks): the last bar is the forming one."""
    tf_ms = tf_sec * 1000
    d = ms_to_day(end_ms)
    t, bid, _ = load_day(symbol, d)
    i = int(np.searchsorted(t, end_ms, "right"))
    parts = [bars_from_ticks(t[:i], bid[:i], tf_ms)]
    have = len(parts[0])
    for _ in range(max_days):
        if have >= n:
            break
        d -= timedelta(days=1)
        b = _aggregate(_base_bars(symbol, d), tf_ms)
        if len(b):
            parts.append(b)
            have += len(b)
    bars = np.concatenate(parts[::-1]) if have else np.zeros((0, 5))
    if len(bars) > 1:                       # a bar split by the day boundary: merge duplicates
        same = np.flatnonzero(bars[1:, 0] == bars[:-1, 0])
        for k in same[::-1]:
            bars[k, 2] = max(bars[k, 2], bars[k + 1, 2])
            bars[k, 3] = min(bars[k, 3], bars[k + 1, 3])
            bars[k, 4] = bars[k + 1, 4]
        if len(same):
            bars = np.delete(bars, same + 1, axis=0)
    return bars[-n:]
