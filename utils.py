# utils.py - Capital, Lot, Risk Calculator

def position_size(capital, risk_percent, entry, stoploss):
    risk_amount = capital * (risk_percent / 100)
    per_unit_risk = abs(entry - stoploss)
    if per_unit_risk == 0:
        return {"risk_amount": risk_amount, "qty": 0, "note": "Entry aur SL same hai"}
    qty = int(risk_amount // per_unit_risk)
    return {
        "risk_amount": round(risk_amount, 2),
        "per_unit_risk": round(per_unit_risk, 2),
        "qty": qty,
        "max_loss_if_sl_hit": round(qty * per_unit_risk, 2),
    }

def risk_reward(entry, target, stoploss, qty=1):
    reward = abs(target - entry) * qty
    risk = abs(entry - stoploss) * qty
    rr = round(reward / risk, 2) if risk else 0
    return {"reward": reward, "risk": risk, "rr_ratio": rr,
            "verdict": "ACHA" if rr >= 1.5 else "WEAK - Avoid" if rr < 1 else "OK"}

def lots_for_capital(capital, premium, lot_size, max_capital_per_trade_pct=20):
    cost_per_lot = premium * lot_size
    max_budget = capital * (max_capital_per_trade_pct / 100)
    lots = int(max_budget // cost_per_lot) if cost_per_lot else 0
    return {"cost_per_lot": round(cost_per_lot, 2), "max_budget": round(max_budget, 2),
            "affordable_lots": max(0, lots), "fits": cost_per_lot <= max_budget}
