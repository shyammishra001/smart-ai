"""
QuantPulse Risk Engine
Independent capital and risk validation.

Python: 3.10+
No external dependencies.
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_FLOOR


ZERO = Decimal("0")


def decimal_value(value):
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Invalid numeric value")
    return result


def floor_units(value):
    return int(value.to_integral_value(rounding=ROUND_FLOOR))


@dataclass(frozen=True)
class RiskResult:
    approved: bool
    reason: str
    quantity: int = 0
    lots: int = 0
    investment: float = 0.0
    planned_loss: float = 0.0
    planned_profit: float = 0.0
    risk_reward: float = 0.0
    capital_risk_pct: float = 0.0


def reject(reason):
    return RiskResult(approved=False, reason=reason)


def calculate_safe_quantity(
    *,
    capital,
    available_cash,
    entry,
    stop_loss,
    target,
    lot_size,
    max_risk_amount,
    max_investment,
    remaining_daily_risk,
    estimated_round_trip_cost_per_lot,
    slippage_per_unit,
    minimum_rr,
):
    """
    Position sizing for fully funded long trades.
    Works for long equity and long option premium.
    Enforces BOTH available cash limit AND maximum planned loss risk budget.
    """
    try:
        capital = decimal_value(capital)
        cash = decimal_value(available_cash)
        entry = decimal_value(entry)
        sl = decimal_value(stop_loss)
        target = decimal_value(target)
        maximum_loss = decimal_value(max_risk_amount)
        max_investment = decimal_value(max_investment)
        daily_remaining = decimal_value(remaining_daily_risk)
        costs = decimal_value(estimated_round_trip_cost_per_lot)
        slippage = decimal_value(slippage_per_unit)
        minimum_rr = decimal_value(minimum_rr)
        raw_lot = decimal_value(lot_size)
        if raw_lot != raw_lot.to_integral_value():
            return reject("INVALID_LOT_SIZE")
        lot = int(raw_lot)
    except (ValueError, TypeError, InvalidOperation, OverflowError):
        return reject("INVALID_INPUT")

    if capital <= ZERO or cash <= ZERO:
        return reject("INSUFFICIENT_CAPITAL")
    if lot <= 0:
        return reject("INVALID_LOT_SIZE")
    if not (ZERO < sl < entry < target):
        return reject("INVALID_TRADE_LEVELS")
    if maximum_loss <= ZERO:
        return reject("NO_RISK_BUDGET")
    if daily_remaining <= ZERO:
        return reject("DAILY_RISK_EXHAUSTED")
    if max_investment <= ZERO:
        return reject("INVALID_INVESTMENT_LIMIT")
    if costs < ZERO or slippage < ZERO:
        return reject("INVALID_COST_INPUT")
    if minimum_rr <= ZERO:
        return reject("INVALID_RR_LIMIT")

    permitted_risk = min(maximum_loss, daily_remaining, capital)
    permitted_investment = min(cash, max_investment, capital)

    lot_value = entry * lot
    cash_per_lot = lot_value + costs + slippage * lot
    loss_per_lot = (entry - sl) * lot + costs + slippage * lot
    profit_per_lot = (target - entry) * lot - costs - slippage * lot

    if loss_per_lot <= ZERO:
        return reject("INVALID_LOSS_CALCULATION")
    if profit_per_lot <= ZERO:
        return reject("NO_NET_REWARD")

    risk_reward = profit_per_lot / loss_per_lot
    if risk_reward < minimum_rr:
        return reject("LOW_RISK_REWARD")

    lots_by_cash = floor_units(permitted_investment / cash_per_lot)
    lots_by_risk = floor_units(permitted_risk / loss_per_lot)
    lots = min(lots_by_cash, lots_by_risk)

    if lots < 1:
        return reject("ONE_LOT_EXCEEDS_CASH_OR_RISK_LIMIT")

    quantity = lots * lot
    investment = entry * quantity
    total_loss = loss_per_lot * lots
    total_profit = profit_per_lot * lots
    risk_pct = (total_loss / capital) * Decimal("100")

    if total_loss > permitted_risk:
        return reject("RISK_LIMIT_EXCEEDED")
    if cash_per_lot * lots > permitted_investment:
        return reject("CASH_LIMIT_EXCEEDED")

    return RiskResult(
        approved=True,
        reason="APPROVED",
        quantity=quantity,
        lots=lots,
        investment=round(float(investment), 2),
        planned_loss=round(float(total_loss), 2),
        planned_profit=round(float(total_profit), 2),
        risk_reward=round(float(risk_reward), 4),
        capital_risk_pct=round(float(risk_pct), 4),
    )
