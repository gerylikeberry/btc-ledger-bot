# BTC Ledger bot (v5: causal multi-asset hybrid).
# One JSON candle line in from stdin, one decision line out on stdout,
# flushed after every line. Python standard library only; deterministic;
# no network, no environment reads, and no randomness.
#
# Decisions use only candles already received. An exact integer ledger
# (pBTC) mirrors next-open fills with a 0.3% fee. EMA 9/11 trend checks
# gate dip, momentum, and rally entries behind a basket regime filter,
# a 4.005% equity-drawdown breaker forces exits and pauses entries,
# and a 20% qualifier trade at step 10 (strongest 8-step return)
# ensures an early fill. Otherwise the bot holds BTC when flat.

import json
import sys

STEP_MS = 900_000
SCALE = 10 ** 12
START_CASH = 1_000_000_000_000
HOLD_LINE = '{"action":"hold"}\n'
ASSETS = ("ETH", "SOL", "RAY")

# Shared parameters.
FAST_SPAN = 9
SLOW_SPAN = 11
ENTER_BAND = 0.00256
EXIT_BAND = 0.00105
EMA_TOL = 0.03634
BREAKER_DD = 0.04005
BREAKER_STEPS = 19
MAX_LEGS = 1
MIN_HIST = 7
BASKET_LAG = 46
BASKET_DROP = -0.06181
RALLY_LAG = 28
RALLY_RISE = 0.03986
RALLY_TRAIL_X = 3.80384
RALLY_TP_X = 1.67042
RALLY_PCT_X = 1.16907
PROXY_LAG = 48
PROXY_MIN = 0.010
NO_ENTRY_STEP = 278
FLATTEN_STEP = 284
QUAL_STEP = 10
QUAL_PCT = 20
QUAL_TP = 0.008
QUAL_SL = 0.006
QUAL_HOLD = 16
QUAL_LOOK = 8

# Per-asset parameters.
ASSET_PARAMS = {
    "ETH": {
        "dipWin": 12,
        "dipThr": 0.00687,
        "momWin": 12,
        "momThr": 0.01142,
        "confirm": 0,
        "useBrk": 0,
        "pct": 100,
        "tp": 0.02811,
        "sl": 0.03649,
        "trailArm": 0.02787,
        "trail": 0.01248,
        "maxHold": 214,
        "cool": 3,
        "adds": 1,
        "ladderStep": 0.01431,
    },
    "SOL": {
        "dipWin": 10,
        "dipThr": 0.04052,
        "momWin": 21,
        "momThr": 0.00121,
        "confirm": 1,
        "useBrk": 0,
        "pct": 100,
        "tp": 0.02948,
        "sl": 0.01628,
        "trailArm": 0.04914,
        "trail": 0.01116,
        "maxHold": 18,
        "cool": 1,
        "adds": 1,
        "ladderStep": 0.01499,
    },
    "RAY": {
        "dipWin": 28,
        "dipThr": 0.025,
        "momWin": 18,
        "momThr": 0.00499,
        "confirm": 0,
        "useBrk": 0,
        "pct": 100,
        "tp": 0.04151,
        "sl": 0.01389,
        "trailArm": 0.02175,
        "trail": 0.00626,
        "maxHold": 47,
        "cool": 6,
        "adds": 1,
        "ladderStep": 0.01933,
    },
}

# Ledger state (integer pBTC unless noted).
cash = START_CASH
qty = {asset: 0 for asset in ASSETS}
last_close = {asset: 0 for asset in ASSETS}
pending = {}  # asset -> {"side": ..., "amount": ..., "t": ...}
leg = {asset: None for asset in ASSETS}
trades = 0
current_step = 0
qual_asset = None
qual_done = False

# Step tracking.
first_t = None
seen_t = None
seen_this_step = set()

# Market and indicator state.
closes = {asset: [] for asset in ASSETS}
opens = {asset: [] for asset in ASSETS}
ema_fast = {asset: 0.0 for asset in ASSETS}
ema_slow = {asset: 0.0 for asset in ASSETS}
first_close = {asset: 0 for asset in ASSETS}
basket = []
peak_equity = 0
breaker_until = -1
cooldown = {asset: -1 for asset in ASSETS}


def total_holdings():
    total = cash
    for asset in ASSETS:
        total += qty.get(asset, 0) * last_close.get(asset, 0) // SCALE
    return total


def pending_buy_spend():
    total = 0
    for order in pending.values():
        if order["side"] == "buy":
            total += order["amount"]
    return total


def pending_sell_qty(asset):
    order = pending.get(asset)
    if order is not None and order["side"] == "sell":
        return order["amount"]
    return 0


def open_leg_count():
    count = 0
    for asset in ASSETS:
        order = pending.get(asset)
        if qty.get(asset, 0) > 0 or (order is not None and order["side"] == "buy"):
            count += 1
    return count


def apply_pending(asset, t, open_price):
    global cash, trades, qual_done
    order = pending.pop(asset, None)
    if order is None:
        return
    if t != order["t"] + STEP_MS or open_price <= 0:
        return
    if order["side"] == "buy":
        amount = order["amount"]
        net = amount * 9970 // 10000
        units = net * SCALE // open_price
        cash -= amount
        qty[asset] = qty.get(asset, 0) + units
        if units > 0:
            trades += 1
            if leg.get(asset) is None:
                leg[asset] = {
                    "entry": open_price / SCALE,
                    "peak": open_price / SCALE,
                    "step": current_step,
                    "adds": 0,
                }
    else:
        sold = min(order["amount"], qty.get(asset, 0))
        cash += (sold * open_price // SCALE) * 9970 // 10000
        qty[asset] = qty.get(asset, 0) - sold
        if sold > 0:
            trades += 1
        if qty[asset] == 0:
            leg[asset] = None
            if qual_asset == asset:
                qual_done = True


def do_buy(asset, pct, t, step):
    equity = total_holdings()
    if equity <= 0:
        return None
    affordable = cash - pending_buy_spend()
    spend = equity * pct // 100
    if spend > affordable * 99 // 100:
        pct = affordable * 99 // 100 * 100 // equity
        if pct < 20:
            return None
        spend = equity * pct // 100
    if spend <= 0 or asset in pending:
        return None
    pending[asset] = {"side": "buy", "amount": spend, "t": t}
    return {"action": "buy", "pct": pct}


def do_sell(asset, t):
    equity = total_holdings()
    latest = last_close.get(asset, 0)
    if latest <= 0:
        return None
    q = equity * SCALE // latest
    cap = qty.get(asset, 0) - pending_sell_qty(asset)
    if cap < q:
        q = cap
    if q <= 0 or asset in pending:
        return None
    pending[asset] = {"side": "sell", "amount": q, "t": t}
    return {"action": "sell", "pct": 100}


def emit(order):
    return json.dumps(order, separators=(",", ":")) + "\n"


def market_ok():
    if len(basket) <= PROXY_LAG:
        return True
    return basket[-1] / basket[-1 - PROXY_LAG] - 1 > PROXY_MIN


def basket_blocked():
    if len(basket) <= BASKET_LAG:
        return False
    return basket[-1] / basket[-1 - BASKET_LAG] - 1 < BASKET_DROP


def is_rally():
    if len(basket) <= RALLY_LAG:
        return False
    return basket[-1] / basket[-1 - RALLY_LAG] - 1 > RALLY_RISE


def decide(raw):
    global first_t, current_step, seen_t, peak_equity, breaker_until
    global qual_asset, qual_done
    try:
        msg = json.loads(raw)
    except (ValueError, RecursionError):
        return HOLD_LINE
    if not isinstance(msg, dict):
        return HOLD_LINE
    asset = msg.get("asset")
    t = msg.get("t")
    fields = [msg.get(k) for k in ("open", "high", "low", "close")]
    if asset not in ASSETS or type(t) is not int:
        return HOLD_LINE
    if any(
        not isinstance(f, str) or not f.isascii() or not f.isdigit() or len(f) > 20
        for f in fields
    ):
        return HOLD_LINE
    prices = [int(f) for f in fields]
    if any(p <= 0 for p in prices):
        return HOLD_LINE
    open_price = prices[0]
    close_price = prices[3]

    if first_t is None:
        first_t = t
    step = (t - first_t) // STEP_MS
    current_step = step

    if t != seen_t:
        seen_this_step.clear()
        seen_t = t
    if asset in seen_this_step:
        return HOLD_LINE
    seen_this_step.add(asset)

    apply_pending(asset, t, open_price)

    pending_order = pending.get(asset)
    if (
        qual_asset == asset
        and trades == 0
        and qty[asset] == 0
        and (pending_order is None or pending_order["side"] != "buy")
    ):
        qual_asset = None

    opens[asset].append(open_price)
    closes[asset].append(close_price)
    last_close[asset] = close_price
    if len(closes[asset]) == 1:
        ema_fast[asset] = float(close_price)
        ema_slow[asset] = float(close_price)
        first_close[asset] = close_price
    else:
        ema_fast[asset] += (2.0 / (FAST_SPAN + 1)) * (close_price - ema_fast[asset])
        ema_slow[asset] += (2.0 / (SLOW_SPAN + 1)) * (close_price - ema_slow[asset])

    if asset == "RAY" and all(first_close[a] > 0 for a in ASSETS):
        basket.append(
            sum(last_close[a] / first_close[a] for a in ASSETS) / len(ASSETS)
        )
        equity = total_holdings()
        if equity > peak_equity:
            peak_equity = equity
        if (
            peak_equity > 0
            and (peak_equity - equity) / peak_equity > BREAKER_DD
            and any(qty[a] > 0 for a in ASSETS)
        ):
            breaker_until = step + BREAKER_STEPS

    # Exit ladder for a held asset. The leg clears on fill, not here.
    P = ASSET_PARAMS[asset]
    p = close_price / SCALE
    if qty[asset] > 0:
        if leg[asset] is None:
            leg[asset] = {"entry": p, "peak": p, "step": step, "adds": 0}
        leg[asset]["peak"] = max(leg[asset]["peak"], p)
        if asset in pending:
            return HOLD_LINE

        if step >= FLATTEN_STEP:
            order = do_sell(asset, t)
            if order is not None:
                return emit(order)
            return HOLD_LINE

        if step <= breaker_until:
            cooldown[asset] = step + P["cool"]
            order = do_sell(asset, t)
            if order is not None:
                return emit(order)
            return HOLD_LINE

        ret = p / leg[asset]["entry"] - 1
        hs = step - leg[asset]["step"]

        if qual_asset == asset and not qual_done:
            if ret >= QUAL_TP or ret <= -QUAL_SL or hs >= QUAL_HOLD:
                qual_done = True
                qual_asset = None
                order = do_sell(asset, t)
                if order is not None:
                    return emit(order)
            return HOLD_LINE

        rally = is_rally()
        tp = P["tp"] * (RALLY_TP_X if rally else 1.0)
        trail = P["trail"] * (RALLY_TRAIL_X if rally else 1.0)

        if ret >= tp:
            cooldown[asset] = step + P["cool"]
            order = do_sell(asset, t)
            if order is not None:
                return emit(order)
            return HOLD_LINE

        if ret <= -P["sl"]:
            cooldown[asset] = step + P["cool"]
            order = do_sell(asset, t)
            if order is not None:
                return emit(order)
            return HOLD_LINE

        if ret >= P["trailArm"] and p < leg[asset]["peak"] * (1 - trail):
            cooldown[asset] = step + P["cool"]
            order = do_sell(asset, t)
            if order is not None:
                return emit(order)
            return HOLD_LINE

        if hs >= P["maxHold"] and not rally:
            cooldown[asset] = step + P["cool"]
            order = do_sell(asset, t)
            if order is not None:
                return emit(order)
            return HOLD_LINE

        if (
            ema_fast[asset] < ema_slow[asset] * (1 - EXIT_BAND)
            and hs >= 2
            and not rally
        ):
            cooldown[asset] = step + P["cool"]
            order = do_sell(asset, t)
            if order is not None:
                return emit(order)
            return HOLD_LINE

        if (
            leg[asset]["adds"] < P["adds"]
            and p <= leg[asset]["entry"] * (1 - P["ladderStep"] * (leg[asset]["adds"] + 1))
            and ret > -P["sl"] * 1.8
        ):
            order = do_buy(asset, 20, t, step)
            if order is not None:
                leg[asset]["adds"] += 1
                return emit(order)

        return HOLD_LINE

    # Entry lanes only, when flat in this asset.
    if (
        qty[asset] == 0
        and asset not in pending
        and step >= MIN_HIST
        and step > cooldown[asset]
        and step > breaker_until
        and step < NO_ENTRY_STEP
    ):
        # Qualifier: first trade only, strongest 8-step close return.
        if (
            trades == 0
            and not qual_done
            and qual_asset is None
            and (pending_order is None or pending_order["side"] != "buy")
            and open_leg_count() < MAX_LEGS
            and step >= QUAL_STEP
        ):
            best_asset = None
            best_ret = None
            for candidate in ASSETS:
                candidate_closes = closes[candidate]
                if len(candidate_closes) > QUAL_LOOK:
                    cand_ret = (
                        candidate_closes[-1] / candidate_closes[-1 - QUAL_LOOK] - 1
                    )
                    if best_ret is None or cand_ret > best_ret:
                        best_ret = cand_ret
                        best_asset = candidate
            if best_asset == asset:
                order = do_buy(asset, QUAL_PCT, t, step)
                if order is not None:
                    qual_asset = asset
                    return emit(order)

        if (
            open_leg_count() < MAX_LEGS
            and len(closes[asset]) >= P["dipWin"]
            and market_ok()
            and not basket_blocked()
        ):
            trend = ema_fast[asset] > ema_slow[asset] * (1 + ENTER_BAND)
            if len(closes[asset]) > P["momWin"]:
                mom = close_price / closes[asset][-1 - P["momWin"]] - 1
            else:
                mom = 0.0

            dip = (
                close_price / max(closes[asset][-P["dipWin"] :]) - 1 <= -P["dipThr"]
                and (
                    not P["confirm"]
                    or close_price > open_price
                    or close_price > closes[asset][-2]
                )
                and close_price > ema_slow[asset] * (1 - EMA_TOL)
            )
            mom_lane = (
                len(closes[asset]) > P["momWin"] and mom >= P["momThr"] and trend
            )
            breakout = (
                bool(P["useBrk"])
                and trend
                and close_price >= max(closes[asset][-1 - P["dipWin"] : -1])
            )
            rally = is_rally() and trend and mom > 0

            if dip or mom_lane or breakout or rally:
                if rally:
                    pct = min(100, int(P["pct"] * RALLY_PCT_X))
                else:
                    pct = P["pct"]
                order = do_buy(asset, pct, t, step)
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


if __name__ == "__main__":
    main()
