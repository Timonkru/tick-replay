# How fills, costs and rules are modelled

A replay is only as honest as its fill model. These are the rules; every number is an assumption and can be
changed in `config/profiles.json` (same structure as `DEFAULTS` in `replay/profiles.py`, only the keys you want).

## Prices

* Ticks come from your tick files (Dukascopy by default), not from your broker. Each account sees its own bid and
  ask: **spread = the wider of the recorded spread and the broker floor** (`min_spread`, mode `floor`), or always the
  floor (`fixed`), or as recorded (`source`).
* Built-in broker profiles: `ftmo` (USD, prop) and `pepperstone` (EUR). Their floors are estimates of typical spreads,
  not measured from your account.
* Exchange rates are constant (`usd_per`). No swap, no margin check, commission 0 unless you set
  `commission_per_lot_side`.

## Fills

| Order | Fill |
|---|---|
| Market | first tick after the click plus latency (hand 250 ms, expert 80 ms, copier 400 ms); while paused: at once |
| Buy / Sell Stop, stop loss | first tick through the level, gap included, plus `slip_stop` against you |
| Buy / Sell Limit, take profit | exactly at the limit price, never better |

Your orders never wait in a queue and never move the book: a limit fills as soon as the price touches it. In a thin
market that is optimistic.

## Size and R

* Lots from risk: `balance x risk % x Guardian multiplier / (stop distance x value per point)`, rounded down to the
  lot step. The lot size ruler and the one-click panel use the same rule.
* **R** of a trade = result / planned risk money. Slippage and spread therefore cost visible R.
* A trade without a stop is measured against the risk % of its account (1 R = that amount, marked with `*`).

## Benchmark: the mirror trade

For every closed trade the engine also replays its mirror: the opposite direction, same entry time, same stop
distance, same exit time unless stopped earlier, same costs.

* `(you + mirror) / 2` = what a coin flip earns with your timing and management (negative: costs).
* `(you - mirror) / 2` = **direction R**, what your choice of direction added.

A positive average R with a direction R near zero means the result came from management or luck, not from reading
the direction. Statistics print n, standard error and t; groups with fewer than 30 trades are greyed out.

## Accounts and rules

* **Prop rules** (FTMO style): daily loss 5 % of the initial balance measured from the day-start balance on equity,
  total loss 10 %, target 10 %. A breach fails the account.
* **Guardian expert** (Navigator > Tools): closes a trade at the per-trade loss (`InpRiskPerTrade`), locks the day
  when equity falls below the balance cap (`InpMaxDailyLoss`) or the equity trail (`InpEquityTrailBase` plus
  `InpRiskPerTrade` per open position, from the day's high), stops at `InpOverallStop` below the equity high and
  scales new risk linearly down to `InpMinRiskPct` with the drawdown. The trading day changes at 17:00 New York.
* **Copier:** when an order of the master fills, a market order goes to the target account with the same risk %
  (without a stop: the lots scaled by the balance ratio), 400 ms later; closes and stop changes follow. Pending orders
  are copied only once they fill.

## What is not modelled

Swap, margin calls, broker rejections, requotes, partial fills, news spread widening beyond the recorded spread,
your own market impact. Replay days can be recognised; blind mode hides only the date.
