from dataclasses import dataclass, field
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
    lot_size: int = 50
    est_lots: int = 0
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
    mover_radar: float = 0.0
    target2: float = 0.0
    rr_ratio: float = 2.0
    quote_status: str = "LIVE_VERIFIED"
    scan_id: str = ""
    generated_at: float = 0.0
    expires_at: float = 0.0
    quote_timestamp: float = 0.0
    planned_loss: float = 0.0
    capital_risk_pct: float = 0.0
    risk_reason: str = ""
    mtf_score: float = 0.0
    mtf_label: str = ""
    hist_vols: list = field(default_factory=list)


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
    row.mover_radar = round(max(0.0, float(row.volume_ratio or 0.0) * float(row.atr_pct or 2.0)), 2)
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
    sort_by: str = "score",
    dir_filter: str = "ALL",
    status_filter: str = "ALL",
    ml_filter: str = "ALL",
    chg_filter: str = "ALL",
    vol_filter: str = "ALL",
    min_score: float = 0.0,
) -> dict:
    scored = [compute_score(r, weights) for r in rows]

    # 1) Apply rich multi-dimensional filters
    q = (search or "").strip().upper()
    df = (dir_filter or "ALL").strip().upper()
    sf = (status_filter or "ALL").strip().upper()
    mf = (ml_filter or "ALL").strip().upper()
    cf = (chg_filter or "ALL").strip().upper()
    vf = (vol_filter or "ALL").strip().upper()
    ms = float(min_score or 0.0)

    filtered: list[StockSignal] = []
    for r in scored:
        if q:
            alias = SYMBOL_ALIASES.get(r.symbol.upper(), "")
            if not (
                q in r.symbol.upper()
                or q in alias
                or q in r.reasons.upper()
                or q in r.oi_label.upper()
                or q in r.pipeline_status.upper()
                or q in r.signal_grade.upper()
            ):
                continue

        if ms > 0 and r.score < ms:
            continue

        if df in ("CE", "PE", "NO_TRADE") and r.direction_call != df:
            continue

        st_up = (r.pipeline_status or "").upper()
        if sf == "BUY_READY" and ("BUY_READY" not in st_up and "EXECUTE" not in st_up and "ALL 4 PASS" not in st_up):
            continue
        elif sf == "PRE_SCREEN_PASS" and ("PRE_SCREEN" not in st_up and "BUY_READY" not in st_up and "BOUGHT" not in st_up):
            continue
        elif sf == "BOUGHT" and "BOUGHT" not in st_up:
            continue

        if mf == "BULL" and r.ml_up_prob < 53.0:
            continue
        elif mf == "BEAR" and r.ml_up_prob > 47.0:
            continue
        elif mf == "STRONG" and ("A+" not in (r.signal_grade or "") and "STRONG" not in (r.signal_grade or "") and abs(r.ml_up_prob - 50.0) < 4.5):
            continue

        if cf == "GAINERS" and r.change_pct < 1.0:
            continue
        elif cf == "LOSERS" and r.change_pct > -1.0:
            continue
        elif cf == "BIG" and abs(r.change_pct) < 2.0:
            continue

        oi_up = (r.oi_label or "").upper()
        if vf == "HIGH_RVOL" and r.volume_ratio < 1.2:
            continue
        elif vf == "BUYING" and ("BUY" not in oi_up and "UP" not in oi_up and "LONG" not in oi_up and "COVER" not in oi_up):
            continue
        elif vf == "SELLING" and ("SELL" not in oi_up and "DOWN" not in oi_up and "SHORT" not in oi_up and "UNWIND" not in oi_up):
            continue

        filtered.append(r)

    # 2) Apply chosen sort order
    sb = (sort_by or "score").strip().lower()
    if sb == "ml_high":
        filtered.sort(key=lambda x: (x.ml_up_prob, x.score), reverse=True)
    elif sb == "ml_low":
        filtered.sort(key=lambda x: (x.ml_up_prob, -x.score))
    elif sb == "chg_desc":
        filtered.sort(key=lambda x: (x.change_pct, x.score), reverse=True)
    elif sb == "chg_asc":
        filtered.sort(key=lambda x: (x.change_pct, -x.score))
    elif sb == "chg_abs":
        filtered.sort(key=lambda x: (abs(x.change_pct), x.score), reverse=True)
    elif sb == "mover_radar":
        filtered.sort(key=lambda x: (x.mover_radar, x.volume_ratio), reverse=True)
    elif sb == "rvol":
        filtered.sort(key=lambda x: (x.volume_ratio, x.score), reverse=True)
    elif sb == "strength":
        filtered.sort(key=lambda x: (x.oi_strength, x.score), reverse=True)
    elif sb == "ready_first":
        def _ready_rank(x: StockSignal) -> int:
            s = (x.pipeline_status or "").upper()
            if "BUY_READY" in s:
                return 0
            if "BOUGHT" in s:
                return 1
            if "PRE_SCREEN" in s:
                return 2
            return 3
        filtered.sort(key=lambda x: (_ready_rank(x), -x.score))
    else:
        filtered.sort(key=lambda x: x.score, reverse=True)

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
            "lot_size": r.lot_size,
            "est_lots": r.est_lots,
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
            "mover_radar": r.mover_radar,
            "target2": r.target2,
            "rr_ratio": r.rr_ratio,
            "quote_status": r.quote_status,
            "scan_id": r.scan_id,
            "generated_at": r.generated_at,
            "expires_at": r.expires_at,
            "planned_loss": r.planned_loss,
            "capital_risk_pct": r.capital_risk_pct,
            "risk_reason": r.risk_reason,
            "mtf_score": r.mtf_score,
            "mtf_label": r.mtf_label,
        }
        for idx, r in enumerate(filtered[start:end])
    ]
    return {
        "total": total,
        "universe_total": len(scored),
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "items": items,
    }
