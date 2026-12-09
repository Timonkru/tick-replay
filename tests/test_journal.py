"""Journal analyzer: reads FTMO and MT5 exports (synthetic rows) and matches the original command line tool."""
import importlib.util
import os
from datetime import datetime, timezone

import pytest

from replay import journal

FTMO = (
    'Ticket,Öffnen,Typ,Lots,Symbol,Preis,SL,TP,Schließung,Preis,Swap,Kommission,Gewinn,Pips,"Dauer des Trades in Sekunden"\n'
    '1,"2026-04-10 19:01:01",sell,4,US30.cash,41000.5,41050.0,40900.0,"2026-04-10 19:02:49",41020.5,0,-3,-80.0,-20,108\n'
    '2,"2026-04-10 18:52:25",sell,4,US30.cash,41040.25,41080.0,0,"2026-04-10 18:59:53",41010.0,0,0,120.0,30.2,448\n'
    '3,"2026-04-13 09:05:00",buy,1.5,GER40.cash,23100,0,0,"2026-04-13 09:35:00",23120,-1.5,0,30.0,20,1800\n'
    ',,balance,,,,,,,,,,100000,,\n'
)
MT5 = ("Time\tPosition\tSymbol\tType\tVolume\tPrice\tS / L\tT / P\tTime\tPrice\tCommission\tSwap\tProfit\n"
       "2026.04.10 19:01:01\t7\tDAX\tbuy\t1\t100\t\t\t2026.04.10 19:31:01.250\t110\t-1,00\t0\t1 010,50\n")


def test_ftmo_export_with_duplicate_price_columns():
    trades, info = journal.parse_csv(FTMO)
    assert len(trades) == 3 and info["skipped"] == 1
    first = trades[0]                                   # sorted by close time: ticket 2 closed first
    assert first["ticket"] == "2" and first["open_price"] == 41040.25 and first["close_price"] == 41010.0
    assert trades[1]["net"] == -83.0                    # profit + commission
    assert trades[2]["net"] == 28.5                     # profit + swap
    assert datetime.fromtimestamp(first["close_ms"] / 1000, timezone.utc).hour == 18      # time as written


def test_mt5_table_with_two_time_columns_and_decimal_comma():
    trades, _ = journal.parse_csv(MT5)
    t = trades[0]
    assert t["net"] == 1009.5 and t["open_price"] == 100 and t["close_price"] == 110
    assert t["close_ms"] - t["open_ms"] == 30 * 60 * 1000


def test_statistics_by_hand():
    trades, _ = journal.parse_csv(FTMO)
    s = journal.analyze(trades, 1000.0)                 # nets in order: +120.0, -83.0, +28.5
    assert s["n"] == 3 and s["winners"] == 2 and s["net_profit"] == 65.5
    assert s["profit_factor"] == round(148.5 / 83.0, 2)
    assert s["equity"] == [1000.0, 1120.0, 1037.0, 1065.5]
    assert s["max_drawdown"] == 83.0 and s["max_drawdown_pct"] == round(83.0 / 1120.0 * 100, 2)
    assert s["max_win_streak"] == 1 and s["max_lose_streak"] == 1
    assert s["by_weekday"]["Friday"]["n"] == 2 and s["by_weekday"]["Monday"]["n"] == 1
    assert s["by_side"]["short"]["net"] == 37.0 and not s["reliable"]


def test_matches_the_original_tool():
    path = os.environ.get("TJA_ORIGINAL") or os.path.join(os.path.dirname(__file__), "..", "..", "_archiv", "github-repos",
                                                         "trade-journal-analyzer", "trade_journal_analyzer.py")
    if not os.path.exists(path):
        pytest.skip("original analyzer not on this machine")
    spec = importlib.util.spec_from_file_location("tja", path)
    tja = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tja)
    trades, _ = journal.parse_csv(FTMO)
    utc = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).replace(tzinfo=None)   # noqa: E731
    old = tja.calculate_stats([tja.Trade(t["ticket"], t["symbol"], "buy" if t["side"] > 0 else "sell", utc(t["open_ms"]),
                                         utc(t["close_ms"]), t["open_price"], t["close_price"], t["volume"], t["net"])
                               for t in trades], 1000.0)
    new = journal.analyze(trades, 1000.0)
    for a, b in (("total_trades", "n"), ("win_rate", "win_rate"), ("net_profit", "net_profit"), ("max_drawdown", "max_drawdown"),
                 ("max_win_streak", "max_win_streak"), ("max_lose_streak", "max_lose_streak"), ("avg_win", "avg_win"),
                 ("avg_loss", "avg_loss")):
        assert old[a] == pytest.approx(new[b], abs=0.006), a
    assert old["profit_factor"] == pytest.approx(new["profit_factor"], abs=0.006)
    assert {k: v["net"] for k, v in old["weekday_stats"].items()} == pytest.approx({k: v["net"] for k, v in new["by_weekday"].items()})
