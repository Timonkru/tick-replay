"""
Where Tick Replay finds its data. Everything has a default inside the repository (data/...), so a fresh
clone works after downloading ticks. To use data that lives elsewhere, copy config/local.example.json to
config/local.json (not tracked by git) and change the paths there; relative paths are read from the
repository folder. Environment variables win over both (TICK_REPLAY_TICKS, TICK_REPLAY_DOM, ...).

  ticks           one parquet per symbol and UTC day: <ticks>/<SYMBOL>/ticks_YYYY-MM-DD.parquet (time_ms, bid, ask)
  dom             optional order book cache: <dom>/<SYMBOL>/dom_YYYY-MM-DD.npz (see docs/DATA.md)
  calendar        optional economic calendar, MT5 export format (see docs/DATA.md)
  calendar_rules  optional second calendar with only the big releases, used outside the span of `calendar`
  tester_reports  optional folder with MT5 tester trade lists (*.trades.csv) for the trade_list expert
  experts         folders scanned for experts (Python files); the first one receives dropped files
"""
from __future__ import annotations

import json
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
LOCAL_CONFIG = os.path.join(ROOT, "config", "local.json")
DEFAULTS = {
    "ticks": "data/ticks",
    "dom": "data/dom",
    "calendar": "data/calendar/calendar.csv",
    "calendar_rules": "",
    "tester_reports": "data/tester_reports",
    "experts": ["Experts"],
}
ENV = {"ticks": "TICK_REPLAY_TICKS", "dom": "TICK_REPLAY_DOM", "calendar": "TICK_REPLAY_CALENDAR",
       "calendar_rules": "TICK_REPLAY_CALENDAR_RULES", "tester_reports": "TICK_REPLAY_TESTER_REPORTS"}


def _abs(p: str) -> str:
    return "" if not p else os.path.abspath(p if os.path.isabs(p) else os.path.join(ROOT, p))


def load() -> dict:
    cfg = dict(DEFAULTS)
    if os.path.exists(LOCAL_CONFIG):
        with open(LOCAL_CONFIG, encoding="utf-8") as f:
            cfg.update({k: v for k, v in json.load(f).items() if k in DEFAULTS})
    for key, var in ENV.items():
        if os.environ.get(var):
            cfg[key] = os.environ[var]
    if os.environ.get("TICK_REPLAY_DATA"):                # older name of TICK_REPLAY_TICKS
        cfg["ticks"] = os.environ["TICK_REPLAY_DATA"]
    out = {k: _abs(v) for k, v in cfg.items() if k != "experts"}
    out["experts"] = [_abs(p) for p in (cfg["experts"] if isinstance(cfg["experts"], list) else [cfg["experts"]])]
    return out


P = load()
TICKS, DOM, CALENDAR, CALENDAR_RULES, TESTER_REPORTS = P["ticks"], P["dom"], P["calendar"], P["calendar_rules"], P["tester_reports"]
EXPERT_DIRS = P["experts"]
