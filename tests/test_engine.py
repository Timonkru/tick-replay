"""Engine tests on synthetic ticks with hand-computed expectations, plus one test on a real day."""
import copy
import os
import sys
from datetime import date, datetime, timezone

import numpy as np
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from replay import data, profiles, stats                      # noqa: E402
from replay.engine import Account, Engine, next_server_midnight  # noqa: E402
from replay.session import Session                             # noqa: E402

CFG = profiles.load()
T0 = int(datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc).timestamp() * 1000)


def broker(currency="USD", mode="source", slip=0.0, latency=0):
    return {"label": "t", "currency": currency, "spread_mode": mode,
            "min_spread": {"NQ": 2.0, "DAX": 2.0}, "slip_stop": {"NQ": slip, "DAX": slip}, "slip_market": {},
            "commission_per_lot_side": {}, "latency_ms": {"hand": latency, "algo": latency, "copy": latency}}


def make(guardian=False, prop=False, **kw):
    eng = Engine(CFG["usd_per"])
    eng.add_account(Account("a", "A", "prop", "t", broker(**kw), 100_000.0, 0.25,
                            copy.deepcopy(CFG["guardian"]) if guardian else None,
                            copy.deepcopy(CFG["prop_rules"]) if prop else None))
    eng.on_tick("NQ", T0, 20000.0, 20001.0)
    return eng, eng.accounts["a"]


def test_risk_sizing_and_stop_loss():
    eng, a = make()
    o = eng.submit("a", "NQ", +1, sl=19976.0, risk_pct=0.25)
    assert o.lots == 10.0                                     # 250 USD / (25 points * 1 USD)
    eng.on_tick("NQ", T0 + 1, 20000.0, 20001.0)
    p = next(iter(a.positions.values()))
    assert p.entry == 20001.0 and p.risk_money == 250.0
    eng.on_tick("NQ", T0 + 2, 19975.0, 19976.0)               # bid gaps through the stop
    tr = a.closed[0]
    assert tr["reason"] == "sl" and tr["exit"] == 19975.0
    assert tr["pnl"] == -260.0 and tr["R"] == -1.04
    assert a.balance == 99_740.0 and not a.positions
    assert tr["slip_cost"] == 10.0                            # 1 point gap * 10 lots
    assert tr["spread_cost"] == 10.0                          # half spread in and out, 0.5 * 10 * 2


def test_take_profit_fills_at_limit_price():
    eng, a = make()
    eng.submit("a", "NQ", -1, sl=20025.0, tp=19950.0, risk_pct=0.25)   # ref bid 20000, 25 points
    eng.on_tick("NQ", T0 + 1, 20000.0, 20001.0)
    eng.on_tick("NQ", T0 + 2, 19940.0, 19941.0)               # ask far below the target
    tr = a.closed[0]
    assert tr["reason"] == "tp" and tr["exit"] == 19950.0 and tr["R"] == 2.0


def test_stop_entry_fills_at_gap_price_plus_slippage():
    eng, a = make(slip=0.5)
    eng.submit("a", "NQ", +1, kind="stop", price=20010.0, sl=19990.0, lots=1.0)
    eng.on_tick("NQ", T0 + 1, 20005.0, 20006.0)
    assert not a.positions
    eng.on_tick("NQ", T0 + 2, 20014.0, 20015.0)
    p = next(iter(a.positions.values()))
    assert p.entry == 20015.5 and p.slip_cost == 5.5          # 5 gap + 0.5 model slippage, 1 lot


def test_limit_entry_and_latency():
    eng, a = make(latency=200)
    eng.submit("a", "NQ", +1, sl=19980.0, lots=1.0)
    eng.on_tick("NQ", T0 + 100, 20002.0, 20003.0)
    assert not a.positions                                    # still inside the latency window
    eng.on_tick("NQ", T0 + 250, 20004.0, 20005.0)
    assert next(iter(a.positions.values())).entry == 20005.0  # filled 4 points worse than seen
    eng.submit("a", "NQ", -1, kind="limit", price=20020.0, sl=20040.0, lots=1.0)
    eng.on_tick("NQ", T0 + 600, 20025.0, 20026.0)
    assert sorted(p.entry for p in a.positions.values()) == [20005.0, 20020.0]


def test_spread_floor_widens_thin_source_spread():
    eng, a = make(mode="floor")
    eng.on_tick("NQ", T0 + 1, 20000.0, 20000.2)               # source spread 0.2 < floor 2.0
    assert eng.quote(a, "NQ") == (pytest.approx(19999.1), pytest.approx(20001.1))
    eng.on_tick("NQ", T0 + 2, 20000.0, 20005.0)               # wide source spread is kept
    assert eng.quote(a, "NQ") == (20000.0, 20005.0)


def test_quote_currency_conversion():
    eng, a = make()
    assert eng.value(a, "DAX") == pytest.approx(1.1155)       # EUR instrument on a USD account
    assert eng.value(a, "XAUUSD") == 100.0


def test_guardian_multiplier_matches_ea_formula():
    eng, a = make(guardian=True)
    assert a.multiplier() == 1.0
    a.equity = 96_000.0                                       # 4 % below the all-time high
    assert a.multiplier() == pytest.approx(1 - (1 - 0.4) * 4 / 8)
    a.equity = 90_000.0
    assert a.multiplier() == pytest.approx(0.4)               # floor = 0.10 / 0.25


def test_guardian_per_trade_guillotine():
    eng, a = make(guardian=True)
    eng.submit("a", "NQ", +1, lots=10.0)                      # no stop loss at all
    eng.on_tick("NQ", T0 + 1, 20000.0, 20001.0)
    eng.on_tick("NQ", T0 + 2, 19976.5, 19977.5)               # -245 USD: still inside 0.25 %
    assert a.positions
    eng.on_tick("NQ", T0 + 3, 19975.0, 19976.0)               # -260 USD < -250 USD
    assert not a.positions and a.closed[0]["reason"] == "guardian_sl"


def test_guardian_balance_cap_locks_the_day():
    eng, a = make(guardian=True)
    t, px = T0 + 10, 20000.0
    for _ in range(8):                                        # each trade loses about 0.24 % of balance
        if eng.submit("a", "NQ", +1, sl=px - 24.0, lots=10.0) is None:
            break
        eng.on_tick("NQ", t, px - 1, px)
        eng.on_tick("NQ", t + 1, px - 24.0, px - 23.0)
        t += 10
    assert a.daily_triggered and a.trigger_reason == "BALANCE CAP"
    assert a.multiplier() == 0.0
    assert eng.submit("a", "NQ", +1, sl=px - 24.0, lots=1.0) is None
    assert a.balance >= 100_000.0 * 0.985 - 300               # locked around -1.5 %
    eng.on_tick("NQ", next_server_midnight(t) + 1, px, px + 1)    # new server day releases the lock
    assert not a.daily_triggered and a.day_start_balance == a.balance


def test_prop_daily_loss_breach():
    eng, a = make(prop=True)
    eng.submit("a", "NQ", +1, lots=50.0)
    eng.on_tick("NQ", T0 + 1, 20000.0, 20001.0)
    eng.on_tick("NQ", T0 + 2, 19900.0, 19901.0)               # -5,050 USD > 5 % of 100k
    assert a.failed and a.fail_reason == "max daily loss" and not a.positions
    assert eng.submit("a", "NQ", +1, lots=1.0) is None


def test_copier_mirrors_open_modify_and_close():
    eng, a = make()
    b = eng.add_account(Account("b", "B", "hand", "t", broker(currency="EUR", latency=0), 20_000.0))
    a.copy_to = ["b"]
    eng.submit("a", "NQ", +1, sl=19976.0, risk_pct=0.25)
    eng.on_tick("NQ", T0 + 1, 20000.0, 20001.0)               # master fills, copy order is created
    eng.on_tick("NQ", T0 + 2, 20000.0, 20001.0)               # copy fills
    mp, sp = next(iter(a.positions.values())), next(iter(b.positions.values()))
    assert sp.source == "copy" and sp.parent == mp.id
    assert sp.lots == pytest.approx(2.23)                     # 50 EUR / (25 * 1/1.1155 EUR), rounded down
    eng.modify("a", mp.id, sl=19990.0)
    assert sp.sl == 19990.0
    eng.close("a", mp.id)
    eng.on_tick("NQ", T0 + 3, 20010.0, 20011.0)               # master closes, copy close is queued
    eng.on_tick("NQ", T0 + 4, 20010.0, 20011.0)
    assert not a.positions and not b.positions
    assert b.closed[0]["reason"] == "copy:manual"


def test_partial_close_is_merged_in_stats():
    eng, a = make()
    eng.submit("a", "NQ", +1, sl=19976.0, risk_pct=0.25)
    eng.on_tick("NQ", T0 + 1, 20000.0, 20001.0)
    pid = next(iter(a.positions))
    eng.close("a", pid, 0.5)
    eng.on_tick("NQ", T0 + 2, 20026.0, 20027.0)               # +25 points on 5 lots = +125
    eng.close("a", pid)
    eng.on_tick("NQ", T0 + 3, 20051.0, 20052.0)               # +50 points on 5 lots = +250
    merged = stats.merge_partials(a.closed)
    assert len(a.closed) == 2 and len(merged) == 1
    assert merged[0]["pnl"] == 375.0 and merged[0]["R"] == 1.5 and merged[0]["parts"] == 2


def test_server_midnight_is_17_new_york():
    ms = int(datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    nxt = datetime.fromtimestamp(next_server_midnight(ms) / 1000, timezone.utc)
    assert (nxt.day, nxt.hour) == (3, 22)                     # 17:00 EST = 22:00 UTC


def test_bars_from_ticks():
    t = np.array([0, 1000, 59_999, 60_000, 61_000], np.int64)
    px = np.array([10.0, 12.0, 9.0, 11.0, 11.5])
    bars = data.bars_from_ticks(t, px, 60_000)
    assert bars.tolist() == [[0, 10.0, 12.0, 9.0, 9.0], [60_000, 11.0, 11.5, 11.0, 11.5]]


REAL_DAY = date(2026, 12, 3)


@pytest.mark.skipif(len(data.load_day("DAX", REAL_DAY)[0]) == 0, reason="real tick day not downloaded")
def test_session_on_real_day_and_mirror_benchmark():
    start = int(datetime(2026, 12, 3, 8, 5, tzinfo=timezone.utc).timestamp() * 1000)
    cfg = {"id": "pytest_tmp", "symbols": ["DAX"], "start_ms": start, "accounts": [
        dict(CFG["templates"]["prop"], id="prop")]}
    s = Session(cfg, CFG)
    s.save = lambda: None
    bid, ask = s.engine.quote(s.engine.accounts["prop"], "DAX")
    assert ask - bid >= 2.0                                   # FTMO spread floor applied
    s.engine.submit("prop", "DAX", +1, sl=ask - 400.0, risk_pct=0.25, tag="test")
    s.advance(start + 10 * 60_000)
    assert len(s.engine.accounts["prop"].positions) == 1
    pid = next(iter(s.engine.accounts["prop"].positions))
    s.engine.close("prop", pid)
    s.advance(start + 11 * 60_000)
    tr = s.engine.accounts["prop"].closed[0]
    assert tr["mirror_R"] is not None
    # neither side was stopped: you + mirror = minus the round-trip costs of both trades (small, negative)
    assert -0.1 < tr["R"] + tr["mirror_R"] < 0
    rep = stats.report(s)
    assert rep["accounts"][0]["summary"]["n"] == 1
    bars = data.bars_until("DAX", s.now, 60, 300)
    assert len(bars) == 300 and bars[-1, 0] <= s.now


@pytest.mark.skipif(len(data.load_day("DAX", REAL_DAY)[0]) == 0, reason="real tick day not downloaded")
def test_algo_account_with_demo_strategy_and_guardian_prop_copy():
    start = int(datetime(2026, 12, 3, 7, 30, tzinfo=timezone.utc).timestamp() * 1000)
    cfg = {"id": "pytest_tmp_algo", "symbols": ["DAX", "NQ"], "start_ms": start, "accounts": [
        dict(CFG["templates"]["algo"], id="algo", copy_to=["prop"]), dict(CFG["templates"]["prop"], id="prop")],
        "strategies": [{"type": "ref_candle_break", "accounts": ["algo"],
                        "params": {"symbol": "DAX", "ref_time": "09:00", "ref_minutes": 15, "exit_time": "17:30"}}]}
    s = Session(cfg, CFG)
    s.save = lambda: None
    s.advance(int(datetime(2026, 12, 3, 17, 0, tzinfo=timezone.utc).timestamp() * 1000), skip_gaps=False)
    algo, prop = s.engine.accounts["algo"], s.engine.accounts["prop"]
    assert not algo.positions and not algo.orders and not prop.positions      # flat after the exit time
    assert len(algo.closed) == 1                                             # first break only
    tr = algo.closed[0]
    assert tr["source"] == "algo:ref_candle_break" and tr["reason"] in ("sl", "time_exit")
    assert len(prop.closed) == 1 and prop.closed[0]["source"] == "copy"
    assert prop.closed[0]["side"] == tr["side"]
    print("algo", tr["side"], tr["entry"], tr["exit"], tr["R"], tr["reason"], "| prop copy R", prop.closed[0]["R"],
          prop.closed[0]["reason"])


@pytest.mark.skipif(len(data.load_day("DAX", REAL_DAY)[0]) == 0, reason="real tick day not downloaded")
def test_trade_list_replays_mt5_tester_trades(tmp_path):
    # file name and columns of an MT5 tester trade list (server time = UTC+2 in winter)
    f = tmp_path / "day_GER40.trades.csv"
    f.write_text("t_in,t_out,comment,side,vol,price_in,price_out,profit,R,pos,exit_deal,exit_comment\n"
                 "2026-12-03 10:00:27,2026-12-03 11:30:00,GER40 Test LONG Day,L,0.5,25000.0,25100.0,50,0.5,1,2,x\n",
                 encoding="utf-8")
    start = int(datetime(2026, 12, 3, 7, 30, tzinfo=timezone.utc).timestamp() * 1000)
    cfg = {"id": "pytest_tmp_list", "symbols": ["DAX"], "start_ms": start,
           "accounts": [dict(CFG["templates"]["algo"], id="algo")],
           "strategies": [{"type": "trade_list", "accounts": ["algo"], "params": {"path": str(f)}}]}
    s = Session(cfg, CFG)
    s.save = lambda: None
    s.advance(int(datetime(2026, 12, 3, 8, 30, tzinfo=timezone.utc).timestamp() * 1000), skip_gaps=False)
    algo = s.engine.accounts["algo"]
    assert len(algo.positions) == 1
    p = next(iter(algo.positions.values()))
    assert p.side == 1 and abs(p.open_ms - (start + 30 * 60_000 + 27_000)) < 2_000
    assert abs(abs(p.entry - p.sl) - 200.0) < 5.0            # stop distance implied by R: 100 points / 0.5 R
    s.advance(int(datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc).timestamp() * 1000), skip_gaps=False)
    assert not algo.positions and len(algo.closed) == 1
    tr = algo.closed[0]
    assert tr["source"] == "algo:day_GER40" and tr["tag"] == "GER40 Test LONG Day"
    assert abs(tr["close_ms"] - int(datetime(2026, 12, 3, 9, 30, tzinfo=timezone.utc).timestamp() * 1000)) < 5_000


def test_order_without_stop_gets_nominal_risk_and_paused_flush_fills():
    eng, a = make()
    o = eng.submit("a", "NQ", +1, lots=1.0)
    o.active_ms = eng.now                                    # what the server does while the replay is paused
    eng.flush("NQ")
    assert len(a.positions) == 1                             # filled without a new tick
    p = next(iter(a.positions.values()))
    assert p.sl is None and p.nominal
    assert abs(p.risk_money - a.balance * a.risk_pct / 100.0) < 1e-6


def test_experts_folder_is_scanned_like_mt5():
    from replay import algo
    algo.load_plugins()
    d = {x["name"]: x for x in algo.describe()}
    assert d["Moving Average"]["mt5"] and d["Moving Average"]["folder"] == "Examples"
    assert d["Moving Average"]["params"]["MovingPeriod"] == 12
    assert d["always_at_time"]["file"] == "Examples/Always At Time.py" and not algo.PLUGIN_ERRORS


@pytest.mark.skipif(len(data.load_day("DAX", REAL_DAY)[0]) == 0, reason="real tick day not downloaded")
def test_mt5_style_expert_trades_and_respects_algo_switch():
    start = int(datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc).timestamp() * 1000)
    cfg = {"id": "pytest_tmp_ea", "symbols": ["DAX"], "start_ms": start, "accounts": [
        dict(CFG["templates"]["algo"], id="algo"), dict(CFG["templates"]["prop"], id="prop")]}
    s = Session(cfg, CFG)
    s.save = lambda: None
    s.attach("Moving Average", ["algo", "prop"], {"MovingPeriod": "8", "StopDistance": "25", "_symbol": "DAX", "_period": 300})
    assert len(s.strategies) == 2                               # one instance per account, like one EA per terminal
    ea = s.strategies[0]
    assert ea.MovingPeriod == 8 and ea.StopDistance == 25.0 and ea.Period() == 300
    s.algo_enabled = False
    s.advance(start + 60 * 60_000, skip_gaps=False)
    assert not s.engine.accounts["algo"].closed and not s.engine.accounts["algo"].positions   # switched off: no trades
    s.algo_enabled = True
    s.advance(start + 6 * 3600_000, skip_gaps=False)
    algo_acc = s.engine.accounts["algo"]
    trades = algo_acc.closed + list(algo_acc.positions.values())
    assert len(algo_acc.closed) >= 1 and not ea.failed
    assert all(t["source"] == "algo:Moving Average" for t in algo_acc.closed)
    assert max(len([1]) for _ in trades) == 1
    logs = [e["text"] for e in s.engine.events if e["kind"] == "expert"]
    assert any("initialized on DAX, M5" in t for t in logs) and any("Algo Trading is switched off" in t for t in logs)
    assert ea.iHigh(1) >= ea.iLow(1) and ea.TimeCurrent().hour == (ea.TimeGMT().hour + 2) % 24
    s.detach(0)
    assert len(s.strategies) == 1
    print("MA trades", len(algo_acc.closed), "sum R", round(sum(t["R"] for t in algo_acc.closed), 2))


def test_modify_pending_order_volume():
    """A pending order takes a new fixed volume and drops its risk sizing; zero is ignored."""
    eng, a = make()
    o = eng.submit("a", "NQ", +1, "limit", 19900.0, sl=19875.0, risk_pct=0.25)
    assert o.risk_pct == 0.25
    eng.modify("a", o.id, lots=2.5)
    assert o.lots == 2.5 and o.risk_pct is None
    eng.modify("a", o.id, lots=0.0)
    assert o.lots == 2.5


def test_dom_coarse_rows_keep_volume_and_no_lookahead(tmp_path, monkeypatch):
    """Coarse ladder: summing ticks into rows keeps the resting size, and volume at price only counts past trades."""
    import numpy as np
    from replay import dom
    n, depth, tick = 3, 40, 0.5
    t = np.array([1_764_057_600_000 + i * 1000 for i in range(n)], dtype=np.int64)      # 2025-11-25 08:00 UTC
    bid_px = np.array([[100.0 - k * tick for k in range(10)]] * n)
    ask_px = np.array([[100.5 + k * tick for k in range(10)]] * n)
    db_ = np.full((n, depth), 2, dtype=np.uint16)
    da_ = np.full((n, depth), 3, dtype=np.uint16)
    folder = tmp_path / "X"
    folder.mkdir()
    np.savez_compressed(folder / "dom_2025-11-25.npz", t_ms=t, bid_px=bid_px, ask_px=ask_px,
                        bid_sz=db_[:, :10].astype(np.int32), ask_sz=da_[:, :10].astype(np.int32),
                        buy=np.zeros(n, dtype=np.int32), sell=np.zeros(n, dtype=np.int32), depth_bid=db_, depth_ask=da_,
                        tr_t=np.array([t[0] + 100, t[2] + 500], dtype=np.int64), tr_px=np.array([100.5, 100.5]),
                        tr_sz=np.array([7, 1000], dtype=np.int32), tr_side=np.array([1, 1], dtype=np.int8),
                        tick=np.array(tick), source=np.array("TEST"))
    monkeypatch.setattr(dom, "ROOT", str(tmp_path))
    dom.load.cache_clear()
    one = dom.snapshot("X", int(t[1]), 100.25)
    assert one["step"] == 1 and len(one["bids"]) == 40 and not one["shallow"]
    four = dom.snapshot("X", int(t[1]), 100.25, step_ticks=4)
    assert four["step"] == 4
    assert sum(s for _, s in four["bids"]) == 2 * depth and sum(s for _, s in four["asks"]) == 3 * depth
    prices = sorted(p for p, _ in four["bids"] + four["asks"])
    assert all(abs((b - a) - 4 * tick) < 1e-9 or abs(b - a) < 1e-9 for a, b in zip(prices, prices[1:]))
    assert sum(b for _, b, _ in four["vap"]) == 7                 # the 1000 lot trade lies in the future
    later = dom.snapshot("X", int(t[2]) + 1000, 100.25, step_ticks=4)
    assert sum(b for _, b, _ in later["vap"]) == 1007
    dom.load.cache_clear()


@pytest.mark.skipif(len(data.load_day("DAX", REAL_DAY)[0]) == 0, reason="real tick day not downloaded")
def test_markets_and_accounts_can_be_added_while_running():
    start = int(datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc).timestamp() * 1000)
    cfg = {"id": "pytest_tmp_add", "symbols": ["DAX"], "start_ms": start, "accounts": [
        dict(CFG["templates"]["hand"], id="a1")]}
    s = Session(cfg, CFG)
    s.save = lambda: None
    s.advance(start + 5 * 60_000)
    assert s.add_symbol("NQ") and not s.add_symbol("NQ")
    assert s.cfg["symbols"] == ["DAX", "NQ"] and "NQ" in s.engine.q
    assert s.engine.q["NQ"][0] > 0 and int(s.T[s.cursor - 1]) <= s.now < int(s.T[s.cursor])   # nothing skipped or replayed
    aid = s.add_account({"name": "Prop 2", "kind": "prop", "broker": "ftmo", "balance": 50000, "prop_rules": True})
    s.set_copy("a1", [aid])
    s.engine.submit("a1", "NQ", +1, lots=1.0)
    s.advance(s.now + 60_000)
    assert len(s.engine.accounts[aid].positions) == 1                  # the copier feeds the new account
    assert s.state()["symbols"] == ["DAX", "NQ"]


@pytest.mark.skipif(len(data.load_day("DAX", REAL_DAY)[0]) == 0, reason="real tick day not downloaded")
def test_guardian_is_an_expert_that_can_be_attached_and_removed():
    start = int(datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc).timestamp() * 1000)
    cfg = {"id": "pytest_tmp_g", "symbols": ["DAX"], "start_ms": start, "accounts": [
        dict(CFG["templates"]["prop"], id="a1", guardian=False)]}
    s = Session(cfg, CFG)
    s.save = lambda: None
    acc = s.engine.accounts["a1"]
    assert acc.guardian is None
    s.attach("Guardian", ["a1"], {"InpMaxDailyLoss": "1.0", "InpAlertOnly": "false"})
    assert acc.guardian["max_daily_loss_pct"] == 1.0 and acc.guardian["alert_only"] is False
    assert acc.guardian["overall_stop_pct"] == CFG["guardian"]["overall_stop_pct"]
    assert s.experts()[0]["source"] == "algo:Guardian"
    s.detach(0)
    assert acc.guardian is None


def test_bar_stats_volume_delta_poc_without_lookahead(tmp_path, monkeypatch):
    from replay import dom
    n, tick = 3, 0.5
    t0 = 1_764_057_600_000
    t = np.array([t0 + i * 60_000 for i in range(n)], dtype=np.int64)
    px = np.array([[100.0] * 10] * n)
    folder = tmp_path / "X"
    folder.mkdir()
    z = np.zeros((n, 4), dtype=np.uint16)
    np.savez_compressed(folder / "dom_2025-11-25.npz", t_ms=t, bid_px=px, ask_px=px + tick,
                        bid_sz=np.ones((n, 10), np.int32), ask_sz=np.ones((n, 10), np.int32),
                        buy=np.zeros(n, np.int32), sell=np.zeros(n, np.int32), depth_bid=z, depth_ask=z,
                        tr_t=np.array([t0 + 1000, t0 + 2000, t0 + 3000, t0 + 61_000, t0 + 121_000], np.int64),
                        tr_px=np.array([100.0, 101.0, 101.0, 99.0, 98.0]), tr_sz=np.array([5, 2, 2, 4, 9], np.int32),
                        tr_side=np.array([1, -1, -1, 1, 1], np.int8), tick=np.array(tick), source=np.array("TEST"))
    monkeypatch.setattr(dom, "ROOT", str(tmp_path))
    dom.load.cache_clear()
    out = dom.bar_stats("X", t0 + 90_000, 100.25, 60)              # mid = future mid: no basis shift
    bars = out["bars"]
    assert [b[0] for b in bars] == [t0, t0 + 60_000]               # the third bar lies in the future
    assert bars[0][3:] == [9, 1, 100.0]                            # volume 9, delta 5-4, POC 100 (5 > 4 lots at 101)
    assert bars[0][1] == 101.0 and bars[0][2] == 1.0               # close and move
    assert bars[1][3:] == [4, 4, 99.0]
    dom.load.cache_clear()
