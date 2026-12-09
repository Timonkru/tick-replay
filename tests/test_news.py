"""Calendar: UTC parsing, merge of the two sources, and no value before its release time."""
from datetime import datetime, timezone

from replay import news


def ms(*a):
    return int(datetime(*a, tzinfo=timezone.utc).timestamp() * 1000)


def make(tmp_path):
    mt5 = tmp_path / "cal.csv"
    mt5.write_text("\n".join([
        "time;country;currency;event;importance;actual;forecast;previous",
        "2025.04.04 12:30;US;USD;Nonfarm Payrolls;HIGH;228.000;139.000;151.000",
        "2025.04.04 12:30;US;USD;Private Nonfarm Payrolls;MODERATE;209.000;145.000;140.000",
        "2025.04.04 15:25;US;USD;Fed Chair Powell Speech;HIGH;;;"]) + "\n", encoding="utf-8")
    rules = tmp_path / "rules.csv"
    rules.write_text("\n".join([
        "event,time_utc,region,importance,actual,forecast,previous,ticker",
        "NFP,2024-03-08 13:30:00,US,HIGH,275,200,,",
        "NFP,2025-04-04 12:30:00,US,HIGH,228,139,,",
        "EARN,2024-04-25 20:00:00,US,MEDIUM,,,,MSFT"]) + "\n", encoding="utf-8")
    return news.load(str(mt5), str(rules))


def test_sources_merge_without_duplicates(tmp_path):
    cal = make(tmp_path)
    names = [(e["name"], e["src"]) for e in cal["events"]]
    assert names == [("Nonfarm Payrolls", "rules"), ("Earnings MSFT", "rules"), ("Nonfarm Payrolls", "mt5"),
                     ("Private Nonfarm Payrolls", "mt5"), ("Fed Chair Powell Speech", "mt5")]
    assert cal["full"] == (ms(2025, 4, 4, 12, 30), ms(2025, 4, 4, 15, 25))
    assert cal["events"][2]["imp"] == 3 and cal["events"][3]["imp"] == 2 and cal["events"][1]["ccy"] == "USD"


def test_actual_is_hidden_until_release(tmp_path):
    cal = make(tmp_path)
    t = ms(2025, 4, 4, 12, 30)
    before = news.window(t - 1, t - 3_600_000, t + 3_600_000, cal)
    assert [e["name"] for e in before] == ["Nonfarm Payrolls", "Private Nonfarm Payrolls"]
    assert all(e["actual"] is None and not e["released"] for e in before)
    assert before[0]["forecast"] == 139.0 and before[0]["previous"] == 151.0
    at = news.window(t, t - 3_600_000, t + 3_600_000, cal)
    assert at[0]["actual"] == 228.0 and at[0]["released"]


def test_real_calendar_is_utc():
    cal = news.calendar()
    if not cal["full"]:
        return                                   # export not on this machine
    t = ms(2025, 4, 4, 12, 30)
    assert any(e["name"] == "Nonfarm Payrolls" and e["ccy"] == "USD" for e in news.window(t, t, t, cal))


def test_event_days_one_per_day_and_only_the_named_release(tmp_path):
    cal = make(tmp_path)
    days = news.event_days("NFP", cal)
    assert [d["name"] for d in days] == ["Nonfarm Payrolls", "Nonfarm Payrolls"]    # 2024 rules row + 2025 export row
    assert days[1]["ms"] == ms(2025, 4, 4, 12, 30)
    assert news.event_days("FOMC", cal) == [] and news.event_days("nonsense", cal) == []


def test_real_fomc_days_are_fed_decisions():
    days = news.event_days("FOMC")
    if not days:
        return
    from datetime import datetime as dt
    hours = {dt.fromtimestamp(d["ms"] / 1000, timezone.utc).hour for d in days if d["ms"] > ms(2023, 4, 1)}
    assert hours <= {18, 19} and 20 <= sum(1 for d in days if ms(2023, 4, 1) <= d["ms"] <= ms(2026, 10, 1)) <= 30
