import csv
import json
from pathlib import Path

DEFAULT_WEIGHTS = {
    "vol_w": 35.0,
    "mom_w": 35.0,
    "rsi_w": 15.0,
    "breakout_w": 15.0,
    "win_rate": 0.0,
    "total_closed": 0,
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


def train_from_journal(csv_path: Path, weights_path: Path) -> dict:
    weights = load_weights(weights_path)
    if not csv_path.exists():
        return {**weights, "message": "अभी कोई क्लोज़्ड ट्रेड नहीं है। पहले पेपर ट्रेड रिकॉर्ड होने दें।"}

    rows = []
    with csv_path.open("r", newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r.get("status") in ("TP_HIT", "SL_HIT", "CLOSED"):
                rows.append(r)

    if not rows:
        return {**weights, "message": "अभी कोई TP_HIT या SL_HIT ट्रेड नहीं मिला। पेपर मोड चलने दें।"}

    tp_hits = sum(1 for r in rows if r.get("status") == "TP_HIT")
    sl_hits = sum(1 for r in rows if r.get("status") == "SL_HIT")
    total_closed = len(rows)
    win_rate = round((tp_hits / total_closed) * 100.0, 1)

    cat_wins = {"Vol": 0, "Move": 0, "RSI": 0, "Near": 0}
    cat_losses = {"Vol": 0, "Move": 0, "RSI": 0, "Near": 0}
    for r in rows:
        reasons = r.get("reasons", "")
        is_win = r.get("status") == "TP_HIT" or float(r.get("pnl_pct", 0) or 0) > 0
        for key in cat_wins:
            if key in reasons:
                if is_win:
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
    weights["win_rate"] = win_rate
    weights["total_closed"] = total_closed
    weights["tp_hits"] = tp_hits
    weights["sl_hits"] = sl_hits

    weights_path.write_text(json.dumps(weights, indent=2), encoding="utf-8")
    return {
        **weights,
        "message": f"ट्रेनिंग पूरी हुई! {total_closed} ट्रेड्स पर Win Rate: {win_rate}% (TP: {tp_hits}, SL: {sl_hits})।",
    }
