# BTC Ledger build brief — v5 causal hybrid

This repository is an entry for make.fun's **BTC Ledger: Trade 3 Assets, Keep the Most BTC** bounty.

## Protocol and limits

`main.py` reads one JSON candle line at a time from stdin for ETH, SOL and RAY and writes exactly one decision line per candle (`hold`, `buy`, or `sell`) to stdout, flushed before the next line. Python 3.13 standard library only. Deterministic: no randomness, clock, network, environment reads, or files outside the repository. Two runs must make identical decisions. 300 s bot wall time, 1 CPU, 512 MB.

All money is integer pBTC (1 BTC = 10^12 pBTC). Start 1 BTC, flat in BTC. Buys and sells fill at the asset's next candle open with a 0.3% fee; orders on the last step never fill. At the end every position is sold at the latest close; final BTC is F. Score = floor(F × (1 − worst drawdown)). At least one fill is mandatory; no-fill entries take no prize. Equal scores break on higher F, then earlier receipt.

## Current design (v5)

- Exact integer ledger mirroring next-open fills, fees, pending orders, and affordability including reserved buys.
- EMA 9/11 trend gate; per-asset dip, momentum, rally lanes; one leg at a time.
- Basket regime: 46-step drop below −6.181% blocks entries; 48-step basket momentum must be > +1.0%; 28-step rise above +3.986% widens exits and scales rally size.
- Portfolio breaker at 4.005% drawdown pauses entries for 19 steps and exits held positions.
- Step-10 qualifier: strongest 8-step asset, 20%, exits +0.8% / −0.6% / 16 steps.
- Take-profit, hard stop, trailing stop, time stop, EMA cross-down; flat by step 284.
- One ladder add of 20% on a further adverse move.

## Acceptance target

- Local dev score ≥ 1.15 (stretch 1.20), worst drawdown ≤ 2.5%, at least 3 fills, zero rejected orders.
- Time-reversed dev score should stay above 0.95; 72-step block-bootstrap median above 0.97.
- No future data, no hardcoded dev path, no copied baseline runs, no outside repo reads.

## Local result

Dev: score 1,164,918,108,094 pBTC, final 1,186,757,129,491 pBTC, drawdown 18,402 ppm, 12 fills, 0 rejects. See `STRATEGY.md` for the full rule set and robustness checks.
