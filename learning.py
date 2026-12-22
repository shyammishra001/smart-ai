from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

IST = ZoneInfo("Asia/Kolkata")

DEFAULT_WEIGHTS = {
    "EMA_TREND": 18.0,
    "VWAP_ALIGN": 14.0,
    "RSI_MOMO": 12.0,
    "VOL_SURGE": 15.0,
    "BREAKOUT_20": 16.0,
    "MTF_15M": 15.0,
    "ADX_TREND": 10.0,
}

REASON_TO_FACTOR = {
    "ema": "EMA_TREND",
    "vwap": "VWAP_ALIGN",
    "rsi": "RSI_MOMO",
    "volume": "VOL_SURGE",
    "breakout": "BREAKOUT_20",
    "breakdown": "BREAKOUT_20",
    "15m": "MTF_15M",
    "adx": "ADX_TREND",
}


def default_model():
    return {
        "updated_at": "",
        "samples_learned": 0,
        "overall_win_rate": 50.0,
        "factor_weights": dict(DEFAULT_WEIGHTS),
        "factor_stats": {},
        "symbol_stats": {},
        "direction_stats": {},
        "optimal_sl_pct": 0.22,
        "optimal_tp1_pct": 0.35,
    }


def _extract_factors(row):
    raw_factors = str(row.get("factors", "") or "").strip()
    if raw_factors and raw_factors.lower() != "nan":
        return [x.strip() for x in raw_factors.split("|") if x.strip()]

    reasons = str(row.get("reasons", "") or "").lower()
    found = set()
    for kw, tag in REASON_TO_FACTOR.items():
        if kw in reasons:
            found.add(tag)
    return list(found)


def train_from_signals(signals_df: pd.DataFrame):
    """
    Learns from closed signals in CSV using Bayesian-smoothed win-rate updates.
    Adjusts factor weights, tracks stock reliability, and returns updated model JSON.
    """
    model = default_model()
    model["updated_at"] = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")

    if signals_df is None or signals_df.empty:
        return model

    df = signals_df.copy()
    df["status_up"] = df["status"].astype(str).str.upper()
    df["pnl_num"] = pd.to_numeric(df["pnl"], errors="coerce").fillna(0.0)

    closed = df[~df["status_up"].isin(["OPEN", "OPEN_PAPER", "", "NAN"])].copy()
    if closed.empty:
        return model

    closed["is_win"] = (
        (closed["pnl_num"] > 0)
        | (closed["status_up"].isin(["TP1_HIT", "TP2_HIT"]))
    ).astype(int)

    n_total = len(closed)
    overall_wr = float(closed["is_win"].mean()) * 100.0
    model["samples_learned"] = int(n_total)
    model["overall_win_rate"] = round(overall_wr, 1)

    # 1. Learn Factor Weights (Bayesian prior = 4 pseudo-samples at 50% win rate)
    prior_n = 4.0
    prior_wr = 0.50
    factor_wins = {k: 0 for k in DEFAULT_WEIGHTS}
    factor_total = {k: 0 for k in DEFAULT_WEIGHTS}

    for _, row in closed.iterrows():
        win = int(row["is_win"])
        for f in _extract_factors(row):
            if f in factor_total:
                factor_total[f] += 1
                factor_wins[f] += win

    new_weights = {}
    factor_stats = {}
    for f, base_w in DEFAULT_WEIGHTS.items():
        cnt = factor_total[f]
        wins = factor_wins[f]
        smoothed_wr = (wins + prior_n * prior_wr) / (cnt + prior_n)
        # Scale weight gently between 0.65x and 1.35x based on real win performance
        multiplier = max(0.65, min(1.35, 1.0 + (smoothed_wr - 0.50) * 1.4))
        new_weights[f] = round(base_w * multiplier, 2)
        factor_stats[f] = {
            "trades": cnt,
            "wins": wins,
            "win_rate": round((wins / cnt) * 100, 1) if cnt > 0 else 50.0,
            "weight": new_weights[f],
        }

    model["factor_weights"] = new_weights
    model["factor_stats"] = factor_stats

    # 2. Learn Symbol Reliability
    sym_stats = {}
    for sym, grp in closed.groupby("symbol"):
        sym_key = str(sym).strip().upper()
        if not sym_key:
            continue
        cnt = len(grp)
        wins = int(grp["is_win"].sum())
        avg_pnl = float(grp["pnl_num"].mean())
        smoothed_wr = (wins + 3.0 * 0.50) / (cnt + 3.0)
        # Score adjustment between -10 and +10
        adj = round((smoothed_wr - 0.50) * 20.0, 1)
        sym_stats[sym_key] = {
            "trades": cnt,
            "wins": wins,
            "win_rate": round((wins / cnt) * 100, 1),
            "avg_pnl": round(avg_pnl, 2),
            "score_adj": adj,
        }
    model["symbol_stats"] = sym_stats

    # 3. Learn Direction Regime Bias (BULLISH vs BEARISH)
    dir_stats = {}
    for d, grp in closed.groupby("direction"):
        d_key = str(d).strip().upper()
        if not d_key:
            continue
        cnt = len(grp)
        wins = int(grp["is_win"].sum())
        smoothed_wr = (wins + 5.0 * 0.50) / (cnt + 5.0)
        dir_stats[d_key] = {
            "trades": cnt,
            "wins": wins,
            "win_rate": round((wins / cnt) * 100, 1),
            "score_adj": round((smoothed_wr - 0.50) * 10.0, 1),
        }
    model["direction_stats"] = dir_stats

    return model


def apply_learning_to_setup(setup: dict, model: dict) -> dict:
    """Applies learned symbol & direction adjustments and computes estimated win probability."""
    if not setup:
        return setup

    enriched = dict(setup)
    if not model or model.get("samples_learned", 0) == 0:
        base_prob = min(85.0, max(45.0, 35.0 + enriched.get("score", 50) * 0.55))
        enriched["learned_adj"] = 0.0
        enriched["est_accuracy"] = round(base_prob, 1)
        return enriched

    sym = str(enriched.get("symbol", "")).upper()
    direction = str(enriched.get("direction", "")).upper()

    sym_adj = float((model.get("symbol_stats", {}).get(sym) or {}).get("score_adj", 0.0))
    dir_adj = float((model.get("direction_stats", {}).get(direction) or {}).get("score_adj", 0.0))
    total_adj = round(max(-15.0, min(15.0, sym_adj + dir_adj)), 1)

    adjusted_score = int(max(0, min(100, round(enriched.get("score", 50) + total_adj))))
    overall_wr = float(model.get("overall_win_rate", 50.0))
    est_acc = min(92.0, max(25.0, (overall_wr * 0.45) + (adjusted_score * 0.55)))

    enriched["base_score"] = enriched.get("score", 0)
    enriched["score"] = adjusted_score
    enriched["learned_adj"] = total_adj
    enriched["est_accuracy"] = round(est_acc, 1)

    if total_adj >= 2:
        enriched.setdefault("reasons", []).append(f"AI Memory Boost (+{total_adj})")
    elif total_adj <= -2:
        enriched.setdefault("reasons", []).append(f"AI Risk Caution ({total_adj})")

    return enriched
