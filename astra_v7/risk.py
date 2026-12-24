import math

from config import (
    MIN_DELTA,
    MAX_DELTA,
    MAX_SPREAD,
    MIN_RR,
)


def valid_option(bid, ask, delta, volume, oi):
    values = [bid, ask, delta, volume, oi]

    if not all(math.isfinite(x) for x in values):
        return False

    if bid <= 0 or ask < bid:
        return False

    if volume <= 0 or oi <= 0:
        return False

    if not MIN_DELTA <= abs(delta) <= MAX_DELTA:
        return False

    mid = (bid + ask) / 2

    return (ask - bid) / mid <= MAX_SPREAD


def size_trade(entry, stop, lot, capital, risk, fees=0):
    if not all(
        math.isfinite(x)
        for x in [entry, stop, lot, capital, risk, fees]
    ):
        return 0

    if lot <= 0 or int(lot) != lot:
        return 0

    if not 0 < stop < entry:
        return 0

    if fees < 0 or capital <= fees or risk <= fees:
        return 0

    lot = int(lot)

    risk_lot = (entry - stop) * lot
    cost_lot = entry * lot

    lots = min(
        math.floor((capital - fees) / cost_lot),
        math.floor((risk - fees) / risk_lot),
    )

    return max(0, lots) * lot


def build_plan(setup, option, capital, risk, fees):
    entry = float(option["ask"])
    delta = abs(float(option["delta"]))
    tick = float(option["tick_size"])
    lot = int(option["lot_size"])

    if tick <= 0 or lot <= 0:
        return None

    atr = float(setup["atr"])
    spot = float(setup["spot"])

    if setup["direction"] == "BULLISH":
        invalidation = float(setup["swing_low"]) - 0.1 * atr
        distance = spot - invalidation
    else:
        invalidation = float(setup["swing_high"]) + 0.1 * atr
        distance = invalidation - spot

    if not 0.3 * atr <= distance <= 2.0 * atr:
        return None

    spread = option["ask"] - option["bid"]

    risk_unit = delta * distance + spread

    stop = math.floor(
        (entry - risk_unit) / tick
    ) * tick

    target1 = math.floor(
        (entry + delta * atr * 1.8 - spread) / tick
    ) * tick

    target2 = math.floor(
        (entry + delta * atr * 2.8 - spread) / tick
    ) * tick

    stop = round(stop, 2)
    target1 = round(target1, 2)
    target2 = round(target2, 2)

    if not 0 < stop < entry < target1 < target2:
        return None

    if stop >= option["bid"]:
        return None

    qty = size_trade(
        entry, stop, lot, capital, risk, fees
    )

    available = int(option.get("ask_quantity", 0))

    qty = min(qty, (available // lot) * lot)

    if qty <= 0:
        return None

    planned_risk = (entry - stop) * qty + fees
    reward = (target1 - entry) * qty - fees

    if planned_risk <= 0:
        return None

    rr = reward / planned_risk

    if rr < MIN_RR:
        return None

    return {
        **setup,
        **option,
        "entry": entry,
        "stoploss": stop,
        "target1": target1,
        "target2": target2,
        "quantity": qty,
        "lots": qty // lot,
        "capital_required": round(entry * qty + fees, 2),
        "planned_risk": round(planned_risk, 2),
        "estimated_reward": round(reward, 2),
        "risk_reward": round(rr, 2),
        "underlying_invalidation": round(invalidation, 2),
        "status": "PAPER_PLAN_ONLY",
    }
