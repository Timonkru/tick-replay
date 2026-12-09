"""
Depth of market for the replay: a futures order book (one snapshot per second) read from a cache file per
symbol and day (<dom>/<SYMBOL>/dom_YYYY-MM-DD.npz, format in docs/DATA.md). Without such files the ladder is a
plain price ladder for order entry.

The book belongs to the future, the replay trades the CFD. The snapshot is pinned to the CFD mid price
(future mid -> CFD mid), the measured difference is reported as `basis`. Only the state at or before the
session clock is ever returned, so the ladder cannot leak the future.

Coarse ladder (as in a classic order flow ladder): with step_ticks > 1 the tick levels are summed into rows of
step_ticks ticks, on the future's own price grid, and the volume traded so far that day is added per row
(bought = buyer was the aggressor). Needs a cache file that holds depth and trades (see build_dom_cache.py);
an older file only has the best 10 levels and is marked `shallow`.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from functools import lru_cache

import numpy as np

from .paths import DOM as ROOT                 # noqa: E402
MAX_AGE_MS = 5_000          # older than this = the book file has a gap here: show nothing
FLOW_WINDOW_MS = 60_000


@lru_cache(maxsize=16)
def load(symbol: str, day: str):
    path = os.path.join(ROOT, symbol, f"dom_{day}.npz")
    if not os.path.exists(path):
        return None
    z = np.load(path)
    d = {k: z[k] for k in ("t_ms", "bid_px", "bid_sz", "ask_px", "ask_sz")}
    d["cum_buy"] = np.cumsum(z["buy"].astype(np.int64))
    d["cum_sell"] = np.cumsum(z["sell"].astype(np.int64))
    d["tick"] = float(z["tick"])
    d["source"] = str(z["source"])
    d["deep"] = "depth_bid" in z.files
    if d["deep"]:
        for k in ("depth_bid", "depth_ask", "tr_t", "tr_sz", "tr_side"):
            d[k] = z[k]
        d["tr_idx"] = np.round(z["tr_px"] / d["tick"]).astype(np.int64)      # trade price as a tick index
    d["_vap"] = {}                                                            # step -> (trades used, bought, sold)
    return d


def _vap(d, upto: int, st: int):
    """Volume bought and sold per row key up to trade number `upto`; extended in place while the clock moves on."""
    n, bought, sold = d["_vap"].get(st, (0, {}, {}))
    if upto < n:
        n, bought, sold = 0, {}, {}
    if upto > n:
        keys = d["tr_idx"][n:upto] // st
        sz, side = d["tr_sz"][n:upto], d["tr_side"][n:upto]
        for tgt, mask in ((bought, side > 0), (sold, side < 0)):
            if mask.any():
                u, inv = np.unique(keys[mask], return_inverse=True)
                for k, v in zip(u.tolist(), np.bincount(inv, weights=sz[mask]).astype(np.int64).tolist()):
                    tgt[k] = tgt.get(k, 0) + v
    d["_vap"][st] = (upto, bought, sold)
    return bought, sold


def days(symbol: str) -> list[str]:
    folder = os.path.join(ROOT, symbol)
    if not os.path.isdir(folder):
        return []
    return sorted(f[4:-4] for f in os.listdir(folder) if f.startswith("dom_") and f.endswith(".npz"))


def snapshot(symbol: str, ms: int, mid: float, step_ticks: int = 1, rows: int = 48):
    d = load(symbol, datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d"))
    if d is None or len(d["t_ms"]) == 0:
        return None
    t = d["t_ms"]
    i = int(np.searchsorted(t, ms, "right")) - 1
    if i < 0 or ms - int(t[i]) > MAX_AGE_MS:
        return None
    shift = mid - (float(d["bid_px"][i, 0]) + float(d["ask_px"][i, 0])) / 2.0
    j = int(np.searchsorted(t, ms - FLOW_WINDOW_MS, "right")) - 1
    buy = int(d["cum_buy"][i] - (d["cum_buy"][j] if j >= 0 else 0))
    sell = int(d["cum_sell"][i] - (d["cum_sell"][j] if j >= 0 else 0))
    out = {"basis": round(-shift, 2), "tick": d["tick"], "source": d["source"], "buy_1m": buy, "sell_1m": sell,
           "step": 1, "shallow": not d["deep"], "vap": []}
    st = max(1, int(step_ticks))
    if not d["deep"]:
        out["bids"] = [[round(float(p) + shift, 2), int(s)] for p, s in zip(d["bid_px"][i], d["bid_sz"][i])]
        out["asks"] = [[round(float(p) + shift, 2), int(s)] for p, s in zip(d["ask_px"][i], d["ask_sz"][i])]
        return out
    tick = d["tick"]
    bb, ba = int(round(float(d["bid_px"][i, 0]) / tick)), int(round(float(d["ask_px"][i, 0]) / tick))
    price = lambda key: round(key * st * tick + shift, 2)                     # row price on the CFD scale
    out["step"] = st
    if st:
        for name, best, depth, sign in (("bids", bb, d["depth_bid"][i], -1), ("asks", ba, d["depth_ask"][i], 1)):
            keys = (best + sign * np.arange(len(depth))) // st
            lo = min(int(keys[0]), int(keys[-1]))
            sums = np.bincount(keys - lo, weights=depth).astype(np.int64)
            ks = sorted(range(len(sums)), key=lambda k: abs(k + lo - best // st))[:rows]
            out[name] = [[price(k + lo), int(sums[k])] for k in ks if sums[k]]
    bought, sold = _vap(d, int(np.searchsorted(d["tr_t"], ms, "right")), st)
    c = (bb + ba) // 2 // st
    out["vap"] = [[price(k), bought.get(k, 0), sold.get(k, 0)] for k in range(c - rows, c + rows + 1)
                  if k in bought or k in sold]
    return out


def bar_stats(symbol: str, ms: int, mid: float, tf_sec: int, n: int = 40):
    """Per bar of tf_sec up to the clock: [start_ms, close, move, volume, delta, poc] on the CFD price scale.
    delta = bought minus sold (aggressor side), poc = price with the most volume in that bar."""
    d = load(symbol, datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d"))
    if d is None or not d["deep"] or len(d["t_ms"]) == 0:
        return None
    i = int(np.searchsorted(d["t_ms"], ms, "right")) - 1
    if i < 0:
        return None
    shift = mid - (float(d["bid_px"][i, 0]) + float(d["ask_px"][i, 0])) / 2.0
    tf = max(5, int(tf_sec)) * 1000
    k = int(np.searchsorted(d["tr_t"], ms, "right"))
    j = int(np.searchsorted(d["tr_t"], (ms // tf - n + 1) * tf, "left"))
    if k <= j:
        return {"tick": d["tick"], "source": d["source"], "bars": []}
    t, sz, side, idx = d["tr_t"][j:k], d["tr_sz"][j:k].astype(np.int64), d["tr_side"][j:k], d["tr_idx"][j:k]
    b = t // tf
    starts = np.flatnonzero(np.r_[True, b[1:] != b[:-1]])
    ends = np.r_[starts[1:], len(t)]
    tick, out = d["tick"], []
    for a0, a1 in zip(starts.tolist(), ends.tolist()):
        u, inv = np.unique(idx[a0:a1], return_inverse=True)
        poc = float(u[int(np.argmax(np.bincount(inv, weights=sz[a0:a1])))]) * tick + shift
        o, c = float(idx[a0]) * tick + shift, float(idx[a1 - 1]) * tick + shift
        out.append([int(b[a0]) * tf, round(c, 2), round(c - o, 2), int(sz[a0:a1].sum()),
                    int((sz[a0:a1] * np.sign(side[a0:a1])).sum()), round(poc, 2)])
    return {"tick": tick, "source": d["source"], "bars": out}
