# User guide

The screen follows MetaTrader 5: toolbar at the top, Market Watch and Navigator on the left, charts in the middle,
the depth of market (DOM) beside the active chart, accounts on the right, the terminal at the bottom.

## Home page

* **Start session:** pick markets (chips), a day (or leave it empty for a random one), the start time, then press
  the green button or Enter. **Blind** picks a random day and hides the date.
* **Event day:** trade only days with a release (FOMC, NFP, US CPI, Core PCE, US Retail Sales, ISM, ECB, BoE) on
  which all chosen markets have ticks. A specific or a random day; the session starts the set number of minutes
  before the release. Needs a calendar file (see [DATA.md](DATA.md)).
* **Accounts:** hand, prop or algo, broker profile, balance, FTMO rules, copier target. More accounts can be added
  while a session runs.
* **Experts:** experts that are attached at the start, for example the Guardian on the prop account.
* **Continue:** every session is saved; resume it later. **Record:** all closed trades of all sessions in R, by
  setup, market, account type and source. **Trade journal:** analyzer for CSV exports of real accounts.
* **Model:** the assumptions about spread, fills and rules in use.

## Toolbar

First row (the replay): **Play / Pause / Resume** (Space), speed 0.5x to 900x, the replay clock, steps +1s +10s +1m
+5m (arrow right = 1 s, Shift + arrow right = 1 min), jump to a time, next day, the next calendar release with a
countdown (click opens the Calendar tab), Stats, Trade journal, Home.

Second row (the chart): time frames S5 to H4 for the active chart, object tools, Indicators, Algo Trading, New Order,
windows (Navigator, DOM, Accounts), number of charts.

## Charts

* Up to four charts, each with its own market; click a chart to make it active. The market is chosen in the chart
  caption or by clicking a row of the Market Watch.
* **Mouse:** wheel = zoom, drag = scroll, double-click = back to the latest bar. Drag the **price axis** up or down to
  squeeze or stretch the prices (fixed scale; then the chart also scrolls vertically), double-click the price axis to
  return to the automatic scale. Drag the **time axis** to change the bar width. The small grey triangle at the top
  sets the free room right of the last bar (chart shift).
* Right-click > **Chart colors** switches between the light MT5 look and dark.
* Grey dotted lines mark a new day; triangles on the time axis mark calendar releases (orange = high impact).
  Hover them for the release.
* **Trade arrows:** entry and exit of every closed trade, joined by a dotted line (blue buy, red sell); open
  positions show their entry arrow.

## Trading

* **One-click panel** (top left of every chart): SELL at the bid, BUY at the ask, the volume between them (arrows
  step it). The bar above the charts holds **Risk %**, **SL dist**, **TP dist** and **Setup** (a short text that
  groups your trades in the statistics).
* **Lot size ruler** (ruler icon): drag from the entry to the stop. The lots for the chosen accounts appear beside
  the line; on release the distance becomes SL dist and the lots go into the volume field, so the next BUY or SELL
  has exactly this size and stop. Changing Risk % recalculates the lots at once.
* **Orders on the chart:** right-click a price: above the market Buy Stop / Sell Limit, below it Buy Limit / Sell
  Stop, plus buy or sell at market and "Delete all pending orders".
* **Lines:** drag an order, stop or target line to move it. Drag the line of an open position to pull a stop
  (below a long, above a short) or a target out of it. The small **x** at the right end deletes the order, removes
  the stop or target, or closes the position. Right-click a line for the same actions plus close half and stop to
  breakeven.
* **Keys over the chart:** S = plan the stop at the cursor, T = target, E = entry (pending order), X = clear.
* **New Order** opens the ticket for exact prices.
* Without a stop a trade counts its account's risk % as 1 R (marked with *).
* While the clock is paused market orders fill at once at the current quote.

## Objects and indicators

* Object tools in the toolbar: horizontal line, vertical line, trend line, rectangle, Fibonacci retracement (two
  points), Fibonacci extension (three clicks: start, end, retracement point), text. Click or drag in the chart; Esc
  cancels. Click an object to select it, drag it or its corners, Delete removes it, right-click it for more.
* **Indicators** (toolbar or right-click): Moving Average (SMA, EMA, SMMA, LWMA), Bollinger Bands, Parabolic SAR,
  Price Channel in the chart; RSI, Stochastic, MACD, ATR in sub windows. Period and color are set in the dialog.
* Objects and indicators belong to the market and are kept in the browser.

## Depth of market

The ladder beside the active chart: click left of a price to buy there, right of it to sell (limit or stop
depending on the side of the market), right-click cancels your orders on that row. Rows follow the time frame of
the chart (a typical candle spans about ten rows); the button in the header switches to tick rows. With order book
files the inner columns show resting size, the outer columns the volume sold and bought at that price today, and
the table below shows per bar: close, move, delta (bought minus sold), volume, the price with the most volume
(POC) and `!` when a bar closed against its delta.

## Accounts

Click an account to trade only it; tick boxes to trade several at once. Each card shows balance, equity, the day,
FTMO limits, the Guardian state and the copier target. **+ Add account** adds one while the session runs;
**+ Add market** in the Market Watch adds a market.

## Terminal

Drag its top edge to change its height; the arrow collapses it.

* **Trade:** per account its positions (filled triangles), then the balance line, then its pending orders (open
  triangles, "placed"). Double-click S/L, T/P, the order price or the volume to change it (a smaller volume of a
  position closes the difference). BE = stop to entry, 1/2 = close half, x = close or delete.
* **History**, **Experts** (expert output), **Calendar** (releases of the last day and the next two; actual values
  only after the release; Jump moves the clock to one minute before it), **Journal** (fills, rejects, Guardian).

## Evaluation

**Stats** evaluates the running session in R with the mirror benchmark (see [MODEL.md](MODEL.md)); **Record** on
the home page does the same over all sessions. n, standard error and t are always shown; fewer than 30 trades are
marked as a first impression, not a result.
