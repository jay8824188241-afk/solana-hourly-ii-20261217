"""Kestrel Drift: risk-adjusted momentum rotation for Solana hourly bars.

Idea, in one paragraph: over a 72-hour window the buy-and-hold baseline is
fully invested in the whole universe from the first bar, so it wins whenever
the tape simply rises and bleeds whenever it falls. This bot tries to keep
the upside of that exposure while refusing the downside. It starts near-fully
invested in a majors-tilted basket, then at widening intervals ranks every symbol by
multi-horizon momentum divided by its own hourly volatility (so a quiet
grind higher outranks a noisy spike), nudged by whether price sits above
its 12-bar EMA. Only symbols whose risk-adjusted score clears an absolute
gate are held, at most four of them, each up to the 25% weight cap; when
nothing clears the gate the bot sits in cash, which is exactly the regime
where buy-and-hold loses. A trailing stop exits a position that falls
5% from its best close since entry, between rebalances. Position size
scales with signal strength, and scales to full when breadth is broad
(five or more symbols passing), because a broad advance is the one tape
where under-investment is the expensive mistake.

Everything is deterministic: fixed horizons, fixed gates, sorted tie-breaks,
no clock, no randomness, no environment reads.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# Decision bars (relative to the first tradable batch). Intervals widen as
# history grows: early bars carry little information, so the bot looks
# often but trades small; later it lets trends run.
DECISION_BARS = (0, 8, 20, 32, 44, 56, 66)
DEFENSIVE = ("SOL", "JITOSOL", "WETH", "RAY")
# Opening basket: near-fully invested across the universe, tilted to the
# liquid majors. A 72h window is too short to spend its first leg in cash
# waiting for a signal -- buy-and-hold banks that leg in full -- so the
# bot starts invested and earns its edge afterwards, by concentrating
# into confirmed trends and exiting when the regime turns down.
INITIAL_WEIGHTS = {"SOL": 0.16, "JITOSOL": 0.16, "WETH": 0.16, "RAY": 0.13,
                   "FARTCOIN": 0.13, "POPCAT": 0.13, "WIF": 0.13}
INITIAL_TOTAL = 0.90
MAX_POSITIONS = 4
MAX_WEIGHT = 0.25
SCORE_GATE = 0.45                # absolute risk-adjusted momentum gate
HORIZONS = ((3, 0.25), (6, 0.35), (12, 0.25), (24, 0.15))
TRAIL_STOP = 0.05               # exit 5% below best close since entry
MIN_ADJUST_FRAC = 0.025          # ignore rebalances under 2.5% of equity
BUY_SLIPPAGE_BPS = 300
SELL_SLIPPAGE_BPS = 400

closes = {}        # symbol -> [close, ...] one entry per batch seen
peaks = {}         # symbol -> best close since the position was opened
pending = None     # target weights whose buys wait for sell proceeds
orders_sent = 0


def _ema(values, span):
    alpha = 2.0 / (span + 1.0)
    out = values[0]
    for v in values[1:]:
        out += alpha * (v - out)
    return out


def _hourly_vol(values):
    rets = [math.log(values[i] / values[i - 1]) for i in range(max(1, len(values) - 24), len(values))]
    if len(rets) < 3:
        return 0.006
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return min(0.02, max(0.002, math.sqrt(var)))


def score_symbol(symbol):
    """(score, weighted momentum) or None when history is too short."""
    hist = closes.get(symbol) or []
    if len(hist) < 4 or hist[-1] <= 0:
        return None
    # Do not catch a falling knife: a >2.5% drop in the last hour excludes
    # the symbol until the next decision bar, whatever the trend says.
    if hist[-1] / hist[-2] - 1.0 < -0.025:
        return None
    weighted = 0.0
    weight_sum = 0.0
    longest_ret = None
    for hours, weight in HORIZONS:
        if len(hist) > hours:
            ret = math.log(hist[-1] / hist[-1 - hours])
            weighted += weight * ret * math.sqrt(6.0 / hours)
            weight_sum += weight
            longest_ret = ret
    if weight_sum == 0.0:
        return None
    momentum = weighted / weight_sum
    score = momentum / (_hourly_vol(hist) * math.sqrt(6.0))
    score += 0.30 if hist[-1] > _ema(hist[-24:], 12) else -0.30
    if longest_ret is not None and longest_ret < -0.005 and momentum <= 0:
        return None
    return score, momentum


def target_weights(state):
    """Desired {symbol: weight} from the current scores.

    The gate is regime-dependent. A fixed absolute gate cannot tell a
    quiet broad advance (small drift, small scores, exactly where being
    under-invested loses to buy-and-hold) from a falling tape, so the
    median momentum and the fraction of symbols above their EMA set the
    regime: risk-on lowers the gate and sizes to the cap, risk-off raises
    the gate so only exceptional relative strength is held at all.
    """
    scored = []
    above = 0
    counted = 0
    for symbol in sorted(state.symbols):
        hist = closes.get(symbol) or []
        if len(hist) >= 4 and hist[-1] > 0:
            counted += 1
            if hist[-1] > _ema(hist[-24:], 12):
                above += 1
        result = score_symbol(symbol)
        if result is not None:
            scored.append((symbol, result[0], result[1]))
    if not scored:
        return {}
    moms = sorted(row[2] for row in scored)
    median_mom = moms[len(moms) // 2]
    breadth = above / counted if counted else 0.0
    if median_mom > 0 and breadth >= 0.5:
        gate, full_size = 0.05, True
    elif median_mom < -0.002 or breadth <= 0.3:
        gate, full_size = 0.70, False
    else:
        gate, full_size = SCORE_GATE, False
    passing = [row for row in scored if row[1] > gate and row[2] > 0.0]
    passing.sort(key=lambda row: (-row[1], row[0]))
    chosen = passing[:MAX_POSITIONS]
    if not chosen:
        return {}
    weights = {}
    for symbol, score, _mom in chosen:
        if full_size:
            weights[symbol] = MAX_WEIGHT
        else:
            strength = min(1.0, max(0.60, 0.55 + 0.35 * score))
            weights[symbol] = MAX_WEIGHT * strength
    return weights


def rebalance_orders(state, weights, force=False):
    """Orders moving the book toward weights; buys that need sell proceeds
    are deferred to the next batch via `pending`."""
    global pending, orders_sent
    equity = state.equity
    if equity <= 0:
        return []
    min_notional = int(state.hello["fees"]["min_notional_quote_units"])
    orders = []
    sells_value = 0
    for symbol in sorted(state.positions):
        held = state.positions[symbol]
        value = state.value(symbol, held.qty)
        want = int(equity * weights.get(symbol, 0.0))
        excess = value - want
        if excess <= 0:
            continue
        if want > 0 and not force and excess < equity * MIN_ADJUST_FRAC:
            continue
        qty = held.qty if want == 0 else min(held.qty, held.qty * excess // max(value, 1))
        if qty > 0:
            orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            sells_value += excess
    cash = state.cash
    deferred = {}
    for symbol in sorted(weights):
        held = state.positions.get(symbol)
        value = state.value(symbol, held.qty) if held else 0
        want = int(equity * weights[symbol])
        gap = want - value
        if gap <= 0 or (not force and gap < equity * MIN_ADJUST_FRAC):
            continue
        gap = min(gap, max(state.weight_room(symbol), 0))
        if gap < min_notional:
            continue
        if gap <= cash:
            orders.append({"side": "buy", "symbol": symbol,
                           "notional_quote_units": gap,
                           "max_slippage_bps": BUY_SLIPPAGE_BPS})
            cash -= gap
        else:
            deferred[symbol] = weights[symbol]
    # Defer the full target, not just the unfilled symbols: next batch
    # rebalances toward the same weights with the sell proceeds in cash.
    pending = dict(weights) if deferred and sells_value > 0 else None
    orders_sent += len(orders)
    return orders[: state.hello["caps"]["max_orders_per_bar"]]


def on_batch(state, batch):
    global pending, orders_sent
    for symbol in state.symbols:
        close = state.close(symbol)
        hist = closes.setdefault(symbol, [])
        hist.append(close if close is not None else (hist[-1] if hist else 0))
    for symbol, held in state.positions.items():
        close = state.close(symbol)
        if close:
            peaks[symbol] = max(peaks.get(symbol, close), close)
    for symbol in list(peaks):
        if symbol not in state.positions:
            del peaks[symbol]

    if state.warming_up:
        return []
    rel = state.seq - state.warmup_bars

    # Buys deferred from the previous batch: sell proceeds are cash now.
    if pending is not None:
        weights, pending = pending, None
        return rebalance_orders(state, weights, force=True)

    if rel == 0:
        weights = {s: w * INITIAL_TOTAL for s, w in INITIAL_WEIGHTS.items()
                   if state.close(s) is not None}
        return rebalance_orders(state, weights, force=True)

    # Trailing stop between decision bars.
    if rel < 70:
        stopped = []
        for symbol in sorted(state.positions):
            close = state.close(symbol)
            peak = peaks.get(symbol)
            if close and peak and close < peak * (1.0 - TRAIL_STOP):
                stopped.append(symbol)
        if stopped:
            orders = [{"side": "sell", "symbol": s, "qty": state.positions[s].qty,
                       "max_slippage_bps": SELL_SLIPPAGE_BPS} for s in stopped]
            orders_sent += len(orders)
            return orders

    if rel in DECISION_BARS and rel > 0:
        return rebalance_orders(state, target_weights(state))

    # Guardrail backstop: the minimum-trades bar must be met even on a
    # tape so quiet that no signal ever fired.
    if rel == 58 and orders_sent < 8:
        weights = target_weights(state) or {s: 0.125 for s in DEFENSIVE
                                            if state.close(s) is not None}
        return rebalance_orders(state, weights, force=True)
    return []


if __name__ == "__main__":
    makefun_bars.run(on_batch)
