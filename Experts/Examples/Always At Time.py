"""
Example plugin and benchmark: always enter at a fixed local time, with a fixed stop distance,
and leave at a fixed time. Copy this file to write your own expert.

Why it exists: an "always X" strategy is the comparison line for any timing idea. If your
hand trades around the open do not beat "always long at the open", there is no edge in them.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

from replay.algo import Strategy
from replay.profiles import SYMBOLS


class AlwaysAtTime(Strategy):
    name = "always_at_time"
    title = "Benchmark: always long/short at a fixed time"
    PARAMS = {"symbol": "DAX", "side": "long", "entry_time": "09:00", "exit_time": "17:30",
              "stop_distance": 30.0, "risk_pct": ""}

    def __init__(self, session, accounts, params):
        super().__init__(session, accounts, params)
        self.sym = self.p["symbol"]
        self.symbols = [self.sym]
        self.tz = ZoneInfo(SYMBOLS[self.sym].tz)

    def _minute(self, ms):
        dt = datetime.fromtimestamp(ms / 1000, self.tz)
        return f"{dt.hour:02d}:{dt.minute:02d}"

    def on_minute(self, ms):
        now = self._minute(ms)
        if now == self.p["entry_time"] and self.sym in self.engine.q:
            side = 1 if str(self.p["side"]).lower().startswith("l") else -1
            bid, ask = self.engine.q[self.sym]
            ref = ask if side > 0 else bid
            self.submit(self.sym, side, sl=ref - side * float(self.p["stop_distance"]), tag="always_" + self.p["side"])
        elif now == self.p["exit_time"]:
            self.flatten(self.sym)
