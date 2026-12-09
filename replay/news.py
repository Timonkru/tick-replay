"""
Economic calendar for the replay: what was scheduled, and what had already been published at the
session clock. A value released after the clock is never handed out, so the calendar cannot leak
the future.

Sources (paths in replay/paths.py, times are UTC, formats in docs/DATA.md):
  - calendar: MT5 calendar export (tools/ExportCalendar.mq5), all countries with actual / forecast / previous
  - calendar_rules (optional): a list of only the big releases (FOMC, NFP, CPI, ECB, ...), used outside the
    span of the first file; its rows may carry no values
"""
from __future__ import annotations

import csv
import os
from bisect import bisect_left, bisect_right
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
from .paths import CALENDAR as MT5_CSV, CALENDAR_RULES as RULE_CSV   # noqa: E402

IMPORTANCE = {"HIGH": 3, "MODERATE": 2, "MEDIUM": 2, "LOW": 1}
REGION_CCY = {"US": "USD", "EZ": "EUR", "DE": "EUR", "UK": "GBP", "JP": "JPY"}
RULE_NAMES = {
    "BOE": "BoE Interest Rate Decision", "BOJ": "BoJ Interest Rate Decision", "CLAIMS": "Initial Jobless Claims",
    "CPI": "CPI", "DE_IFO": "Ifo Business Climate", "DE_ZEW": "ZEW Economic Sentiment", "ECB": "ECB Interest Rate Decision",
    "ECB_PRESS": "ECB Press Conference", "EZ_CPI_FLASH": "CPI flash estimate", "FOMC": "Fed Interest Rate Decision",
    "FOMC_MINUTES": "FOMC Minutes", "FOMC_PRESS": "FOMC Press Conference", "GDP_ADV": "GDP advance estimate",
    "ISM_MFG": "ISM Manufacturing PMI", "ISM_SRV": "ISM Services PMI", "JOLTS": "JOLTS Job Openings",
    "NFP": "Nonfarm Payrolls", "PCE": "Core PCE Price Index", "PPI": "PPI", "RETAIL": "Retail Sales",
    "UK_CPI": "CPI", "UMICH": "Michigan Consumer Sentiment",
}
DAY_MS = 86_400_000
_cache: dict | None = None


def _num(s) -> float | None:
    try:
        v = float(s)
    except (TypeError, ValueError):
        return None
    return None if v != v else v


def _ms(s: str, fmt: str) -> int:
    return int(datetime.strptime(s.strip(), fmt).replace(tzinfo=timezone.utc).timestamp() * 1000)


def _lines(path: str) -> list[str]:
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return raw.decode(enc).splitlines()
        except UnicodeError:
            continue
    return raw.decode("utf-8", "replace").splitlines()


def load(mt5_csv: str = MT5_CSV, rule_csv: str = RULE_CSV) -> dict:
    """Read both sources into one list sorted by time. `full` is the span with the complete calendar."""
    events, full = [], None
    if mt5_csv and os.path.exists(mt5_csv):
        for r in csv.DictReader(_lines(mt5_csv), delimiter=";"):
            try:
                ms = _ms(r["time"], "%Y.%m.%d %H:%M")
            except (KeyError, ValueError):
                continue
            if True:
                events.append({"ms": ms, "ccy": r.get("currency", ""), "country": r.get("country", ""),
                               "name": r.get("event", ""), "imp": IMPORTANCE.get(r.get("importance", ""), 0),
                               "actual": _num(r.get("actual")), "forecast": _num(r.get("forecast")),
                               "previous": _num(r.get("previous")), "src": "mt5"})
        if events:
            full = (min(e["ms"] for e in events), max(e["ms"] for e in events))
    basic = None
    if rule_csv and os.path.exists(rule_csv):
        rows = []
        for r in csv.DictReader(_lines(rule_csv)):
            if True:
                try:
                    ms = _ms(r["time_utc"], "%Y-%m-%d %H:%M:%S")
                except (KeyError, ValueError, TypeError):
                    continue
                if full and full[0] <= ms <= full[1] + DAY_MS:
                    continue                     # the export covers this span completely
                code, region = r.get("event", ""), r.get("region", "")
                name = f"Earnings {r.get('ticker', '')}".strip() if code == "EARN" else RULE_NAMES.get(code, code)
                rows.append({"ms": ms, "ccy": REGION_CCY.get(region, region), "country": region, "name": name,
                             "imp": IMPORTANCE.get(r.get("importance", ""), 0), "actual": _num(r.get("actual")),
                             "forecast": _num(r.get("forecast")), "previous": _num(r.get("previous")), "src": "rules"})
        if rows:
            basic = (min(e["ms"] for e in rows), max(e["ms"] for e in rows))
            events += rows
    events.sort(key=lambda e: (e["ms"], -e["imp"], e["name"]))
    return {"events": events, "times": [e["ms"] for e in events], "full": full, "basic": basic}


def calendar() -> dict:
    global _cache
    if _cache is None:
        _cache = load()
    return _cache


def window(now_ms: int, from_ms: int, to_ms: int, cal: dict | None = None) -> list[dict]:
    """Events between from_ms and to_ms as known at now_ms: the actual value only once it is out."""
    cal = cal or calendar()
    i, j = bisect_left(cal["times"], from_ms), bisect_right(cal["times"], to_ms)
    out = []
    for e in cal["events"][i:j]:
        released = e["ms"] <= now_ms
        out.append(dict(e, released=released, actual=e["actual"] if released else None))
    return out


def coverage(cal: dict | None = None) -> dict:
    cal = cal or calendar()
    return {"full": cal["full"], "basic": cal["basic"], "count": len(cal["events"])}


# Event days: which release defines the day (both calendar sources, names as they appear there)
EVENT_TYPES = {
    "FOMC": ("USD", ("Fed Interest Rate Decision",)),
    "NFP": ("USD", ("Nonfarm Payrolls",)),
    "US CPI": ("USD", ("CPI", "CPI m/m", "Core CPI m/m")),
    "Core PCE": ("USD", ("Core PCE Price Index", "Core PCE Price Index m/m")),
    "US Retail Sales": ("USD", ("Retail Sales", "Retail Sales m/m")),
    "ISM Manufacturing": ("USD", ("ISM Manufacturing PMI",)),
    "ECB": ("EUR", ("ECB Interest Rate Decision",)),
    "BoE": ("GBP", ("BoE Interest Rate Decision",)),
}


def event_days(kind: str, cal: dict | None = None) -> list[dict]:
    """First release of this kind per UTC day, oldest first: {"ms", "name"}."""
    cal = cal or calendar()
    if kind not in EVENT_TYPES:
        return []
    ccy, names = EVENT_TYPES[kind]
    seen, out = set(), []
    for e in cal["events"]:
        if e["ccy"] == ccy and e["name"] in names:
            day = e["ms"] // DAY_MS
            if day not in seen:
                seen.add(day)
                out.append({"ms": e["ms"], "name": e["name"]})
    return out
