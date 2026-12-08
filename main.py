# BTC Ledger bot (v4-A: flat start, trend entry, trailing stop, fallback).
# One JSON candle line in from stdin, one decision line out on stdout,
# flushed after every line. Python standard library only; deterministic.
#
# Own-ledger arithmetic mirrors the market: buys spend a whole percent of
# total holdings, sells are sized off the latest close, every fill lands at
# the next candle's open with a 0.3% fee, and integer pBTC amounts floor the
# way the rules say. Pending orders are applied when the asset's next candle
# arrives (a gap of more than one step means the order never filled).
#
# Decisions, in order:
#  - Start flat in BTC. No position is opened until an asset has at least
#    49 closes, positive 48-step momentum, EMA12 above EMA48 and price
#    above EMA48; the best risk-adjusted momentum then wins and is bought
#    with 100% of holdings on its own candle line. No qualifying trend
#    means stay in BTC.
#  - Holding an asset: sell everything if the close falls more than the
#    stop distance below the highest close since entry. The distance is set
#    once at entry from volatility: ten times the standard deviation of the
#    last 48 fifteen-minute returns, clamped to 2.5%-5.5% (3% until enough
#    history exists). No trend exit while holding.
#  - Flat, after a 32-step (8h) cooldown following any stop-out: re-enter
#    under the same trend rules as the first entry.
#  - No rotation while holding: a better-looking asset never displaces the
#    current position, because a buy funded by a not-yet-filled sell is
#    rejected by the ledger anyway.
#  - Fallback: if step 280 is reached with no filled trade at all, buy 20%
#    of holdings in the strongest qualifying asset (ETH if none qualifies),
#    so the entry has at least one fill. Never more than 20%.

import json
import math
import sys

STEP_MS = 900_000
SCALE = 10 ** 12
FEE_NUM = 9970
FEE_DEN = 10_000
START_CASH = 1_000_000_000_000
HOLD_LINE = '{"action":"hold"}\n'
MIN_HOLD_STEPS = 8
STOP_COOLDOWN_STEPS = 32
DEFAULT_STOP_BP = 300
FALLBACK_STEP = 280

cash = START_CASH
qty = {}
last_close = {}
closes = {}
ema_fast = {}
ema_slow = {}
pending = {}          # asset -> (side, amount, decision_t)
entry_step = {}
peak_close = {}
stop_bp = {}
first_t = None
cooldown_until = -1
has_filled = False


def value_of(q, price):
    return (q * price) // SCALE if price > 0 else 0


def total_holdings():
    total = cash
    for asset, q in qty.items():
        if q > 0:
            total += value_of(q, last_close.get(asset, 0))
    return total


def available_cash():
    reserved = 0
    for side, amount, _t in pending.values():
        if side == "buy":
            reserved += amount
    return cash - reserved


def apply_pending(asset, t, open_price):
    global cash, has_filled
    order = pending.pop(asset, None)
    if order is None:
        return
    side, amount, decided_t = order
    if t != decided_t + STEP_MS or open_price <= 0:
        # No candle at the next step: the order never fills. If it was the
        # entry buy for a flat asset, forget that entry.
        if side == "buy" and qty.get(asset, 0) == 0:
            entry_step.pop(asset, None)
            peak_close.pop(asset, None)
            stop_bp.pop(asset, None)
        return
    if side == "buy":
        net = (amount * FEE_NUM) // FEE_DEN
        bought = (net * SCALE) // open_price
        cash -= amount
        qty[asset] = qty.get(asset, 0) + bought
        if bought > 0:
            has_filled = True
    else:
        sold = min(qty.get(asset, 0), amount)
        if sold > 0:
            cash += (value_of(sold, open_price) * FEE_NUM) // FEE_DEN
            qty[asset] -= sold
            has_filled = True


def momentum(asset, horizon):
    series = closes.get(asset, [])
    if len(series) <= horizon:
        return None
    return series[-1] / series[-1 - horizon] - 1.0


def return_sd(asset, horizon=48):
    series = closes.get(asset, [])
    if len(series) < 17:
        return None
    tail = series[-(horizon + 1):]
    rets = [tail[i] / tail[i - 1] - 1.0 for i in range(1, len(tail))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var)


def fresh_stop_bp(asset):
    sd = return_sd(asset)
    if sd is None:
        return None
    bp = int(100_000 * sd + 0.5)
    return max(250, min(550, bp))


def effective_stop_bp(asset):
    frozen = stop_bp.get(asset)
    if frozen is not None:
        return frozen
    if len(closes.get(asset, [])) >= 49:
        frozen = fresh_stop_bp(asset)
        if frozen is not None:
            stop_bp[asset] = frozen
            return frozen
    return DEFAULT_STOP_BP


def send_buy(asset, pct, holdings, t, step_idx):
    spend = (holdings * pct) // 100
    if spend <= 0 or spend > available_cash():
        return None
    pending[asset] = ("buy", spend, t)
    entry_step[asset] = step_idx
    peak_close[asset] = last_close[asset]
    stop_bp[asset] = fresh_stop_bp(asset)
    return {"action": "buy", "pct": pct}


def send_sell(asset, pct, holdings, t):
    held = qty.get(asset, 0)
    if held <= 0:
        return None
    latest = last_close.get(asset, 0)
    if latest <= 0:
        return None
    amount_value = (holdings * pct) // 100
    sell_qty = (amount_value * SCALE) // latest
    if sell_qty >= held:
        sell_qty = held
    if sell_qty <= 0:
        return None
    pending[asset] = ("sell", sell_qty, t)
    return {"action": "sell", "pct": pct}


def emit(order):
    return json.dumps(order, separators=(",", ":")) + "\n"


def decide(raw):
    global first_t, cooldown_until
    try:
        msg = json.loads(raw)
    except (ValueError, RecursionError):
        return HOLD_LINE
    if not isinstance(msg, dict):
        return HOLD_LINE
    asset = msg.get("asset")
    t = msg.get("t")
    fields = [msg.get(k) for k in ("open", "high", "low", "close")]
    if not isinstance(asset, str) or type(t) is not int:
        return HOLD_LINE
    if any(not isinstance(f, str) or not f.isascii() or not f.isdigit() or len(f) > 20 for f in fields):
        return HOLD_LINE
    open_price = int(fields[0])
    close_price = int(fields[3])

    if first_t is None:
        first_t = t
    step_idx = (t - first_t) // STEP_MS

    apply_pending(asset, t, open_price)

    series = closes.setdefault(asset, [])
    series.append(close_price)
    last_close[asset] = close_price
    if len(series) == 1:
        ema_fast[asset] = float(close_price)
        ema_slow[asset] = float(close_price)
    else:
        ema_fast[asset] += (2.0 / 13.0) * (close_price - ema_fast[asset])
        ema_slow[asset] += (2.0 / 49.0) * (close_price - ema_slow[asset])

    holdings = total_holdings()
    if holdings <= 0:
        return HOLD_LINE

    held_qty = qty.get(asset, 0)
    held_value = value_of(held_qty, close_price)

    # Holding this asset: trailing stop only.
    if held_value > 0:
        if asset not in entry_step:
            entry_step[asset] = step_idx
            stop_bp[asset] = fresh_stop_bp(asset)
        peak_close[asset] = max(peak_close.get(asset, close_price), close_price)
        stop = effective_stop_bp(asset)
        peak = peak_close[asset]
        stopped = close_price * 10_000 < peak * (10_000 - stop)
        catastrophic = close_price * 10_000 < peak * (10_000 - 2 * stop)
        if stopped and (step_idx - entry_step[asset] >= MIN_HOLD_STEPS or catastrophic):
            order = send_sell(asset, 100, holdings, t)
            if order is not None:
                entry_step.pop(asset, None)
                peak_close.pop(asset, None)
                stop_bp.pop(asset, None)
                cooldown_until = step_idx + STOP_COOLDOWN_STEPS
                return emit(order)
        return HOLD_LINE

    # Holding something else, or an earlier order is still in flight: wait.
    invested = sum(value_of(q, last_close.get(a, 0)) for a, q in qty.items() if q > 0)
    if invested > holdings // 50 or pending:
        return HOLD_LINE

    # Flat: trend entry, best risk-adjusted momentum wins.
    if step_idx < cooldown_until:
        return HOLD_LINE
    best_asset = None
    best_score = None
    for candidate in list(closes.keys()):
        cand_series = closes[candidate]
        if len(cand_series) <= 48:
            continue
        mom48 = momentum(candidate, 48)
        if mom48 is None or mom48 <= 0:
            continue
        if ema_fast.get(candidate, 0.0) <= ema_slow.get(candidate, 0.0):
            continue
        if cand_series[-1] <= ema_slow.get(candidate, 0.0):
            continue
        sd = return_sd(candidate)
        if sd is None or sd <= 0:
            continue
        score = mom48 / (sd * math.sqrt(48))
        if best_score is None or score > best_score:
            best_score = score
            best_asset = candidate

    # Fallback: no filled trade by the fallback step. Buy only 20% of the
    # strongest qualifying asset, or ETH if none qualifies.
    if step_idx >= FALLBACK_STEP and not has_filled:
        chosen = best_asset if best_asset is not None else "ETH"
        if chosen == asset:
            order = send_buy(asset, 20, holdings, t, step_idx)
            if order is not None:
                return emit(order)
        return HOLD_LINE

    if best_asset == asset:
        order = send_buy(asset, 100, holdings, t, step_idx)
        if order is not None:
            return emit(order)
    return HOLD_LINE


def main():
    source = sys.stdin.buffer
    sink = sys.stdout
    while True:
        raw = source.readline()
        if not raw:
            return
        text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        sink.write(decide(text))
        sink.flush()


main()
