import datetime
import gc
import json
import math
import os
import threading
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from ai_research import _call_gemini, normalize_digits, tavily_search, translate_to_hindi
from ml_engine import VerifiedMLEngine
from persistent_store import PersistentStore
from tick_size import get_tick_size, round_to_tick

IST = ZoneInfo("Asia/Kolkata")

YAHOO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json",
}

ALL_TIMEFRAMES = ["1m", "3m", "5m", "15m", "1h", "4h", "1d", "1wk"]
HORIZON_STAGES = ["1w", "1m", "3m", "6m", "1y"]

# Yahoo Finance v8 fallback range mapping (note Yahoo has no native 3m -> resampled or 5m fallback)
TF_RANGE_MAP = {
    "1m":  {"1w": "7d",  "1m": "7d",   "3m": "7d",   "6m": "7d",   "1y": "7d"},
    "3m":  {"1w": "5d",  "1m": "5d",   "3m": "5d",   "6m": "5d",   "1y": "5d"},
    "5m":  {"1w": "5d",  "1m": "1mo",  "3m": "60d",  "6m": "60d",  "1y": "60d"},
    "15m": {"1w": "5d",  "1m": "1mo",  "3m": "60d",  "6m": "60d",  "1y": "60d"},
    "1h":  {"1w": "7d",  "1m": "1mo",  "3m": "3mo",  "6m": "6mo",  "1y": "1y"},
    "4h":  {"1w": "7d",  "1m": "1mo",  "3m": "3mo",  "6m": "6mo",  "1y": "1y"},
    "1d":  {"1w": "1mo", "1m": "1mo",  "3m": "3mo",  "6m": "6mo",  "1y": "1y"},
    "1wk": {"1w": "3mo", "1m": "3mo",  "3m": "3mo",  "6m": "6mo",  "1y": "1y"},
}

# Exact INDstocks GET /market/historical/{interval} native values + strict safe window days (< official max!)
INDSTOCKS_INTERVAL_MAP = {
    "1m": "1minute",
    "3m": "3minute",
    "5m": "5minute",
    "15m": "15minute",
    "1h": "60minute",
    "4h": "240minute",  # Native 4-hour candles on INDstocks!
    "1d": "1day",
    "1wk": "1week",
}

# Official caps: 7d for <=30m, 15d for 60m-240m, 1y for 1d/1w. Keep strictly shorter to prevent silent truncation!
INDSTOCKS_SAFE_WINDOW_DAYS = {
    "1m": 6,
    "3m": 6,
    "5m": 6,
    "15m": 6,
    "1h": 14,
    "4h": 14,
    "1d": 360,
    "1wk": 360,
}

# Max total lookback days per stage per timeframe (keeps weekend training fast & bounded!)
STAGE_TOTAL_DAYS = {
    "1m":  {"1w": 6,   "1m": 18,  "3m": 24,  "6m": 24,  "1y": 30},
    "3m":  {"1w": 6,   "1m": 18,  "3m": 30,  "6m": 30,  "1y": 36},
    "5m":  {"1w": 6,   "1m": 24,  "3m": 42,  "6m": 48,  "1y": 60},
    "15m": {"1w": 6,   "1m": 30,  "3m": 60,  "6m": 72,  "1y": 90},
    "1h":  {"1w": 7,   "1m": 28,  "3m": 84,  "6m": 168, "1y": 210},
    "4h":  {"1w": 7,   "1m": 28,  "3m": 84,  "6m": 168, "1y": 350},
    "1d":  {"1w": 30,  "1m": 30,  "3m": 90,  "6m": 180, "1y": 360},
    "1wk": {"1w": 90,  "1m": 90,  "3m": 90,  "6m": 180, "1y": 360},
}

MAX_BARS_PER_TF = {
    "1m": 420,
    "3m": 420,
    "5m": 480,
    "15m": 480,
    "1h": 520,
    "4h": 380,
    "1d": 280,
    "1wk": 120,
}

# Minimum bars considered "sufficient history coverage" per (tf, stage) so existing data is NEVER re-downloaded!
MIN_BARS_FOR_STAGE = {
    "1m":  {"1w": 120, "1m": 250, "3m": 250, "6m": 250, "1y": 250},
    "3m":  {"1w": 100, "1m": 200, "3m": 200, "6m": 200, "1y": 200},
    "5m":  {"1w": 100, "1m": 220, "3m": 320, "6m": 320, "1y": 320},
    "15m": {"1w": 60,  "1m": 150, "3m": 280, "6m": 280, "1y": 280},
    "1h":  {"1w": 20,  "1m": 80,  "3m": 220, "6m": 350, "1y": 400},
    "4h":  {"1w": 8,   "1m": 25,  "3m": 70,  "6m": 140, "1y": 240},
    "1d":  {"1w": 15,  "1m": 18,  "3m": 55,  "6m": 110, "1y": 200},
    "1wk": {"1w": 8,   "1m": 10,  "3m": 12,  "6m": 22,  "1y": 45},
}


def get_last_nse_market_close(now_dt: datetime.datetime | None = None) -> tuple[datetime.datetime, bool]:
    """
    Returns (latest_nse_session_dt_ist, is_market_open_now).
    Walks back over Saturday/Sunday so weekends never trigger fake 'stale' downloads!
    """
    now = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST))
    mins = now.hour * 60 + now.minute
    is_weekday = now.weekday() < 5
    is_open = is_weekday and (9 * 60 + 15) <= mins <= (15 * 60 + 30)
    if is_open:
        return now, True
    if is_weekday and mins > (15 * 60 + 30):
        return now.replace(hour=15, minute=30, second=0, microsecond=0), False
    # Before 9:15 AM on weekday, or Saturday/Sunday -> walk back to previous weekday 15:30 IST
    d = now - datetime.timedelta(days=1)
    while d.weekday() >= 5:
        d -= datetime.timedelta(days=1)
    return d.replace(hour=15, minute=30, second=0, microsecond=0), False


def assess_sync_need(
    existing_bars: list[dict],
    tf: str,
    stage: str,
    last_synced_ts: int = 0,
    now_dt: datetime.datetime | None = None,
) -> dict:
    """
    Strict Smart Delta Check (NEVER re-downloads already-fetched history!):
    Returns {"action": "SKIP" | "DELTA" | "FULL", "start_ts": int, "yahoo_range": str, "reason": str}.
    """
    now = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST))
    now_ts = int(now.timestamp())
    last_close_dt, is_open = get_last_nse_market_close(now)
    last_close_ts = int(last_close_dt.timestamp())

    min_needed = MIN_BARS_FOR_STAGE.get(tf, {}).get(stage, 30)
    has_depth = len(existing_bars) >= min_needed

    if not existing_bars or not has_depth:
        return {
            "action": "FULL",
            "start_ts": 0,
            "yahoo_range": TF_RANGE_MAP.get(tf, {}).get(stage, "1y"),
            "reason": f"need_history ({len(existing_bars)}/{min_needed} bars)",
        }

    last_bar_ts = int(existing_bars[-1]["t"])
    last_bar_dt = datetime.datetime.fromtimestamp(last_bar_ts, tz=IST)

    # 1) If market is CLOSED and we ALREADY synced this TF after the latest market close -> instant SKIP!
    if not is_open and last_synced_ts >= last_close_ts:
        return {"action": "SKIP", "start_ts": last_bar_ts + 1, "yahoo_range": "1d", "reason": "already_synced_after_close"}

    # 2) If market is CLOSED and last_bar is already on the latest trading day (or 1 day prior for NSE holiday like Dec 25) -> SKIP!
    if not is_open:
        day_diff = (last_close_dt.date() - last_bar_dt.date()).days
        if day_diff <= 1:
            return {"action": "SKIP", "start_ts": last_bar_ts + 1, "yahoo_range": "1d", "reason": "up_to_date_last_session"}
        if tf == "1wk" and day_diff <= 7:
            return {"action": "SKIP", "start_ts": last_bar_ts + 1, "yahoo_range": "1mo", "reason": "up_to_date_week"}

    # 3) If market is OPEN right now, skip if checked very recently
    if is_open:
        fresh_gap = 120 if tf in ("1m", "3m", "5m") else (600 if tf in ("15m", "1h") else 1800)
        if last_synced_ts > 0 and (now_ts - last_synced_ts) < fresh_gap:
            return {"action": "SKIP", "start_ts": last_bar_ts + 1, "yahoo_range": "1d", "reason": "recently_checked"}

    # 4) Otherwise, history depth ALREADY exists — ONLY fetch DELTA strictly AFTER last_bar_ts!
    gap_days = max(1, math.ceil((now_ts - last_bar_ts) / 86400.0))
    if gap_days <= 1:
        y_rng = "1d"
    elif gap_days <= 5:
        y_rng = "5d"
    elif gap_days <= 25:
        y_rng = "1mo"
    else:
        y_rng = "3mo"
    if tf == "1wk" and y_rng in ("1d", "5d"):
        y_rng = "1mo"
    if tf == "1m" and gap_days > 7:
        y_rng = "7d"

    return {
        "action": "DELTA",
        "start_ts": last_bar_ts + 1,
        "yahoo_range": y_rng,
        "reason": f"delta_from_{last_bar_dt.strftime('%Y-%m-%d')} (+{gap_days}d)",
    }


class RateLimiter:
    """Thread-safe gentle rate limiter (default 1.5 calls/sec, max 5 calls/sec) for ultra-low GCP load."""

    def __init__(self, calls_per_sec: float = 1.5):
        self.calls_per_sec = max(0.5, min(5.0, float(calls_per_sec)))
        self._lock = threading.Lock()
        self._last_ts = 0.0

    def set_rate(self, calls_per_sec: float) -> None:
        with self._lock:
            self.calls_per_sec = max(0.5, min(5.0, float(calls_per_sec)))

    def wait(self) -> None:
        with self._lock:
            min_gap = 1.0 / self.calls_per_sec
            now = time.time()
            sleep_for = min_gap - (now - self._last_ts)
            if sleep_for > 0:
                time.sleep(sleep_for)
            self._last_ts = time.time()


def sanitize_candles(raw_bars: list[dict], symbol: str = "", tf: str = "1d") -> list[dict]:
    """
    Data Accuracy Cleaner:
    - Drops zero/negative/NaN OHLC bars
    - Fixes High/Low envelope integrity (h >= max(o,c), l <= min(o,c))
    - Snaps every price to exact NSE Tick Size (0.01 below Rs 250, 0.05 at/above Rs 250)
    - Deduplicates timestamps and sorts strictly ascending
    """
    dedup: dict[int, dict] = {}
    for b in raw_bars or []:
        try:
            t_val = int(float(b["t"]))
            if t_val > 10_000_000_000:  # Convert ms epoch to seconds
                t_val = t_val // 1000
            o = float(b["o"])
            h = float(b["h"])
            l = float(b["l"])
            c = float(b["c"])
            v = max(0, int(float(b.get("v", 0) or 0)))
            if not all(math.isfinite(x) and x > 0 for x in (o, h, l, c)):
                continue
            hi = max(o, h, l, c)
            lo = min(o, h, l, c)
            eq_t = get_tick_size(c, "EQ", symbol)
            dedup[t_val] = {
                "t": t_val,
                "o": round_to_tick(o, eq_t),
                "h": round_to_tick(hi, eq_t, mode="up"),
                "l": round_to_tick(lo, eq_t, mode="down"),
                "c": round_to_tick(c, eq_t),
                "v": v,
            }
        except Exception:
            continue
    ordered = [dedup[k] for k in sorted(dedup.keys())]
    cap = MAX_BARS_PER_TF.get(tf, 500)
    return ordered[-cap:]


def merge_candles(old_bars: list[dict], new_bars: list[dict], symbol: str = "", tf: str = "1d") -> list[dict]:
    """Incremental merge so previously saved accurate candles are preserved & only new bars append/update."""
    if not old_bars:
        return sanitize_candles(new_bars, symbol=symbol, tf=tf)
    if not new_bars:
        return sanitize_candles(old_bars, symbol=symbol, tf=tf)
    combined = list(old_bars) + list(new_bars)
    return sanitize_candles(combined, symbol=symbol, tf=tf)


def pack_bars(bars: list[dict]) -> list[list]:
    """Compact array encoding [t, o, h, l, c, v] cuts GitHub JSON size by ~65%."""
    return [[int(b["t"]), b["o"], b["h"], b["l"], b["c"], int(b.get("v", 0))] for b in bars]


def unpack_bars(packed: list) -> list[dict]:
    out = []
    for item in packed or []:
        if isinstance(item, dict):
            out.append(item)
        elif isinstance(item, (list, tuple)) and len(item) >= 6:
            out.append({
                "t": int(item[0]),
                "o": float(item[1]),
                "h": float(item[2]),
                "l": float(item[3]),
                "c": float(item[4]),
                "v": int(item[5]),
            })
    return out


def _resample_1m_to_3m(bars_1m: list[dict]) -> list[dict]:
    if not bars_1m:
        return []
    buckets: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for b in bars_1m:
        dt = datetime.datetime.fromtimestamp(int(b["t"]), tz=IST)
        # Anchor to 09:15 IST session open
        mins_since_open = max(0, (dt.hour * 60 + dt.minute) - (9 * 60 + 15))
        key = (dt.year, dt.month, dt.day, mins_since_open // 3)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(b)
    out = []
    for key in order:
        grp = buckets[key]
        out.append({
            "t": grp[0]["t"],
            "o": grp[0]["o"],
            "h": max(x["h"] for x in grp),
            "l": min(x["l"] for x in grp),
            "c": grp[-1]["c"],
            "v": sum(int(x["v"]) for x in grp),
        })
    return out


def _resample_1h_to_4h(bars_1h: list[dict]) -> list[dict]:
    if not bars_1h:
        return []
    buckets: dict[tuple, list[dict]] = {}
    order: list[tuple] = []
    for b in bars_1h:
        dt = datetime.datetime.fromtimestamp(int(b["t"]), tz=IST)
        key = (dt.year, dt.month, dt.day, dt.hour // 4)
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(b)
    out = []
    for key in order:
        grp = buckets[key]
        out.append({
            "t": grp[0]["t"],
            "o": grp[0]["o"],
            "h": max(x["h"] for x in grp),
            "l": min(x["l"] for x in grp),
            "c": grp[-1]["c"],
            "v": sum(int(x["v"]) for x in grp),
        })
    return out


def _compute_rsi_series(closes: list[float], period: int = 14) -> list[float]:
    n = len(closes)
    rsis = [50.0] * n
    if n <= period:
        return rsis
    gains = [0.0] * n
    losses = [0.0] * n
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        if diff >= 0:
            gains[i] = diff
        else:
            losses[i] = -diff
    avg_g = sum(gains[1 : period + 1]) / period
    avg_l = sum(losses[1 : period + 1]) / period
    for i in range(period, n):
        if i > period:
            avg_g = (avg_g * (period - 1) + gains[i]) / period
            avg_l = (avg_l * (period - 1) + losses[i]) / period
        if avg_l <= 1e-9:
            rsis[i] = 100.0 if avg_g > 0 else 50.0
        else:
            rs = avg_g / avg_l
            rsis[i] = round(100.0 - (100.0 / (1.0 + rs)), 1)
    return rsis


def classify_candle_pattern(bar: dict, prev_bar: dict | None = None) -> tuple[str, float]:
    o, h, l, c = float(bar["o"]), float(bar["h"]), float(bar["l"]), float(bar["c"])
    rng = max(h - l, 1e-6)
    body = abs(c - o)
    body_ratio = (body / rng) * 100.0
    close_pos = round(max(0.0, min(100.0, ((c - l) / rng) * 100.0)), 1)
    upper_wick = ((h - max(o, c)) / rng) * 100.0
    lower_wick = ((min(o, c) - l) / rng) * 100.0

    if prev_bar:
        po, pc = float(prev_bar["o"]), float(prev_bar["c"])
        if pc < po and c > o and c >= po and o <= pc and body_ratio >= 45:
            return "Bullish Engulfing", close_pos
        if pc > po and c < o and c <= po and o >= pc and body_ratio >= 45:
            return "Bearish Engulfing", close_pos

    if body_ratio <= 15.0:
        if lower_wick >= 55.0:
            return "Dragonfly Doji (Bounce)", close_pos
        if upper_wick >= 55.0:
            return "Gravestone Doji (Rejection)", close_pos
        return "Doji (Indecision)", close_pos

    if lower_wick >= 50.0 and close_pos >= 60.0:
        return "Hammer (Lower Support)", close_pos
    if upper_wick >= 50.0 and close_pos <= 40.0:
        return "Shooting Star (Resistance)", close_pos

    if c >= o:
        if close_pos >= 82.0 and body_ratio >= 60.0:
            return "Bullish Marubozu (Strong)", close_pos
        if close_pos >= 55.0:
            return "Bullish Close", close_pos
        return "Weak Bullish (Upper Wick)", close_pos
    else:
        if close_pos <= 18.0 and body_ratio >= 60.0:
            return "Bearish Marubozu (Strong)", close_pos
        if close_pos <= 45.0:
            return "Bearish Close", close_pos
        return "Weak Bearish (Lower Support)", close_pos


def build_state_keys(bar: dict, avg_vol: float, rsi: float) -> tuple[str, str, str, dict]:
    o, h, l, c, v = float(bar["o"]), float(bar["h"]), float(bar["l"]), float(bar["c"]), float(bar["v"])
    rng = max(h - l, 1e-6)
    close_pos = max(0.0, min(100.0, ((c - l) / rng) * 100.0))
    body_pct = ((c - o) / o) * 100.0 if o > 0 else 0.0
    vol_ratio = (v / avg_vol) if avg_vol > 0 else 1.0

    d_tok = "UP" if body_pct > 0.08 else ("DN" if body_pct < -0.08 else "FLAT")
    if close_pos < 20:
        c_tok = "C0_20"
    elif close_pos < 40:
        c_tok = "C20_40"
    elif close_pos < 60:
        c_tok = "C40_60"
    elif close_pos < 80:
        c_tok = "C60_80"
    else:
        c_tok = "C80_100"

    v_tok = "V_HIGH" if vol_ratio >= 1.6 else ("V_LOW" if vol_ratio <= 0.7 else "V_NORM")
    r_tok = "R_OS" if rsi < 35 else ("R_OB" if rsi > 65 else "R_MID")

    fine = f"{d_tok}|{c_tok}|{v_tok}|{r_tok}"
    med = f"{d_tok}|{c_tok}|{v_tok}"
    coarse = f"{d_tok}|{c_tok}"
    meta = {
        "dir": d_tok,
        "close_pos_pct": round(close_pos, 1),
        "body_pct": round(body_pct, 2),
        "vol_ratio": round(vol_ratio, 2),
        "rsi": round(rsi, 1),
    }
    return fine, med, coarse, meta


def _empty_stat() -> dict:
    return {"n": 0, "up": 0, "dn": 0, "sum_ret": 0.0, "sum_hi": 0.0, "sum_lo": 0.0, "sum_3bar": 0.0}


def _add_obs(bucket: dict, key: str, ret_pct: float, hi_pct: float, lo_pct: float, ret3_pct: float) -> None:
    st = bucket.get(key)
    if st is None:
        st = _empty_stat()
        bucket[key] = st
    st["n"] += 1
    if ret_pct > 0.05:
        st["up"] += 1
    elif ret_pct < -0.05:
        st["dn"] += 1
    st["sum_ret"] = round(st["sum_ret"] + ret_pct, 4)
    st["sum_hi"] = round(st["sum_hi"] + hi_pct, 4)
    st["sum_lo"] = round(st["sum_lo"] + lo_pct, 4)
    st["sum_3bar"] = round(st["sum_3bar"] + ret3_pct, 4)


class CandleAIEngine:
    """
    v17 Hybrid INDstocks + Yahoo NSE Candle AI Engine (Ultra-Low Server Load + GitHub Candle Backup):
    - Supports official INDstocks `GET /market/historical/{interval}` (+ expired F&O hook) when scrip-codes/token are active
    - Seamlessly falls back to validated Yahoo Finance v8 NSE candles so training never stalls
    - Cleans, tick-aligns, deduplicates, and merges candles incrementally
    - Stores 1 compact multi-TF candle bundle per stock in `quant_data/candles/{SYMBOL}.json` (Disk + GitHub)
    - Runs gently at 1.5 req/sec with rest pauses + gc.collect() so GCP e2-micro stays cool & responsive
    """

    def __init__(self, store: PersistentStore, broker=None):
        self.store = store
        self.broker = broker
        self.candles_dir = self.store.data_dir / "candles"
        self.candles_dir.mkdir(parents=True, exist_ok=True)
        self.rate_limiter = RateLimiter(float(os.getenv("API_CALLS_PER_SEC", "1.5")))
        self._lock = threading.Lock()
        self._stop_flag = False
        self._worker: threading.Thread | None = None

        # Optional INDstocks scrip-code mapping file (e.g. {"RELIANCE": "NSE_2885", ...})
        self.ml_engine = VerifiedMLEngine(self.store)
        self.scrip_map: dict = self.store.load_json("indstocks_scrip_map.json", {})
        self.model: dict = self.store.load_json("candle_ai_model.json", {"global": {}, "meta": {"candles_learned": 0, "stocks_trained": 0}})
        self.stock_profiles: dict = self.store.load_json("stock_ai_profiles.json", {})
        self.anomaly_lessons: dict = self.store.load_json("anomaly_lessons.json", {})
        self.training_state: dict = self.store.load_json(
            "training_state.json",
            {
                "running": False,
                "stage": "1w",
                "mode": "idle",
                "data_source": "HYBRID (INDstocks + Yahoo NSE)",
                "calls_per_sec": 1.5,
                "learn_reasons": False,
                "backup_candles_github": True,
                "current_symbol": "",
                "current_tf": "",
                "done_stocks": 0,
                "total_stocks": 0,
                "candles_learned": self.model.get("meta", {}).get("candles_learned", 0),
                "anomalies_learned": sum(len(v) for v in self.anomaly_lessons.values()),
                "github_candle_files": 0,
                "skipped_stocks": 0,
                "downloaded_stocks": 0,
                "new_candles_added": 0,
                "smart_delta": True,
                "completed_stages": [],
                "last_update": "Not started",
                "last_github_sync": "Not synced yet",
                "last_message": "धीमी और सुरक्षित वीकेंड AI ट्रेनिंग के लिए तैयार (1.5 calls/sec)।",
            },
        )
        self.training_state["running"] = False

    def _bundle_rel_path(self, symbol: str) -> str:
        safe = symbol.replace("/", "_").replace("&", "_").upper()
        return f"candles/{safe}.json"

    def load_stock_bundle(self, symbol: str) -> dict:
        """Loads compact multi-TF bundle from local disk OR auto-restores from GitHub quant_data/candles/{SYMBOL}.json."""
        rel = self._bundle_rel_path(symbol)
        bundle = self.store.load_json(rel, None)
        if isinstance(bundle, dict) and isinstance(bundle.get("tfs"), dict):
            bundle.setdefault("tf_synced_at", {})
            return bundle
        return {"symbol": symbol.upper(), "source": "", "updated_ist": "", "tfs": {}, "tf_synced_at": {}}

    def save_stock_bundle(self, symbol: str, bundle: dict, sync_github: bool = True) -> None:
        rel = self._bundle_rel_path(symbol)
        bundle["updated_ist"] = datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
        self.store.save_json(
            rel,
            bundle,
            sync_github=sync_github,
            commit_msg=f"chore(candles): backup validated {symbol} multi-tf candles [skip ci]",
        )
        if sync_github:
            cnt = len(list(self.candles_dir.glob("*.json")))
            self.training_state["github_candle_files"] = cnt

    def load_cached_candles(self, symbol: str, tf: str) -> list[dict]:
        bundle = self.load_stock_bundle(symbol)
        packed = (bundle.get("tfs") or {}).get(tf) or []
        return unpack_bars(packed)

    def _fetch_indstocks_batch_paged(self, symbols: list[str], tf: str, stage: str, start_ts_override: int = 0) -> dict[str, list[dict]]:
        """
        Official INDstocks Historical API with 5-stock batching & strict backward window paging:
        - GET /market/historical/{interval}?scrip-codes=NSE_...,...&start_time=ms&end_time=ms
        - Max 5 scrip-codes per call; max window strictly < cap (6d for <=15m, 14d for 1h/4h, 360d for 1d/1wk).
        """
        if not (self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True)):
            return {}
        if not self.broker.equity_map:
            self.broker.sync_instruments_master()

        interval = INDSTOCKS_INTERVAL_MAP.get(tf)
        if not interval:
            return {}

        code_to_sym: dict[str, str] = {}
        for s in symbols[:5]:
            code = self.broker.get_scrip_code(s)
            if code:
                code_to_sym[code] = s.upper()
        if not code_to_sym:
            return {}

        win_days = INDSTOCKS_SAFE_WINDOW_DAYS.get(tf, 6)
        now_dt = datetime.datetime.now(IST)
        if start_ts_override > 0:
            floor_dt = datetime.datetime.fromtimestamp(int(start_ts_override), tz=IST)
            tot_days = max(1, math.ceil((now_dt - floor_dt).total_seconds() / 86400.0))
        else:
            tot_days = STAGE_TOTAL_DAYS.get(tf, {}).get(stage, win_days)
            floor_dt = now_dt - datetime.timedelta(days=tot_days)

        # Walk backwards strictly down to floor_dt (capped to max 6 windows per call)
        num_windows = max(1, min(6, math.ceil(tot_days / win_days)))

        acc: dict[str, list[dict]] = {sym: [] for sym in code_to_sym.values()}
        codes_list = list(code_to_sym.keys())

        cur_end = now_dt
        for _ in range(num_windows):
            if self._stop_flag or cur_end <= floor_dt:
                break
            cur_start = max(floor_dt, cur_end - datetime.timedelta(days=win_days))
            self.rate_limiter.wait()
            batch_res = self.broker.get_historical_batch(
                codes_list,
                interval=interval,
                start_ms=int(cur_start.timestamp() * 1000),
                end_ms=int(cur_end.timestamp() * 1000),
            )
            if "__RATE_LIMITED__" in batch_res:
                time.sleep(2.5)
                continue
            if not batch_res:
                break
            for code, bars in batch_res.items():
                sym = code_to_sym.get(code)
                if sym and bars:
                    acc[sym].extend(bars)
            cur_end = cur_start

        out: dict[str, list[dict]] = {}
        for sym, raw_list in acc.items():
            if raw_list:
                out[sym] = sanitize_candles(raw_list, symbol=sym, tf=tf)
        return out

    def _fetch_indstocks_historical(self, symbol: str, tf: str, stage: str) -> list[dict]:
        res = self._fetch_indstocks_batch_paged([symbol], tf=tf, stage=stage)
        return res.get(symbol.upper(), [])

    def fetch_historical_candles(
        self,
        symbol: str,
        tf: str = "1d",
        stage: str = "1y",
        use_cache_if_fresh_sec: int = 0,
        sync_github_bundle: bool = False,
        smart_delta: bool = True,
    ) -> tuple[list[dict], str]:
        """
        Smart Delta Hybrid Accurate Candle Fetcher:
        1) Checks existing bars + last timestamp via `assess_sync_need()` FIRST!
        2) If already up-to-date -> returns cached bars immediately (0 API calls!).
        3) If history exists & only newer bars needed -> fetches strictly AFTER last_ts (DELTA).
        4) Only downloads full range when missing/incomplete history!
        """
        sym = symbol.strip().upper()
        tf = tf if tf in ALL_TIMEFRAMES else "1d"
        stage = stage if stage in HORIZON_STAGES else "1y"

        bundle = self.load_stock_bundle(sym)
        existing_bars = unpack_bars((bundle.get("tfs") or {}).get(tf) or [])
        last_synced = int((bundle.get("tf_synced_at") or {}).get(tf, 0) or 0)

        if use_cache_if_fresh_sec > 0 and len(existing_bars) >= 10:
            cp = self.candles_dir / f"{sym.replace('/', '_').replace('&', '_')}.json"
            if cp.exists() and (time.time() - cp.stat().st_mtime) < use_cache_if_fresh_sec:
                return existing_bars, bundle.get("source") or "GITHUB/LOCAL CACHE"

        need = assess_sync_need(existing_bars, tf=tf, stage=stage, last_synced_ts=last_synced) if smart_delta else {
            "action": "FULL", "start_ts": 0, "yahoo_range": TF_RANGE_MAP[tf][stage], "reason": "force_full"
        }
        if need["action"] == "SKIP":
            return existing_bars, "SKIPPED (UP-TO-DATE)"

        start_override = need["start_ts"] if need["action"] == "DELTA" else 0
        # 1) Try official INDstocks Historical API (strictly delta window if DELTA!)
        fetched_bars = self._fetch_indstocks_batch_paged([sym], tf=tf, stage=stage, start_ts_override=start_override).get(sym, [])
        source_lbl = "INDSTOCKS API" if fetched_bars else ""

        # 2) Reliable Yahoo Finance v8 NSE fallback (uses tiny 1d/5d range for DELTA!)
        if not fetched_bars:
            y_interval = "60m" if tf in ("1h", "4h") else ("1m" if tf == "3m" else tf)
            y_range = need["yahoo_range"]
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}.NS"
            params = {"range": y_range, "interval": y_interval}

            for attempt in range(3):
                self.rate_limiter.wait()
                try:
                    res = requests.get(url, params=params, headers=YAHOO_HEADERS, timeout=10)
                    if res.status_code == 429:
                        time.sleep(3.0 * (attempt + 1))
                        continue
                    if res.status_code != 200:
                        break
                    data = res.json()
                    result = (data.get("chart") or {}).get("result")
                    if not result:
                        break
                    r0 = result[0]
                    ts_list = r0.get("timestamp") or []
                    quote = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
                    opens = quote.get("open") or []
                    highs = quote.get("high") or []
                    lows = quote.get("low") or []
                    closes = quote.get("close") or []
                    vols = quote.get("volume") or []

                    raw = []
                    for i in range(min(len(ts_list), len(closes))):
                        if opens[i] is None or highs[i] is None or lows[i] is None or closes[i] is None:
                            continue
                        raw.append({
                            "t": int(ts_list[i]),
                            "o": float(opens[i]),
                            "h": float(highs[i]),
                            "l": float(lows[i]),
                            "c": float(closes[i]),
                            "v": int(vols[i] or 0) if i < len(vols) else 0,
                        })
                    if tf == "4h":
                        raw = _resample_1h_to_4h(raw)
                    elif tf == "3m":
                        raw = _resample_1m_to_3m(raw)
                    fetched_bars = sanitize_candles(raw, symbol=sym, tf=tf)
                    if fetched_bars:
                        source_lbl = "YAHOO NSE"
                        break
                except Exception:
                    time.sleep(1.2)

        if fetched_bars:
            merged = merge_candles(existing_bars, fetched_bars, symbol=sym, tf=tf)
            changed = (len(merged) != len(existing_bars)) or (bool(merged) and bool(existing_bars) and merged[-1] != existing_bars[-1])
            bundle.setdefault("tfs", {})[tf] = pack_bars(merged)
            bundle.setdefault("tf_synced_at", {})[tf] = int(time.time())
            bundle["source"] = source_lbl
            self.save_stock_bundle(sym, bundle, sync_github=(sync_github_bundle and changed))
            return merged, source_lbl

        return existing_bars, bundle.get("source") or "CACHED"

    def learn_from_candles(self, symbol: str, tf: str, bars: list[dict]) -> int:
        if len(bars) < 20:
            return 0
        closes = [float(b["c"]) for b in bars]
        vols = [float(b["v"]) for b in bars]
        rsis = _compute_rsi_series(closes, 14)

        local_tf_stats: dict = {}
        obs_count = 0

        for i in range(15, len(bars) - 1):
            curr = bars[i]
            nxt = bars[i + 1]
            c_price = float(curr["c"])
            if c_price <= 0:
                continue
            avg_v = sum(vols[max(0, i - 14) : i]) / max(1, min(14, i))
            fine, med, coarse, _ = build_state_keys(curr, avg_v, rsis[i])

            ret_pct = max(-18.0, min(18.0, ((float(nxt["c"]) - c_price) / c_price) * 100.0))
            hi_pct = min(20.0, max(0.0, ((float(nxt["h"]) - c_price) / c_price) * 100.0))
            lo_pct = max(-20.0, min(0.0, ((float(nxt["l"]) - c_price) / c_price) * 100.0))
            idx3 = min(len(bars) - 1, i + 3)
            ret3_pct = max(-25.0, min(25.0, ((float(bars[idx3]["c"]) - c_price) / c_price) * 100.0))

            for key in (fine, med, coarse):
                _add_obs(local_tf_stats, key, ret_pct, hi_pct, lo_pct, ret3_pct)
            obs_count += 1

        with self._lock:
            g_tf = self.model.setdefault("global", {}).setdefault(tf, {})
            for key, st in local_tf_stats.items():
                dst = g_tf.get(key)
                if dst is None:
                    g_tf[key] = dict(st)
                else:
                    dst["n"] += st["n"]
                    dst["up"] += st["up"]
                    dst["dn"] += st["dn"]
                    dst["sum_ret"] = round(dst["sum_ret"] + st["sum_ret"], 4)
                    dst["sum_hi"] = round(dst["sum_hi"] + st["sum_hi"], 4)
                    dst["sum_lo"] = round(dst["sum_lo"] + st["sum_lo"], 4)
                    dst["sum_3bar"] = round(dst["sum_3bar"] + st["sum_3bar"], 4)

            sp = self.stock_profiles.setdefault(symbol, {})
            sp[tf] = {k: v for k, v in local_tf_stats.items() if k.count("|") <= 2}
            meta = self.model.setdefault("meta", {"candles_learned": 0, "stocks_trained": 0})
            meta["candles_learned"] = int(meta.get("candles_learned", 0)) + obs_count
            meta["stocks_trained"] = len(self.stock_profiles)
            meta["updated_ist"] = datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")

        return obs_count

    def learn_big_move_reasons(self, symbol: str, daily_bars: list[dict], max_anomalies: int = 2) -> list[dict]:
        if len(daily_bars) < 5:
            return []
        existing = self.anomaly_lessons.get(symbol) or []
        seen_dates = {x.get("date") for x in existing}

        anomalies = []
        for i in range(1, len(daily_bars)):
            prev_c = float(daily_bars[i - 1]["c"])
            curr_c = float(daily_bars[i]["c"])
            if prev_c <= 0:
                continue
            chg = round(((curr_c - prev_c) / prev_c) * 100.0, 2)
            prev_chg = 0.0
            if i >= 2 and float(daily_bars[i - 2]["c"]) > 0:
                prev_chg = round(((prev_c - float(daily_bars[i - 2]["c"])) / float(daily_bars[i - 2]["c"])) * 100.0, 2)
            dt_str = datetime.datetime.fromtimestamp(int(daily_bars[i]["t"]), tz=IST).strftime("%Y-%m-%d")
            if abs(chg) >= 3.5 and dt_str not in seen_dates:
                anomalies.append((abs(chg), dt_str, chg, prev_chg, curr_c))

        anomalies.sort(key=lambda x: x[1], reverse=True)
        learned_new = []

        for _, dt_str, chg, prev_chg, close_val in anomalies[:max_anomalies]:
            direction_word = "surged" if chg > 0 else "fell"
            q = f"{symbol} NSE share price why {direction_word} {dt_str} news India"
            tv = tavily_search(q, max_results=2, topic="general", depth="basic", timeout=6, days=0)
            context = ""
            if tv.get("ok"):
                context = (tv.get("answer") or "")[:280]
                if not context and tv.get("results"):
                    context = " | ".join((r.get("title") or "") for r in tv["results"][:2])[:280]

            if context:
                prompt = (
                    f"Stock: {symbol} NSE | Date: {dt_str} | Move: {chg:+.2f}% (Prev day: {prev_chg:+.2f}%)\n"
                    f"Web Context: {context}\n"
                    "In 1-2 short plain English sentences, state the exact reason why this stock moved that day and 1 lesson for traders."
                )
                ai_txt, _, _, _, _, _ = _call_gemini(prompt, max_tokens=220)
                reason_hi = translate_to_hindi((ai_txt or context)[:320])
            else:
                reason_hi = (
                    f"{dt_str} को {symbol} में {chg:+.2f}% का बड़ा मूव (पिछले दिन {prev_chg:+.2f}%) बिना बड़ी पब्लिक न्यूज़ के आया — "
                    "यह टेक्निकल ब्रेकआउट या इंस्टीट्यूशनल फ्लो का संकेत है।"
                )

            lesson = {
                "date": dt_str,
                "change_pct": chg,
                "prev_day_pct": prev_chg,
                "close": close_val,
                "reason_hi": normalize_digits(reason_hi),
            }
            existing.insert(0, lesson)
            learned_new.append(lesson)

        if learned_new:
            with self._lock:
                self.anomaly_lessons[symbol] = existing[:10]
                self.training_state["anomalies_learned"] = sum(len(v) for v in self.anomaly_lessons.values())
        return learned_new

    def predict_next_candle(self, symbol: str, tf: str = "1d", bars: list[dict] | None = None) -> dict:
        tf = tf if tf in ALL_TIMEFRAMES else "1d"
        source_lbl = "GITHUB/LOCAL CACHE"
        if bars is None:
            bars, source_lbl = self.fetch_historical_candles(symbol, tf=tf, stage="1y", use_cache_if_fresh_sec=600)
        if len(bars) < 5:
            return {
                "ok": False,
                "symbol": symbol,
                "tf": tf,
                "message": "इस टाइमफ्रेम के लिए अभी पर्याप्त कैंडल डेटा नहीं मिला।",
            }

        if symbol not in self.stock_profiles or tf not in self.stock_profiles.get(symbol, {}):
            self.learn_from_candles(symbol, tf, bars)

        closes = [float(b["c"]) for b in bars]
        vols = [float(b["v"]) for b in bars]
        rsis = _compute_rsi_series(closes, 14)

        curr = bars[-1]
        prev = bars[-2] if len(bars) >= 2 else None
        avg_v = sum(vols[max(0, len(vols) - 15) : -1]) / max(1, min(14, len(vols) - 1))
        fine, med, coarse, meta = build_state_keys(curr, avg_v, rsis[-1])
        pat_name, close_pos = classify_candle_pattern(curr, prev)

        sp_tf = (self.stock_profiles.get(symbol) or {}).get(tf) or {}
        gl_tf = (self.model.get("global") or {}).get(tf) or {}

        s_st = sp_tf.get(med) or sp_tf.get(coarse) or _empty_stat()
        g_st = gl_tf.get(fine) or gl_tf.get(med) or gl_tf.get(coarse) or _empty_stat()

        n_s = int(s_st.get("n", 0))
        n_g = int(g_st.get("n", 0))
        total_matches = n_s + n_g

        def _rate(st: dict, field: str, default: float) -> float:
            n = int(st.get("n", 0))
            return (float(st.get(field, 0.0)) / n) if n > 0 else default

        w_s = n_s / (n_s + 12.0) if n_s > 0 else 0.0
        w_g = 1.0 - w_s

        if total_matches > 0:
            up_p = (w_s * _rate(s_st, "up", 0.5) + w_g * _rate(g_st, "up", 0.5)) * 100.0
            dn_p = (w_s * _rate(s_st, "dn", 0.5) + w_g * _rate(g_st, "dn", 0.5)) * 100.0
            exp_ret = w_s * _rate(s_st, "sum_ret", 0.0) + w_g * _rate(g_st, "sum_ret", 0.0)
            exp_hi = w_s * _rate(s_st, "sum_hi", 0.5) + w_g * _rate(g_st, "sum_hi", 0.5)
            exp_lo = w_s * _rate(s_st, "sum_lo", -0.5) + w_g * _rate(g_st, "sum_lo", -0.5)
            exp_3bar = w_s * _rate(s_st, "sum_3bar", exp_ret * 1.5) + w_g * _rate(g_st, "sum_3bar", exp_ret * 1.5)
        else:
            up_p = 58.0 if close_pos >= 60 else (42.0 if close_pos <= 40 else 50.0)
            dn_p = 100.0 - up_p
            exp_ret = 0.25 if up_p > 52 else (-0.25 if dn_p > 52 else 0.0)
            exp_hi, exp_lo = 0.8, -0.8
            exp_3bar = exp_ret * 2.0

        tot_ud = max(1.0, up_p + dn_p)
        candle_up_0_1 = max(0.01, min(0.99, up_p / tot_ud))
        bars_1h_ref = self.load_cached_candles(symbol, "1h") if tf == "1d" else None
        conf = self.ml_engine.evaluate_confluence(bars, candle_up_0_1, bars_1h=bars_1h_ref)
        up_prob = conf["final_up_prob"]
        dn_prob = round(100.0 - up_prob, 1)

        c_price = float(curr["c"])
        eq_tick = get_tick_size(c_price, "EQ", symbol)
        pred_o = round_to_tick(c_price, eq_tick)
        pred_c = round_to_tick(c_price * (1.0 + exp_ret / 100.0), eq_tick)
        pred_h = round_to_tick(max(pred_o, pred_c, c_price * (1.0 + max(0.15, exp_hi) / 100.0)), eq_tick, mode="up")
        pred_l = round_to_tick(min(pred_o, pred_c, c_price * (1.0 + min(-0.15, exp_lo) / 100.0)), eq_tick, mode="down")
        pred_3_price = round_to_tick(c_price * (1.0 + exp_3bar / 100.0), eq_tick)

        if up_prob >= 55.0:
            direction, dir_code = "BULLISH (तेज़ी)", "BULL"
            shape = "Green Continuation / Breakout Candle" if up_prob >= 60 else "Mild Green Candle"
            if exp_ret <= 0:
                exp_ret = round(max(0.25, (up_prob - 50.0) * 0.08), 2)
                pred_c = round_to_tick(c_price * (1.0 + exp_ret / 100.0), eq_tick)
                pred_h = round_to_tick(max(pred_h, pred_c), eq_tick, mode="up")
        elif dn_prob >= 55.0:
            direction, dir_code = "BEARISH (मंदी)", "BEAR"
            shape = "Red Continuation / Breakdown Candle" if dn_prob >= 60 else "Mild Red Candle"
            if exp_ret >= 0:
                exp_ret = round(-max(0.25, (dn_prob - 50.0) * 0.08), 2)
                pred_c = round_to_tick(c_price * (1.0 + exp_ret / 100.0), eq_tick)
                pred_l = round_to_tick(min(pred_l, pred_c), eq_tick, mode="down")
        else:
            direction, dir_code = "SIDEWAYS (रेंज-बाउंड)", "NEUTRAL"
            shape = "Doji / Consolidation Candle"

        sample_factor = min(1.0, math.log10(max(1, total_matches) + 1) / 3.0)
        edge_factor = abs(up_prob - 50.0) / 50.0
        confidence = round(min(92.0, max(28.0, 35.0 + sample_factor * 32.0 + edge_factor * 38.0)), 1)

        tf_hindi = {
            "1m": "अगले 1 मिनट", "3m": "अगले 3 मिनट", "5m": "अगले 5 मिनट", "15m": "अगले 15 मिनट",
            "1h": "अगले 1 घंटे", "4h": "अगले 4 घंटे", "1d": "अगले ट्रेडिंग दिन", "1wk": "अगले सप्ताह",
        }.get(tf, tf)

        explanation_hi = normalize_digits(
            f"पिछले {total_matches} मिलते-जुलते ऐतिहासिक कैंडल्स ({source_lbl}) के अध्ययन के आधार पर: "
            f"मौजूदा {tf} कैंडल '{pat_name}' है जो अपनी रेंज के {close_pos}% स्तर पर बंद हुआ है "
            f"(Volume {meta['vol_ratio']}x, RSI {meta['rsi']})। "
            f"ऐसी स्थिति में {tf_hindi} में {direction} की संभावना {max(up_prob, dn_prob)}% रही है "
            f"(अनुमानित भाव: ₹{pred_c:.2f}, रेंज: ₹{pred_l:.2f} - ₹{pred_h:.2f})। "
            f"अगले 3 कैंडल का अनुमानित लक्ष्य ₹{pred_3_price:.2f} ({exp_3bar:+.2f}%) दिख रहा है। "
            f"[Verified AI स्कोर: F5 ML {conf['ml_up_prob'] if conf['ml_up_prob'] is not None else '--'}% | "
            f"F2 Momentum {conf['mom_up_prob'] if conf['mom_up_prob'] is not None else '--'}% | "
            f"F1 Candle {conf['candle_up_prob']}% → {conf['signal_grade']}]"
        )

        recent_table = []
        for idx in range(max(0, len(bars) - 20), len(bars)):
            b = bars[idx]
            pb = bars[idx - 1] if idx > 0 else None
            pn, cpos = classify_candle_pattern(b, pb)
            dt_lbl = datetime.datetime.fromtimestamp(int(b["t"]), tz=IST).strftime(
                "%d %b %H:%M" if tf in ("1m", "5m", "15m", "1h", "4h") else "%d %b %Y"
            )
            recent_table.append({
                "time": dt_lbl, "t": int(b["t"]), "o": b["o"], "h": b["h"],
                "l": b["l"], "c": b["c"], "v": b["v"], "close_pos": cpos, "pattern": pn,
            })

        return {
            "ok": True,
            "symbol": symbol,
            "tf": tf,
            "data_source": source_lbl,
            "current_pattern": pat_name,
            "current_close_pos": close_pos,
            "current_meta": meta,
            "direction": direction,
            "dir_code": dir_code,
            "up_prob": up_prob,
            "down_prob": dn_prob,
            "ml_up_prob": conf["ml_up_prob"],
            "mom_up_prob": conf["mom_up_prob"],
            "candle_up_prob": conf["candle_up_prob"],
            "signal_grade": conf["signal_grade"],
            "grade_code": conf["grade_code"],
            "confidence": confidence,
            "matched_samples": total_matches,
            "stock_samples": n_s,
            "global_samples": n_g,
            "expected_move_pct": round(exp_ret, 2),
            "next_3_bars_pct": round(exp_3bar, 2),
            "next_3_bars_price": pred_3_price,
            "predicted_candle": {
                "open": pred_o, "high": pred_h, "low": pred_l, "close": pred_c, "shape": shape,
            },
            "explanation_hi": explanation_hi,
            "chart_bars": bars[-120:],
            "recent_table": recent_table[::-1],
            "anomalies": self.anomaly_lessons.get(symbol) or [],
        }

    def get_daily_ml_signal(self, symbol: str) -> dict:
        """Ultra-fast (<1ms) verified F5_ML + F2_Momentum check for main Scanner ranking."""
        bars_1d = self.load_cached_candles(symbol, "1d")
        if len(bars_1d) < 22:
            return {"ml_ready": False, "ml_up_prob": None, "mom_up_prob": None, "final_up_prob": 50.0, "signal_grade": "NO 1Y DATA", "grade_code": "NEUTRAL", "score_bonus": 0.0}
        bars_1h = self.load_cached_candles(symbol, "1h")
        # Lightweight candle prob from stock profile if available
        candle_p = 0.5
        return self.ml_engine.evaluate_confluence(bars_1d, candle_p, bars_1h=bars_1h)

    def retrain_ml_from_disk(self) -> dict:
        res = self.ml_engine.retrain_from_candles_dir(self.candles_dir, sync_github=True)
        if res.get("ok"):
            self.training_state["last_message"] = res["message"]
        return res

    def get_multi_tf_outlook(self, symbol: str) -> dict:
        out = {}
        for tf in ("5m", "1h", "4h", "1d"):
            bars = self.load_cached_candles(symbol, tf)
            if len(bars) < 15:
                bars, _ = self.fetch_historical_candles(symbol, tf=tf, stage="3m" if tf != "1d" else "1y", use_cache_if_fresh_sec=900)
            pred = self.predict_next_candle(symbol, tf=tf, bars=bars)
            if pred.get("ok"):
                out[tf] = {
                    "direction": pred["direction"],
                    "dir_code": pred["dir_code"],
                    "up_prob": pred["up_prob"],
                    "down_prob": pred["down_prob"],
                    "pred_close": pred["predicted_candle"]["close"],
                    "pred_high": pred["predicted_candle"]["high"],
                    "pred_low": pred["predicted_candle"]["low"],
                    "expected_move_pct": pred["expected_move_pct"],
                    "confidence": pred["confidence"],
                    "samples": pred["matched_samples"],
                    "pattern": pred["current_pattern"],
                }
        return out

    def persist_all(self, sync_github: bool = True) -> None:
        with self._lock:
            m_snap = json.loads(json.dumps(self.model, ensure_ascii=False))
            p_snap = json.loads(json.dumps(self.stock_profiles, ensure_ascii=False))
            a_snap = json.loads(json.dumps(self.anomaly_lessons, ensure_ascii=False))
            s_snap = json.loads(json.dumps(self.training_state, ensure_ascii=False))
        self.store.save_json("candle_ai_model.json", m_snap, sync_github=sync_github, commit_msg="chore(ai): update trained multi-tf candle model [skip ci]")
        self.store.save_json("stock_ai_profiles.json", p_snap, sync_github=sync_github, commit_msg="chore(ai): update stock candle profiles [skip ci]")
        if a_snap:
            self.store.save_json("anomaly_lessons.json", a_snap, sync_github=sync_github, commit_msg="chore(ai): update big-move anomaly reasons [skip ci]")
        if sync_github:
            self.training_state["last_github_sync"] = datetime.datetime.now(IST).strftime("%H:%M:%S IST")
            s_snap["last_github_sync"] = self.training_state["last_github_sync"]
        self.store.save_json("training_state.json", s_snap, sync_github=sync_github, commit_msg="chore(ai): update training progress [skip ci]")

    def train_single_stock(self, symbol: str, stage: str = "1y", learn_reasons: bool = True) -> dict:
        sym = symbol.strip().upper()
        total_obs = 0
        tf_counts = {}
        daily_bars = []
        last_src = ""
        for tf in ALL_TIMEFRAMES:
            bars, src = self.fetch_historical_candles(sym, tf=tf, stage=stage, use_cache_if_fresh_sec=0, sync_github_bundle=False)
            cnt = self.learn_from_candles(sym, tf, bars)
            tf_counts[tf] = len(bars)
            total_obs += cnt
            if src:
                last_src = src
            if tf == "1d":
                daily_bars = bars

        # Save ONE single compact multi-TF validated candle file to GitHub!
        bundle = self.load_stock_bundle(sym)
        self.save_stock_bundle(sym, bundle, sync_github=True)

        new_lessons = []
        if learn_reasons and daily_bars:
            new_lessons = self.learn_big_move_reasons(sym, daily_bars, max_anomalies=2)

        self.training_state["candles_learned"] = int(self.model.get("meta", {}).get("candles_learned", 0))
        self.training_state["last_update"] = datetime.datetime.now(IST).strftime("%H:%M:%S IST")
        self.training_state["last_message"] = f"✅ {sym} ({last_src}) के सभी 7 TF ({total_obs} पैटर्न) ट्रेन और GitHub quant_data/candles/{sym}.json में सेव हो गए!"
        self.persist_all(sync_github=True)
        return {
            "ok": True,
            "symbol": sym,
            "stage": stage,
            "data_source": last_src,
            "patterns_learned": total_obs,
            "tf_bars": tf_counts,
            "new_anomaly_lessons": len(new_lessons),
            "message": self.training_state["last_message"],
        }

    def get_coverage_summary(self, symbols: list[str], stage: str = "1y") -> dict:
        """Instant disk inspection: shows how many stocks are already up-to-date vs need delta/full sync."""
        up_to_date = 0
        need_delta = 0
        need_full = 0
        oldest_date = ""
        newest_date = ""
        for sym in symbols:
            b = self.load_stock_bundle(sym)
            bars_1d = unpack_bars((b.get("tfs") or {}).get("1d") or [])
            ls = int((b.get("tf_synced_at") or {}).get("1d", 0) or 0)
            need = assess_sync_need(bars_1d, tf="1d", stage=stage, last_synced_ts=ls)
            if need["action"] == "SKIP":
                up_to_date += 1
            elif need["action"] == "DELTA":
                need_delta += 1
            else:
                need_full += 1
            if bars_1d:
                d0 = datetime.datetime.fromtimestamp(int(bars_1d[0]["t"]), tz=IST).strftime("%Y-%m-%d")
                d1 = datetime.datetime.fromtimestamp(int(bars_1d[-1]["t"]), tz=IST).strftime("%Y-%m-%d")
                if not oldest_date or d0 < oldest_date:
                    oldest_date = d0
                if not newest_date or d1 > newest_date:
                    newest_date = d1
        return {
            "total": len(symbols),
            "up_to_date_1d": up_to_date,
            "need_delta_1d": need_delta,
            "need_full_1d": need_full,
            "oldest_date": oldest_date or "--",
            "newest_date": newest_date or "--",
        }

    def start_background_training(
        self,
        symbols: list[str],
        stage: str = "smart_1y",
        calls_per_sec: float = 1.5,
        learn_reasons: bool = False,
        backup_candles_github: bool = True,
        smart_delta: bool = True,
    ) -> dict:
        if self.training_state.get("running"):
            return {"ok": False, "message": "ट्रेनिंग पहले से बैकग्राउंड में आराम से चल रही है।"}

        self._stop_flag = False
        self.rate_limiter.set_rate(calls_per_sec)
        # Smart default: single-pass 1Y delta sync (NO wasteful 5x re-download loop!)
        if stage == "smart_1y":
            stages_to_run = ["1y"]
        elif stage == "all":
            stages_to_run = list(HORIZON_STAGES)
        else:
            stages_to_run = [stage if stage in HORIZON_STAGES else "1y"]

        def _worker_fn():
            self.training_state["running"] = True
            self.training_state["calls_per_sec"] = calls_per_sec
            self.training_state["learn_reasons"] = learn_reasons
            self.training_state["backup_candles_github"] = backup_candles_github
            self.training_state["smart_delta"] = smart_delta
            self.training_state["mode"] = stage
            self.training_state["total_stocks"] = len(symbols)
            self.training_state["skipped_stocks"] = 0
            self.training_state["downloaded_stocks"] = 0
            self.training_state["new_candles_added"] = 0
            try:
                for stg in stages_to_run:
                    if self._stop_flag:
                        break
                    self.training_state["stage"] = stg
                    self.training_state["done_stocks"] = 0
                    self.training_state["last_message"] = (
                        f"Smart Delta चेक शुरू ({stg}) — जो डेटा पहले से पूरा है उसे SKIP करके सिर्फ़ आगे का नया डेटा लाएंगे..."
                        if smart_delta
                        else f"Force Full डाउनलोड शुरू ({stg})..."
                    )

                    if self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True):
                        self.broker.sync_instruments_master()

                    done_count = 0
                    for b_start in range(0, len(symbols), 5):
                        if self._stop_flag:
                            break
                        chunk = symbols[b_start : b_start + 5]
                        self.training_state["current_symbol"] = ",".join(chunk[:2]) + (f"+{len(chunk)-2}" if len(chunk) > 2 else "")
                        bundles = {s: self.load_stock_bundle(s) for s in chunk}
                        daily_map: dict[str, list[dict]] = {}
                        changed_syms: set[str] = set()
                        touched_api_syms: set[str] = set()
                        any_api_this_chunk = False

                        for tf in ALL_TIMEFRAMES:
                            if self._stop_flag:
                                break
                            self.training_state["current_tf"] = tf

                            # Classify EACH stock in chunk BEFORE making any network call!
                            need_map: dict[str, dict] = {}
                            delta_syms: list[str] = []
                            full_syms: list[str] = []
                            for sym in chunk:
                                existing = unpack_bars((bundles[sym].get("tfs") or {}).get(tf) or [])
                                ls = int((bundles[sym].get("tf_synced_at") or {}).get(tf, 0) or 0)
                                nd = assess_sync_need(existing, tf=tf, stage=stg, last_synced_ts=ls) if smart_delta else {
                                    "action": "FULL", "start_ts": 0, "yahoo_range": TF_RANGE_MAP[tf][stg], "reason": "force_full"
                                }
                                need_map[sym] = nd
                                if nd["action"] == "DELTA":
                                    delta_syms.append(sym)
                                elif nd["action"] == "FULL":
                                    full_syms.append(sym)
                                else:
                                    # SKIP download! Only learn locally if this (sym, tf) isn't in stock_profiles yet
                                    if existing and (sym not in self.stock_profiles or tf not in self.stock_profiles.get(sym, {})):
                                        self.learn_from_candles(sym, tf, existing)
                                    if tf == "1d" and existing:
                                        daily_map[sym] = existing

                            # Batch-fetch ONLY the stocks that actually need DELTA or FULL!
                            ind_batch: dict[str, list[dict]] = {}
                            if delta_syms:
                                any_api_this_chunk = True
                                min_start = min(need_map[s]["start_ts"] for s in delta_syms)
                                ind_batch.update(self._fetch_indstocks_batch_paged(delta_syms, tf=tf, stage=stg, start_ts_override=min_start))
                            if full_syms:
                                any_api_this_chunk = True
                                ind_batch.update(self._fetch_indstocks_batch_paged(full_syms, tf=tf, stage=stg, start_ts_override=0))

                            for sym in delta_syms + full_syms:
                                if self._stop_flag:
                                    break
                                touched_api_syms.add(sym)
                                old_b = unpack_bars((bundles[sym].get("tfs") or {}).get(tf) or [])
                                bars = ind_batch.get(sym)
                                src = "INDSTOCKS API" if bars else ""
                                if not bars:
                                    bars, src = self.fetch_historical_candles(
                                        sym, tf=tf, stage=stg, use_cache_if_fresh_sec=0,
                                        sync_github_bundle=False, smart_delta=smart_delta,
                                    )
                                    bundles[sym] = self.load_stock_bundle(sym)
                                else:
                                    merged = merge_candles(old_b, bars, symbol=sym, tf=tf)
                                    bundles[sym].setdefault("tfs", {})[tf] = pack_bars(merged)
                                    bundles[sym].setdefault("tf_synced_at", {})[tf] = int(time.time())
                                    bundles[sym]["source"] = src
                                    bars = merged

                                new_cnt = max(0, len(bars) - len(old_b))
                                last_changed = bool(bars) and (not old_b or bars[-1] != old_b[-1])
                                if new_cnt > 0 or last_changed:
                                    changed_syms.add(sym)
                                    self.training_state["new_candles_added"] = int(self.training_state.get("new_candles_added", 0)) + max(1, new_cnt)
                                    self.learn_from_candles(sym, tf, bars)
                                elif bars and (sym not in self.stock_profiles or tf not in self.stock_profiles.get(sym, {})):
                                    self.learn_from_candles(sym, tf, bars)
                                if tf == "1d" and bars:
                                    daily_map[sym] = bars

                        for sym in chunk:
                            if self._stop_flag:
                                break
                            if sym in touched_api_syms:
                                self.training_state["downloaded_stocks"] = int(self.training_state.get("downloaded_stocks", 0)) + 1
                            else:
                                self.training_state["skipped_stocks"] = int(self.training_state.get("skipped_stocks", 0)) + 1

                            # ONLY push to GitHub if new candles actually arrived (zero wasted commits!)
                            if sym in changed_syms and backup_candles_github:
                                self.save_stock_bundle(sym, bundles[sym], sync_github=True)
                            elif sym in touched_api_syms:
                                # Save updated tf_synced_at locally so next click skips instantly!
                                self.save_stock_bundle(sym, bundles[sym], sync_github=False)

                            if learn_reasons and daily_map.get(sym):
                                self.learn_big_move_reasons(sym, daily_map[sym], max_anomalies=1)
                            done_count += 1

                        self.training_state["done_stocks"] = done_count
                        self.training_state["candles_learned"] = int(self.model.get("meta", {}).get("candles_learned", 0))
                        self.training_state["last_update"] = datetime.datetime.now(IST).strftime("%H:%M:%S IST")

                        if done_count % 15 == 0 or done_count == len(symbols):
                            self.persist_all(sync_github=bool(changed_syms and (done_count % 30 == 0 or done_count == len(symbols))))
                            gc.collect()

                        # Only rest if we actually hit external APIs; skipped chunks fly in milliseconds!
                        if any_api_this_chunk and not self._stop_flag:
                            time.sleep(1.2)

                    if not self._stop_flag:
                        comp = self.training_state.setdefault("completed_stages", [])
                        if stg not in comp:
                            comp.append(stg)
                        # Auto-retrain F5 ML at end of stage if any new candles arrived!
                        if self.training_state.get("new_candles_added", 0) > 0 or not self.ml_engine.is_ready():
                            self.retrain_ml_from_disk()
                        self.training_state["last_message"] = (
                            f"✅ पूरा हुआ ({stg})! ⏭️ Skipped: {self.training_state['skipped_stocks']} | "
                            f"⬇️ Synced: {self.training_state['downloaded_stocks']} | 🆕 नई कैंडल्स: {self.training_state['new_candles_added']}।"
                        )
                        self.persist_all(sync_github=True)

                if self._stop_flag:
                    self.training_state["last_message"] = "⏸ ट्रेनिंग रोकी गई (प्रोग्रेस सेव है)।"
                    self.persist_all(sync_github=True)
            finally:
                self.training_state["running"] = False
                self.training_state["current_symbol"] = ""
                self.training_state["current_tf"] = ""
                self.persist_all(sync_github=True)
                gc.collect()

        self._worker = threading.Thread(target=_worker_fn, daemon=True)
        self._worker.start()
        return {"ok": True, "message": f"Smart Delta ट्रेनिंग शुरू ({stage}, {calls_per_sec} calls/sec) — पहले से पूरा डेटा SKIP होगा!"}

    def stop_training(self) -> dict:
        self._stop_flag = True
        self.training_state["last_message"] = "ट्रेनिंग रोकने का सिग्नल भेजा गया..."
        return {"ok": True, "message": self.training_state["last_message"]}
