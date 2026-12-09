"""
Instrument specs, broker profiles and account templates.

Everything in here is a MODEL ASSUMPTION unless marked as measured. Values can be
overridden without touching code via tick-replay/config/profiles.json (same structure
as DEFAULTS below, only the keys you want to change).
"""
from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
OVERRIDE_PATH = os.path.abspath(os.path.join(HERE, "..", "config", "profiles.json"))


@dataclass(frozen=True)
class SymbolSpec:
    key: str
    quote: str        # quote currency of the instrument
    contract: float   # money per 1.0 price move per 1.0 lot, in quote currency
    lot_min: float
    lot_step: float
    digits: int
    tz: str           # home time zone of the cash session


SYMBOLS = {
    "DAX": SymbolSpec("DAX", "EUR", 1.0, 0.01, 0.01, 1, "Europe/Berlin"),
    "FTSE": SymbolSpec("FTSE", "GBP", 1.0, 0.01, 0.01, 1, "Europe/London"),
    "DOW": SymbolSpec("DOW", "USD", 1.0, 0.01, 0.01, 1, "America/New_York"),
    "NQ": SymbolSpec("NQ", "USD", 1.0, 0.01, 0.01, 1, "America/New_York"),
    "XAUUSD": SymbolSpec("XAUUSD", "USD", 100.0, 0.01, 0.01, 2, "America/New_York"),
}

DEFAULTS = {
    # USD value of one unit of each currency. Constant for the whole replay (assumption).
    # EUR: Dukascopy EURUSD close 2026-10-30, GBP: M1 close 2026-06-05. Add your own currencies here or in config.
    "usd_per": {"USD": 1.0, "EUR": 1.1155, "GBP": 1.3336},
    "brokers": {
        "ftmo": {
            "label": "FTMO (prop)",
            "currency": "USD",
            # floor: spread = max(source spread, min_spread); fixed: always min_spread; source: as recorded
            "spread_mode": "floor",
            # estimates of typical FTMO spreads (FTSE checked against the live terminal)
            "min_spread": {"DAX": 2.0, "FTSE": 1.2, "DOW": 3.0, "NQ": 2.0, "XAUUSD": 0.30},
            # extra adverse slippage on stop entries and stop-loss fills, in price units (assumption)
            "slip_stop": {"DAX": 0.25, "FTSE": 0.15, "DOW": 0.5, "NQ": 0.25, "XAUUSD": 0.05},
            "slip_market": {},
            "commission_per_lot_side": {},      # account currency per lot per side; unknown -> 0
            "latency_ms": {"hand": 250, "algo": 80, "copy": 400},
        },
        "pepperstone": {
            "label": "Pepperstone (own money)",
            "currency": "EUR",
            "spread_mode": "floor",
            # assumption from published typical spreads; XAUUSD 0.19 read from the terminal symbol spec
            "min_spread": {"DAX": 1.2, "FTSE": 1.0, "DOW": 2.4, "NQ": 1.0, "XAUUSD": 0.19},
            "slip_stop": {"DAX": 0.25, "FTSE": 0.15, "DOW": 0.5, "NQ": 0.25, "XAUUSD": 0.05},
            "slip_market": {},
            "commission_per_lot_side": {},
            "latency_ms": {"hand": 250, "algo": 80, "copy": 400},
        },
    },
    # Rule sets. guardian = defaults of the Guardian expert (risk guard, see replay/algo.py).
    "guardian": {
        "max_daily_loss_pct": 1.50,     # InpMaxDailyLoss
        "equity_trail_base_pct": 1.50,  # InpEquityTrailBase
        "risk_per_trade_pct": 0.25,     # InpRiskPerTrade (per-trade guillotine and trail add-on per position)
        "overall_stop_pct": 8.00,       # InpOverallStop
        "min_risk_pct": 0.10,           # InpMinRiskPct
        "close_pending": True,          # InpClosePending
        "alert_only": False,            # InpAlertOnly
    },
    "prop_rules": {                     # FTMO challenge rules
        "max_daily_loss_pct": 5.0,      # of initial balance, measured from day-start balance, on equity
        "max_total_loss_pct": 10.0,     # of initial balance, on equity
        "profit_target_pct": 10.0,
    },
    "templates": {
        "prop": {"name": "Prop (FTMO)", "kind": "prop", "broker": "ftmo", "balance": 100000.0,
                 "risk_pct": 0.25, "guardian": True, "prop_rules": True},
        "hand": {"name": "Hand (Pepperstone)", "kind": "hand", "broker": "pepperstone", "balance": 20000.0,
                 "risk_pct": 0.25, "guardian": False, "prop_rules": False},
        "algo": {"name": "Algo", "kind": "algo", "broker": "pepperstone", "balance": 20000.0,
                 "risk_pct": 0.25, "guardian": False, "prop_rules": False},
    },
}


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if os.path.exists(OVERRIDE_PATH):
        with open(OVERRIDE_PATH, encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    return cfg


def _own_symbols():
    """Symbols added in config/profiles.json under "symbols", e.g.
    {"symbols": {"EURUSD": {"quote": "USD", "contract": 100000, "digits": 5, "tz": "Europe/London"}}}"""
    if not os.path.exists(OVERRIDE_PATH):
        return
    try:
        with open(OVERRIDE_PATH, encoding="utf-8") as f:
            own = json.load(f).get("symbols", {})
    except (OSError, ValueError):
        return
    for key, v in own.items():
        SYMBOLS[key] = SymbolSpec(key, v.get("quote", "USD"), float(v.get("contract", 1.0)), float(v.get("lot_min", 0.01)),
                                  float(v.get("lot_step", 0.01)), int(v.get("digits", 2)), v.get("tz", "UTC"))


_own_symbols()
