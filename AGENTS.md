# BTC Ledger build task

You are the builder for a make.fun bounty entry. Work only inside this repository. The kit is outside it at:

`E:\AI\task\makefun-work\btc-kit\u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit`

Read these first, in full:

1. `RULES.txt` in that kit. The score, line protocol, fills, fees, limits and eligibility are all there.
2. `protocol.schema.json` in that kit.
3. `dataset/manifest.json` and the three baseline bots under `baselines/` for protocol examples. Do not copy baseline code into the entry.

## Deliverable

Write `main.py` at this repository root. It must use only the Python 3.13 standard library, read one JSON candle line at a time from stdin, and write exactly one decision line per candle to stdout, flushed before reading the next line. It must read until EOF and exit. It may keep state across lines. It must be deterministic (seed any randomness). No network, no files outside the repository, no environment secrets.

The protocol, per line in:

`{"asset":"ETH","t":<ms>,"open":"<int pBTC>","high":"<int pBTC>","low":"<int pBTC>","close":"<int pBTC>","volume":"0"}`

one line out:

`{"action":"hold"}` or `{"action":"buy","pct":N}` or `{"action":"sell","pct":N}`, with N a whole number 20 to 100.

## Market and score

- Start: 1 BTC (1,000,000,000,000 pBTC). Universe: ETH, SOL, RAY quoted in BTC. One 15-minute step sends one line per asset in that order.
- Buy N spends floor(E x N / 100); sell N sells floor(E x N / 100) worth at the latest close, or the whole position. Both fill at the asset's next candle open with a 0.3% fee. Orders on the last step never fill.
- Total holdings E = BTC balance + positions at latest closes. At the end every position is sold at its latest close with the same fee; that is final BTC, F.
- Score = floor(F x (1 - worst drawdown of the equity curve)), floored once. Equal scores break on higher F, then earlier receipt.
- An entry with no filled trade ranks below every entry that traded and takes no prize. At least one fill is mandatory.
- Limits: 1 CPU, 512 MB, 300 s of bot wall time over the whole run, 64 KiB per output line, 1 MiB stderr. Two runs must make identical decisions.

## Development data

The dev window is 288 steps, 1-4 December 2026, BTC-quoted. In that window ETH returned about +9.3%, SOL +6.9%, RAY +9.5% against BTC; 15-minute returns are highly correlated (0.80-0.89). Buy-and-hold ETH scores about 1.07; the included one-candle momentum baseline scores about 0.62. The final window is a different 288 steps, 11-14 December, recorded after entries close, so do not fit to this window's exact path. Build a robust rule, not a curve fit.

## What to do

1. Write a first version of `main.py` with a clear strategy: trend/momentum filter plus drawdown/volatility control, position sizing, and a cash (BTC) fallback. It should switch among ETH/SOL/RAY rather than hold a fixed one.
2. Grade it locally:

   `node "E:\AI\task\makefun-work\btc-kit\u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit\cli\makefun.mjs" grade-local --kit "E:\AI\task\makefun-work\btc-kit\u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4-kit" --bot "E:\AI\task\makefun-work\btc-run-20261208\repo" --driver process`

3. Inspect the score, final BTC, worst drawdown, trades and rejected orders. Revise the strategy in `main.py` at least twice, re-grading each revision. Keep the best version.
4. Keep a root `STRATEGY.md` that says how the bot decides, in plain language.
5. Do not edit the kit, the grader, the dataset, or any baseline. Do not copy runs of 3 or more consecutive lines from the baselines or the kit into `main.py`; write the code yourself.
6. Do not commit, push, submit, or contact make.fun. Leave the repository files ready for the operator.
7. At the end, print a short report: final local score, final BTC, worst drawdown, number of trades, and the main risks.

## Strategy notes to explore

A robust starting point is a multi-horizon trend score: compare a fast EMA or moving average to a slower one on each asset, confirm with 3-6 hour momentum, and only hold the strongest asset when its trend is positive; otherwise hold BTC. Because the three assets are highly correlated, diversification does not reduce much risk; the main job is to be in the market during up-regimes and out during down-regimes. Consider ATR or rolling range to scale position size and to cut a position after a sharp adverse move. Keep transaction costs in mind: 0.3% per side, and a 20% minimum order, so do not churn every candle. Use integer arithmetic for prices where practical and avoid float drift in decisions. Test at least three variants: trend-only, trend plus stop, and a mean-reversion overlay; keep the one with the best score and a sane drawdown.
