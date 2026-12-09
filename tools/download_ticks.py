"""
Download Dukascopy tick data (bid/ask, ms) for the replay engine.

QUESTION: none, pure data acquisition.
METHOD: dukascopy_python freeserv endpoint in 6-hour chunks. One parquet per UTC day:
<ticks>/<KEY>/ticks_<YYYY-MM-DD>.parquet (time_ms UTC, bid, ask); <ticks> is set in replay/paths.py.
Resumable: existing days are skipped, failed hours are stored in <day>.missing.json and
fetched again on the next run. Days are processed NEWEST FIRST so the latest history is
usable while older data is still loading.
CAVEATS: Dukascopy (SWFX) index CFDs are not your broker's feed. Price level,
spread and tick density differ. The engine therefore applies its own broker spread model
on top of the mid price instead of trusting the Dukascopy spread.

Usage: python tools/download_ticks.py 2024-01-01 today [KEY ...]
Own symbols: add "dukascopy": "<constant in dukascopy_python.instruments>" to the symbol in config/profiles.json.
"""
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from replay.paths import TICKS as ROOT                         # noqa: E402
from replay.profiles import OVERRIDE_PATH                       # noqa: E402

# key -> name of the constant in dukascopy_python.instruments
INSTRUMENTS = {
    "DAX": "INSTRUMENT_IDX_EUROPE_E_DAAX",
    "FTSE": "INSTRUMENT_IDX_EUROPE_E_FUTSEE_100",
    "DOW": "INSTRUMENT_IDX_AMERICA_E_D_J_IND",
    "NQ": "INSTRUMENT_IDX_AMERICA_E_NQ_100",
    "XAUUSD": "INSTRUMENT_FX_METALS_XAU_USD",
}
if os.path.exists(OVERRIDE_PATH):                                # own symbols from config/profiles.json
    with open(OVERRIDE_PATH, encoding="utf-8") as _f:
        INSTRUMENTS.update({k: v["dukascopy"] for k, v in json.load(_f).get("symbols", {}).items() if v.get("dukascopy")})


def fetch_day(duka, name, d, hours=range(24)):
    out, missing = [], []
    hours = list(hours)
    for h0 in range(0, 24, 6):
        hs = [h for h in hours if h0 <= h < h0 + 6]
        if not hs:
            continue
        a = datetime(d.year, d.month, d.day, hs[0], tzinfo=timezone.utc)
        b = datetime(d.year, d.month, d.day, hs[-1], tzinfo=timezone.utc) + timedelta(hours=1)
        df = None
        for attempt in range(6):
            try:
                df = duka.fetch(name, duka.INTERVAL_TICK, duka.OFFER_SIDE_BID, a, b)
                break
            except Exception as e:  # network errors and throttling
                print(f"  retry {name} {d} {h0:02d}h: {e}", flush=True)
                time.sleep(10 * (attempt + 1))
        if df is None:
            missing.extend(hs)
            continue
        if len(df):
            # pandas 3 no longer guarantees ns resolution: convert explicitly to ms
            t = df.index.as_unit("ms").astype("int64").values.astype(np.int64)
            keep = (t >= int(a.timestamp() * 1000)) & (t < int(b.timestamp() * 1000))
            out.append(pd.DataFrame({"time_ms": t[keep],
                                     "bid": df.bidPrice.values[keep].astype(np.float64),
                                     "ask": df.askPrice.values[keep].astype(np.float64)}))
    if not out:
        empty = pd.DataFrame({"time_ms": np.zeros(0, np.int64), "bid": np.zeros(0), "ask": np.zeros(0)})
        return empty, missing
    df = pd.concat(out, ignore_index=True).drop_duplicates()
    return df.sort_values("time_ms", kind="stable").reset_index(drop=True), missing


def main():
    import dukascopy_python as duka
    import dukascopy_python.instruments as inst
    logging.disable(logging.INFO)
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    d0 = date.fromisoformat(args[0])
    # "today" = last complete UTC day, so a partial day is never stored as finished
    d1 = (datetime.now(timezone.utc).date() - timedelta(days=1)) if args[1] == "today" else date.fromisoformat(args[1])
    keys = args[2:] or list(INSTRUMENTS)
    days = []
    d = d1
    while d >= d0:                                    # newest first
        if d.weekday() != 5:                          # Saturday has no ticks
            days.append(d)
        d -= timedelta(days=1)
    t0 = time.time()
    for i, d in enumerate(days):
        for key in keys:
            name = getattr(inst, INSTRUMENTS[key])
            folder = os.path.join(ROOT, key)
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"ticks_{d.isoformat()}.parquet")
            mpath = os.path.join(folder, f"ticks_{d.isoformat()}.missing.json")
            if os.path.exists(path) and not os.path.exists(mpath):
                continue
            if os.path.exists(path):                  # second pass: only the hours that failed
                old = pd.read_parquet(path)
                new, missing = fetch_day(duka, name, d, json.load(open(mpath)))
                df = pd.concat([old, new]).sort_values("time_ms", kind="stable").reset_index(drop=True)
            else:
                df, missing = fetch_day(duka, name, d)
            df.to_parquet(path + ".tmp", index=False)
            os.replace(path + ".tmp", path)
            if missing:
                json.dump(missing, open(mpath, "w"))
            elif os.path.exists(mpath):
                os.remove(mpath)
            print(f"{d} {key} ticks={len(df):,} missing_hours={missing} elapsed={time.time() - t0:,.0f}s "
                  f"({i + 1}/{len(days)} days)", flush=True)


if __name__ == "__main__":
    main()
