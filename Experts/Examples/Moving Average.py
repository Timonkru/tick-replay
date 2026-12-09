"""
Moving Average: the classic MT5 sample expert, rewritten for Tick Replay. Use it as a template.

Rule: when a finished bar opens below its moving average and closes above it, buy; the opposite, sell.
An open position is closed when a bar crosses back. One position at a time.

EXAMPLE ONLY. This rule has not been tested for an edge.
"""
from replay.expert import Expert


class MovingAverage(Expert):
    title = "Moving Average (example)"
    INPUTS = {
        "RiskPercent": 0.25,      # risk per trade in percent of the balance
        "MovingPeriod": 12,       # bars in the moving average
        "StopDistance": 30.0,     # stop loss distance in price units (DAX: index points)
    }

    def OnInit(self):
        self.Print(f"MA({self.MovingPeriod}), risk {self.RiskPercent} %, stop {self.StopDistance}")

    def OnTick(self):
        if not self.IsNewBar():                      # act once per bar, on its first tick
            return
        ma = self.iMA(self.MovingPeriod, shift=1)    # average up to the bar that just finished
        if ma is None:
            return
        opened, closed = self.iOpen(1), self.iClose(1)
        up, down = opened < ma < closed, opened > ma > closed

        for p in self.Positions():
            if (p.side > 0 and down) or (p.side < 0 and up):
                self.PositionClose(p.id)
            return                                   # one position at a time

        if up:
            sl = self.Ask() - self.StopDistance
            self.Buy(self.LotsForRisk(self.RiskPercent, sl), sl=sl, comment="MA long")
        elif down:
            sl = self.Bid() + self.StopDistance
            self.Sell(self.LotsForRisk(self.RiskPercent, sl), sl=sl, comment="MA short")
