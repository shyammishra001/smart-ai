from datetime import datetime

import pandas as pd

from config import IST
from risk import valid_option, build_plan


def select_contract(api, setup, contracts, capital, risk, fees):
    raw = api.expiries(setup["symbol"])

    today = datetime.now(IST).date()

    expiries = []

    for item in raw:
        if isinstance(item, dict):
            item = item.get("expiry") or item.get("expiry_date")

        try:
            date = pd.Timestamp(item).date()

            if date > today:
                expiries.append(date)
        except Exception:
            continue

    if not expiries:
        return None

    expiry = min(expiries).isoformat()

    chain = api.option_chain(
        setup["equity_security_id"],
        expiry,
        strike_count=6,
    )

    spot = float(chain.get("underlying_ltp") or 0)

    if not spot > 0:
        return None

    direction = setup["direction"]

    sign = 1 if direction == "BULLISH" else -1

    gap = sign * (
        spot - setup["trigger"]
    ) / setup["atr"]

    if not 0 < gap <= 0.35:
        return None

    key = "ce" if direction == "BULLISH" else "pe"

    plans = []

    for strike, legs in chain.get("strikes", {}).items():
        try:
            leg = legs.get(key) or {}

            sid = str(
                leg.get("security_id") or ""
            ).removesuffix(".0")

            meta = contracts.get(sid)

            if not meta:
                continue

            if meta["symbol"] != setup["symbol"]:
                continue

            if meta["option_type"] != key.upper():
                continue

            if (
                str(leg.get("trading_symbol"))
                != meta["trading_symbol"]
            ):
                continue

            bid = float(leg.get("top_bid_price") or 0)
            ask = float(leg.get("top_ask_price") or 0)
            volume = float(leg.get("volume") or 0)
            oi = float(leg.get("oi") or 0)

            delta = float(
                (leg.get("greeks") or {}).get("delta") or 0
            )

            if sign * delta <= 0:
                continue

            if not valid_option(bid, ask, delta, volume, oi):
                continue

            spread = (ask - bid) / ((ask + bid) / 2)

            option = {
                **meta,
                "security_id": sid,
                "strike": float(strike),
                "expiry": expiry,
                "bid": bid,
                "ask": ask,
                "ask_quantity": int(
                    float(leg.get("top_ask_quantity") or 0)
                ),
                "delta": delta,
                "volume": volume,
                "oi": oi,
                "iv": leg.get("iv"),
                "spread_pct": round(spread * 100, 2),
            }

            plan = build_plan(
                {**setup, "spot": spot},
                option,
                capital,
                risk,
                fees,
            )

            if not plan:
                continue

            rank = (
                abs(abs(delta) - 0.55) * 10
                + spread * 30
                + abs(float(strike) - spot) / spot * 10
            )

            plans.append((rank, plan))

        except (KeyError, ValueError, TypeError, OverflowError):
            continue

    if not plans:
        return None

    return min(plans, key=lambda x: x[0])[1]
