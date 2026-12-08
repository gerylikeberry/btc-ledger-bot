# Strategy — BTC Ledger v5 (causal hybrid)

The bot answers one decision per 15-minute candle for ETH, SOL, and RAY
(quoted in BTC), starting with 1 BTC in cash. It is causal: every
decision uses only the current candle and candles already received.
There is no future data, no hardcoded dev path (no dates, prices, or
dev-window trade list in the code), no randomness, no clock, no
network, no environment reads, and no file I/O. Malformed lines and
duplicate asset lines within a step are answered with hold.

## Exact ledger

All money is integer pBTC (1 BTC = 1,000,000,000,000 pBTC,
SCALE = 10^12). The bot mirrors the market ledger:

- State: `cash`, `qty[asset]` (integer units), `last_close[asset]`,
  and at most one `pending[asset]` order `{side, amount, t}` per asset.
  A buy amount is pBTC to spend; a sell amount is units to sell.
- Fills: a pending order fills only when the same asset's next candle
  arrives exactly one step later (`t == order.t + 900,000`) with a
  positive open. Otherwise it is dropped and never fills.
- Buy fill: `net = amount * 9970 // 10000`,
  `units = net * SCALE // open`; cash decreases by the full amount.
  On a positive fill a leg is created at the fill open price
  (entry = peak = open/SCALE, step = fill step, adds = 0) if none exists.
- Sell fill: `sold = min(amount, qty)`;
  `cash += (sold * open // SCALE) * 9970 // 10000`; qty decreases by
  sold. When qty reaches 0 the leg is cleared (on fill, not at
  decision time) and a completed qualifier is marked done.
- Total holdings E = cash + sum(qty[a] * last_close[a] // SCALE).
- Buys (`do_buy`) spend floor(E * pct / 100), capped so the spend
  stays within 99% of cash not already reserved by pending buys;
  below 20% after capping, the order is held instead.
- Sells (`do_sell`) size to the whole position: equity converted at
  the latest close, capped at qty minus any pending sell quantity,
  and always emitted as pct 100. No order is stacked on an asset that
  already has a pending order.
- Orders fill at the next candle open with a 0.3% fee per side.

## Indicators and regime filters

- Step index: `step = (t - first_t) // 900,000` from the first valid
  candle. One leg only: `open_leg_count` counts assets with qty > 0
  or a pending buy, and entries require it to be below MAX_LEGS = 1.
- Per asset: `opens[]` and `closes[]` series, EMA fast/slow with
  spans 9/11 (initialized to the first close, then
  `x += (2 / (span + 1)) * (p - x)`), and `first_close`.
- Basket index, computed on the RAY line of each step after all three
  latest closes are known: mean of last_close[a] / first_close[a].
  Appended to `basket` once per step.
- Market filter (`market_ok`): once more than 48 basket values exist,
  the 48-step basket momentum must be > +1.0% (PROXY_MIN = 0.010).
- Basket gate (`basket_blocked`): once more than 46 basket values
  exist, entries are blocked when the 46-step basket return is below
  -6.181% (BASKET_DROP = -0.06181).
- Rally regime (`is_rally`): more than 28 basket values and a
  28-step basket rise > +3.986% (RALLY_RISE = 0.03986). In a rally,
  take-profit and trailing distances are widened (x1.67042 and
  x3.80384) and the rally entry percent is scaled by 1.16907.
- Portfolio breaker: at each step close, peak equity is updated; if
  drawdown from peak exceeds 4.005% (BREAKER_DD = 0.04005) while any
  position is held, `breaker_until = step + 19`. Entries are blocked
  while step <= breaker_until and held positions are sold.

## Entries (flat in the asset, no pending order)

Shared gates first: step >= 7 (MIN_HIST), step > cooldown[asset],
step > breaker_until, step < 278 (NO_ENTRY_STEP), fewer than
MAX_LEGS open legs, at least dipWin closes, `market_ok()`, and not
`basket_blocked()`. The qualifier (below) is attempted after the step
gates and is also subject to the one-leg gate. Otherwise any lane below fires
a buy at the per-asset pct (100):

- Dip: close is at least dipThr below the maximum of the last dipWin
  closes (`p / max(closes[-dipWin:]) - 1 <= -dipThr`), with a
  confirmation candle where configured (close above open or above
  the prior close), and price still above
  ema_slow * (1 - 0.03634) (EMA_TOL trend cushion).
- Momentum: close return over momWin steps is at least momThr, and
  ema_fast > ema_slow * (1 + 0.00256) (ENTER_BAND trend filter).
- Breakout: only where useBrk is set (all three tuned assets have
  useBrk = 0, so this lane is inactive in the shipped parameters);
  close at or above the max of the prior dipWin closes excluding the
  current candle, with the same trend filter.
- Rally: `is_rally()` plus the trend filter plus positive momWin
  momentum; pct = min(100, int(pct * 1.16907)).

Tuned per-asset parameters:

| asset | dipWin | dipThr | momWin | momThr | confirm | tp | sl | trailArm | trail | maxHold | cool | ladderStep |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ETH | 12 | 0.00687 | 12 | 0.01142 | 0 | 0.02811 | 0.03649 | 0.02787 | 0.01248 | 214 | 3 | 0.01431 |
| SOL | 10 | 0.04052 | 21 | 0.00121 | 1 | 0.02948 | 0.01628 | 0.04914 | 0.01116 | 18 | 1 | 0.01499 |
| RAY | 28 | 0.02500 | 18 | 0.00499 | 0 | 0.04151 | 0.01389 | 0.02175 | 0.00626 | 47 | 6 | 0.01933 |

All three assets use pct 100, useBrk 0, and adds 1.

## Qualifier (first trade)

From step 10 (QUAL_STEP), while no trade has filled, the qualifier
buys 20% (QUAL_PCT) of the asset with the highest 8-step close return
among assets with more than 8 closes, on that asset's own candle
line. If the buy never fills, the qualifier asset is reset after the
pending order lapses so it can retry on a later step. A qualifier
position exits on +0.8% (QUAL_TP), -0.6% (QUAL_SL), or after
16 steps (QUAL_HOLD), skipping the normal exits; on exit the
qualifier is marked done and never repeats.

## Exits (holding the asset)

The leg peak is updated to the current close first. If an order is
already pending for the asset, the bot holds. Then, in order:

1. Flatten: at step >= 284 (FLATTEN_STEP), sell everything.
2. Breaker: while step <= breaker_until, sell everything and set
   cooldown[asset] = step + cool.
3. Qualifier exit (above), when the held asset is the qualifier.
4. Take profit: ret >= tp (tp widened x1.67042 in a rally).
5. Hard stop: ret <= -sl.
6. Trailing stop: ret >= trailArm and price below
   peak * (1 - trail) (trail widened x3.80384 in a rally).
7. Time stop: held steps >= maxHold, unless in a rally.
8. EMA cross-down: ema_fast < ema_slow * (1 - 0.00105) (EXIT_BAND)
   after at least 2 held steps, unless in a rally.
9. Ladder add (not an exit): if adds remain and price is at or below
   entry * (1 - ladderStep * (adds + 1)) while ret > -sl * 1.8, buy
   another 20% of holdings and count the add.

Every normal exit (items 4-8) sets cooldown[asset] = step + cool.
The leg is cleared only when the sell fills at the next open, never
at decision time.

## Dev result

On the published dev window (288 steps):

- Score: 1,164,918,108,094 pBTC (1.1649)
- Final BTC: 1,186,757,129,491 pBTC
- Worst drawdown: 18,402 ppm (1.8402%)
- Fills: 12 (6 round trips); rejected orders: 0
- Fees paid: 33,521,174,562 pBTC

The six round trips (entry step to exit step):

- ETH 10→27 (qualifier)
- RAY 28→76
- ETH 159→231
- RAY 233→250
- ETH 254→271
- RAY 272→284

## Robustness checks

- Time-reversed dev window: score 979,475,882,035 pBTC (0.9795).
- 72-step block bootstrap: median 0.9855, 10th percentile 0.9529,
  worst 0.9242.
- 24-step block bootstrap: median 0.9582. This is the harsher block
  test — shorter blocks break more trend structure — so treat it as
  a warning about choppy regimes rather than the expected case.

The main risks are next-open gap risk through stops, whipsaw around
the breaker and cooldown boundaries, and correlated drawdowns across
ETH/SOL/RAY (the regime and breaker filters are the mitigation, not
diversification). The bot checks affordability including pending-buy
reserves before ordering, so it does not knowingly send orders the
ledger would reject.
