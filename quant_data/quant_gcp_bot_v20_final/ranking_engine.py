from dataclasses import dataclass
from typing import Iterable

SYMBOL_ALIASES = {
    "BHARTIARTL": "AIRTEL BHARTI AIRTEL",
    "SWIGGY": "SWIGGY BUNDL",
    "ZOMATO": "ZOMATO ETERNAL",
    "M&M": "MAHINDRA M&M",
    "TATAMOTORS": "TATA MOTORS",
    "HDFCBANK": "HDFC BANK",
    "ICICIBANK": "ICICI BANK",
    "SBIN": "SBI STATE BANK",
    "RELIANCE": "RELIANCE RIL JIO",
    "BAJFINANCE": "BAJAJ FINANCE",
    "HINDUNILVR": "HUL HINDUSTAN UNILEVER",
}


@dataclass
class StockSignal:
    symbol: str
    ltp: float = 0.0
    prev_close: float = 0.0
    change_pct: float = 0.0
    day_high: float = 0.0
    day_low: float = 0.0
    volume: int = 0
    avg_volume: int = 1
    volume_ratio: float = 1.0
    rsi_14: float = 50.0
    oi_label: str = "Neutral"
    oi_strength: float = 0.0
    option_side: str = "CE"
    strike: str = ""
    delta: float = 0.45
    tick_size: float = 0.05
    eq_tick_size: float = 0.05
    segment: str = "EQ"
    price_source: str = "LIVE NSE"
    entry: float = 0.0
    sl: float = 0.0
    target: float = 0.0
    est_qty: int = 1
    est_cost: float = 0.0
    score: float = 0.0
    reasons: str = ""
    pipeline_status: str = "ANALYZED"
    pipeline_note: str = ""
    ml_up_prob: float = 50.0
    mom_up_prob: float = 50.0
    signal_grade: str = ""
    ml_bonus: float = 0.0
    oi_status: str = "UNAVAILABLE"
    direction_call: str = "NO_TRADE"
    atr_pct: float = 2.0
    target2: float = 0.0
    rr_ratio: float = 2.0
    quote_status: str = "LIVE_VERIFIED"


def compute_score(row: StockSignal, weights: dict | None = None) -> StockSignal:
    w = weights or {"vol_w": 35.0, "mom_w": 35.0, "rsi_w": 15.0, "breakout_w": 15.0}
    score = 0.0
    reasons: list[str] = []

    if row.volume_ratio >= 1.2:
        score += min(w["vol_w"], (row.volume_ratio - 0.9) * (w["vol_w"] * 0.48))
        reasons.append(f"Vol {row.volume_ratio:.1f}x")

    abs_chg = abs(row.change_pct)
    if abs_chg >= 0.5:
        score += min(w["mom_w"], abs_chg * (w["mom_w"] / 4.2))
        reasons.append(f"Move {row.change_pct:+.2f}%")

    if row.change_pct >= 0 and row.rsi_14 >= 55:
        score += min(w["rsi_w"], (row.rsi_14 - 50.0) * (w["rsi_w"] / 30.0))
        reasons.append(f"RSI {row.rsi_14:.0f}")
    elif row.change_pct < 0 and row.rsi_14 <= 45:
        score += min(w["rsi_w"], (50.0 - row.rsi_14) * (w["rsi_w"] / 30.0))
        reasons.append(f"RSI {row.rsi_14:.0f}")

    if row.day_high > row.day_low > 0:
        pos = (row.ltp - row.day_low) / (row.day_high - row.day_low)
        if row.change_pct >= 0 and pos >= 0.75:
            score += w["breakout_w"]
            reasons.append("Near Day High")
        elif row.change_pct < 0 and pos <= 0.25:
            score += w["breakout_w"]
            reasons.append("Near Day Low")

    row.score = round(min(100.0, max(0.0, score + float(getattr(row, "ml_bonus", 0.0) or 0.0))), 1)
    vol_part = min(50.0, max(0.0, (row.volume_ratio - 0.5) * 25.0))
    mom_part = min(50.0, abs_chg * 12.5)
    row.oi_strength = round(min(100.0, max(row.score, vol_part + mom_part)), 1)
    row.reasons = ", ".join(reasons) if reasons else "Flat / Low Momentum"
    if row.pipeline_status in ("PENDING", "ANALYZED", ""):
        if row.score >= 35.0 and row.volume_ratio >= 0.8:
            row.pipeline_status = "TECH+RISK PASS"
        elif row.score < 35.0:
            row.pipeline_status = "LOW SCORE"
        else:
            row.pipeline_status = "RSI/VOL WAIT"
    return row


def query_ranked_table(
    rows: Iterable[StockSignal],
    search: str = "",
    page: int = 1,
    page_size: int = 10,
    weights: dict | None = None,
) -> dict:
    scored = [compute_score(r, weights) for r in rows]
    scored.sort(key=lambda x: x.score, reverse=True)

    q = search.strip().upper()
    if q:
        filtered = []
        for r in scored:
            alias = SYMBOL_ALIASES.get(r.symbol.upper(), "")
            if (
                q in r.symbol.upper()
                or q in alias
                or q in r.reasons.upper()
                or q in r.oi_label.upper()
                or q in r.pipeline_status.upper()
            ):
                filtered.append(r)
    else:
        filtered = scored

    total = len(filtered)
    page_size = max(1, min(page_size, 100))
    total_pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(page, total_pages))

    start = (page - 1) * page_size
    end = start + page_size
    items = [
        {
            "rank": start + idx + 1,
            "symbol": r.symbol,
            "score": r.score,
            "oi_strength": r.oi_strength,
            "remaining_pct": round(max(0.0, 100.0 - r.oi_strength), 1),
            "ltp": r.ltp,
            "change_pct": r.change_pct,
            "volume_ratio": r.volume_ratio,
            "rsi_14": r.rsi_14,
            "oi_label": r.oi_label,
            "option_side": r.option_side,
            "strike": r.strike,
            "delta": r.delta,
            "tick_size": r.tick_size,
            "eq_tick_size": r.eq_tick_size,
            "segment": r.segment,
            "price_source": r.price_source,
            "est_qty": r.est_qty,
            "est_cost": r.est_cost,
            "entry": r.entry,
            "sl": r.sl,
            "target": r.target,
            "reasons": r.reasons,
            "pipeline_status": r.pipeline_status,
            "pipeline_note": r.pipeline_note,
            "ml_up_prob": r.ml_up_prob,
            "mom_up_prob": r.mom_up_prob,
            "signal_grade": r.signal_grade,
            "oi_status": r.oi_status,
            "direction_call": r.direction_call,
            "atr_pct": r.atr_pct,
            "target2": r.target2,
            "rr_ratio": r.rr_ratio,
            "quote_status": r.quote_status,
        }
        for idx, r in enumerate(filtered[start:end])
    ]
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "items": items,
    }
