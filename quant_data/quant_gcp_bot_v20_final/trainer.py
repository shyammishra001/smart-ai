import csv
import json
from pathlib import Path

DEFAULT_WEIGHTS = {
    "vol_w": 35.0,
    "mom_w": 35.0,
    "rsi_w": 15.0,
    "breakout_w": 15.0,
    "win_rate": 0.0,           # Legacy alias for profitable_rate
    "target_hit_rate": 0.0,    # Strictly TP_HIT / verified_closed
    "profitable_rate": 0.0,    # Strictly net pnl > 0 / verified_closed
    "sl_first_rate": 0.0,      # Strictly SL_HIT / verified_closed
    "profit_factor": 0.0,
    "expectancy_pct": 0.0,
    "total_closed": 0,
    "excluded_estimated": 0,
    "tp_hits": 0,
    "sl_hits": 0,
}


def load_weights(path: Path) -> dict:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {**DEFAULT_WEIGHTS, **data}
        except Exception:
            pass
    return dict(DEFAULT_WEIGHTS)


def _is_verified_trade_row(r: dict) -> bool:
    """AUDIT FIX #10/#13: Exclude estimated/unverified trades from AI accuracy & weight calibration."""
    ps = str(r.get("price_source") or "").upper()
    qs = str(r.get("quote_status") or "").upper()
    if "EST" in ps or "ESTIMATED" in qs or "UNAVAILABLE" in qs or "INCOMPLETE" in qs:
        return False
    return True


def train_from_journal(csv_path: Path, weights_path: Path) -> dict:
    weights = load_weights(weights_path)
    if not csv_path.exists():
        return {**weights, "message": "अभी कोई क्लोज़्ड ट्रेड नहीं है। पहले पेपर ट्रेड रिकॉर्ड होने दें।"}

    all_closed = []
    verified_rows = []
    excluded_est = 0
    with csv_path.open("r", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("status") in ("TP_HIT", "SL_HIT", "CLOSED"):
                all_closed.append(r)
                if _is_verified_trade_row(r):
                    verified_rows.append(r)
                else:
                    excluded_est += 1

    if not verified_rows:
        return {
            **weights,
            "excluded_estimated": excluded_est,
            "message": f"कोई Verified क्लोज़्ड ट्रेड नहीं मिला ({excluded_est} अनुमानित/EST ट्रेड ट्रेनिंग से बाहर रखे गए)।",
        }

    total_closed = len(verified_rows)
    tp_hits = sum(1 for r in verified_rows if r.get("status") == "TP_HIT")
    sl_hits = sum(1 for r in verified_rows if r.get("status") == "SL_HIT")
    profitable_cnt = sum(1 for r in verified_rows if float(r.get("pnl_pct", 0) or 0) > 0)

    target_hit_rate = round((tp_hits / total_closed) * 100.0, 1)
    profitable_rate = round((profitable_cnt / total_closed) * 100.0, 1)
    sl_first_rate = round((sl_hits / total_closed) * 100.0, 1)

    gross_win = sum(max(0.0, float(r.get("pnl_pct", 0) or 0)) for r in verified_rows)
    gross_loss = sum(abs(min(0.0, float(r.get("pnl_pct", 0) or 0))) for r in verified_rows)
    profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else (round(gross_win, 2) if gross_win > 0 else 0.0)
    expectancy_pct = round(sum(float(r.get("pnl_pct", 0) or 0) for r in verified_rows) / total_closed, 3)

    # Calibrate indicator weights using strictly verified Target-Hit / Positive-Expectancy outcomes
    cat_wins = {"Vol": 0, "Move": 0, "RSI": 0, "Near": 0}
    cat_losses = {"Vol": 0, "Move": 0, "RSI": 0, "Near": 0}
    for r in verified_rows:
        reasons = r.get("reasons", "")
        pnl_p = float(r.get("pnl_pct", 0) or 0)
        is_target_or_strong_win = (r.get("status") == "TP_HIT") or (r.get("status") == "CLOSED" and pnl_p >= 1.0)
        for key in cat_wins:
            if key in reasons:
                if is_target_or_strong_win:
                    cat_wins[key] += 1
                else:
                    cat_losses[key] += 1

    def adjust(base: float, key: str, min_v: float, max_v: float) -> float:
        w = cat_wins[key]
        l = cat_losses[key]
        if w + l == 0:
            return base
        ratio = (w - l) / (w + l)
        return round(max(min_v, min(max_v, base + ratio * 6.0)), 1)

    weights["vol_w"] = adjust(35.0, "Vol", 20.0, 45.0)
    weights["mom_w"] = adjust(35.0, "Move", 20.0, 45.0)
    weights["rsi_w"] = adjust(15.0, "RSI", 8.0, 25.0)
    weights["breakout_w"] = adjust(15.0, "Near", 8.0, 25.0)
    weights["win_rate"] = profitable_rate
    weights["target_hit_rate"] = target_hit_rate
    weights["profitable_rate"] = profitable_rate
    weights["sl_first_rate"] = sl_first_rate
    weights["profit_factor"] = profit_factor
    weights["expectancy_pct"] = expectancy_pct
    weights["total_closed"] = total_closed
    weights["excluded_estimated"] = excluded_est
    weights["tp_hits"] = tp_hits
    weights["sl_hits"] = sl_hits

    weights_path.write_text(json.dumps(weights, indent=2), encoding="utf-8")
    return {
        **weights,
        "message": (
            f"Verified ट्रेनिंग पूरी! {total_closed} ट्रेड ({excluded_est} EST बाहर) | "
            f"Target Hit: {target_hit_rate}% | Profitable: {profitable_rate}% | SL First: {sl_first_rate}% | PF: {profit_factor}"
        ),
    }
