"""Steady Spot Basket strategy for the predicted-crypto-week-02 race.

Pure functions only: no network, no secrets. The score is annualized
MPPM(gamma=10) over UTC daily splits, which punishes large daily swings
far more than it rewards raw return, so this strategy keeps gross spot
exposure small, stages entries, and brakes hard on drawdown. Spot only:
no leverage, no funding, and liquidation (the -100 score floor) is
impossible.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

ASSETS = ("BTC-USD", "ETH-USD", "SOL-USD")
MAX_GROSS = 0.35          # max fraction of equity invested in total
MAX_PER_ASSET = 0.15      # max fraction of equity in one coin
REBALANCE_BAND = 0.0015   # ignore deviations below 0.15% of equity
MIN_ORDER_USD = 100.0     # skip dust orders
TRANCHES = 4              # staged entry slices per asset (12 fills total)
DD_HALVE = 0.03           # drawdown from peak that halves all targets
DD_FLATTEN = 0.06         # drawdown that cuts gross to FLATTEN_GROSS
FLATTEN_GROSS = 0.10
EMA_FAST = 12
EMA_SLOW = 48


@dataclass
class Order:
    symbol: str
    side: str  # "buy" or "sell"
    notional_usd: float


def ema(values: list[float], span: int) -> float | None:
    if not values:
        return None
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def realized_vol(prices: list[float]) -> float | None:
    """Std-dev of log returns; None when there is too little history."""
    if len(prices) < 8:
        return None
    rets = [math.log(b / a) for a, b in zip(prices, prices[1:]) if a > 0 and b > 0]
    if len(rets) < 7:
        return None
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var)


def target_weights(history: dict[str, list[float]]) -> dict[str, float]:
    """Inverse-vol weights capped per asset, scaled to MAX_GROSS.

    An asset trading below its slow EMA gets its weight halved so a
    downtrend is never fought at full size.
    """
    raw: dict[str, float] = {}
    for sym in ASSETS:
        vol = realized_vol(history.get(sym, []))
        # Floor the vol (and assume 1% when unknown) so inverse-vol
        # stays a mild tilt, never a winner-take-all signal.
        raw[sym] = 1.0 / max(vol, 0.002) if vol else 100.0
    total = sum(raw.values())
    equal = 1.0 / len(ASSETS)
    weights = {}
    for sym in ASSETS:
        share = 0.5 * equal + 0.5 * min(raw[sym] / total, 0.5)
        weights[sym] = min(MAX_GROSS * share, MAX_PER_ASSET)
    for sym in ASSETS:
        prices = history.get(sym, [])
        slow = ema(prices, EMA_SLOW)
        if slow is not None and prices and prices[-1] < slow:
            weights[sym] *= 0.5
    return weights


def drawdown_scale(equity: float, peak_equity: float) -> float:
    """Multiplier on all targets given drawdown from the equity peak."""
    if peak_equity <= 0 or equity >= peak_equity:
        return 1.0
    dd = 1.0 - equity / peak_equity
    if dd >= DD_FLATTEN:
        return FLATTEN_GROSS / MAX_GROSS
    if dd >= DD_HALVE:
        return 0.5
    return 1.0


def plan_orders(
    equity: float,
    holdings_usd: dict[str, float],
    history: dict[str, list[float]],
    peak_equity: float,
    tranches_done: int,
) -> list[Order]:
    """Orders moving holdings toward targets.

    During the staged entry (tranches_done < TRANCHES) each asset only
    buys up to its tranche slice of target, which spreads the first
    fills over time instead of one large order. Afterwards a rebalance
    band keeps turnover (and fees) low. Sells are never staged: risk
    reduction happens immediately.
    """
    if equity <= 0:
        return []
    weights = target_weights(history)
    scale = drawdown_scale(equity, peak_equity)
    stage = min(tranches_done + 1, TRANCHES) / TRANCHES
    orders: list[Order] = []
    for sym in ASSETS:
        target = equity * weights[sym] * scale
        held = holdings_usd.get(sym, 0.0)
        goal = target * stage if target > held else target
        delta = goal - held
        if abs(delta) < max(MIN_ORDER_USD, REBALANCE_BAND * equity):
            continue
        # predicted.gg caps one order at 25% of equity; stay far below.
        notional = min(abs(delta), 0.20 * equity)
        if delta < 0:
            notional = min(notional, held)
            if notional < MIN_ORDER_USD:
                continue
            orders.append(Order(sym, "sell", round(notional, 2)))
        else:
            orders.append(Order(sym, "buy", round(notional, 2)))
    return orders
