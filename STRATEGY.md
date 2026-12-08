# Strategy

The bot answers one decision per 15-minute candle for ETH, SOL and RAY
(quoted in BTC), starting with 1 BTC in cash. It keeps its own integer ledger of
cash, positions and pending orders, mirroring the market rules: an order
fills at the asset's next candle open with a 0.3% fee, a buy spends a whole
percent of total holdings, and a sell is sized at the latest close. An order
whose asset has no candle at the next step is treated as never filled.
Anything the bot cannot parse is answered with hold, so it never falls out
of step. It uses no data beyond the candles it has already received.

How it decides, in order:

1. Flat start, trend entry only. The bot starts in BTC and opens no
   position until a candidate has at least 49 closes, positive 48-step
   (12-hour) momentum, EMA12 above EMA48, and price above EMA48. Among
   qualifying assets it picks the best risk-adjusted momentum (48-step
   momentum divided by 48-step volatility) and buys 100% of holdings when
   that asset's own candle line arrives. If no asset qualifies, it stays
   in BTC. There is no unconditional opening trade.
2. Holding one asset. It holds that single position and does not rotate,
   even if another asset looks stronger; the three assets are highly
   correlated, and a buy funded by a sell that has not filled yet would be
   rejected by the ledger. The only exit while holding is a trailing stop:
   if a close falls below the highest close since entry by more than the
   stop distance, it sells everything. The stop distance is fixed once at
   entry, at ten times the standard deviation of the last 48
   fifteen-minute returns, clamped between 2.5% and 5.5% (3% as a
   fallback if volatility cannot be estimated). The stop is not armed
   during the first 8 steps after entry
   unless the fall reaches twice the stop distance. There is no
   moving-average exit while holding: in flat markets those crosses churn
   the position, pay the 0.3% fee each way, and repeatedly sell near local
   lows.
3. Cash after a stop-out, then re-entry. For 32 steps (8 hours) after
   selling everything it stays in BTC, waiting out dead-cat bounces that
   would otherwise cause repeated stop-outs in a downtrend. After the
   cooldown it can re-enter under exactly the same trend rules as the
   first entry in point 1, in whichever asset then qualifies best. A
   stop-out is not a permanent exit, and no position is held by force:
   every episode starts from flat and needs a fresh qualifying trend.
   Re-entries can pick SOL or RAY as well as ETH, but positions are taken
   one episode at a time rather than rotated inside an episode.
4. Fallback trade. If step 280 is reached with no filled trade at all
   (no qualifying trend in the first 280 steps), the bot buys 20% of
   holdings in the strongest qualifying asset, or in ETH if none
   qualifies, never more than 20%. This exists only so the entry has at
   least one filled trade; the trailing stop applies to that position
   like any other.

Sizing for trend entries is all-in or all-out (the fallback trade above
is the exception) because every order must be at least 20% of
holdings and every round trip pays about 0.6% in fees; small trims and
frequent switching cost more than they gain at 15-minute scale. The main
risks are a sharp fall straight through the trailing stop before the sell
fills at the next open, a choppy sideways window that triggers the stop
near a local low and re-enters late after the cooldown, and a qualifying
trend that reverses immediately after entry. The
internal ledger checks available cash (including spends reserved by
pending buys) before sending any buy, so orders are not knowingly sent
that the ledger would reject.

## Local dev result

On the published dev window, the entry graded by the kit's own scorer
(`grade-local --worktree --driver process`) scores 1.063809942258: final
1.083421709606 BTC, worst drawdown 1.81%, one filled trade (ETH), no
rejected orders. The single trade is the trend entry; no stop was
triggered. The same scorer, with no transcripts attached, reports the
entry as not yet prize-eligible; the transcript bundle supplies the
authorship and cost evidence at submission.
