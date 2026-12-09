"""
Import your own tick data from CSV into the tick store (one parquet per UTC day).

Accepted layouts (detected from the header, separator , ; or tab):
  * generic:      time, bid, ask          time = ISO date-time or epoch milliseconds
  * MT5 export:   <DATE> <TIME> <BID> <ASK> ...   (Symbols > Ticks > Export in MetaTrader 5)
Rows without bid or ask (MT5 writes only the changed side) take the last known value.

Times are read in the time zone given with --tz (default UTC). MT5 exports are in server time; for most
brokers that is UTC+2 in winter and UTC+3 in summer, which is New York time + 7 hours: use --tz mt5.

Usage:
  python tools/import_ticks.py DAX my_dax_ticks.csv
  python tools/import_ticks.py EURUSD EURUSD_ticks.csv --tz mt5
Existing days are replaced. The symbol must be known (built in, or added in config/profiles.json).
"""
import argparse
import csv
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from replay.paths import TICKS                                   # noqa: E402
from replay.profiles import SYMBOLS                               # noqa: E402

NY = ZoneInfo("America/New_York")


def to_utc_ms(text: str, tz) -> int:
    text = text.strip()
    if text.isdigit():
        return int(text)
    dt = datetime.fromisoformat(text.replace(".", "-", 2) if text[4:5] == "." else text)
    if tz == "mt5":                                   # server time = New York + 7 h
        dt = (dt - timedelta(hours=7)).replace(tzinfo=NY)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=tz)
    return int(dt.timestamp() * 1000)


def read(path: str, tz):
    with open(path, encoding="utf-8-sig", newline="") as f:
        head = f.readline()
        sep = "\t" if "\t" in head else ";" if head.count(";") > head.count(",") else ","
        cols = [c.strip().strip("<>").lower() for c in head.strip().split(sep)]
        rows = csv.reader(f, delimiter=sep)
        t, b, a = [], [], []
        last_b = last_a = None
        mt5 = "date" in cols and "time" in cols
        ib, ia = cols.index("bid"), cols.index("ask")
        for r in rows:
            if not r or len(r) <= max(ib, ia):
                continue
            stamp = f"{r[cols.index('date')]} {r[cols.index('time')]}" if mt5 else r[cols.index("time")]
            bid = float(r[ib]) if r[ib].strip() else last_b
            ask = float(r[ia]) if r[ia].strip() else last_a
            last_b, last_a = bid, ask
            if bid is None or ask is None:
                continue
            t.append(to_utc_ms(stamp, tz))
            b.append(bid)
            a.append(ask)
    order = np.argsort(np.array(t, dtype=np.int64), kind="stable")
    return np.array(t, dtype=np.int64)[order], np.array(b)[order], np.array(a)[order]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("symbol")
    ap.add_argument("csv")
    ap.add_argument("--tz", default="UTC", help="time zone of the file, e.g. Europe/Berlin, or 'mt5' for server time")
    args = ap.parse_args()
    if args.symbol not in SYMBOLS:
        sys.exit(f"unknown symbol {args.symbol}: add it to config/profiles.json (see config/profiles.example.json)")
    tz = "mt5" if args.tz == "mt5" else ZoneInfo(args.tz)
    t, b, a = read(args.csv, tz)
    if not len(t):
        sys.exit("no ticks found: the file needs columns time, bid, ask (or the MT5 tick export layout)")
    out = os.path.join(TICKS, args.symbol)
    os.makedirs(out, exist_ok=True)
    day = t // 86_400_000
    for d in np.unique(day):
        m = day == d
        name = datetime.fromtimestamp(int(d) * 86400, timezone.utc).strftime("ticks_%Y-%m-%d.parquet")
        pd.DataFrame({"time_ms": t[m], "bid": b[m], "ask": a[m]}).to_parquet(os.path.join(out, name), index=False)
    print(f"{len(t):,} ticks in {len(np.unique(day))} days written to {out}")


if __name__ == "__main__":
    main()
