import csv
import datetime
import io
import os
import threading
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from ai_research import fetch_tavily_news_items, init_research_cache, quick_news_sentiment, translate_to_hindi
from candle_ai import CandleAIEngine
from persistent_store import PersistentStore
from ranking_engine import StockSignal, compute_score
from tick_size import build_valid_trade_levels, get_tick_size, round_to_tick
from token_vault import load_enc_from_github, save_text_to_github
from trainer import load_weights, train_from_journal

IST = ZoneInfo("Asia/Kolkata")

DEFAULT_UNIVERSE = [
    "RELIANCE", "TCS", "HDFCBANK", "ICICIBANK", "INFY", "SBIN", "BHARTIARTL", "ITC",
    "LT", "KOTAKBANK", "AXISBANK", "HINDUNILVR", "BAJFINANCE", "MARUTI", "SUNPHARMA",
    "TATAMOTORS", "M&M", "NTPC", "POWERGRID", "TATASTEEL", "ADANIENT", "ADANIPORTS",
    "HCLTECH", "WIPRO", "ASIANPAINT", "ULTRACEMCO", "TITAN", "BAJAJFINSV", "JSWSTEEL",
    "COALINDIA", "ONGC", "GRASIM", "INDUSINDBK", "TECHM", "DRREDDY", "CIPLA", "BPCL",
    "BRITANNIA", "EICHERMOT", "DIVISLAB", "HEROMOTOCO", "APOLLOHOSP", "TATACONSUM",
    "HINDALCO", "NESTLEIND", "SBILIFE", "HDFCLIFE", "BAJAJ-AUTO", "TRENT", "BEL",
    "HAL", "DLF", "ZOMATO", "SWIGGY", "JIOFIN", "VBL", "SIEMENS", "ABB", "INDIGO", "CHOLAFIN",
    "GAIL", "IOC", "PFC", "RECLTD", "IRCTC", "BHEL", "SAIL", "PNB", "BANKBARODA",
    "CANBK", "IDFCFIRSTB", "FEDERALBNK", "AUBANK", "BANDHANBNK", "RBLBANK", "LICHSGFIN",
    "MUTHOOTFIN", "SHRIRAMFIN", "M&MFIN", "PEL", "LUPIN", "AUROPHARMA", "BIOCON",
    "ALKEM", "TORNTPHARM", "TVSMOTOR", "ASHOKLEY", "BHARATFORG", "MOTHERSON", "BALKRISIND",
    "BOSCHLTD", "MRF", "PIDILITIND", "HAVELLS", "VOLTAS", "POLYCAB", "DIXON", "CROMPTON",
    "GODREJCP", "DABUR", "MARICO", "COLPAL", "TATAPOWER", "ADANIPOWER", "ADANIGREEN",
    "NHPC", "JSWENERGY", "NMDC", "VEDL", "NATIONALUM", "JINDALSTEL", "AMBUJACEM",
    "ACC", "SHREECEM", "DALBHARAT", "LODHA", "OBEROIRLTY", "GODREJPROP", "PRESTIGE",
    "COFORGE", "PERSISTENT", "LTIM", "MPHASIS", "KPITTECH", "TATAELXSI", "NAUKRI", "PAYTM",
    "NYKAA", "POLICYBZR", "DELHIVERY", "SUZLON", "IREDA", "RVNL", "IRFC", "MAZDOCK", "COCHINSHIP"
]

YAHOO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json",
}

NSE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.nseindia.com/option-chain",
}


def ist_now_str() -> str:
    return datetime.datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")


def ist_time_str() -> str:
    return datetime.datetime.now(IST).strftime("%H:%M:%S IST")


def compute_rsi(closes: list[float], period: int = 14) -> float:
    if len(closes) < period + 1:
        return 50.0
    s = pd.Series(closes, dtype="float64")
    delta = s.diff()
    gain = delta.clip(lower=0).rolling(period).mean()
    loss = (-delta.clip(upper=0)).rolling(period).mean()
    rs = gain / loss.replace(0, 1e-9)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    val = rsi.iloc[-1]
    return round(float(val), 1) if pd.notna(val) else 50.0



def compute_atr_pct(highs: list[float], lows: list[float], closes: list[float], period: int = 14) -> float:
    n = min(len(highs), len(lows), len(closes))
    if n < 3 or closes[-1] <= 0:
        return 2.0
    trs = []
    start = max(1, n - period)
    for i in range(start, n):
        tr = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )
        trs.append(tr)
    atr = (sum(trs) / len(trs)) if trs else (closes[-1] * 0.02)
    return round(max(0.8, min(6.0, (atr / closes[-1]) * 100.0)), 2)


def compute_time_adjusted_rvol(today_vol: int, hist_vols_excluding_today: list[int], now_dt: datetime.datetime | None = None) -> float:
    """
    AUDIT FIX #9: Time-Adjusted Intraday Relative Volume.
    - Excludes today's partial volume from the 14-day baseline average.
    - During NSE market hours (09:15 - 15:30 IST), scales full-day average volume by expected
      cumulative intraday volume fraction (U-shaped NSE curve: higher volume in opening/closing hour).
    """
    valid_hist = [int(v) for v in hist_vols_excluding_today if v and int(v) > 0]
    if not valid_hist or today_vol <= 0:
        return 1.0
    avg_full_day = sum(valid_hist[-14:]) / len(valid_hist[-14:])
    if avg_full_day <= 0:
        return 1.0

    now = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST))
    mins = now.hour * 60 + now.minute
    open_m = 9 * 60 + 15
    close_m = 15 * 60 + 30
    is_weekday = now.weekday() < 5

    if is_weekday and open_m <= mins < close_m:
        elapsed = max(5, mins - open_m)
        frac_lin = elapsed / 375.0
        # Smooth NSE intraday U-shape cumulative curve (first 45m ~ 22% of day vol, mid-day slower, last 45m ~ 22%)
        if elapsed <= 45:
            expected_frac = 0.04 + (elapsed / 45.0) * 0.18
        elif elapsed <= 330:
            expected_frac = 0.22 + ((elapsed - 45.0) / 285.0) * 0.56
        else:
            expected_frac = 0.78 + ((elapsed - 330.0) / 45.0) * 0.22
        expected_frac = max(0.05, min(1.0, 0.5 * frac_lin + 0.5 * expected_frac))
        expected_vol_so_far = avg_full_day * expected_frac
        return round(min(15.0, today_vol / max(1.0, expected_vol_so_far)), 2)

    return round(min(15.0, today_vol / avg_full_day), 2)


def determine_direction_call(
    ltp: float,
    day_high: float,
    day_low: float,
    change_pct: float,
    rsi_14: float,
    vol_ratio: float,
    ml_up_prob: float | None = None,
) -> tuple[str, str]:
    """
    AUDIT FIX #7: Smart CE / PE / NO_TRADE Direction Engine.
    Prevents Gap-Up Fade traps (e.g. +1% above prev close but collapsed near Day Low -> NOT CE!).
    Returns (direction_call: 'CE' | 'PE' | 'NO_TRADE', option_side_hint: 'CE' | 'PE').
    """
    rng = max(0.0, day_high - day_low)
    day_pos = ((ltp - day_low) / rng) if rng > 1e-6 else 0.5

    bull_pts = 0.0
    bear_pts = 0.0

    # 1) Intraday structure position (most important — catches gap-up fades & gap-down bounces!)
    if day_pos >= 0.65:
        bull_pts += 2.0
    elif day_pos <= 0.35:
        bear_pts += 2.0

    # 2) Net daily change (only aligned if not fading sharply)
    if change_pct >= 0.6:
        bull_pts += 1.2 if day_pos >= 0.45 else 0.2
    elif change_pct <= -0.6:
        bear_pts += 1.2 if day_pos <= 0.55 else 0.2

    # 3) RSI momentum confirmation
    if rsi_14 >= 55:
        bull_pts += 1.0
    elif rsi_14 <= 45:
        bear_pts += 1.0

    # 4) Verified F5 ML confirmation if available
    if ml_up_prob is not None:
        if ml_up_prob >= 56.0:
            bull_pts += 1.5
        elif ml_up_prob <= 44.0:
            bear_pts += 1.5

    # 5) Volume confirmation bonus
    if vol_ratio >= 1.2:
        if bull_pts > bear_pts:
            bull_pts += 0.6
        elif bear_pts > bull_pts:
            bear_pts += 0.6

    # Gap-up fade trap guard: positive vs prev_close, yet trading in bottom 25% of today's range
    if change_pct > 0 and day_pos < 0.25:
        return ("PE" if bear_pts >= 2.5 else "NO_TRADE"), "PE"
    # Gap-down bounce guard: negative vs prev_close, yet trading in top 25% of today's range
    if change_pct < 0 and day_pos > 0.75:
        return ("CE" if bull_pts >= 2.5 else "NO_TRADE"), "CE"

    if bull_pts >= 3.0 and (bull_pts - bear_pts) >= 1.2:
        return "CE", "CE"
    if bear_pts >= 3.0 and (bear_pts - bull_pts) >= 1.2:
        return "PE", "PE"
    return "NO_TRADE", ("CE" if bull_pts >= bear_pts else "PE")


def build_unified_trade_plan(
    entry_raw: float,
    atr_pct: float = 2.0,
    segment: str = "EQ",
    symbol: str = "",
) -> dict:
    """
    AUDIT FIX #12: Single unified ATR-dynamic TradePlan used identically across Scanner,
    4-Stage Pipeline, and open_trade() — ZERO mismatch between displayed & executed SL/Target!
    """
    seg = (segment or "EQ").upper()
    if seg == "EQ":
        # Dynamic SL = 0.85 * ATR(14)% clamped cleanly to [1.2%, 3.0%]; Target1 = 2x SL (1:2 R:R), Target2 = 3x SL
        sl_pct = max(0.012, min(0.030, (atr_pct * 0.85) / 100.0))
        tp1_pct = sl_pct * 2.0
        tp2_pct = sl_pct * 3.0
    else:
        # Dynamic F&O premium SL scaled by underlying volatility, clamped to [8%, 18%]; Target1 = 2x SL (1:2 R:R)
        sl_pct = max(0.08, min(0.18, (atr_pct * 5.0) / 100.0))
        tp1_pct = sl_pct * 2.0
        tp2_pct = sl_pct * 3.0

    entry, sl, tp1, tick = build_valid_trade_levels(entry_raw, sl_pct=sl_pct, tp_pct=tp1_pct, segment=seg, symbol=symbol)
    tp2 = round_to_tick(entry * (1.0 + tp2_pct), tick, mode="up")
    if tp2 <= tp1:
        tp2 = round_to_tick(tp1 + tick * 2, tick, mode="up")
    risk = max(tick, entry - sl)
    rr = round((tp1 - entry) / risk, 2)
    return {
        "entry": entry,
        "sl": sl,
        "target": tp1,
        "target2": tp2,
        "tick_size": tick,
        "sl_pct": round(sl_pct * 100.0, 2),
        "tp1_pct": round(tp1_pct * 100.0, 2),
        "rr_ratio": rr,
    }


def fetch_stock_news(symbol: str = "", limit: int = 12, translate_titles: bool = False) -> list[dict]:
    items: list[dict] = []
    if os.getenv("TAVILY_API_KEY", "").strip():
        items = fetch_tavily_news_items(symbol=symbol, limit=limit)

    if not items:
        query = f"{symbol}+NSE+stock+India" if symbol else "NSE+Indian+stock+market+nifty+stocks"
        url = f"https://news.google.com/rss/search?q={query}&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            res = requests.get(url, timeout=6, headers=YAHOO_HEADERS)
            res.raise_for_status()
            root = ET.fromstring(res.text)
            for item in root.findall(".//item")[:limit]:
                raw_title = item.findtext("title", "").strip()
                link = item.findtext("link", "").strip()
                pub_date = item.findtext("pubDate", "").strip()
                source = item.findtext("source", "News").strip()
                if raw_title:
                    items.append({
                        "title": raw_title,
                        "raw_title": raw_title,
                        "snippet": "",
                        "link": link,
                        "pub_date": pub_date,
                        "source": source,
                        "via": "RSS",
                        "symbol": symbol or "MARKET",
                    })
        except Exception:
            pass

    if translate_titles and items:
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(translate_to_hindi, it["raw_title"]): it for it in items}
            for fut in as_completed(futs):
                it = futs[fut]
                try:
                    it["title"] = fut.result() or it["raw_title"]
                except Exception:
                    pass
    return items


def fetch_live_spot_quote(sym: str) -> dict | None:
    """Fast real-time intraday quote (1m) for exact live NSE spot LTP."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}.NS"
    params = {"range": "1d", "interval": "1m"}
    try:
        res = requests.get(url, params=params, headers=YAHOO_HEADERS, timeout=5)
        if res.status_code != 200:
            return None
        result = (res.json().get("chart") or {}).get("result")
        if not result:
            return None
        r0 = result[0]
        meta = r0.get("meta") or {}
        quote = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
        closes = [float(c) for c in (quote.get("close") or []) if c is not None]
        raw_ltp = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0))
        if raw_ltp <= 0:
            return None
        eq_tick = get_tick_size(raw_ltp, segment="EQ", symbol=sym)
        ltp = round_to_tick(raw_ltp, eq_tick)
        prev_close = round_to_tick(float(meta.get("chartPreviousClose") or meta.get("previousClose") or ltp), eq_tick)
        chg_pct = round(((ltp - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else 0.0
        return {
            "ltp": ltp,
            "prev_close": prev_close,
            "change_pct": chg_pct,
            "eq_tick": eq_tick,
            "market_state": meta.get("marketState", ""),
        }
    except Exception:
        return None


def try_fetch_nse_option_ltp(sym: str, strike_price: int, side: str) -> float | None:
    """Best-effort live NSE Option Chain LTP lookup (returns None cleanly if cloud IP blocked)."""
    try:
        sess = requests.Session()
        sess.get("https://www.nseindia.com", headers=NSE_HEADERS, timeout=4)
        res = sess.get(
            f"https://www.nseindia.com/api/option-chain-equities?symbol={sym}",
            headers=NSE_HEADERS,
            timeout=5,
        )
        if res.status_code != 200:
            return None
        records = (res.json().get("records") or {}).get("data") or []
        best_ltp = None
        for rec in records:
            if int(round(float(rec.get("strikePrice") or 0))) == int(strike_price):
                leg = rec.get(side.upper())
                if leg and float(leg.get("lastPrice") or 0) > 0:
                    best_ltp = round_to_tick(float(leg["lastPrice"]), 0.05)
                    break
        return best_ltp
    except Exception:
        return None


def fetch_one_yahoo_chart(sym: str, weights: dict, trade_segment: str = "EQ") -> StockSignal | None:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}.NS"
    params = {"range": "1mo", "interval": "1d"}
    try:
        res = requests.get(url, params=params, headers=YAHOO_HEADERS, timeout=8)
        if res.status_code != 200:
            return None
        data = res.json()
        result = (data.get("chart") or {}).get("result")
        if not result:
            return None
        r0 = result[0]
        quote = ((r0.get("indicators") or {}).get("quote") or [{}])[0]
        closes_raw = quote.get("close") or []
        highs_raw = quote.get("high") or []
        lows_raw = quote.get("low") or []
        vols_raw = quote.get("volume") or []

        valid_idx = [i for i, c in enumerate(closes_raw) if c is not None]
        if len(valid_idx) < 2:
            return None

        closes = [float(closes_raw[i]) for i in valid_idx]
        last_i = valid_idx[-1]
        meta = r0.get("meta") or {}
        meta_price = meta.get("regularMarketPrice")
        raw_ltp = float(meta_price) if (meta_price is not None and float(meta_price) > 0) else float(closes[-1])
        eq_tick = get_tick_size(raw_ltp, segment="EQ", symbol=sym)
        ltp = round_to_tick(raw_ltp, eq_tick)
        prev_close = round_to_tick(float(closes[-2]), eq_tick)
        meta_high = meta.get("regularMarketDayHigh")
        meta_low = meta.get("regularMarketDayLow")
        raw_high = float(meta_high) if (meta_high is not None and float(meta_high) > 0) else (float(highs_raw[last_i]) if highs_raw[last_i] is not None else raw_ltp)
        raw_low = float(meta_low) if (meta_low is not None and float(meta_low) > 0) else (float(lows_raw[last_i]) if lows_raw[last_i] is not None else raw_ltp)
        day_high = round_to_tick(max(raw_high, raw_ltp), eq_tick)
        day_low = round_to_tick(min(raw_low, raw_ltp), eq_tick)

        highs = [float(highs_raw[i]) if highs_raw[i] is not None else float(closes_raw[i]) for i in valid_idx]
        lows = [float(lows_raw[i]) if lows_raw[i] is not None else float(closes_raw[i]) for i in valid_idx]
        vols = [int(vols_raw[i]) for i in valid_idx if vols_raw[i] is not None]
        vol = vols[-1] if vols else 0
        hist_vols = vols[:-1] if len(vols) >= 2 else vols
        avg_vol = int(sum(hist_vols[-14:]) / max(1, len(hist_vols[-14:]))) if hist_vols else 1
        vol_ratio = compute_time_adjusted_rvol(vol, hist_vols)
        chg_pct = round(((ltp - prev_close) / prev_close) * 100.0, 2) if prev_close > 0 else 0.0
        rsi_14 = compute_rsi(closes, 14)
        atr_pct = compute_atr_pct(highs, lows, closes, 14)

        dir_call, side = determine_direction_call(ltp, day_high, day_low, chg_pct, rsi_14, vol_ratio, ml_up_prob=None)
        seg = (trade_segment or "EQ").upper()
        if seg == "EQ":
            plan = build_unified_trade_plan(ltp, atr_pct=atr_pct, segment="EQ", symbol=sym)
            strike_label = f"{sym} EQ"
            price_src = "LIVE NSE"
            q_status = "LIVE_VERIFIED"
        else:
            step = 50 if ltp >= 1000 else (10 if ltp >= 200 else 5)
            atm = int(round(ltp / step) * step)
            plan = build_unified_trade_plan(max(5.0, ltp * 0.025), atr_pct=atr_pct, segment="FO", symbol=sym)
            strike_label = f"{sym} {atm} {side}" if dir_call != "NO_TRADE" else f"{sym} NO TRADE"
            price_src = "OPT EST (UNVERIFIED)"
            q_status = "ESTIMATED"

        # AUDIT FIX #6: Honest Price-Volume Activity label (NEVER fake Futures OI from Volume!)
        if vol_ratio >= 1.5 and chg_pct > 0:
            act_lbl = "Vol Buying (OI: N/A)"
        elif vol_ratio >= 1.5 and chg_pct < 0:
            act_lbl = "Vol Selling (OI: N/A)"
        elif chg_pct > 0:
            act_lbl = "Mild Up (OI: N/A)"
        elif chg_pct < 0:
            act_lbl = "Mild Down (OI: N/A)"
        else:
            act_lbl = "Flat (OI: N/A)"

        sig = StockSignal(
            symbol=sym,
            ltp=ltp,
            prev_close=prev_close,
            change_pct=chg_pct,
            day_high=day_high,
            day_low=day_low,
            volume=vol,
            avg_volume=avg_vol,
            volume_ratio=vol_ratio,
            rsi_14=rsi_14,
            oi_label=act_lbl,
            oi_status="UNAVAILABLE",
            direction_call=dir_call,
            option_side=side,
            strike=strike_label,
            delta=0.45,
            tick_size=plan["tick_size"],
            eq_tick_size=eq_tick,
            segment=seg,
            price_source=price_src,
            quote_status=q_status,
            entry=plan["entry"],
            sl=plan["sl"],
            target=plan["target"],
            target2=plan["target2"],
            rr_ratio=plan["rr_ratio"],
            atr_pct=atr_pct,
        )
        return compute_score(sig, weights)
    except Exception:
        return None


class QuantBrain:
    def __init__(
        self,
        broker,
        data_folder: str = "quant_data",
        paper_max_positions: int = 10,
        paper_min_score: float = 35.0,
        live_min_score: float = 75.0,
        trade_segment: str = "EQ",
        github_repo: str = "",
        github_token: str = "",
        github_branch: str = "main",
    ):
        self.broker = broker
        self.paper_max_positions = paper_max_positions
        self.paper_min_score = paper_min_score
        self.live_min_score = live_min_score
        self.trade_segment = (trade_segment or "EQ").upper()
        self.paper_profile = os.getenv("PAPER_PROFILE", "MIRROR").upper()  # MIRROR (exact Live rules) or RESEARCH
        self.data_dir = Path(data_folder)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.gh_folder = data_folder.strip("/")
        self.csv_path = self.data_dir / "signals_log.csv"
        self.scan_csv_path = self.data_dir / "latest_scan.csv"
        self.weights_path = self.data_dir / "model_weights.json"

        self.github_repo = github_repo
        self.github_token = github_token
        self.github_branch = github_branch

        self.store = PersistentStore(self.data_dir, github_repo, github_token, github_branch)
        init_research_cache(self.store)
        self.candle_ai = CandleAIEngine(self.store, broker=self.broker)
        self.weights = load_weights(self.weights_path)
        self.universe_rows: list[StockSignal] = []
        self.stock_map: dict[str, StockSignal] = {}
        loaded_pos = self.store.load_json("active_positions.json", {})
        self.active_positions: dict[str, dict] = loaded_pos if isinstance(loaded_pos, dict) else {}
        loaded_plogs = self.store.load_json("pipeline_logs.json", [])
        self.pipeline_logs: list[dict] = loaded_plogs if isinstance(loaded_plogs, list) else []
        self._sync_signals_csv_from_github_if_missing()
        self.trade_history: list[dict] = self._load_trade_history()
        self._reconcile_open_trades_from_csv()
        self.last_scan: str = "Not started"
        self.last_live_tick: str = "Not started"
        self.last_github_sync: str = "Not synced yet"
        self.last_error: str = ""
        self.is_scanning: bool = False
        self._scan_lock = threading.Lock()
        self._pos_lock = threading.Lock()

    def _sync_signals_csv_from_github_if_missing(self) -> None:
        if self.csv_path.exists() and self.csv_path.stat().st_size > 0:
            return
        if not (self.github_repo and self.github_token):
            return
        for gh_path in [f"{self.gh_folder}/{self.csv_path.name}", self.csv_path.name]:
            try:
                txt = load_enc_from_github(self.github_repo, gh_path, self.github_token, self.github_branch)
                if txt and txt.strip():
                    self.csv_path.write_text(txt, encoding="utf-8")
                    return
            except Exception:
                continue

    def _load_trade_history(self) -> list[dict]:
        if not self.csv_path.exists():
            return []
        try:
            with self.csv_path.open("r", newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            for r in rows:
                r.setdefault("trade_id", "")
                r.setdefault("closed_by", "OPEN" if r.get("status") in ("PAPER_EXECUTED", "LIVE_ORDER_SENT") else "SYSTEM")
                r.setdefault("tick_size", "0.05")
                r.setdefault("segment", "FO" if (r.get("strike") or "").endswith(("CE", "PE")) else "EQ")
                r.setdefault("price_source", "LIVE NSE" if r["segment"] == "EQ" else "OPT EST")
                r.setdefault("current_price", r.get("entry", "0"))
                entry_f = float(r.get("entry") or 0)
                qty_i = int(float(r.get("qty") or 1))
                r.setdefault("invested_amount", str(round(entry_f * qty_i, 2)))
                r.setdefault("free_cash_after", "")
                r.setdefault("pnl", "0")
                r.setdefault("pnl_pct", "0")
            return rows[::-1][:80]
        except Exception:
            return []

    def _reconcile_open_trades_from_csv(self) -> None:
        if not self.csv_path.exists():
            return
        try:
            with self.csv_path.open("r", newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        except Exception:
            return

        open_from_csv: dict[str, dict] = {}
        for idx, r in enumerate(rows):
            sym = (r.get("symbol") or "").strip().upper()
            if not sym:
                continue
            status = (r.get("status") or "").strip().upper()
            if status in ("PAPER_EXECUTED", "LIVE_ORDER_SENT"):
                strike_str = r.get("strike") or f"{sym} EQ"
                seg = (r.get("segment") or ("FO" if strike_str.endswith(("CE", "PE")) else "EQ")).upper()
                t_sz = float(r.get("tick_size") or (0.05 if seg == "FO" else get_tick_size(float(r.get("entry") or 100), "EQ")))
                entry_val = round_to_tick(float(r.get("entry") or 0), t_sz)
                sl_val = round_to_tick(float(r.get("sl") or 0), t_sz, mode="down")
                tp_val = round_to_tick(float(r.get("target") or 0), t_sz, mode="up")
                curr_val = round_to_tick(float(r.get("current_price") or entry_val), t_sz)
                qty_i = int(float(r.get("qty") or (50 if seg == "FO" else 1)))
                inv_amt = round(entry_val * qty_i, 2)
                open_from_csv[sym] = {
                    "trade_id": r.get("trade_id") or f"CSV-{idx+1}-{sym}",
                    "entry_date": r.get("date_ist") or "",
                    "entry_time": r.get("time_ist") or "",
                    "symbol": sym,
                    "strike": strike_str,
                    "segment": seg,
                    "price_source": r.get("price_source") or ("LIVE NSE" if seg == "EQ" else "OPT EST (SPOT-LINKED)"),
                    "score": float(r.get("score") or 0),
                    "entry_spot": 0.0,
                    "entry": entry_val,
                    "current_price": curr_val,
                    "sl": sl_val,
                    "target": tp_val,
                    "tick_size": t_sz,
                    "qty": qty_i,
                    "invested_amount": inv_amt,
                    "current_value": round(curr_val * qty_i, 2),
                    "pnl": round((curr_val - entry_val) * qty_i, 2),
                    "pnl_pct": round(((curr_val - entry_val) / entry_val) * 100.0, 2) if entry_val > 0 else 0.0,
                    "status": status,
                    "closed_by": "OPEN",
                    "mode": r.get("mode") or "PAPER",
                    "reasons": r.get("reasons") or "Recovered from signals_log.csv",
                    "recovered_from_csv": True,
                }
            elif status in ("CLOSED", "TP_HIT", "SL_HIT"):
                open_from_csv.pop(sym, None)

        changed = False
        for sym, pos in open_from_csv.items():
            if sym not in self.active_positions:
                self.active_positions[sym] = pos
                changed = True

        for sym, pos in self.active_positions.items():
            strike_str = pos.get("strike") or f"{sym} EQ"
            seg = (pos.get("segment") or ("FO" if strike_str.endswith(("CE", "PE")) else "EQ")).upper()
            pos["segment"] = seg
            pos.setdefault("price_source", "LIVE NSE" if seg == "EQ" else "OPT EST (SPOT-LINKED)")
            t_sz = float(pos.get("tick_size") or (0.05 if seg == "FO" else get_tick_size(float(pos.get("entry") or 100), "EQ")))
            pos["tick_size"] = t_sz
            pos["entry"] = round_to_tick(float(pos.get("entry") or 0), t_sz)
            pos["sl"] = round_to_tick(float(pos.get("sl") or 0), t_sz, mode="down")
            pos["target"] = round_to_tick(float(pos.get("target") or 0), t_sz, mode="up")
            pos["current_price"] = round_to_tick(float(pos.get("current_price") or pos["entry"]), t_sz)
            qty_i = max(1, int(float(pos.get("qty") or 1)))
            pos["qty"] = qty_i
            pos["invested_amount"] = round(pos["entry"] * qty_i, 2)
            pos["current_value"] = round(pos["current_price"] * qty_i, 2)
            pos.setdefault("trade_id", f"ACTIVE-{sym}")
            pos.setdefault("closed_by", "OPEN")

        if changed:
            self.save_active_positions()

    def get_realized_pnl(self) -> float:
        total = 0.0
        for r in self.trade_history:
            if r.get("status") in ("CLOSED", "TP_HIT", "SL_HIT"):
                try:
                    total += float(r.get("pnl") or 0.0)
                except Exception:
                    pass
        return round(total, 2)

    def get_wallet_summary(self, total_capital: float) -> dict:
        """Exact transparent Capital Ledger: Total, Deducted/Invested, Available Cash, Realized & Unrealized P&L."""
        cap = round(float(total_capital or 0.0), 2)
        used_margin = 0.0
        current_holdings_val = 0.0
        unrealized_pnl = 0.0
        for p in self.active_positions.values():
            inv = round(float(p.get("entry") or 0) * int(p.get("qty") or 0), 2)
            curr_v = round(float(p.get("current_price") or p.get("entry") or 0) * int(p.get("qty") or 0), 2)
            p["invested_amount"] = inv
            p["current_value"] = curr_v
            used_margin += inv
            current_holdings_val += curr_v
            unrealized_pnl += (curr_v - inv)

        used_margin = round(used_margin, 2)
        current_holdings_val = round(current_holdings_val, 2)
        unrealized_pnl = round(unrealized_pnl, 2)
        realized_pnl = self.get_realized_pnl()
        available_cash = round(cap + realized_pnl - used_margin, 2)
        net_equity = round(cap + realized_pnl + unrealized_pnl, 2)
        total_pnl = round(realized_pnl + unrealized_pnl, 2)
        total_pnl_pct = round((total_pnl / cap) * 100.0, 2) if cap > 0 else 0.0
        used_pct = round((used_margin / cap) * 100.0, 1) if cap > 0 else 0.0
        return {
            "total_capital": cap,
            "used_margin": used_margin,
            "used_pct": used_pct,
            "available_cash": available_cash,
            "current_holdings_value": current_holdings_val,
            "unrealized_pnl": unrealized_pnl,
            "realized_pnl": realized_pnl,
            "total_pnl": total_pnl,
            "total_pnl_pct": total_pnl_pct,
            "net_equity": net_equity,
            "open_count": len(self.active_positions),
        }

    def load_universe(self) -> list[str]:
        custom = Path("universe.txt")
        if custom.exists():
            syms = [line.strip().upper() for line in custom.read_text(encoding="utf-8").splitlines() if line.strip()]
            if syms:
                return syms
        return DEFAULT_UNIVERSE

    def calculate_order_qty(
        self,
        total_capital: float,
        available_cash: float,
        unit_price: float,
        segment: str = "EQ",
        paper_mode: bool = True,
        lot_size: int = 50,
    ) -> tuple[int, float]:
        """
        Strict Capital-Safe Position Sizing:
        - NEVER exceeds available_cash!
        - EQ mode: splits budget cleanly across slots (~20% of capital per trade capped by available_cash), exact whole shares.
        - FO mode: uses multiples of lot size (default 50) strictly within available_cash.
        Returns (qty, total_cost). Returns (0, 0.0) if insufficient free cash.
        """
        if unit_price <= 0 or available_cash <= 0:
            return 0, 0.0
        max_slots = self.paper_max_positions if paper_mode else 1
        per_trade_cap = max(total_capital / max(1, max_slots), total_capital * 0.20)
        budget = min(available_cash, per_trade_cap)

        seg = (segment or "EQ").upper()
        if seg == "EQ":
            qty = int(budget // unit_price)
            if qty <= 0 and unit_price <= available_cash:
                qty = 1
            if qty <= 0:
                return 0, 0.0
            return qty, round(qty * unit_price, 2)

        lot_size = max(1, int(lot_size or 50))
        lot_cost = unit_price * lot_size
        if lot_cost > available_cash:
            return 0, 0.0
        lots = max(1, int(budget // lot_cost))
        qty = lots * lot_size
        while qty * unit_price > available_cash and lots > 1:
            lots -= 1
            qty = lots * lot_size
        return qty, round(qty * unit_price, 2)

    def _populate_estimated_costs(self, rows: list[StockSignal], capital: float, paper_mode: bool) -> None:
        wallet = self.get_wallet_summary(capital)
        free_cash = max(0.0, wallet["available_cash"])
        for r in rows:
            lot_sz = self.broker.get_lot_size(r.symbol, 50) if self.broker else 50
            qty, cost = self.calculate_order_qty(capital, free_cash, r.entry, segment=r.segment, paper_mode=paper_mode, lot_size=lot_sz)
            r.est_qty = qty
            r.est_cost = cost

    def evaluate_4stage_pipeline(self, sig: StockSignal, capital: float, paper_mode: bool) -> dict:
        strict_rules = (not paper_mode) or (self.paper_profile == "MIRROR")
        min_score = self.live_min_score if strict_rules else self.paper_min_score
        dir_ok = sig.direction_call in ("CE", "PE")
        stage1_ok = (sig.score >= min_score) and dir_ok

        news_items = fetch_stock_news(sig.symbol, limit=4, translate_titles=False)
        news_code, news_reason = quick_news_sentiment(news_items)
        if sig.option_side == "CE":
            stage2_ok = news_code != "BEARISH"
        else:
            stage2_ok = news_code != "BULLISH"

        if strict_rules:
            vol_ok = sig.volume_ratio >= 1.25
            rsi_ok = (sig.option_side == "CE" and 52 <= sig.rsi_14 <= 78) or (sig.option_side == "PE" and 22 <= sig.rsi_14 <= 48)
            stage3_ok = vol_ok and rsi_ok
        else:
            vol_ok = sig.volume_ratio >= 0.9
            rsi_ok = (sig.option_side == "CE" and 45 <= sig.rsi_14 <= 82) or (sig.option_side == "PE" and 18 <= sig.rsi_14 <= 55)
            stage3_ok = vol_ok and rsi_ok

        risk_pts = max(0.01, sig.entry - sig.sl)
        reward_pts = max(0.0, sig.target - sig.entry)
        rr_ratio = round(reward_pts / risk_pts, 2)
        wallet = self.get_wallet_summary(capital)
        lot_sz = self.broker.get_lot_size(sig.symbol, 50) if self.broker else 50
        qty, cost = self.calculate_order_qty(capital, wallet["available_cash"], sig.entry, segment=sig.segment, paper_mode=paper_mode, lot_size=lot_sz)
        stage4_ok = (rr_ratio >= 1.9) and (qty > 0) and (cost <= wallet["available_cash"]) and (capital >= 1000)

        all_passed = stage1_ok and stage2_ok and stage3_ok and stage4_ok
        risk_lbl = f"PASS (RR 1:{rr_ratio}, ₹{cost})" if stage4_ok else (
            f"LOW CASH (Free ₹{wallet['available_cash']})" if qty <= 0 else f"FAIL (RR 1:{rr_ratio})"
        )
        report = {
            "time": ist_time_str(),
            "symbol": sig.symbol,
            "strike": sig.strike,
            "score": sig.score,
            "stage1_find": "PASS" if stage1_ok else (f"NO_TRADE ({sig.direction_call})" if not dir_ok else f"FAIL (<{min_score})"),
            "stage2_news": f"PASS ({news_code})" if stage2_ok else f"BLOCK ({news_code})",
            "stage3_tech": "PASS" if stage3_ok else f"FAIL (Vol {sig.volume_ratio}x, RSI {sig.rsi_14})",
            "stage4_risk": risk_lbl,
            "decision": "EXECUTE" if all_passed else "SKIP",
            "news_note": news_reason,
        }
        sig.pipeline_status = "ALL 4 PASS" if all_passed else "CHECK FAILED"
        sig.pipeline_note = f"News:{report['stage2_news']} | Tech:{report['stage3_tech']} | Risk:{report['stage4_risk']}"
        return report

    def open_trade(self, sig: StockSignal, capital: float, paper_mode: bool, pipeline_note: str = "") -> tuple[dict | None, str]:
        with self._pos_lock:
            max_pos = self.paper_max_positions if paper_mode else 1
            if sig.symbol in self.active_positions:
                return None, f"{sig.symbol} पहले से खरीदा हुआ (Active) है।"
            if len(self.active_positions) >= max_pos:
                return None, f"अधिकतम सीमा ({max_pos} पोजीशन) पूरी हो चुकी है।"

            # Fetch FRESH real-time underlying spot price
            live_q = fetch_live_spot_quote(sig.symbol)
            live_spot = live_q["ltp"] if live_q else sig.ltp
            broker_ltp = self.broker.fetch_live_ltp(sig.symbol) if self.broker else None
            if broker_ltp:
                live_spot = round_to_tick(broker_ltp, get_tick_size(broker_ltp, "EQ", sig.symbol))

            seg = (sig.segment or self.trade_segment or "EQ").upper()
            atr_pct = float(getattr(sig, "atr_pct", 2.0) or 2.0)
            quote_status = "LIVE_VERIFIED"
            opt_expiry = ""
            opt_oi = 0
            opt_oi_chg = 0

            if seg == "EQ":
                plan = build_unified_trade_plan(live_spot, atr_pct=atr_pct, segment="EQ", symbol=sig.symbol)
                price_source = "LIVE INDSTOCKS" if broker_ltp else "LIVE NSE"
                strike_lbl = f"{sig.symbol} EQ"
                eq_i = self.broker.get_equity_info(sig.symbol) if self.broker else None
                opt_sec_id = eq_i["security_id"] if eq_i else ""
                opt_scrip = eq_i["scrip_code"] if eq_i else ""
                lot_sz = 1
                opt_delta = 1.0
                if (not paper_mode) and (not opt_sec_id):
                    return None, f"Live Equity ऑर्डर ब्लॉक: {sig.symbol} का INDstocks security_id नहीं मिला।"
            else:
                # AUDIT FIX #10: Try official INDstocks Option Chain with real Greeks FIRST!
                ind_opt = self.broker.pick_best_option_contract(sig.symbol, side=sig.option_side, min_delta=0.30) if self.broker else None
                if ind_opt and ind_opt.get("last_price", 0) > 0 and ind_opt.get("security_id"):
                    entry_raw = float(ind_opt["last_price"])
                    strike_lbl = ind_opt["trading_symbol"]
                    opt_sec_id = ind_opt["security_id"]
                    opt_scrip = ind_opt["scrip_code"]
                    opt_expiry = str(ind_opt.get("expiry") or "")
                    opt_oi = int(ind_opt.get("oi") or 0)
                    opt_oi_chg = int(ind_opt.get("oi_change") or 0)
                    lot_sz = int(ind_opt["lot_size"])
                    opt_delta = float(ind_opt["delta"])
                    price_source = f"LIVE INDSTOCKS OPT (Δ{opt_delta})"
                    quote_status = "LIVE_VERIFIED"
                else:
                    # HARD BLOCK in Live Mode: NEVER allow estimated option premium or missing security_id!
                    if not paper_mode:
                        return None, f"Live F&O ऑर्डर ब्लॉक: {sig.symbol} का असली Option Chain कॉन्ट्रैक्ट/प्रीमियम उपलब्ध नहीं है (अनुमानित भाव पर Live ट्रेड बंद है)।"
                    step = 50 if live_spot >= 1000 else (10 if live_spot >= 200 else 5)
                    atm = int(round(live_spot / step) * step)
                    strike_lbl = f"{sig.symbol} {atm} {sig.option_side}"
                    opt_sec_id = ""
                    opt_scrip = ""
                    lot_sz = self.broker.get_lot_size(sig.symbol, 50) if self.broker else 50
                    opt_delta = sig.delta
                    opt_live = try_fetch_nse_option_ltp(sig.symbol, atm, sig.option_side)
                    if opt_live and opt_live > 0:
                        entry_raw = opt_live
                        price_source = "LIVE NSE OPT"
                        quote_status = "LIVE_VERIFIED"
                    else:
                        entry_raw = max(5.0, live_spot * 0.025)
                        price_source = "OPT EST (EXCLUDED FROM AI)"
                        quote_status = "ESTIMATED"

                plan = build_unified_trade_plan(entry_raw, atr_pct=atr_pct, segment="FO", symbol=sig.symbol)

            entry_clean = plan["entry"]
            sl_clean = plan["sl"]
            tp_clean = plan["target"]
            tp2_clean = plan["target2"]
            t_sz = plan["tick_size"]

            wallet = self.get_wallet_summary(capital)
            free_cash = wallet["available_cash"]
            qty, invested_amount = self.calculate_order_qty(capital, free_cash, entry_clean, segment=seg, paper_mode=paper_mode, lot_size=lot_sz)
            if qty <= 0 or invested_amount > free_cash:
                min_req = round(entry_clean * (lot_sz if seg == "FO" else 1), 2)
                return None, f"पर्याप्त कैपिटल नहीं बचा! चाहिए ₹{min_req:.2f}, बचा फ्री कैश: ₹{free_cash:.2f}।"

            trade_id = f"{datetime.datetime.now(IST).strftime('%Y%m%d-%H%M%S')}-{sig.symbol}"
            exec_res = self.broker.place_order(
                sig.symbol, strike_lbl, qty, "BUY", paper_mode,
                security_id=opt_sec_id, segment=seg, limit_price=entry_clean,
                sl_price=sl_clean, target_price=tp_clean,
                remarks=f"qp21-{trade_id}",
                verify_fill=(not paper_mode),
            )
            exec_status = str(exec_res.get("status") or "REJECTED").upper()

            if exec_status == "TOKEN_EXPIRED":
                return None, exec_res.get("message", "INDmoney टोकन एक्सपायर हो गया।")

            # AUDIT FIX #3: STRICTLY reject non-filled broker orders! NEVER create Active Position on ERROR/REJECTED/PENDING/UNKNOWN!
            if exec_status not in ("PAPER_EXECUTED", "FILLED", "PARTIALLY_FILLED"):
                return None, f"ऑर्डर Active नहीं हुआ ({exec_status}): {exec_res.get('reason') or exec_res.get('message', 'Order not filled')}"

            # Use ACTUAL broker filled_qty & actual avg_fill_price if Live!
            actual_qty = int(exec_res.get("filled_qty") or qty)
            actual_entry = float(exec_res.get("avg_price") or 0.0)
            if (not paper_mode) and actual_entry > 0:
                actual_entry = round_to_tick(actual_entry, t_sz)
                # Re-validate SL/TP around actual broker fill price
                replan = build_unified_trade_plan(actual_entry, atr_pct=atr_pct, segment=seg, symbol=sig.symbol)
                entry_clean, sl_clean, tp_clean, tp2_clean = replan["entry"], replan["sl"], replan["target"], replan["target2"]
            invested_amount = round(entry_clean * actual_qty, 2)
            free_cash_after = round(free_cash - invested_amount, 2)

            pos = {
                "trade_id": trade_id,
                "order_id": str(exec_res.get("order_id") or ""),
                "child_order_id": str(exec_res.get("child_order_id") or ""),
                "entry_date": datetime.datetime.now(IST).strftime("%Y-%m-%d"),
                "entry_time": ist_time_str(),
                "symbol": sig.symbol,
                "security_id": opt_sec_id,
                "scrip_code": opt_scrip,
                "option_expiry": opt_expiry,
                "delta": opt_delta,
                "oi_at_entry": opt_oi,
                "oi_chg_at_entry": opt_oi_chg,
                "strike": strike_lbl,
                "segment": seg,
                "price_source": price_source,
                "quote_status": quote_status,
                "score": sig.score,
                "underlying_entry_ltp": live_spot,
                "underlying_ltp": live_spot,
                "entry_spot": live_spot,
                "current_spot": live_spot,
                "entry": entry_clean,
                "current_price": entry_clean,
                "sl": sl_clean,
                "target": tp_clean,
                "target2": tp2_clean,
                "tick_size": t_sz,
                "qty": actual_qty,
                "invested_amount": invested_amount,
                "current_value": invested_amount,
                "free_cash_after": free_cash_after,
                "pnl": 0.0,
                "pnl_pct": 0.0,
                "status": exec_status,
                "closed_by": "OPEN",
                "mode": "PAPER" if paper_mode else "LIVE",
                "paper_profile": self.paper_profile if paper_mode else "LIVE",
                "reasons": sig.reasons,
                "pipeline_note": pipeline_note or sig.pipeline_note,
            }
            self.active_positions[sig.symbol] = pos
            self.save_active_positions()
            self._append_trade_csv(pos)
            return pos, "OK"

    def save_active_positions(self) -> None:
        self.store.save_json(
            "active_positions.json",
            self.active_positions,
            sync_github=True,
            commit_msg="chore(positions): sync active positions [skip ci]",
        )

    def close_trade(self, symbol: str, exit_status: str = "CLOSED", closed_by: str = "USER_MANUAL", total_capital: float = 0.0) -> tuple[dict | None, str]:
        """
        AUDIT FIX #4: For LIVE trades, NEVER silently pop from active_positions!
        Must verify broker position, cancel linked GTT leg, send actual SELL exit, and confirm fill!
        """
        with self._pos_lock:
            pos = self.active_positions.get(symbol)
            if not pos:
                return None, f"{symbol} सक्रिय पोजीशन में नहीं मिला।"

            if str(pos.get("mode") or "PAPER").upper() == "LIVE":
                ex_res = self.broker.exit_live_position(pos)
                if not ex_res.get("ok"):
                    pos["status"] = ex_res.get("status", "EXIT_PENDING")
                    self.save_active_positions()
                    return None, ex_res.get("message") or "Broker पर Exit कन्फर्म नहीं हुआ — पोजीशन अभी Active रखी गई है!"
                if ex_res.get("exit_price") and float(ex_res["exit_price"]) > 0:
                    pos["current_price"] = round_to_tick(float(ex_res["exit_price"]), float(pos.get("tick_size") or 0.05))
                    entry = float(pos["entry"])
                    qty = int(pos["qty"])
                    pos["current_value"] = round(pos["current_price"] * qty, 2)
                    pos["pnl"] = round((pos["current_price"] - entry) * qty, 2)
                    pos["pnl_pct"] = round(((pos["current_price"] - entry) / entry) * 100.0, 2) if entry > 0 else 0.0
                if ex_res.get("status") == "ALREADY_CLOSED_ON_BROKER":
                    closed_by = "BROKER_GTT_OR_MANUAL"

            pos = self.active_positions.pop(symbol, None)
            pos["status"] = exit_status
            pos["closed_by"] = closed_by
            pos["exit_time"] = ist_time_str()
            if total_capital > 0:
                w = self.get_wallet_summary(total_capital)
                pos["free_cash_after"] = round(w["available_cash"] + float(pos.get("pnl") or 0), 2)
            self.save_active_positions()
            self._append_trade_csv(pos)
            return pos, "OK"

    def close_all_trades(self, closed_by: str = "USER_CLOSE_ALL", total_capital: float = 0.0) -> tuple[int, list[str]]:
        syms = list(self.active_positions.keys())
        closed_cnt = 0
        errs = []
        for s in syms:
            pos, err = self.close_trade(s, "CLOSED", closed_by=closed_by, total_capital=total_capital)
            if pos:
                closed_cnt += 1
            elif err:
                errs.append(f"{s}: {err}")
        return closed_cnt, errs

    def refresh_active_positions_live(self, total_capital: float = 0.0) -> None:
        """
        AUDIT FIX #11: Strictly separates Underlying Spot LTP vs Option Premium LTP!
        - Never mixes equity scrip_code into an FO option price lookup.
        - Never overwrites underlying stock_map.ltp or zeroes change_pct with an option price.
        - Never triggers official TP_HIT / SL_HIT on ESTIMATED (unverified) option premiums.
        """
        syms = list(self.active_positions.keys())
        if not syms:
            return

        # Separate EQ codes vs verified NFO option codes
        eq_codes: dict[str, str] = {}
        opt_codes: dict[str, str] = {}
        for s in syms:
            p = self.active_positions.get(s) or {}
            seg = str(p.get("segment") or "EQ").upper()
            if seg == "EQ":
                c = p.get("scrip_code") or (self.broker.get_scrip_code(s) if self.broker else "")
                if c and c.startswith("NSE_"):
                    eq_codes[s] = c
            else:
                c = str(p.get("scrip_code") or "")
                if c.startswith("NFO_"):
                    opt_codes[s] = c

        # 1) Single batch INDstocks LTP call for all verified codes
        ind_ltps: dict[str, float] = {}
        all_codes = list(set(list(eq_codes.values()) + list(opt_codes.values())))
        if all_codes and self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True):
            ind_ltps = self.broker.get_quotes_ltp(all_codes)

        # 2) Yahoo spot fallback ONLY for EQ positions missing INDstocks quote OR FO positions needing spot display
        need_spot = [s for s in syms if (s not in eq_codes or eq_codes[s] not in ind_ltps)]
        spot_quotes: dict[str, dict] = {}
        if need_spot:
            with ThreadPoolExecutor(max_workers=6) as ex:
                futs = {ex.submit(fetch_live_spot_quote, s): s for s in need_spot}
                for fut in as_completed(futs):
                    s = futs[fut]
                    try:
                        q = fut.result()
                        if q:
                            spot_quotes[s] = q
                    except Exception:
                        continue

        self.last_live_tick = ist_time_str()
        changed = False
        to_close: list[tuple[str, str, str]] = []

        with self._pos_lock:
            for sym in syms:
                pos = self.active_positions.get(sym)
                if not pos:
                    continue
                seg = str(pos.get("segment") or ("FO" if (pos.get("strike") or "").endswith(("CE", "PE")) else "EQ")).upper()
                t_sz = float(pos.get("tick_size") or 0.05)
                entry = float(pos["entry"])
                qty = int(pos["qty"])

                # Update underlying spot cleanly (NEVER with option price!)
                sq = spot_quotes.get(sym)
                if sq:
                    pos["underlying_ltp"] = sq["ltp"]
                    pos["current_spot"] = sq["ltp"]
                    if sym in self.stock_map:
                        self.stock_map[sym].ltp = sq["ltp"]
                        self.stock_map[sym].change_pct = sq["change_pct"]

                if seg == "EQ":
                    c = eq_codes.get(sym, "")
                    if c and c in ind_ltps:
                        curr_px = round_to_tick(ind_ltps[c], t_sz)
                        pos["underlying_ltp"] = curr_px
                        pos["current_spot"] = curr_px
                        pos["price_source"] = "LIVE INDSTOCKS"
                        pos["quote_status"] = "LIVE_VERIFIED"
                        if sym in self.stock_map:
                            self.stock_map[sym].ltp = curr_px
                    elif sq:
                        curr_px = round_to_tick(sq["ltp"], t_sz)
                        pos["price_source"] = "LIVE NSE"
                        pos["quote_status"] = "LIVE_VERIFIED"
                    else:
                        continue
                else:
                    # F&O Option tracking: ONLY verified NFO_ quote counts as LIVE_VERIFIED!
                    oc = opt_codes.get(sym, "")
                    if oc and oc in ind_ltps:
                        curr_px = round_to_tick(ind_ltps[oc], 0.05)
                        pos["price_source"] = "LIVE INDSTOCKS OPT"
                        pos["quote_status"] = "LIVE_VERIFIED"
                    elif sq:
                        # Display-only spot-linked estimate for paper reference — NEVER triggers official TP/SL!
                        entry_spot = float(pos.get("underlying_entry_ltp") or pos.get("entry_spot") or 0)
                        if entry_spot <= 0:
                            pos["underlying_entry_ltp"] = sq["ltp"]
                            entry_spot = sq["ltp"]
                        spot_diff = sq["ltp"] - entry_spot
                        if str(pos.get("strike") or "").endswith("PE"):
                            spot_diff = -spot_diff
                        delta_v = float(pos.get("delta") or 0.45)
                        curr_px = round_to_tick(max(0.05, entry + (spot_diff * delta_v)), 0.05)
                        pos["price_source"] = "OPT EST (EXCLUDED FROM AI)"
                        pos["quote_status"] = "ESTIMATED"
                    else:
                        continue

                if curr_px != pos.get("current_price"):
                    changed = True
                pos["current_price"] = curr_px
                pos["invested_amount"] = round(entry * qty, 2)
                pos["current_value"] = round(curr_px * qty, 2)
                pos["pnl"] = round((curr_px - entry) * qty, 2)
                pos["pnl_pct"] = round(((curr_px - entry) / entry) * 100.0, 2) if entry > 0 else 0.0

                # AUDIT FIX #11: Only LIVE_VERIFIED quotes may trigger automated TP_HIT / SL_HIT!
                if pos.get("quote_status") == "LIVE_VERIFIED":
                    if curr_px >= float(pos["target"]):
                        to_close.append((sym, "TP_HIT", "AUTO_TP"))
                    elif curr_px <= float(pos["sl"]):
                        to_close.append((sym, "SL_HIT", "AUTO_SL"))

        for sym, status, who in to_close:
            self.close_trade(sym, status, closed_by=who, total_capital=total_capital)

        if changed and self.active_positions:
            self.store.save_json("active_positions.json", self.active_positions, sync_github=False)

    def refresh_universe(self, capital: float, auto_trade: bool, paper_mode: bool) -> list[StockSignal]:
        if not self._scan_lock.acquire(blocking=False):
            return self.universe_rows
        self.is_scanning = True
        try:
            symbols = self.load_universe()
            rows: list[StockSignal] = []
            self.last_error = ""

            # 1) Sync official INDstocks Instruments Master (SECURITY_ID, LOT_UNITS, TICK_SIZE) & fetch 1-call batch live quotes!
            ind_quotes: dict = {}
            if self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True):
                self.broker.sync_instruments_master()
                codes = [self.broker.get_scrip_code(s) for s in symbols]
                codes = [c for c in codes if c]
                if codes:
                    ind_quotes = self.broker.get_quotes_full(codes)

            with ThreadPoolExecutor(max_workers=12) as ex:
                futures = {ex.submit(fetch_one_yahoo_chart, s, self.weights, self.trade_segment): s for s in symbols}
                for fut in as_completed(futures):
                    sig = fut.result()
                    if sig is not None:
                        # Overlay 100% REAL INDstocks live NSE quote if available!
                        code = self.broker.get_scrip_code(sig.symbol) if self.broker else ""
                        iq = ind_quotes.get(code) if code else None
                        if iq and float(iq.get("live_price") or 0) > 0:
                            eq_info = self.broker.get_equity_info(sig.symbol) or {}
                            eq_t = float(eq_info.get("tick_size") or get_tick_size(float(iq["live_price"]), "EQ", sig.symbol))
                            sig.eq_tick_size = eq_t
                            sig.ltp = round_to_tick(float(iq["live_price"]), eq_t)
                            if iq.get("prev_close") and float(iq["prev_close"]) > 0:
                                sig.prev_close = round_to_tick(float(iq["prev_close"]), eq_t)
                            if iq.get("day_high") and float(iq["day_high"]) > 0:
                                sig.day_high = round_to_tick(float(iq["day_high"]), eq_t)
                            if iq.get("day_low") and float(iq["day_low"]) > 0:
                                sig.day_low = round_to_tick(float(iq["day_low"]), eq_t)
                            if iq.get("day_change_percentage") is not None:
                                sig.change_pct = round(float(iq["day_change_percentage"]), 2)
                            if iq.get("volume") and int(iq["volume"]) > 0:
                                sig.volume = int(iq["volume"])
                                if sig.avg_volume > 0:
                                    sig.volume_ratio = compute_time_adjusted_rvol(sig.volume, [sig.avg_volume])
                            if sig.segment == "EQ":
                                plan = build_unified_trade_plan(sig.ltp, atr_pct=sig.atr_pct, segment="EQ", symbol=sig.symbol)
                                sig.entry, sig.sl, sig.target, sig.target2 = plan["entry"], plan["sl"], plan["target"], plan["target2"]
                                sig.tick_size, sig.rr_ratio = plan["tick_size"], plan["rr_ratio"]
                                sig.price_source = "LIVE INDSTOCKS"
                                sig.quote_status = "LIVE_VERIFIED"
                        # Overlay F5_ML + F2_Momentum and RE-COMPUTE Smart CE/PE/NO_TRADE Direction!
                        ml_sig = self.candle_ai.get_daily_ml_signal(sig.symbol)
                        ml_prob_val = None
                        if ml_sig.get("ml_ready"):
                            ml_prob_val = float(ml_sig["ml_up_prob"])
                            sig.ml_up_prob = ml_prob_val
                            sig.mom_up_prob = float(ml_sig["mom_up_prob"] or 50.0)
                            sig.signal_grade = str(ml_sig["signal_grade"] or "")

                        # AUDIT FIX #7: Re-evaluate Direction AFTER live quote & ML overlay!
                        sig.direction_call, sig.option_side = determine_direction_call(
                            sig.ltp, sig.day_high, sig.day_low, sig.change_pct, sig.rsi_14, sig.volume_ratio, ml_up_prob=ml_prob_val
                        )
                        if sig.segment == "FO":
                            step = 50 if sig.ltp >= 1000 else (10 if sig.ltp >= 200 else 5)
                            atm = int(round(sig.ltp / step) * step)
                            sig.strike = f"{sig.symbol} {atm} {sig.option_side}" if sig.direction_call != "NO_TRADE" else f"{sig.symbol} NO TRADE"

                        if ml_sig.get("ml_ready"):
                            gcode = ml_sig.get("grade_code", "NEUTRAL")
                            if (sig.direction_call == "CE" and gcode in ("A_PLUS_BUY", "ML_BUY", "MOM_BUY")) or (
                                sig.direction_call == "PE" and gcode in ("A_PLUS_SELL", "ML_SELL", "MOM_SELL")
                            ):
                                sig.ml_bonus = float(ml_sig["score_bonus"])
                            elif (sig.direction_call == "CE" and gcode in ("A_PLUS_SELL", "ML_SELL")) or (
                                sig.direction_call == "PE" and gcode in ("A_PLUS_BUY", "ML_BUY")
                            ):
                                sig.ml_bonus = -10.0
                            else:
                                sig.ml_bonus = 0.0
                        sig = compute_score(sig, self.weights)
                        rows.append(sig)

            rows.sort(key=lambda x: x.score, reverse=True)
            if rows:
                self.universe_rows = rows
                self.stock_map = {r.symbol: r for r in rows}
                self.refresh_active_positions_live(total_capital=capital)
                if self.active_positions:
                    self.save_active_positions()

                min_sc = self.paper_min_score if paper_mode else self.live_min_score
                for r in rows:
                    if r.symbol in self.active_positions:
                        r.pipeline_status = "BOUGHT (ACTIVE)"
                        r.pipeline_note = "Position currently open"
                        continue
                    score_ok = r.score >= min_sc
                    strong_breakout = abs(r.change_pct) >= 2.5 and r.volume_ratio >= 1.5
                    if paper_mode:
                        vol_ok = r.volume_ratio >= 0.8
                        rsi_ok = (r.option_side == "CE" and 42 <= r.rsi_14 <= 85) or (r.option_side == "PE" and 15 <= r.rsi_14 <= 58)
                    else:
                        vol_ok = r.volume_ratio >= 1.3
                        rsi_ok = (r.option_side == "CE" and 52 <= r.rsi_14 <= 80) or (r.option_side == "PE" and 20 <= r.rsi_14 <= 48)
                    tech_ok = (vol_ok and rsi_ok) or strong_breakout
                    risk_pts = max(0.01, r.entry - r.sl)
                    rr = round((r.target - r.entry) / risk_pts, 2)
                    risk_ok = rr >= 2.0
                    if score_ok and tech_ok and risk_ok:
                        r.pipeline_status = "BUY READY"
                    elif not score_ok:
                        r.pipeline_status = "LOW SCORE"
                    elif not tech_ok:
                        r.pipeline_status = "RSI/VOL WAIT"
                    else:
                        r.pipeline_status = "RISK WAIT"

                top_cands = rows[:15]
                evaluated = []
                with ThreadPoolExecutor(max_workers=6) as pex:
                    fut_map = {pex.submit(self.evaluate_4stage_pipeline, c, capital, paper_mode): c for c in top_cands}
                    for fut in as_completed(fut_map):
                        cand = fut_map[fut]
                        try:
                            rep = fut.result()
                            if cand.symbol in self.active_positions:
                                cand.pipeline_status = "BOUGHT (ACTIVE)"
                                rep["decision"] = "BOUGHT"
                            evaluated.append((cand, rep))
                        except Exception:
                            continue

                evaluated.sort(key=lambda pair: (0 if pair[1]["decision"] in ("EXECUTE", "BOUGHT") else 1, -pair[0].score))

                max_pos = self.paper_max_positions if paper_mode else 1
                final_logs = []
                for cand, rep in evaluated:
                    if paper_mode and auto_trade and rep["decision"] == "EXECUTE" and cand.symbol not in self.active_positions and len(self.active_positions) < max_pos:
                        opened, err_reason = self.open_trade(cand, capital, paper_mode, cand.pipeline_note)
                        if opened:
                            cand.pipeline_status = "BOUGHT (ACTIVE)"
                            rep["decision"] = "BOUGHT"
                        elif err_reason:
                            rep["stage4_risk"] = err_reason[:45]
                            rep["decision"] = "LOW CASH"
                    elif cand.symbol in self.active_positions:
                        cand.pipeline_status = "BOUGHT (ACTIVE)"
                        rep["decision"] = "BOUGHT"
                    final_logs.append(rep)

                if final_logs:
                    self.pipeline_logs = final_logs[:25]
                    self.store.save_json("pipeline_logs.json", self.pipeline_logs, sync_github=True, commit_msg="chore(pipeline): update 4-stage passed stocks [skip ci]")

                self._populate_estimated_costs(rows, capital, paper_mode)
                self.save_scan_snapshot(rows)
            else:
                self.last_error = "NSE डेटा प्राप्त नहीं हो पाया (Yahoo Finance rate-limit या नेटवर्क चेक करें)।"
            self.last_scan = ist_time_str()
            return self.universe_rows
        finally:
            self.is_scanning = False
            self._scan_lock.release()

    def run_training(self) -> dict:
        res = train_from_journal(self.csv_path, self.weights_path)
        self.weights = load_weights(self.weights_path)
        if self.github_repo and self.github_token and self.weights_path.exists():
            try:
                save_text_to_github(
                    self.github_repo,
                    f"{self.gh_folder}/{self.weights_path.name}",
                    self.github_token,
                    self.weights_path.read_text(encoding="utf-8"),
                    "chore(ml): update calibrated model weights [skip ci]",
                    self.github_branch,
                )
            except Exception:
                pass
        return res

    def save_scan_snapshot(self, rows: list[StockSignal]) -> None:
        buf = io.StringIO()
        fieldnames = ["timestamp_ist", "rank", "symbol", "segment", "price_source", "score", "oi_strength", "ltp", "change_pct", "volume_ratio", "rsi_14", "changing_oi", "tick_size", "entry", "sl", "target", "est_qty", "est_cost", "pipeline_status", "reasons"]
        writer = csv.DictWriter(buf, fieldnames=fieldnames)
        writer.writeheader()
        ts = ist_now_str()
        for idx, r in enumerate(rows, start=1):
            writer.writerow({
                "timestamp_ist": ts,
                "rank": idx,
                "symbol": r.symbol,
                "segment": r.segment,
                "price_source": r.price_source,
                "score": r.score,
                "oi_strength": r.oi_strength,
                "ltp": r.ltp,
                "change_pct": r.change_pct,
                "volume_ratio": r.volume_ratio,
                "rsi_14": r.rsi_14,
                "changing_oi": r.oi_label,
                "tick_size": r.tick_size,
                "entry": r.entry,
                "sl": r.sl,
                "target": r.target,
                "est_qty": r.est_qty,
                "est_cost": r.est_cost,
                "pipeline_status": r.pipeline_status,
                "reasons": r.reasons,
            })
        csv_text = buf.getvalue()
        self.scan_csv_path.write_text(csv_text, encoding="utf-8")
        if self.github_repo and self.github_token:
            try:
                save_text_to_github(
                    self.github_repo,
                    f"{self.gh_folder}/{self.scan_csv_path.name}",
                    self.github_token,
                    csv_text,
                    f"chore(scan): update {self.gh_folder}/{self.scan_csv_path.name} ({ts}) [skip ci]",
                    self.github_branch,
                )
                self.last_github_sync = ist_time_str()
            except Exception as exc:
                self.last_github_sync = f"Sync error: {str(exc)[:40]}"

    def _append_trade_csv(self, trade: dict) -> None:
        fieldnames = ["trade_id", "date_ist", "time_ist", "symbol", "segment", "price_source", "quote_status", "order_id", "strike", "score", "tick_size", "entry", "current_price", "sl", "target", "qty", "invested_amount", "free_cash_after", "pnl", "pnl_pct", "status", "closed_by", "mode", "reasons"]
        row = {
            "trade_id": trade.get("trade_id", ""),
            "date_ist": datetime.datetime.now(IST).strftime("%Y-%m-%d"),
            "time_ist": trade.get("exit_time") or trade.get("entry_time") or ist_time_str(),
            "symbol": trade["symbol"],
            "segment": trade.get("segment", "EQ"),
            "price_source": trade.get("price_source", "LIVE NSE"),
            "quote_status": trade.get("quote_status", "LIVE_VERIFIED"),
            "order_id": trade.get("order_id", ""),
            "strike": trade["strike"],
            "score": trade["score"],
            "tick_size": trade.get("tick_size", 0.05),
            "entry": trade["entry"],
            "current_price": trade.get("current_price", trade["entry"]),
            "sl": trade["sl"],
            "target": trade["target"],
            "qty": trade["qty"],
            "invested_amount": trade.get("invested_amount", round(float(trade["entry"]) * int(trade["qty"]), 2)),
            "free_cash_after": trade.get("free_cash_after", ""),
            "pnl": trade.get("pnl", 0.0),
            "pnl_pct": trade.get("pnl_pct", 0.0),
            "status": trade["status"],
            "closed_by": trade.get("closed_by", "OPEN"),
            "mode": trade.get("mode", "PAPER"),
            "reasons": trade.get("reasons", ""),
        }
        existing_rows = []
        if self.csv_path.exists() and self.csv_path.stat().st_size > 0:
            try:
                with self.csv_path.open("r", newline="", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    old_fields = reader.fieldnames or []
                    if old_fields != fieldnames:
                        for old_r in reader:
                            existing_rows.append({k: old_r.get(k, "") for k in fieldnames})
            except Exception:
                existing_rows = []

        if existing_rows:
            with self.csv_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(existing_rows)
                writer.writerow(row)
        else:
            exists = self.csv_path.exists() and self.csv_path.stat().st_size > 0
            with self.csv_path.open("a", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                if not exists:
                    writer.writeheader()
                writer.writerow(row)

        self.trade_history.insert(0, row)
        self.trade_history = self.trade_history[:80]

        if self.github_repo and self.github_token:
            try:
                save_text_to_github(
                    self.github_repo,
                    f"{self.gh_folder}/{self.csv_path.name}",
                    self.github_token,
                    self.csv_path.read_text(encoding="utf-8"),
                    f"chore(trades): log {trade['symbol']} {trade['status']} [skip ci]",
                    self.github_branch,
                )
            except Exception:
                pass
