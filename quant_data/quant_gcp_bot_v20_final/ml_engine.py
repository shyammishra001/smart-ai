import datetime
import json
import math
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

IST = ZoneInfo("Asia/Kolkata")


def compute_ema(arr: np.ndarray, span: int) -> np.ndarray:
    alpha = 2.0 / (span + 1.0)
    out = np.empty_like(arr, dtype=np.float64)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1.0 - alpha) * out[i - 1]
    return out


def compute_rsi(closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    rsis = np.full(n, 50.0, dtype=np.float64)
    if n <= period:
        return rsis
    diffs = np.diff(closes, prepend=closes[0])
    gains = np.where(diffs > 0, diffs, 0.0)
    losses = np.where(diffs < 0, -diffs, 0.0)
    avg_g = np.mean(gains[1 : period + 1])
    avg_l = np.mean(losses[1 : period + 1])
    for i in range(period, n):
        if i > period:
            avg_g = (avg_g * (period - 1) + gains[i]) / period
            avg_l = (avg_l * (period - 1) + losses[i]) / period
        rsis[i] = (100.0 if avg_g > 0 else 50.0) if avg_l <= 1e-9 else (100.0 - 100.0 / (1.0 + avg_g / avg_l))
    return rsis


def extract_features_at_index(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    vols: np.ndarray,
    ema9: np.ndarray,
    ema21: np.ndarray,
    rsi14: np.ndarray,
    i: int,
) -> dict | None:
    """
    v26 UNIFIED Feature Extractor — used IDENTICALLY in BOTH Training & Live Inference!
    Guarantees ZERO train-serve skew (fixes v25 `intraday_bias` mismatch).
    """
    if i < 21 or i >= len(closes):
        return None
    c, o, h, l, v = closes[i], opens[i], highs[i], lows[i], vols[i]
    if c <= 0 or o <= 0:
        return None

    rng = max(h - l, 1e-6)
    close_pos = max(0.0, min(100.0, ((c - l) / rng) * 100.0))
    body_pct = ((c - o) / o) * 100.0
    ret1 = ((c - closes[i - 1]) / max(closes[i - 1], 1e-6)) * 100.0
    ret3 = ((c - closes[i - 3]) / max(closes[i - 3], 1e-6)) * 100.0
    ret5 = ((c - closes[i - 5]) / max(closes[i - 5], 1e-6)) * 100.0
    avg_v = float(np.mean(vols[max(0, i - 14) : i]))
    vol_ratio = (v / avg_v) if avg_v > 0 else 1.0
    upper_wick = ((h - max(o, c)) / rng) * 100.0
    lower_wick = ((min(o, c) - l) / rng) * 100.0
    ema_gap = ((ema9[i] - ema21[i]) / max(ema21[i], 1e-6)) * 100.0
    dist_ema21 = ((c - ema21[i]) / max(ema21[i], 1e-6)) * 100.0
    hi20 = float(np.max(highs[i - 19 : i + 1]))
    lo20 = float(np.min(lows[i - 19 : i + 1]))
    pos20 = (c - lo20) / max(hi20 - lo20, 1e-6)

    # Consistent 12th feature: daily range expansion vs 14-day average range (identical in train & live!)
    prev_ranges = (highs[max(0, i - 14) : i] - lows[max(0, i - 14) : i]) / np.maximum(closes[max(0, i - 14) : i], 1e-6)
    avg_rng_pct = float(np.mean(prev_ranges)) if len(prev_ranges) > 0 else 0.02
    curr_rng_pct = rng / max(c, 1e-6)
    range_expansion = (curr_rng_pct / max(avg_rng_pct, 1e-4)) - 1.0

    return {
        "close_pos": close_pos,
        "body_pct": body_pct,
        "ret1": ret1,
        "ret3": ret3,
        "ret5": ret5,
        "vol_ratio": vol_ratio,
        "rsi": float(rsi14[i]),
        "upper_wick": upper_wick,
        "lower_wick": lower_wick,
        "ema_gap": ema_gap,
        "dist_ema21": dist_ema21,
        "pos20": pos20,
        "range_expansion": range_expansion,
    }


def extract_latest_features(bars: list[dict], bars_1h: list[dict] | None = None) -> dict | None:
    """Computes the exact 12 causal features from the latest candle (requires >= 22 bars)."""
    if not bars or len(bars) < 22:
        return None
    opens = np.array([float(b["o"]) for b in bars], dtype=np.float64)
    highs = np.array([float(b["h"]) for b in bars], dtype=np.float64)
    lows = np.array([float(b["l"]) for b in bars], dtype=np.float64)
    closes = np.array([float(b["c"]) for b in bars], dtype=np.float64)
    vols = np.array([float(b.get("v", 0) or 0) for b in bars], dtype=np.float64)

    ema9 = compute_ema(closes, 9)
    ema21 = compute_ema(closes, 21)
    rsi14 = compute_rsi(closes, 14)
    return extract_features_at_index(opens, highs, lows, closes, vols, ema9, ema21, rsi14, len(bars) - 1)


def feature_vector(r: dict) -> list[float]:
    rexp = float(r.get("range_expansion", r.get("intraday_bias", 0.0)))
    return [
        (r["close_pos"] - 50.0) / 50.0,
        max(-5.0, min(5.0, r["body_pct"])) / 5.0,
        max(-5.0, min(5.0, r["ret1"])) / 5.0,
        max(-10.0, min(10.0, r["ret3"])) / 10.0,
        max(-15.0, min(15.0, r["ret5"])) / 15.0,
        min(4.0, r["vol_ratio"]) - 1.0,
        (r["rsi"] - 50.0) / 50.0,
        (r["upper_wick"] - r["lower_wick"]) / 100.0,
        max(-5.0, min(5.0, r["ema_gap"])) / 5.0,
        max(-8.0, min(8.0, r["dist_ema21"])) / 8.0,
        (r["pos20"] - 0.5) * 2.0,
        max(-2.0, min(2.0, rexp)) / 2.0,
    ]


def compute_f2_momentum_prob(r: dict) -> float:
    """EMA + Close-Position + Volume-Return + RSI momentum scorer."""
    s = 0.0
    s += 0.30 if r["ema_gap"] > 0.25 else (-0.30 if r["ema_gap"] < -0.25 else 0.0)
    s += 0.25 if r["close_pos"] >= 65 else (-0.25 if r["close_pos"] <= 35 else 0.0)
    s += 0.20 if (r["ret1"] > 0.4 and r["vol_ratio"] >= 1.2) else (-0.20 if (r["ret1"] < -0.4 and r["vol_ratio"] >= 1.2) else 0.0)
    s += 0.15 if r["rsi"] > 54 else (-0.15 if r["rsi"] < 46 else 0.0)
    return 1.0 / (1.0 + math.exp(-s * 2.2))


class VerifiedMLEngine:
    """
    v26 Honest Walk-Forward Validated ML Engine:
    - Exact 100% parity between training features and live inference features (ZERO train-serve skew).
    - Computes blind chronological Out-of-Sample (OOS) accuracy on the last 20% of dates.
    - If OOS accuracy < 52.0% (no statistical edge over coin-flip), sets `has_real_edge = False`
      and automatically zeroes `score_bonus` so weak ML never corrupts scanner rankings!
    """

    def __init__(self, store):
        self.store = store
        self.w: np.ndarray | None = None
        self.b: float = 0.0
        self.mu: np.ndarray | None = None
        self.sd: np.ndarray | None = None
        self.meta: dict = {
            "trained_rows": 0,
            "trained_stocks": 0,
            "oos_rows": 0,
            "oos_accuracy_pct": 0.0,
            "oos_hiconf_accuracy_pct": 0.0,
            "has_real_edge": False,
            "feature_schema": "v26_unified",
            "updated_ist": "Not trained",
        }
        self.load_weights()

    def is_ready(self) -> bool:
        return self.w is not None and self.mu is not None and self.sd is not None and len(self.w) == 12

    def has_verified_edge(self) -> bool:
        return bool(self.is_ready() and self.meta.get("has_real_edge") is True and float(self.meta.get("oos_accuracy_pct") or 0.0) >= 52.0)

    def load_weights(self) -> bool:
        cfg = self.store.load_json("best_formula_config.json", {})
        if not isinstance(cfg, dict):
            return False
        mw = cfg.get("ml_weights") or {}
        w = mw.get("w")
        mu = mw.get("mu")
        sd = mw.get("sd")
        if isinstance(w, list) and len(w) == 12 and isinstance(mu, list) and len(mu) == 12 and isinstance(sd, list) and len(sd) == 12:
            self.w = np.array(w, dtype=np.float64)
            self.b = float(mw.get("b", 0.0))
            self.mu = np.array(mu, dtype=np.float64)
            self.sd = np.array(sd, dtype=np.float64)
            oos_acc = float(cfg.get("oos_accuracy_pct") or 0.0)
            schema = str(cfg.get("feature_schema") or "legacy")
            # Legacy pre-v26 weights without verified OOS validation are treated as unverified (no bonus)!
            has_edge = bool(schema == "v26_unified" and oos_acc >= 52.0)
            self.meta = {
                "trained_rows": int(cfg.get("trained_rows") or cfg.get("stocks_tested", 0) * 200),
                "trained_stocks": int(cfg.get("stocks_tested") or 0),
                "oos_rows": int(cfg.get("oos_rows") or 0),
                "oos_accuracy_pct": round(oos_acc, 2),
                "oos_hiconf_accuracy_pct": round(float(cfg.get("oos_hiconf_accuracy_pct") or 0.0), 2),
                "has_real_edge": has_edge,
                "feature_schema": schema,
                "updated_ist": cfg.get("updated_ist") or cfg.get("cutoff_date") or "Loaded",
            }
            return True
        return False

    def predict_f5_ml_prob(self, feat: dict) -> float | None:
        if not self.is_ready() or not feat:
            return None
        x = (np.array(feature_vector(feat), dtype=np.float64) - self.mu) / self.sd
        z = float(np.clip(np.dot(x, self.w) + self.b, -20.0, 20.0))
        return 1.0 / (1.0 + math.exp(-z))

    def evaluate_confluence(self, bars: list[dict], candle_up_prob_0_1: float, bars_1h: list[dict] | None = None) -> dict:
        feat = extract_latest_features(bars, bars_1h=None)
        if not feat:
            up_p = round(candle_up_prob_0_1 * 100.0, 1)
            return {
                "ml_ready": False,
                "ml_has_edge": False,
                "ml_up_prob": None,
                "mom_up_prob": None,
                "candle_up_prob": up_p,
                "final_up_prob": up_p,
                "signal_grade": "CANDLE ONLY",
                "grade_code": "NEUTRAL",
                "score_bonus": 0.0,
            }

        mom_p = compute_f2_momentum_prob(feat)
        ml_p = self.predict_f5_ml_prob(feat)
        has_edge = self.has_verified_edge()

        if ml_p is not None:
            ml_hiconf_bull = ml_p >= 0.55
            ml_hiconf_bear = ml_p <= 0.45
            mom_bull = mom_p >= 0.56
            mom_bear = mom_p <= 0.44

            if has_edge:
                if ml_hiconf_bull or ml_hiconf_bear:
                    final_p = 0.65 * ml_p + 0.25 * mom_p + 0.10 * candle_up_prob_0_1
                else:
                    final_p = 0.50 * ml_p + 0.35 * mom_p + 0.15 * candle_up_prob_0_1

                if ml_hiconf_bull and mom_bull:
                    grade, gcode, bonus = "🔥 A+ PRO BUY (ML+MOM)", "A_PLUS_BUY", 12.0
                elif ml_hiconf_bear and mom_bear:
                    grade, gcode, bonus = "🔥 A+ PRO SELL (ML+MOM)", "A_PLUS_SELL", 12.0
                elif ml_hiconf_bull:
                    grade, gcode, bonus = "✅ ML STRONG BUY", "ML_BUY", 8.0
                elif ml_hiconf_bear:
                    grade, gcode, bonus = "✅ ML STRONG SELL", "ML_SELL", 8.0
                elif mom_p >= 0.66 and ml_p >= 0.50:
                    grade, gcode, bonus = "⚡ MOM BREAKOUT BUY", "MOM_BUY", 6.0
                elif mom_p <= 0.34 and ml_p <= 0.50:
                    grade, gcode, bonus = "⚡ MOM BREAKDOWN SELL", "MOM_SELL", 6.0
                else:
                    grade, gcode, bonus = "⏸ NEUTRAL / WAIT", "NEUTRAL", 0.0
            else:
                # Honest guard: when OOS accuracy < 52%, ML gets ZERO score bonus (won't bias rankings!)
                final_p = 0.55 * mom_p + 0.25 * candle_up_prob_0_1 + 0.20 * ml_p
                bonus = 0.0
                if mom_p >= 0.66:
                    grade, gcode = "⚡ MOM BUY (ML Low-Edge)", "MOM_BUY"
                elif mom_p <= 0.34:
                    grade, gcode = "⚡ MOM SELL (ML Low-Edge)", "MOM_SELL"
                else:
                    grade, gcode = "⏸ NEUTRAL (ML Low-Edge)", "NEUTRAL"
        else:
            final_p = 0.55 * mom_p + 0.45 * candle_up_prob_0_1
            if mom_p >= 0.68:
                grade, gcode, bonus = "⚡ MOM BUY (Train ML)", "MOM_BUY", 4.0
            elif mom_p <= 0.32:
                grade, gcode, bonus = "⚡ MOM SELL (Train ML)", "MOM_SELL", 4.0
            else:
                grade, gcode, bonus = "⏸ NEUTRAL", "NEUTRAL", 0.0

        return {
            "ml_ready": ml_p is not None,
            "ml_has_edge": has_edge,
            "ml_up_prob": round(ml_p * 100.0, 1) if ml_p is not None else None,
            "mom_up_prob": round(mom_p * 100.0, 1),
            "candle_up_prob": round(candle_up_prob_0_1 * 100.0, 1),
            "final_up_prob": round(max(1.0, min(99.0, final_p * 100.0)), 1),
            "signal_grade": grade,
            "grade_code": gcode,
            "score_bonus": bonus,
        }

    def retrain_from_candles_dir(self, candles_dir: Path, sync_github: bool = True) -> dict:
        """
        v26 Walk-Forward Validated Trainer:
        - Uses the EXACT same `extract_features_at_index()` as live inference (0% train-serve skew!).
        - Chronological 80% Train / 20% Blind Out-of-Sample Test split per stock so reported accuracy is 100% honest!
        """
        X_train_rows, y_train_rows = [], []
        X_test_rows, y_test_rows = [], []
        stocks_used = 0

        for fp in sorted(candles_dir.glob("*.json")):
            try:
                obj = json.loads(fp.read_text(encoding="utf-8"))
                tfs = obj.get("tfs") or {}
                raw_1d = tfs.get("1d") or []
                if len(raw_1d) < 40:
                    continue
                bars = []
                for it in raw_1d:
                    if isinstance(it, dict):
                        bars.append(it)
                    elif isinstance(it, (list, tuple)) and len(it) >= 6:
                        bars.append({"t": int(it[0]), "o": float(it[1]), "h": float(it[2]), "l": float(it[3]), "c": float(it[4]), "v": int(it[5])})
                bars.sort(key=lambda x: x["t"])
                n = len(bars)
                if n < 40:
                    continue

                opens = np.array([b["o"] for b in bars], dtype=np.float64)
                highs = np.array([b["h"] for b in bars], dtype=np.float64)
                lows = np.array([b["l"] for b in bars], dtype=np.float64)
                closes = np.array([b["c"] for b in bars], dtype=np.float64)
                vols = np.array([b["v"] for b in bars], dtype=np.float64)
                ema9 = compute_ema(closes, 9)
                ema21 = compute_ema(closes, 21)
                rsi14 = compute_rsi(closes, 14)

                split_idx = max(25, int(21 + (n - 22) * 0.80))
                stocks_used += 1
                for i in range(21, n - 1):
                    feat = extract_features_at_index(opens, highs, lows, closes, vols, ema9, ema21, rsi14, i)
                    if not feat:
                        continue
                    fv = feature_vector(feat)
                    lbl = 1.0 if closes[i + 1] > closes[i] else 0.0
                    if i < split_idx:
                        X_train_rows.append(fv)
                        y_train_rows.append(lbl)
                    else:
                        X_test_rows.append(fv)
                        y_test_rows.append(lbl)
            except Exception:
                continue

        if len(X_train_rows) < 80:
            return {"ok": False, "message": f"ML ट्रेनिंग के लिए पर्याप्त 1Y डेली कैंडल्स नहीं मिले ({len(X_train_rows)} rows)।"}

        X_tr = np.array(X_train_rows, dtype=np.float64)
        y_tr = np.array(y_train_rows, dtype=np.float64)
        mu = np.mean(X_tr, axis=0)
        sd = np.std(X_tr, axis=0) + 1e-6
        Xn_tr = (X_tr - mu) / sd
        n_tr, d = Xn_tr.shape
        w = np.zeros(d, dtype=np.float64)
        b = 0.0
        for _ in range(400):
            z = np.clip(Xn_tr @ w + b, -20.0, 20.0)
            p = 1.0 / (1.0 + np.exp(-z))
            err = p - y_tr
            w -= 0.08 * ((Xn_tr.T @ err) / n_tr + 0.05 * w)
            b -= 0.08 * float(np.mean(err))

        # Blind Out-of-Sample evaluation (last 20% chronological dates!)
        oos_acc = 0.0
        oos_hi_acc = 0.0
        n_te = len(X_test_rows)
        if n_te >= 20:
            X_te = (np.array(X_test_rows, dtype=np.float64) - mu) / sd
            y_te = np.array(y_test_rows, dtype=np.float64)
            p_te = 1.0 / (1.0 + np.exp(-np.clip(X_te @ w + b, -20.0, 20.0)))
            preds = (p_te >= 0.5).astype(np.float64)
            oos_acc = round(float(np.mean(preds == y_te)) * 100.0, 2)
            hi_mask = (p_te >= 0.55) | (p_te <= 0.45)
            if int(np.sum(hi_mask)) >= 5:
                oos_hi_acc = round(float(np.mean(preds[hi_mask] == y_te[hi_mask])) * 100.0, 2)

        has_edge = bool(oos_acc >= 52.0)
        self.w, self.b, self.mu, self.sd = w, b, mu, sd
        ts = datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
        self.meta = {
            "trained_rows": int(n_tr),
            "trained_stocks": stocks_used,
            "oos_rows": int(n_te),
            "oos_accuracy_pct": oos_acc,
            "oos_hiconf_accuracy_pct": oos_hi_acc,
            "has_real_edge": has_edge,
            "feature_schema": "v26_unified",
            "updated_ist": ts,
        }

        existing = self.store.load_json("best_formula_config.json", {})
        if not isinstance(existing, dict):
            existing = {}
        existing.update({
            "winner_formula": "v26 Unified Walk-Forward ML",
            "feature_schema": "v26_unified",
            "stocks_tested": stocks_used,
            "trained_rows": int(n_tr),
            "oos_rows": int(n_te),
            "oos_accuracy_pct": oos_acc,
            "oos_hiconf_accuracy_pct": oos_hi_acc,
            "has_real_edge": has_edge,
            "updated_ist": ts,
            "ml_weights": {
                "w": [round(float(x), 5) for x in w.tolist()],
                "b": round(float(b), 5),
                "mu": [round(float(x), 5) for x in mu.tolist()],
                "sd": [round(float(x), 5) for x in sd.tolist()],
            },
        })
        self.store.save_json(
            "best_formula_config.json",
            existing,
            sync_github=sync_github,
            commit_msg=f"chore(ml): walk-forward retrain v26 OOS {oos_acc}% on {stocks_used} stocks [skip ci]",
        )
        edge_note = "✅ Verified Edge" if has_edge else "⚠️ Low Edge (<52%) — Score Bonus OFF (Safe)"
        return {
            "ok": True,
            "stocks": stocks_used,
            "rows": int(n_tr),
            "oos_rows": int(n_te),
            "oos_accuracy_pct": oos_acc,
            "oos_hiconf_accuracy_pct": oos_hi_acc,
            "has_real_edge": has_edge,
            "updated_ist": ts,
            "message": f"ML ट्रेन हुआ ({stocks_used} स्टॉक्स) | Blind OOS Accuracy: {oos_acc}% (HiConf: {oos_hi_acc}%) — {edge_note}",
        }
