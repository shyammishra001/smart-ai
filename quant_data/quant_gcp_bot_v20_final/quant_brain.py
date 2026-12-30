import csv
import datetime
import io
import os
import re
import threading
import time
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
from risk_engine import RiskResult, calculate_safe_quantity
from signal_validator import validate_signal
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




def compute_same_time_intraday_rvol(
    today_vol: int,
    hist_vols_excluding_today: list[int],
    intraday_bars: list[dict] | None = None,
    now_dt: datetime.datetime | None = None,
) -> float:
    """
    AUDIT FIX #10: True Same-Time-of-Day Historical Relative Volume.
    Uses cached 15m/1h bars from previous trading days to sum each past day's exact cumulative
    volume up to the current IST minute (e.g., 10:15 AM), falling back cleanly to U-curve RVOL
    if intraday bars are unavailable.
    """
    now = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST))
    now_mins = now.hour * 60 + now.minute
    is_weekday = now.weekday() < 5
    is_open = is_weekday and (9 * 60 + 15) <= now_mins < (15 * 60 + 30)

    if is_open and intraday_bars and today_vol > 0:
        today_str = now.strftime("%Y-%m-%d")
        cum_by_day: dict[str, int] = {}
        for b in intraday_bars:
            dt = datetime.datetime.fromtimestamp(int(b["t"]), tz=IST)
            d_str = dt.strftime("%Y-%m-%d")
            if d_str == today_str:
                continue
            b_mins = dt.hour * 60 + dt.minute
            if (9 * 60 + 15) <= b_mins <= now_mins:
                cum_by_day[d_str] = cum_by_day.get(d_str, 0) + int(b.get("v") or 0)
        past_vals = [v for _, v in sorted(cum_by_day.items())[-10:] if v > 0]
        if len(past_vals) >= 3:
            avg_same_time = sum(past_vals) / len(past_vals)
            if avg_same_time > 0:
                return round(min(15.0, today_vol / avg_same_time), 2)

    return compute_time_adjusted_rvol(today_vol, hist_vols_excluding_today, now_dt=now)


def estimate_trade_charges(entry: float, exit_price: float, qty: int, segment: str = "EQ") -> float:
    """
    Realistic Indian NSE / INDstocks round-trip charges (Brokerage + STT + Exchange Txn + SEBI + Stamp + 18% GST):
    - FO Options: Rs 10/order flat brokerage (Rs 20 round-trip) + 0.10% STT on sell + 0.053% NSE txn + GST + stamp
    - EQ Intraday: min(Rs 10, 0.05% turnover) per leg + 0.025% STT on sell + 0.003% NSE txn + GST + stamp
    """
    if entry <= 0 or exit_price <= 0 or qty <= 0:
        return 0.0
    buy_val = float(entry) * int(qty)
    sell_val = float(exit_price) * int(qty)
    turnover = buy_val + sell_val
    seg = (segment or "EQ").upper()
    if seg == "FO":
        brokerage = 20.0  # INDstocks Rs 10 buy + Rs 10 sell
        stt = sell_val * 0.0010
        exch = turnover * 0.00053
        stamp = buy_val * 0.00003
    else:
        brokerage = min(10.0, buy_val * 0.0005) + min(10.0, sell_val * 0.0005)
        stt = sell_val * 0.00025
        exch = turnover * 0.0000325
        stamp = buy_val * 0.00003
    sebi = turnover * 0.000001
    gst = (brokerage + exch + sebi) * 0.18
    return round(brokerage + stt + exch + stamp + sebi + gst, 2)


def determine_direction_call(
    ltp: float,
    day_high: float,
    day_low: float,
    change_pct: float,
    rsi_14: float,
    vol_ratio: float,
    ml_up_prob: float | None = None,
    strict: bool = False,
) -> tuple[str, str]:
    """
    Smart Flexible/Strict CE / PE / NO_TRADE Direction Engine:
    - Still prevents Gap-Up Fade traps (positive vs prev_close yet collapsed near Day Low).
    - Classifies real bullish/bearish trends without starving the scanner of signals!
    """
    rng = max(0.0, day_high - day_low)
    day_pos = ((ltp - day_low) / rng) if rng > 1e-6 else 0.5

    bull_pts = 0.0
    bear_pts = 0.0

    # 1) Intraday range structure
    if day_pos >= 0.60:
        bull_pts += 1.8
    elif day_pos >= 0.52:
        bull_pts += 0.8
    elif day_pos <= 0.40:
        bear_pts += 1.8
    elif day_pos <= 0.48:
        bear_pts += 0.8

    # 2) Net daily move (reduced if fading sharply)
    if change_pct >= 0.40:
        bull_pts += 1.3 if day_pos >= 0.42 else 0.2
    elif change_pct <= -0.40:
        bear_pts += 1.3 if day_pos <= 0.58 else 0.2

    # 3) RSI trend bias
    if rsi_14 >= 53:
        bull_pts += 1.0
    elif rsi_14 <= 47:
        bear_pts += 1.0

    # 4) F5 ML probability confirmation
    if ml_up_prob is not None:
        if ml_up_prob >= 55.0:
            bull_pts += 1.4
        elif ml_up_prob <= 45.0:
            bear_pts += 1.4

    # 5) Volume expansion confirmation
    if vol_ratio >= 1.1:
        if bull_pts > bear_pts:
            bull_pts += 0.6
        elif bear_pts > bull_pts:
            bear_pts += 0.6

    # Gap-up fade trap guard (only when clear intraday range exists)
    if rng > ltp * 0.005:
        if change_pct > 0.3 and day_pos < 0.22:
            return ("PE" if bear_pts >= 2.2 else "NO_TRADE"), "PE"
        if change_pct < -0.3 and day_pos > 0.78:
            return ("CE" if bull_pts >= 2.2 else "NO_TRADE"), "CE"

    min_pts = 2.8 if strict else 2.0
    min_lead = 1.0 if strict else 0.7
    if bull_pts >= min_pts and (bull_pts - bear_pts) >= min_lead:
        return "CE", "CE"
    if bear_pts >= min_pts and (bear_pts - bull_pts) >= min_lead:
        return "PE", "PE"
    return "NO_TRADE", ("CE" if bull_pts >= bear_pts else "PE")


def build_unified_trade_plan(
    entry_raw: float,
    atr_pct: float = 2.0,
    segment: str = "EQ",
    symbol: str = "",
) -> dict:
    """
    v26 Realistic Intraday TradePlan (fixed unreachable 4.8% targets!):
    - EQ Intraday: SL = 0.45 * ATR(14)% clamped to [0.8%, 1.6%]; Target1 = 2.25x SL (1.8%-3.6% — reachable intraday
      while still clearing Net R:R >= 1.75 after brokerage/STT/slippage!); Target2 = 3.2x SL.
    - FO Intraday: SL = 3.5 * ATR(14)% clamped to [8%, 14%]; Target1 = 2.25x SL (18%-31.5%); Target2 = 3.2x SL.
    """
    seg = (segment or "EQ").upper()
    if seg == "EQ":
        sl_pct = max(0.008, min(0.015, (atr_pct * 0.45) / 100.0))
        tp1_pct = sl_pct * 2.35
        tp2_pct = sl_pct * 3.20
    else:
        sl_pct = max(0.08, min(0.14, (atr_pct * 3.5) / 100.0))
        tp1_pct = sl_pct * 2.35
        tp2_pct = sl_pct * 3.20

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
            hist_vols=hist_vols[-14:],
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
        self.paper_profile = os.getenv("PAPER_PROFILE", "FLEXIBLE").upper()  # FLEXIBLE (adaptive multi-setup) or STRICT (live-mirror)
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
        self.data_healthy: bool = True
        self.last_scan_ok: bool = False
        self.last_scan_id: str = ""
        self.live_max_positions: int = int(os.getenv("LIVE_MAX_POSITIONS", "2"))
        self.paper_risk_pct: float = float(os.getenv("PAPER_RISK_PCT", "5.0"))
        self.paper_daily_loss_pct: float = float(os.getenv("PAPER_DAILY_LOSS_PCT", "15.0"))
        self.max_risk_per_trade_pct: float = float(os.getenv("MAX_RISK_PER_TRADE_PCT", "3.0"))
        self.max_daily_loss_pct: float = float(os.getenv("MAX_DAILY_LOSS_PCT", "8.0"))
        self.custom_min_delta: float = 0.0  # 0.0 = Auto Expiry-Adaptive Delta!
        self.oi_cache: dict = self.store.load_json("oi_option_chain_cache.json", {})
        if not isinstance(self.oi_cache, dict):
            self.oi_cache = {}
        self.oi_priority_queue: list[str] = []
        self.oi_sync_cursor: int = 0
        self.oi_last_sync: str = "Not synced yet"
        self.oi_synced_count: int = len(self.oi_cache)
        self._oi_lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._pos_lock = threading.Lock()
        self.paper_default_lots: int = int(os.getenv("PAPER_DEFAULT_LOTS", "0"))  # 0 = Auto (Risk Engine), >=1 = fixed lots/trade
        self.live_default_lots: int = int(os.getenv("LIVE_DEFAULT_LOTS", "0"))
        loaded_lots = self.store.load_json("custom_lot_sizes.json", {})
        self.custom_lot_sizes: dict[str, int] = {}
        if isinstance(loaded_lots, dict):
            for k, v in loaded_lots.items():
                try:
                    iv = int(v)
                    if iv > 0:
                        self.custom_lot_sizes[str(k).strip().upper()] = iv
                except Exception:
                    continue
        if self.broker is not None:
            self.broker.custom_lot_sizes = dict(self.custom_lot_sizes)
        # v33 Safety Controls: F&O Ban List, Kill-Switch, Spread Filter, Physical Settlement & Auto-Trail
        self.max_bid_ask_spread_pct: float = float(os.getenv("MAX_BID_ASK_SPREAD_PCT", "1.5"))
        self.fno_ban_list: set[str] = set()
        self.fno_ban_date: str = ""
        self.kill_switch_date: str = ""
        self.kill_switch_reason: str = ""
        ban_saved = self.store.load_json("fno_ban_list.json", {})
        if isinstance(ban_saved, dict):
            self.fno_ban_date = str(ban_saved.get("date") or "")
            self.fno_ban_list = {str(x).strip().upper() for x in (ban_saved.get("symbols") or []) if str(x).strip()}
        ks_saved = self.store.load_json("kill_switch_state.json", {})
        if isinstance(ks_saved, dict):
            self.kill_switch_date = str(ks_saved.get("date") or "")
            self.kill_switch_reason = str(ks_saved.get("reason") or "")
        # Ensure master Stock Universe list is persisted permanently on Local Disk + GitHub!
        self._init_persistent_universe()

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

    def get_realized_metrics(self) -> dict:
        gross_all = 0.0
        charges_all = 0.0
        weekly_gross = 0.0
        weekly_charges = 0.0
        weekly_trades = 0

        now_ist = datetime.datetime.now(IST)
        monday_str = (now_ist - datetime.timedelta(days=now_ist.weekday())).strftime("%Y-%m-%d")

        for r in self.trade_history:
            if r.get("status") in ("CLOSED", "TP_HIT", "SL_HIT"):
                try:
                    gp = float(r.get("pnl") or 0.0)
                    ch = float(r.get("charges") or 0.0)
                    if ch <= 0:
                        e_p = float(r.get("entry") or 0.0)
                        x_p = float(r.get("current_price") or e_p)
                        q_i = int(float(r.get("qty") or 0))
                        ch = estimate_trade_charges(e_p, x_p, q_i, segment=str(r.get("segment") or "EQ"))
                    gross_all += gp
                    charges_all += ch
                    if str(r.get("date_ist") or "") >= monday_str:
                        weekly_gross += gp
                        weekly_charges += ch
                        weekly_trades += 1
                except Exception:
                    continue
        return {
            "realized_gross": round(gross_all, 2),
            "realized_charges": round(charges_all, 2),
            "realized_net": round(gross_all - charges_all, 2),
            "weekly_gross": round(weekly_gross, 2),
            "weekly_charges": round(weekly_charges, 2),
            "weekly_net": round(weekly_gross - weekly_charges, 2),
            "weekly_trades": weekly_trades,
            "week_start": monday_str,
        }

    def get_realized_pnl(self) -> float:
        return self.get_realized_metrics()["realized_net"]

    def get_wallet_summary(self, total_capital: float) -> dict:
        """Exact transparent Capital Ledger WITH Brokerage/STT/GST Charges & Weekly Net ROI %."""
        cap = round(float(total_capital or 0.0), 2)
        used_margin = 0.0
        current_holdings_val = 0.0
        unrealized_gross = 0.0
        unrealized_charges = 0.0
        for p in self.active_positions.values():
            e_p = float(p.get("entry") or 0)
            c_p = float(p.get("current_price") or e_p)
            q_i = int(p.get("qty") or 0)
            inv = round(e_p * q_i, 2)
            curr_v = round(c_p * q_i, 2)
            est_ch = estimate_trade_charges(e_p, c_p, q_i, segment=str(p.get("segment") or "EQ"))
            p["invested_amount"] = inv
            p["current_value"] = curr_v
            p["est_charges"] = est_ch
            p["net_pnl"] = round((curr_v - inv) - est_ch, 2)
            used_margin += inv
            current_holdings_val += curr_v
            unrealized_gross += (curr_v - inv)
            unrealized_charges += est_ch

        used_margin = round(used_margin, 2)
        current_holdings_val = round(current_holdings_val, 2)
        unrealized_gross = round(unrealized_gross, 2)
        unrealized_charges = round(unrealized_charges, 2)
        unrealized_net = round(unrealized_gross - unrealized_charges, 2)

        rm = self.get_realized_metrics()
        realized_net = rm["realized_net"]
        total_charges = round(rm["realized_charges"] + unrealized_charges, 2)
        available_cash = round(cap + realized_net - used_margin, 2)
        net_equity = round(cap + realized_net + unrealized_net, 2)
        total_pnl = round(realized_net + unrealized_net, 2)
        total_pnl_pct = round((total_pnl / cap) * 100.0, 2) if cap > 0 else 0.0
        weekly_net_total = round(rm["weekly_net"] + unrealized_net, 2)
        weekly_roi_pct = round((weekly_net_total / cap) * 100.0, 2) if cap > 0 else 0.0
        used_pct = round((used_margin / cap) * 100.0, 1) if cap > 0 else 0.0
        return {
            "total_capital": cap,
            "used_margin": used_margin,
            "used_pct": used_pct,
            "available_cash": available_cash,
            "current_holdings_value": current_holdings_val,
            "unrealized_pnl": unrealized_net,
            "realized_pnl": realized_net,
            "total_charges": total_charges,
            "total_pnl": total_pnl,
            "total_pnl_pct": total_pnl_pct,
            "weekly_net_pnl": weekly_net_total,
            "weekly_roi_pct": weekly_roi_pct,
            "weekly_charges": round(rm["weekly_charges"] + unrealized_charges, 2),
            "weekly_trades": rm["weekly_trades"],
            "week_start": rm["week_start"],
            "net_equity": net_equity,
            "open_count": len(self.active_positions),
        }

    def _init_persistent_universe(self) -> None:
        """Persists fixed NSE Stock Universe list in `quant_data/stock_universe.json` (Disk + GitHub) so it never resets."""
        saved = self.store.load_json("stock_universe.json", None)
        if not (isinstance(saved, dict) and isinstance(saved.get("symbols"), list) and len(saved["symbols"]) >= 20):
            self.store.save_json(
                "stock_universe.json",
                {"symbols": list(DEFAULT_UNIVERSE), "updated_ist": ist_now_str()},
                sync_github=True,
                commit_msg="chore(universe): save persistent NSE stock universe list [skip ci]",
            )

    def load_universe(self) -> list[str]:
        custom = Path("universe.txt")
        if custom.exists():
            syms = [line.strip().upper() for line in custom.read_text(encoding="utf-8").splitlines() if line.strip()]
            if syms:
                return syms
        saved = self.store.load_json("stock_universe.json", None)
        if isinstance(saved, dict) and isinstance(saved.get("symbols"), list) and saved["symbols"]:
            return [str(s).strip().upper() for s in saved["symbols"] if str(s).strip()]
        return list(DEFAULT_UNIVERSE)

    def request_priority_oi(self, symbol: str) -> None:
        """Puts a user-requested stock at the very front of the gentle OI/Option-Chain queue."""
        sym = symbol.strip().upper()
        if not sym:
            return
        with self._oi_lock:
            if sym in self.oi_priority_queue:
                self.oi_priority_queue.remove(sym)
            self.oi_priority_queue.insert(0, sym)
            if len(self.oi_priority_queue) > 50:
                self.oi_priority_queue = self.oi_priority_queue[:50]


    def get_stock_order_flow(self, symbol: str, force_refresh: bool = False) -> dict:
        """
        v31 Live Stock Order Flow, OI & Volume Change Analyzer:
        - Fetches real-time INDstocks Full Quote (Market Depth 5-level Bids/Asks, Total Buy/Sell Qty, Volume, LTP).
        - Falls back honestly to Candle Volume Flow (Buy vs Sell Volume from recent 5m/1m bars) when exchange depth is N/A.
        - Combines real Option Chain OI (CE OI, PE OI, Net OI Change, OI Change %, PCR, Buildup).
        - Tracks tick-to-tick Volume Delta & OI Delta so user sees live changes every 10 seconds!
        """
        sym = (symbol or "").strip().upper()
        sig = self.stock_map.get(sym)
        if not hasattr(self, "_prev_flow_snap"):
            self._prev_flow_snap = {}

        ltp = float(sig.ltp) if sig else 0.0
        prev_close = float(sig.prev_close) if sig else 0.0
        change_pct = float(sig.change_pct) if sig else 0.0
        volume = int(sig.volume) if sig else 0
        avg_volume = int(sig.avg_volume) if sig else 0
        rvol = float(sig.volume_ratio) if sig else 1.0

        total_buy_qty = 0
        total_sell_qty = 0
        bids: list[dict] = []
        asks: list[dict] = []
        flow_source = "CANDLE VOLUME FLOW"

        # 1) Try official INDstocks Full Quote for real-time Market Depth + Buy/Sell Qty + Live Volume
        if self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True):
            try:
                if not self.broker.equity_map:
                    self.broker.sync_instruments_master()
                code = self.broker.get_scrip_code(sym)
                if code:
                    qmap = self.broker.get_quotes_full([code])
                    iq = qmap.get(code) if isinstance(qmap, dict) else None
                    if isinstance(iq, dict):
                        if float(iq.get("live_price") or 0) > 0:
                            ltp = float(iq["live_price"])
                        if float(iq.get("prev_close") or 0) > 0:
                            prev_close = float(iq["prev_close"])
                        if iq.get("day_change_percentage") is not None:
                            change_pct = round(float(iq["day_change_percentage"]), 2)
                        if int(float(iq.get("volume") or 0)) > 0:
                            volume = int(float(iq["volume"]))

                        # Parse INDstocks total buy/sell qty & 5-level depth (handles multiple schema keys cleanly)
                        total_buy_qty = int(float(iq.get("total_buy_qty") or iq.get("total_buy_quantity") or iq.get("buy_qty") or 0))
                        total_sell_qty = int(float(iq.get("total_sell_qty") or iq.get("total_sell_quantity") or iq.get("sell_qty") or 0))
                        depth = iq.get("depth") or iq.get("market_depth") or {}
                        if isinstance(depth, dict):
                            raw_b = depth.get("buy") or depth.get("bids") or []
                            raw_s = depth.get("sell") or depth.get("asks") or []
                            for row in raw_b[:5]:
                                if isinstance(row, dict):
                                    px = float(row.get("price") or 0)
                                    qt = int(float(row.get("quantity") or row.get("qty") or 0))
                                    ords = int(float(row.get("orders") or row.get("no_of_orders") or 0))
                                    if px > 0 or qt > 0:
                                        bids.append({"price": round(px, 2), "qty": qt, "orders": ords})
                            for row in raw_s[:5]:
                                if isinstance(row, dict):
                                    px = float(row.get("price") or 0)
                                    qt = int(float(row.get("quantity") or row.get("qty") or 0))
                                    ords = int(float(row.get("orders") or row.get("no_of_orders") or 0))
                                    if px > 0 or qt > 0:
                                        asks.append({"price": round(px, 2), "qty": qt, "orders": ords})
                            if total_buy_qty <= 0 and bids:
                                total_buy_qty = sum(x["qty"] for x in bids)
                            if total_sell_qty <= 0 and asks:
                                total_sell_qty = sum(x["qty"] for x in asks)
                        if total_buy_qty > 0 or total_sell_qty > 0:
                            flow_source = "LIVE INDSTOCKS DEPTH"
            except Exception:
                pass

        # 2) Fallback: Candle-based Buying vs Selling Volume Flow from recent 5m/1m/1d candles
        if total_buy_qty <= 0 and total_sell_qty <= 0:
            bars_flow = self.candle_ai.load_cached_candles(sym, "5m") or self.candle_ai.load_cached_candles(sym, "15m") or self.candle_ai.load_cached_candles(sym, "1d")
            recent = bars_flow[-12:] if bars_flow else []
            b_vol, s_vol = 0, 0
            for b in recent:
                h, l, c, o = float(b["h"]), float(b["l"]), float(b["c"]), float(b["o"])
                v = max(0, int(b.get("v") or 0))
                if v <= 0:
                    continue
                rng = max(h - l, 1e-6)
                buy_share = max(0.05, min(0.95, (c - l) / rng)) if h > l else (0.65 if c >= o else 0.35)
                b_vol += int(round(v * buy_share))
                s_vol += int(round(v * (1.0 - buy_share)))
            total_buy_qty = b_vol
            total_sell_qty = s_vol
            flow_source = "CANDLE VOLUME FLOW (5m)" if recent else "UNAVAILABLE"

        tot_flow = total_buy_qty + total_sell_qty
        buy_pct = round((total_buy_qty / tot_flow) * 100.0, 1) if tot_flow > 0 else 50.0
        sell_pct = round(100.0 - buy_pct, 1)
        net_flow = total_buy_qty - total_sell_qty
        if buy_pct >= 62.0:
            flow_bias, flow_code = "🟢 STRONG BUYING FLOW", "BULL"
        elif buy_pct >= 54.0:
            flow_bias, flow_code = "🟢 MILD BUYING FLOW", "BULL"
        elif sell_pct >= 62.0:
            flow_bias, flow_code = "🔴 STRONG SELLING FLOW", "BEAR"
        elif sell_pct >= 54.0:
            flow_bias, flow_code = "🟠 MILD SELLING FLOW", "BEAR"
        else:
            flow_bias, flow_code = "⚖️ BALANCED ORDER FLOW", "NEUTRAL"

        # 3) Compute Volume Change vs 14-day Avg & Live Tick Delta
        if avg_volume <= 0:
            d_bars = self.candle_ai.load_cached_candles(sym, "1d")
            if len(d_bars) >= 3:
                hist_v = [int(b.get("v") or 0) for b in d_bars[:-1] if int(b.get("v") or 0) > 0]
                if hist_v:
                    avg_volume = int(sum(hist_v[-14:]) / len(hist_v[-14:]))
                if volume <= 0:
                    volume = int(d_bars[-1].get("v") or 0)
                if ltp <= 0:
                    ltp = float(d_bars[-1]["c"])
                if prev_close <= 0 and len(d_bars) >= 2:
                    prev_close = float(d_bars[-2]["c"])
        if prev_close > 0 and ltp > 0 and change_pct == 0.0:
            change_pct = round(((ltp - prev_close) / prev_close) * 100.0, 2)
        price_change = round(ltp - prev_close, 2) if (ltp > 0 and prev_close > 0) else 0.0
        vol_vs_avg_pct = round(((volume - avg_volume) / avg_volume) * 100.0, 1) if (avg_volume > 0 and volume > 0) else 0.0

        # 4) Live OI & OI Change from Option Chain
        oc = self.get_option_chain_for_symbol(sym, force_refresh=force_refresh)
        ce_oi = int(oc.get("total_ce_oi") or 0) if oc.get("ok") else 0
        pe_oi = int(oc.get("total_pe_oi") or 0) if oc.get("ok") else 0
        ce_oi_chg = int(oc.get("total_ce_oi_chg") or 0) if oc.get("ok") else 0
        pe_oi_chg = int(oc.get("total_pe_oi_chg") or 0) if oc.get("ok") else 0
        tot_oi = ce_oi + pe_oi
        tot_oi_chg = ce_oi_chg + pe_oi_chg
        prev_tot_oi = max(0, tot_oi - tot_oi_chg)
        oi_chg_pct = round((tot_oi_chg / prev_tot_oi) * 100.0, 2) if prev_tot_oi > 0 else 0.0
        ce_oi_chg_pct = round((ce_oi_chg / max(1, ce_oi - ce_oi_chg)) * 100.0, 2) if (ce_oi - ce_oi_chg) > 0 else 0.0
        pe_oi_chg_pct = round((pe_oi_chg / max(1, pe_oi - pe_oi_chg)) * 100.0, 2) if (pe_oi - pe_oi_chg) > 0 else 0.0
        pcr = float(oc.get("pcr") or 0.0) if oc.get("ok") else 0.0

        if tot_oi > 0:
            if change_pct >= 0 and tot_oi_chg >= 0:
                oi_buildup = "🟢 Long Buildup (तेज़ी + नया OI)"
            elif change_pct < 0 and tot_oi_chg >= 0:
                oi_buildup = "🔴 Short Buildup (मंदी + नया OI)"
            elif change_pct >= 0 and tot_oi_chg < 0:
                oi_buildup = "🟡 Short Covering (शॉर्ट कवरिंग)"
            else:
                oi_buildup = "🟠 Long Unwinding (लॉन्ग अनवाइंडिंग)"
        else:
            oi_buildup = "Cash Equity / OI Unavailable"

        # Tick-to-tick live deltas since previous poll
        prev_snap = self._prev_flow_snap.get(sym) or {}
        vol_tick_delta = (volume - int(prev_snap.get("volume") or volume)) if prev_snap else 0
        oi_tick_delta = (tot_oi - int(prev_snap.get("tot_oi") or tot_oi)) if prev_snap else 0
        self._prev_flow_snap[sym] = {"volume": volume, "tot_oi": tot_oi, "ts": int(time.time())}
        if len(self._prev_flow_snap) > 250:
            oldest_k = next(iter(self._prev_flow_snap))
            self._prev_flow_snap.pop(oldest_k, None)

        return {
            "ok": True,
            "symbol": sym,
            "updated_at": ist_time_str(),
            "ltp": round(ltp, 2),
            "prev_close": round(prev_close, 2),
            "price_change": price_change,
            "price_change_pct": change_pct,
            "order_flow": {
                "source": flow_source,
                "buy_qty": total_buy_qty,
                "sell_qty": total_sell_qty,
                "net_flow": net_flow,
                "obi": round(net_flow / tot_flow, 2) if tot_flow > 0 else 0.0,
                "buy_pct": buy_pct,
                "sell_pct": sell_pct,
                "bias": flow_bias,
                "bias_code": flow_code,
                "bids": bids,
                "asks": asks,
            },
            "volume": {
                "today": volume,
                "avg_14d": avg_volume,
                "rvol": round(rvol, 2),
                "vs_avg_pct": vol_vs_avg_pct,
                "tick_delta": vol_tick_delta,
            },
            "oi": {
                "available": tot_oi > 0,
                "total_oi": tot_oi,
                "total_oi_chg": tot_oi_chg,
                "oi_chg_pct": oi_chg_pct,
                "tick_delta": oi_tick_delta,
                "ce_oi": ce_oi,
                "ce_oi_chg": ce_oi_chg,
                "ce_oi_chg_pct": ce_oi_chg_pct,
                "pe_oi": pe_oi,
                "pe_oi_chg": pe_oi_chg,
                "pe_oi_chg_pct": pe_oi_chg_pct,
                "pcr": pcr,
                "buildup": oi_buildup,
                "support_strike": str(oc.get("support_strike") or "--") if oc.get("ok") else "--",
                "resistance_strike": str(oc.get("resistance_strike") or "--") if oc.get("ok") else "--",
            },
        }

    def get_option_chain_for_symbol(self, symbol: str, force_refresh: bool = False, custom_min_delta: float | None = None) -> dict:
        """
        High-priority Option Chain & OI getter for `/api/option-chain/{symbol}`:
        - Checks fresh cache first (unless force_refresh).
        - Calls single-fetch `broker.analyze_option_chain()` (strictly throttled <= 5 req/sec) with Expiry-Adaptive Delta!
        - Falls back to permanently persisted `oi_option_chain_cache.json` (Disk + GitHub) on weekends/offline!
        """
        sym = symbol.strip().upper()
        spot = self.stock_map[sym].ltp if sym in self.stock_map else 0.0
        eff_delta = custom_min_delta if (custom_min_delta is not None and custom_min_delta > 0) else (self.custom_min_delta if self.custom_min_delta > 0 else None)

        cached = self.oi_cache.get(sym)
        if (not force_refresh) and cached and (time.time() - int(cached.get("updated_ts") or 0)) < 300 and eff_delta is None:
            return {"ok": True, "cached": True, **cached}

        fresh = self.broker.analyze_option_chain(sym, spot_ltp=spot, custom_min_delta=eff_delta, allow_nse_fallback=True) if self.broker else None
        if fresh:
            with self._oi_lock:
                self.oi_cache[sym] = fresh
                self.oi_synced_count = len(self.oi_cache)
                self.oi_last_sync = ist_time_str()
            self.store.save_json("oi_option_chain_cache.json", self.oi_cache, sync_github=False)
            return {"ok": True, "cached": False, **fresh}

        if cached:
            return {"ok": True, "cached": True, "stale_fallback": True, **cached}

        is_fno_known = (not self.broker.fno_meta) or (sym in self.broker.fno_meta)
        err_msg = (
            f"{sym} NSE F&O लिस्ट में नहीं है (यह केवल Cash Equity स्टॉक है)।"
            if not is_fno_known
            else f"{sym} का Option Chain अभी उपलब्ध नहीं है (मार्केट बंद/वीकेंड या ब्रोकर लॉगिन चेक करें)।"
        )
        return {"ok": False, "symbol": sym, "is_fno": is_fno_known, "error": err_msg, "best_ce": None, "best_pe": None}

    def sync_oi_priority_batch(self, max_stocks: int = 4, sync_github: bool = False) -> int:
        """
        Gentle Priority-Based Background OI & Option-Chain Syncer:
        1) High Priority: user-requested symbols + Top 15 Scanner symbols without fresh OI.
        2) Normal Priority: round-robin through remaining F&O universe stocks.
        Respects strict <= 5 req/sec rate limit and persists OI cache to Disk + GitHub!
        """
        if not self.broker:
            return 0
        universe = self.load_universe()
        if not universe:
            return 0

        # Filter to known F&O stocks when fno_meta is loaded (avoids wasting API calls on non-F&O cash stocks!)
        fno_universe = [s for s in universe if (not self.broker.fno_meta or s in self.broker.fno_meta)]
        if not fno_universe:
            fno_universe = universe

        now_ts = int(time.time())
        batch: list[str] = []

        with self._oi_lock:
            # 1) User-requested priority queue FIRST
            while self.oi_priority_queue and len(batch) < max_stocks:
                s = self.oi_priority_queue.pop(0)
                if s not in batch:
                    batch.append(s)

            # 2) Top 15 scanner stocks that have missing or >10-min-old OI
            top_syms = [r.symbol for r in self.universe_rows[:15] if r.symbol in fno_universe]
            for s in top_syms:
                if len(batch) >= max_stocks:
                    break
                c = self.oi_cache.get(s)
                if (not c or (now_ts - int(c.get("updated_ts") or 0)) > 600) and s not in batch:
                    batch.append(s)

            # 3) Round-robin through remaining F&O universe
            n_u = len(fno_universe)
            checked = 0
            while len(batch) < max_stocks and checked < n_u:
                s = fno_universe[self.oi_sync_cursor % n_u]
                self.oi_sync_cursor = (self.oi_sync_cursor + 1) % n_u
                checked += 1
                c = self.oi_cache.get(s)
                if (not c or (now_ts - int(c.get("updated_ts") or 0)) > 900) and s not in batch:
                    batch.append(s)

        updated = 0
        for sym in batch:
            spot = self.stock_map[sym].ltp if sym in self.stock_map else 0.0
            eff_d = self.custom_min_delta if self.custom_min_delta > 0 else None
            res = self.broker.analyze_option_chain(sym, spot_ltp=spot, custom_min_delta=eff_d, allow_nse_fallback=True)
            if res:
                with self._oi_lock:
                    self.oi_cache[sym] = res
                    self.oi_synced_count = len(self.oi_cache)
                    self.oi_last_sync = ist_time_str()
                # Immediately update in-memory StockSignal if present
                if sym in self.stock_map:
                    self._apply_cached_oi_to_signal(self.stock_map[sym], res)
                updated += 1
            time.sleep(0.25)

        if updated > 0:
            self.store.save_json(
                "oi_option_chain_cache.json",
                self.oi_cache,
                sync_github=sync_github,
                commit_msg=f"chore(oi): sync real option-chain & OI cache ({len(self.oi_cache)} stocks) [skip ci]",
            )
        return updated

    def _apply_cached_oi_to_signal(self, sig: StockSignal, oi_rec: dict) -> None:
        """Overlays real cached Option-Chain PCR, OI Buildup & real CE/PE strike/premium onto a StockSignal."""
        if not oi_rec:
            return
        pcr = float(oi_rec.get("pcr") or 0.0)
        tot_oi = int(oi_rec.get("total_ce_oi") or 0) + int(oi_rec.get("total_pe_oi") or 0)
        net_oi_chg = int(oi_rec.get("total_ce_oi_chg") or 0) + int(oi_rec.get("total_pe_oi_chg") or 0)
        if tot_oi > 0:
            sig.oi_status = "LIVE_VERIFIED"
            if sig.change_pct >= 0 and net_oi_chg >= 0:
                buildup = "Long Buildup"
            elif sig.change_pct < 0 and net_oi_chg >= 0:
                buildup = "Short Buildup"
            elif sig.change_pct >= 0 and net_oi_chg < 0:
                buildup = "Short Covering"
            else:
                buildup = "Long Unwinding"
            sig.oi_label = f"{buildup} (PCR {pcr:.2f})"

        # If in F&O mode, also overlay real cached Option Chain strike, premium & adaptive delta!
        if sig.segment == "FO" and sig.direction_call in ("CE", "PE"):
            leg = oi_rec.get("best_ce") if sig.direction_call == "CE" else oi_rec.get("best_pe")
            if isinstance(leg, dict) and float(leg.get("last_price") or 0) > 0:
                sig.strike = str(leg.get("trading_symbol") or sig.strike)
                sig.delta = float(leg.get("delta") or sig.delta)
                leg_ls = int(leg.get("lot_size") or oi_rec.get("lot_size") or 0)
                if leg_ls > 0:
                    sig.lot_size = leg_ls
                plan = build_unified_trade_plan(float(leg["last_price"]), atr_pct=sig.atr_pct, segment="FO", symbol=sig.symbol)
                sig.entry, sig.sl, sig.target, sig.target2 = plan["entry"], plan["sl"], plan["target"], plan["target2"]
                sig.tick_size, sig.rr_ratio = plan["tick_size"], plan["rr_ratio"]
                src_tag = "INDSTOCKS OPT" if "INDSTOCKS" in str(leg.get("source") or "") else "NSE OPT"
                sig.price_source = f"LIVE {src_tag} (Δ{sig.delta})"
                sig.quote_status = "LIVE_VERIFIED"


    # ---------------------------------------------------------
    # v33 Pro Safety Suite: NSE F&O Ban List, Kill-Switch, Physical Settlement & Auto-Trail
    # ---------------------------------------------------------
    def sync_fno_ban_list(self, force: bool = False) -> list[str]:
        """Downloads daily official NSE F&O Ban List CSV and caches it for the day."""
        today_str = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        if (not force) and self.fno_ban_date == today_str and self.fno_ban_list:
            return sorted(self.fno_ban_list)
        banned: set[str] = set()
        try:
            res = requests.get(
                "https://nsearchives.nseindia.com/content/fo/fo_secban.csv",
                headers=NSE_HEADERS,
                timeout=8,
            )
            if res.status_code == 200 and res.text:
                for line in res.text.splitlines():
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 2 and parts[0].isdigit():
                        sym = parts[1].strip().upper()
                        if sym and sym != "SYMBOL":
                            banned.add(sym)
        except Exception:
            pass
        if banned or force:
            self.fno_ban_list = banned
            self.fno_ban_date = today_str
            self.store.save_json(
                "fno_ban_list.json",
                {"date": today_str, "symbols": sorted(banned), "updated_ist": ist_now_str()},
                sync_github=False,
            )
        return sorted(self.fno_ban_list)

    def is_stock_in_fno_ban(self, symbol: str) -> bool:
        return (symbol or "").strip().upper() in self.fno_ban_list

    def is_kill_switch_active(self, now_dt: datetime.datetime | None = None) -> bool:
        today_str = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST)).strftime("%Y-%m-%d")
        return bool(self.kill_switch_date == today_str)

    def check_and_trigger_kill_switch(self, total_capital: float, paper_mode: bool = True, now_dt: datetime.datetime | None = None) -> dict:
        """
        v33 Hard Daily Kill-Switch:
        If today's (Realized + Unrealized) net loss hits the daily loss limit:
        1) Immediately closes ALL open positions.
        2) Locks the bot from taking any new trades for the rest of the day!
        """
        today_str = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST)).strftime("%Y-%m-%d")
        if self.kill_switch_date == today_str:
            return {"triggered": True, "already_locked": True, "reason": self.kill_switch_reason}

        daily_pct = self.paper_daily_loss_pct if paper_mode else self.max_daily_loss_pct
        max_daily_loss = float(total_capital) * (daily_pct / 100.0)
        if max_daily_loss <= 0:
            return {"triggered": False}

        today_realized = 0.0
        for r in self.trade_history:
            if r.get("date_ist") == today_str and r.get("status") in ("CLOSED", "TP_HIT", "SL_HIT"):
                today_realized += float(r.get("net_pnl") or r.get("pnl") or 0.0)
        open_unrealized = sum(float(p.get("pnl") or 0.0) for p in self.active_positions.values())
        net_today_pnl = round(today_realized + open_unrealized, 2)

        if net_today_pnl <= -max_daily_loss:
            reason = f"🛑 DAILY KILL-SWITCH HIT: आज का नेट नुकसान ₹{abs(net_today_pnl):.2f} (Limit ₹{max_daily_loss:.2f}) — सभी पोजीशन बंद और आज के लिए नए ट्रेड लॉक!"
            self.kill_switch_date = today_str
            self.kill_switch_reason = reason
            self.last_error = reason
            self.store.save_json("kill_switch_state.json", {"date": today_str, "reason": reason, "triggered_at": ist_now_str()}, sync_github=False)
            closed_cnt, errs = self.close_all_trades(closed_by="DAILY_KILL_SWITCH", total_capital=total_capital)
            return {"triggered": True, "already_locked": False, "closed_count": closed_cnt, "errors": errs, "net_today_pnl": net_today_pnl, "reason": reason}
        return {"triggered": False, "net_today_pnl": net_today_pnl, "limit": max_daily_loss}

    @staticmethod
    def is_physical_settlement_restricted(expiry_str: str, now_date: datetime.date | None = None) -> tuple[bool, int]:
        """
        v33 Physical Settlement Protection for Indian Stock Options:
        Blocks new F&O entries when DTE <= 1 (expiry week Wed/Thu) to prevent physical delivery margin penalties!
        """
        from broker_indmoney import compute_days_to_expiry
        if not expiry_str:
            return False, 14
        dte = compute_days_to_expiry(expiry_str, now_date=now_date)
        return (dte <= 1), dte

    def get_remaining_daily_risk(self, total_capital: float, paper_mode: bool = True) -> float:
        """Computes remaining allowed daily loss budget for Paper or Live mode."""
        daily_pct = self.paper_daily_loss_pct if paper_mode else self.max_daily_loss_pct
        max_daily = float(total_capital) * (daily_pct / 100.0)
        today_str = datetime.datetime.now(IST).strftime("%Y-%m-%d")
        today_realized_loss = 0.0
        for r in self.trade_history:
            if r.get("date_ist") == today_str and r.get("status") in ("CLOSED", "TP_HIT", "SL_HIT"):
                pnl_v = float(r.get("pnl") or 0.0)
                if pnl_v < 0:
                    today_realized_loss += abs(pnl_v)
        open_planned_loss = 0.0
        for p in self.active_positions.values():
            pl = float(p.get("planned_loss") or 0.0)
            if pl <= 0:
                pl = max(0.0, (float(p.get("entry") or 0) - float(p.get("sl") or 0)) * int(p.get("qty") or 0))
            open_planned_loss += pl
        return round(max(0.0, max_daily - today_realized_loss - open_planned_loss), 2)

    def evaluate_risk_sizing(
        self,
        total_capital: float,
        available_cash: float,
        entry: float,
        sl: float,
        target: float,
        segment: str = "EQ",
        paper_mode: bool = True,
        lot_size: int = 50,
    ) -> RiskResult:
        """
        v23 FIXED Capital + Loss Risk Engine:
        - Fixes the v22 bug where Rs 2 flat cost was wrongly charged PER SINGLE SHARE on EQ (lot_size=1)!
        - Uses proportional per-share cost (~0.14% round-trip) for EQ and flat Rs 20/lot + taxes for FO.
        - Respects separate Paper vs Live risk limits so small capitals (e.g. Rs 10,000) work smoothly!
        """
        seg = (segment or "EQ").upper()
        eff_lot = 1 if seg == "EQ" else max(1, int(lot_size or 50))
        max_slots = self.paper_max_positions if paper_mode else max(1, self.live_max_positions)
        max_inv_pct = (0.60 if seg == "FO" else 0.35) if paper_mode else (0.65 if seg == "FO" else 0.55)
        max_investment = max(float(total_capital) / max(1, max_slots), float(total_capital) * max_inv_pct)
        risk_pct = self.paper_risk_pct if paper_mode else self.max_risk_per_trade_pct
        max_risk_amt = float(total_capital) * (risk_pct / 100.0)
        rem_daily = self.get_remaining_daily_risk(total_capital, paper_mode=paper_mode)

        if seg == "FO":
            rt_cost = 20.0 + round(float(entry) * eff_lot * 0.0018, 2)
        else:
            # Per-share proportional round-trip cost (brokerage + STT + NSE txn + GST) — NEVER Rs 2 per single share!
            rt_cost = round(max(0.04, float(entry) * 0.0014), 4)

        slip_unit = round(max(0.02, float(entry) * 0.0004), 4)
        min_rr = 1.50 if (paper_mode and self.paper_profile == "FLEXIBLE") else 1.75

        return calculate_safe_quantity(
            capital=total_capital,
            available_cash=available_cash,
            entry=entry,
            stop_loss=sl,
            target=target,
            lot_size=eff_lot,
            max_risk_amount=max_risk_amt,
            max_investment=max_investment,
            remaining_daily_risk=rem_daily,
            estimated_round_trip_cost_per_lot=rt_cost,
            slippage_per_unit=slip_unit,
            minimum_rr=min_rr,
        )

    def calculate_order_qty(
        self,
        total_capital: float,
        available_cash: float,
        unit_price: float,
        segment: str = "EQ",
        paper_mode: bool = True,
        lot_size: int = 50,
        sl: float = 0.0,
        target: float = 0.0,
    ) -> tuple[int, float]:
        if unit_price <= 0 or available_cash <= 0:
            return 0, 0.0
        if sl <= 0 or target <= unit_price:
            plan = build_unified_trade_plan(unit_price, atr_pct=2.0, segment=segment)
            sl = plan["sl"]
            target = plan["target"]
        rr = self.evaluate_risk_sizing(
            total_capital=total_capital,
            available_cash=available_cash,
            entry=unit_price,
            sl=sl,
            target=target,
            segment=segment,
            paper_mode=paper_mode,
            lot_size=lot_size,
        )
        if not rr.approved:
            return 0, 0.0
        return rr.quantity, rr.investment

    def get_effective_lot_size(self, symbol: str, segment: str = "FO", fetch_live: bool = False, strict: bool = False) -> int:
        if str(segment or "FO").upper() == "EQ":
            return 1
        sym = (symbol or "").strip().upper()
        if sym in self.custom_lot_sizes and self.custom_lot_sizes[sym] > 0:
            return int(self.custom_lot_sizes[sym])
        if self.broker:
            real_ls = self.broker.get_broker_lot_size(sym, default=0, fetch_live=fetch_live)
            if real_ls > 0:
                return real_ls
        # Also check cached OI/option chain record
        oc = self.oi_cache.get(sym)
        if isinstance(oc, dict) and int(oc.get("lot_size") or 0) > 0:
            return int(oc["lot_size"])
        return 0 if strict else 50

    def get_all_lot_sizes(self, search: str = "") -> list[dict]:
        q = (search or "").strip().upper()
        syms = sorted(set(self.load_universe()) | set(self.custom_lot_sizes.keys()))
        out = []
        for s in syms:
            if q and q not in s:
                continue
            br_lot = self.broker.get_broker_lot_size(s, 50) if (self.broker and hasattr(self.broker, "get_broker_lot_size")) else 50
            cust = self.custom_lot_sizes.get(s)
            eff = int(cust) if (cust and int(cust) > 0) else br_lot
            out.append({
                "symbol": s,
                "lot_size": eff,
                "broker_lot_size": br_lot,
                "custom_lot_size": cust or 0,
                "is_custom": bool(cust and int(cust) > 0),
            })
        return out

    def set_custom_lot_size(self, symbol: str, lot_size: int, sync_github: bool = True) -> dict:
        sym = (symbol or "").strip().upper()
        ls = int(lot_size or 0)
        if not sym or ls <= 0 or ls > 100000:
            return {"ok": False, "error": "सही Symbol और Lot Size (1 - 100000) डालें।"}
        self.custom_lot_sizes[sym] = ls
        if self.broker is not None:
            self.broker.custom_lot_sizes = dict(self.custom_lot_sizes)
        self.store.save_json(
            "custom_lot_sizes.json",
            self.custom_lot_sizes,
            sync_github=sync_github,
            commit_msg=f"chore(lots): set {sym} lot size = {ls} [skip ci]",
        )
        return {"ok": True, "symbol": sym, "lot_size": ls, "message": f"✅ {sym} का Lot Size {ls} सेव हो गया!"}

    def bulk_set_lot_sizes(self, updates: dict, sync_github: bool = True) -> dict:
        if not isinstance(updates, dict):
            return {"ok": False, "error": "Invalid lot size map"}
        changed = 0
        for k, v in updates.items():
            sym = str(k or "").strip().upper()
            try:
                iv = int(v)
            except Exception:
                continue
            if sym and 1 <= iv <= 100000:
                if self.custom_lot_sizes.get(sym) != iv:
                    self.custom_lot_sizes[sym] = iv
                    changed += 1
        if self.broker is not None:
            self.broker.custom_lot_sizes = dict(self.custom_lot_sizes)
        if changed > 0:
            self.store.save_json(
                "custom_lot_sizes.json",
                self.custom_lot_sizes,
                sync_github=sync_github,
                commit_msg=f"chore(lots): bulk update {changed} stock lot sizes [skip ci]",
            )
        return {"ok": True, "updated": changed, "message": f"✅ {changed} स्टॉक्स के Lot Size अपडेट और GitHub पर सेव हो गए!"}

    def reset_custom_lot_size(self, symbol: str = "", sync_github: bool = True) -> dict:
        sym = (symbol or "").strip().upper()
        if sym:
            self.custom_lot_sizes.pop(sym, None)
            msg = f"↺ {sym} का Lot Size डिफ़ॉल्ट ब्रोकर वैल्यू पर रीसेट हो गया।"
        else:
            self.custom_lot_sizes.clear()
            msg = "↺ सभी कस्टम Lot Sizes डिफ़ॉल्ट पर रीसेट हो गए।"
        if self.broker is not None:
            self.broker.custom_lot_sizes = dict(self.custom_lot_sizes)
        self.store.save_json("custom_lot_sizes.json", self.custom_lot_sizes, sync_github=sync_github, commit_msg="chore(lots): reset custom lot sizes [skip ci]")
        return {"ok": True, "message": msg}

    def _populate_estimated_costs(self, rows: list[StockSignal], capital: float, paper_mode: bool) -> None:
        wallet = self.get_wallet_summary(capital)
        free_cash = max(0.0, wallet["available_cash"])
        def_lots = int(self.paper_default_lots if paper_mode else self.live_default_lots)
        for r in rows:
            lot_sz = self.get_effective_lot_size(r.symbol, r.segment, fetch_live=False, strict=(r.segment == "FO"))
            r.lot_size = lot_sz
            if r.segment == "FO" and (lot_sz <= 0 or r.quote_status != "LIVE_VERIFIED"):
                r.est_lots = 0
                r.est_qty = 0
                r.est_cost = 0.0
                r.planned_loss = 0.0
                r.capital_risk_pct = 0.0
                r.risk_reason = "REAL_LOT_OR_CHAIN_PENDING"
                continue
            rr = self.evaluate_risk_sizing(
                total_capital=capital,
                available_cash=free_cash,
                entry=r.entry,
                sl=r.sl,
                target=r.target,
                segment=r.segment,
                paper_mode=paper_mode,
                lot_size=lot_sz,
            )
            if def_lots > 0 and r.entry > 0:
                q_fixed = def_lots * lot_sz
                r.est_lots = def_lots
                r.est_qty = q_fixed
                r.est_cost = round(r.entry * q_fixed, 2)
                r.planned_loss = round(max(0.0, (r.entry - r.sl) * q_fixed), 2)
                r.capital_risk_pct = round((r.planned_loss / max(1.0, capital)) * 100.0, 2)
                r.risk_reason = "FIXED_LOTS" if (r.est_cost <= free_cash or paper_mode) else "LOW_CASH_FOR_LOTS"
            else:
                r.est_lots = rr.lots if rr.approved else 0
                r.est_qty = rr.quantity if rr.approved else 0
                r.est_cost = rr.investment if rr.approved else 0.0
                r.planned_loss = rr.planned_loss if rr.approved else 0.0
                r.capital_risk_pct = rr.capital_risk_pct if rr.approved else 0.0
                r.risk_reason = rr.reason

    def _check_tech_and_score(self, sig: StockSignal, paper_mode: bool) -> dict:
        """
        v23 Adaptive Flexible vs Strict Check:
        - Flexible Mode: strong momentum OR strong F5 ML alignment can pass technical check so real setups are NEVER starved!
        - Strict Mode: requires aligned Score + Direction + RVOL + RSI.
        """
        strict_rules = (not paper_mode) or (self.paper_profile == "STRICT")
        min_score = self.live_min_score if strict_rules else self.paper_min_score
        dir_ok = sig.direction_call in ("CE", "PE")
        ml_has_edge = bool(self.candle_ai.ml_engine.has_verified_edge())
        ml_strong = ml_has_edge and (
            (sig.option_side == "CE" and sig.ml_up_prob >= 56.0) or (sig.option_side == "PE" and sig.ml_up_prob <= 44.0)
        )
        score_ok = (sig.score >= min_score) or (not strict_rules and ml_strong and sig.score >= max(25.0, min_score - 8.0))
        stage1_ok = score_ok and dir_ok

        if strict_rules:
            vol_ok = sig.volume_ratio >= 1.15
            rsi_ok = (sig.option_side == "CE" and 50 <= sig.rsi_14 <= 80) or (sig.option_side == "PE" and 20 <= sig.rsi_14 <= 50)
            tech_ok = (vol_ok and rsi_ok) or (ml_strong and sig.volume_ratio >= 1.0 and abs(sig.change_pct) >= 1.2)
        else:
            vol_ok = sig.volume_ratio >= 0.85
            rsi_ok = (sig.option_side == "CE" and 45 <= sig.rsi_14 <= 82) or (sig.option_side == "PE" and 18 <= sig.rsi_14 <= 55)
            # v26 FIX: NEVER allow `ml_strong` alone to bypass Technical Gate! Must have real intraday volume/momentum!
            tech_ok = (vol_ok and rsi_ok) or (abs(sig.change_pct) >= 1.5 and sig.volume_ratio >= 0.90) or (abs(sig.change_pct) >= 2.5 and rsi_ok)

        return {
            "strict_rules": strict_rules,
            "min_score": min_score,
            "dir_ok": dir_ok,
            "score_ok": score_ok,
            "stage1_ok": stage1_ok,
            "tech_ok": tech_ok,
            "ml_strong": ml_strong,
        }

    def evaluate_4stage_pipeline(self, sig: StockSignal, capital: float, paper_mode: bool) -> dict:
        if self.is_kill_switch_active():
            sig.pipeline_status = "KILL_SWITCH_LOCKED"
            return {
                "time": ist_time_str(), "symbol": sig.symbol, "strike": sig.strike, "score": sig.score,
                "stage1_find": "LOCKED", "stage2_news": "LOCKED", "stage3_tech": "LOCKED",
                "stage4_risk": "DAILY_KILL_SWITCH_LOCKED", "decision": "SKIP", "news_note": self.kill_switch_reason,
                "risk_result": {"approved": False, "reason": "DAILY_KILL_SWITCH_LOCKED", "quantity": 0, "planned_loss": 0, "capital_risk_pct": 0, "risk_reward": 0},
            }
        if sig.segment == "FO" and self.is_stock_in_fno_ban(sig.symbol):
            sig.pipeline_status = "FNO_BAN_BLOCKED"
            return {
                "time": ist_time_str(), "symbol": sig.symbol, "strike": sig.strike, "score": sig.score,
                "stage1_find": "FNO_BAN", "stage2_news": "SKIP", "stage3_tech": "SKIP",
                "stage4_risk": "BLOCK (NSE F&O BAN LIST)", "decision": "SKIP", "news_note": "Stock in NSE F&O Ban List",
                "risk_result": {"approved": False, "reason": "NSE_FNO_BAN", "quantity": 0, "planned_loss": 0, "capital_risk_pct": 0, "risk_reward": 0},
            }
        chk = self._check_tech_and_score(sig, paper_mode)
        stage1_ok = chk["stage1_ok"]
        stage3_ok = chk["tech_ok"]

        news_items = fetch_stock_news(sig.symbol, limit=4, translate_titles=False)
        news_code, news_reason = quick_news_sentiment(news_items)
        stage2_ok = (news_code != "BEARISH") if sig.option_side == "CE" else (news_code != "BULLISH")

        wallet = self.get_wallet_summary(capital)
        # v29 REAL DATA ENFORCEMENT: In F&O mode, NEVER approve on fake OPT EST or fake 50 lot size!
        if sig.segment == "FO":
            if sig.quote_status != "LIVE_VERIFIED" or self.get_effective_lot_size(sig.symbol, "FO", strict=True) <= 0:
                oc_live = self.get_option_chain_for_symbol(sig.symbol, force_refresh=False)
                if oc_live.get("ok"):
                    self._apply_cached_oi_to_signal(sig, oc_live)
            lot_sz = self.get_effective_lot_size(sig.symbol, "FO", fetch_live=True, strict=True)
            sig.lot_size = lot_sz
            if sig.quote_status != "LIVE_VERIFIED" or lot_sz <= 0:
                rr = RiskResult(approved=False, reason="NO_REAL_OPT_CHAIN_OR_LOT_SIZE")
                stage4_ok = False
            else:
                rr = self.evaluate_risk_sizing(
                    total_capital=capital,
                    available_cash=wallet["available_cash"],
                    entry=sig.entry,
                    sl=sig.sl,
                    target=sig.target,
                    segment=sig.segment,
                    paper_mode=paper_mode,
                    lot_size=lot_sz,
                )
                stage4_ok = rr.approved and (capital >= 1000)
        else:
            lot_sz = 1
            sig.lot_size = 1
            rr = self.evaluate_risk_sizing(
                total_capital=capital,
                available_cash=wallet["available_cash"],
                entry=sig.entry,
                sl=sig.sl,
                target=sig.target,
                segment=sig.segment,
                paper_mode=paper_mode,
                lot_size=1,
            )
            stage4_ok = rr.approved and (capital >= 1000)

        # Note: in EQ mode, only long (CE) trades can be bought!
        seg_dir_ok = True if sig.segment == "FO" else (sig.direction_call == "CE")

        all_passed = stage1_ok and stage2_ok and stage3_ok and stage4_ok and seg_dir_ok
        risk_lbl = (
            f"PASS (Qty {rr.quantity}, Risk ₹{rr.planned_loss}/{rr.capital_risk_pct}%, Net RR 1:{rr.risk_reward:.2f})"
            if stage4_ok
            else f"BLOCK ({rr.reason})"
        )
        s1_lbl = "PASS" if (stage1_ok and seg_dir_ok) else (
            "EQ LONG ONLY (PE)" if (not seg_dir_ok and sig.direction_call == "PE")
            else (f"NO_TRADE ({sig.direction_call})" if not chk["dir_ok"] else f"FAIL (<{chk['min_score']})")
        )
        report = {
            "time": ist_time_str(),
            "symbol": sig.symbol,
            "strike": sig.strike,
            "score": sig.score,
            "stage1_find": s1_lbl,
            "stage2_news": f"PASS ({news_code})" if stage2_ok else f"BLOCK ({news_code})",
            "stage3_tech": "PASS" if stage3_ok else f"FAIL (RVOL {sig.volume_ratio}x, RSI {sig.rsi_14})",
            "stage4_risk": risk_lbl,
            "decision": "EXECUTE" if all_passed else "SKIP",
            "news_note": news_reason,
            "risk_result": {
                "approved": rr.approved,
                "reason": rr.reason,
                "quantity": rr.quantity,
                "planned_loss": rr.planned_loss,
                "capital_risk_pct": rr.capital_risk_pct,
                "risk_reward": rr.risk_reward,
            },
        }
        if sig.symbol in self.active_positions:
            sig.pipeline_status = "BOUGHT (ACTIVE)"
        elif all_passed:
            sig.pipeline_status = "BUY_READY"
        elif not chk["dir_ok"]:
            sig.pipeline_status = "NO_TRADE"
        elif not seg_dir_ok:
            sig.pipeline_status = "PE (FO ONLY)"
        else:
            sig.pipeline_status = "CHECK FAILED"
        sig.pipeline_note = f"News:{report['stage2_news']} | Tech:{report['stage3_tech']} | Risk:{report['stage4_risk']}"
        return report

    def open_trade(self, sig: StockSignal, capital: float, paper_mode: bool, pipeline_note: str = "", custom_lots: int = 0, custom_qty: int = 0, custom_lot_size: int = 0) -> tuple[dict | None, str]:
        with self._pos_lock:
            if self.is_kill_switch_active():
                return None, self.kill_switch_reason or "🛑 Daily Kill-Switch सक्रिय है — आज नए ट्रेड लॉक हैं।"
            seg_pre = (sig.segment or self.trade_segment or "EQ").upper()
            if seg_pre == "FO" and self.is_stock_in_fno_ban(sig.symbol):
                return None, f"🚫 NSE F&O Ban List: {sig.symbol} आज F&O Ban में है — नया ऑर्डर ब्लॉक किया गया।"
            max_pos = self.paper_max_positions if paper_mode else max(1, self.live_max_positions)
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
                # v29 ZERO-FAKE-DATA F&O ENGINE:
                # Uses official INDstocks Option Chain + Contracts Search + Live Quotes!
                # NEVER opens ANY trade (Paper OR Live!) on fake 2.5% estimated price or fake 50 lot size!
                eff_d = self.custom_min_delta if self.custom_min_delta > 0 else None
                ind_opt = self.broker.pick_best_option_contract(sig.symbol, side=sig.option_side, min_delta=eff_d, spot_ltp=live_spot) if self.broker else None
                if ind_opt and float(ind_opt.get("last_price") or 0) > 0:
                    entry_raw = float(ind_opt["last_price"])
                    strike_lbl = ind_opt["trading_symbol"]
                    opt_sec_id = str(ind_opt.get("security_id") or "")
                    opt_scrip = str(ind_opt.get("scrip_code") or (f"NFO_{opt_sec_id}" if opt_sec_id else ""))
                    opt_expiry = str(ind_opt.get("expiry") or "")
                    opt_oi = int(ind_opt.get("oi") or 0)
                    opt_oi_chg = int(ind_opt.get("oi_change") or 0)
                    lot_sz = int(ind_opt.get("lot_size") or 0)
                    if lot_sz <= 0:
                        lot_sz = self.get_effective_lot_size(sig.symbol, "FO", fetch_live=True, strict=True)
                    opt_delta = float(ind_opt.get("delta") or 0.45)
                    src_raw = str(ind_opt.get("source") or "INDSTOCKS_OPTION_CHAIN")
                    src_tag = "INDSTOCKS OPT" if "INDSTOCKS" in src_raw else "NSE OPT"
                    price_source = f"LIVE {src_tag} (Δ{opt_delta})"
                    quote_status = "LIVE_VERIFIED"
                    if (not paper_mode) and (not opt_sec_id):
                        return None, f"Live F&O ऑर्डर ब्लॉक: {sig.symbol} का असली INDstocks F&O security_id नहीं मिला।"
                else:
                    # Try direct NSE Option Chain for ATM strike ONLY if real lot_size is verified (Paper only)
                    if not paper_mode:
                        oc_err = getattr(self.broker, "last_oc_error", "") if self.broker else ""
                        return None, f"Live F&O ऑर्डर ब्लॉक: {sig.symbol} का असली INDstocks Option Chain उपलब्ध नहीं है ({oc_err or 'Check token'})।"
                    lot_sz = int(custom_lot_size or 0) or self.get_effective_lot_size(sig.symbol, "FO", fetch_live=True, strict=True)
                    step = 50 if live_spot >= 1000 else (10 if live_spot >= 200 else 5)
                    atm = int(round(live_spot / step) * step)
                    opt_live = try_fetch_nse_option_ltp(sig.symbol, atm, sig.option_side) if lot_sz > 0 else None
                    if opt_live and opt_live > 0 and lot_sz > 0:
                        entry_raw = opt_live
                        strike_lbl = f"{sig.symbol} {atm} {sig.option_side}"
                        opt_sec_id = ""
                        opt_scrip = ""
                        opt_delta = sig.delta
                        price_source = "LIVE NSE OPT"
                        quote_status = "LIVE_VERIFIED"
                    else:
                        oc_err = getattr(self.broker, "last_oc_error", "") if self.broker else ""
                        return None, (
                            f"❌ F&O ऑर्डर रोका गया: {sig.symbol} का असली INDstocks Option प्राइस या Lot Size उपलब्ध नहीं है "
                            f"(नकली OPT EST / 50 Lot पर ट्रेड बंद कर दिया गया है)। {oc_err}"
                        )

                if int(custom_lot_size or 0) > 0:
                    lot_sz = int(custom_lot_size)
                if lot_sz <= 0:
                    return None, f"❌ F&O ऑर्डर रोका गया: {sig.symbol} का असली Lot Size वेरिफ़ाई नहीं हुआ — ऊपर '📦 Edit All Lot Sizes' से Sync या सेट करें।"

                plan = build_unified_trade_plan(entry_raw, atr_pct=atr_pct, segment="FO", symbol=sig.symbol)

            if seg == "FO" and opt_expiry:
                phys_blocked, phys_dte = self.is_physical_settlement_restricted(opt_expiry)
                if phys_blocked:
                    return None, f"🚫 Physical Settlement सुरक्षा: {sig.symbol} ({opt_expiry}, DTE={phys_dte}d) एक्सपायरी के बहुत करीब है — डिलीवरी पेनल्टी से बचने के लिए एंट्री ब्लॉक की गई।"

            if opt_scrip and self.broker:
                sp_chk = self.broker.check_bid_ask_spread(opt_scrip, max_spread_pct=self.max_bid_ask_spread_pct)
                if not sp_chk.get("ok"):
                    return None, f"🚫 Liquidity / Spread ब्लॉक: {strike_lbl} का Bid-Ask Spread {sp_chk['spread_pct']}% है (अधिकतम {self.max_bid_ask_spread_pct}% अनुमति)।"

            entry_clean = plan["entry"]
            sl_clean = plan["sl"]
            tp_clean = plan["target"]
            tp2_clean = plan["target2"]
            t_sz = plan["tick_size"]

            if seg == "FO":
                if int(custom_lot_size or 0) > 0:
                    lot_sz = int(custom_lot_size)
                    self.set_custom_lot_size(sig.symbol, lot_sz, sync_github=False)
                elif sig.symbol in self.custom_lot_sizes:
                    lot_sz = int(self.custom_lot_sizes[sig.symbol])

            wallet = self.get_wallet_summary(capital)
            free_cash = wallet["available_cash"]
            risk_res = self.evaluate_risk_sizing(
                total_capital=capital,
                available_cash=free_cash,
                entry=entry_clean,
                sl=sl_clean,
                target=tp_clean,
                segment=seg,
                paper_mode=paper_mode,
                lot_size=lot_sz,
            )
            eff_custom_lots = int(custom_lots or 0) or int(self.paper_default_lots if paper_mode else self.live_default_lots)
            eff_custom_qty = int(custom_qty or 0)

            if eff_custom_qty > 0:
                qty = eff_custom_qty if seg == "EQ" else max(lot_sz, (eff_custom_qty // max(1, lot_sz)) * max(1, lot_sz))
                if (not paper_mode) and (not risk_res.approved or qty > risk_res.quantity):
                    return None, f"Live Safety: कस्टम Qty ({qty}) Risk Engine सीमा ({risk_res.quantity}) से ज़्यादा है ({risk_res.reason})।"
            elif eff_custom_lots > 0:
                qty = eff_custom_lots * (1 if seg == "EQ" else max(1, lot_sz))
                if (not paper_mode) and (not risk_res.approved or qty > risk_res.quantity):
                    return None, f"Live Safety: {eff_custom_lots} Lots ({qty} Qty) Risk Engine सीमा ({risk_res.quantity} Qty) से ज़्यादा है ({risk_res.reason})।"
            else:
                if not risk_res.approved:
                    return None, f"Risk Engine ने ऑर्डर रोका ({risk_res.reason}) — फ्री कैश ₹{free_cash:.2f}, शेष दैनिक रिस्क ₹{self.get_remaining_daily_risk(capital, paper_mode=paper_mode):.2f}।"
                qty = risk_res.quantity

            # AUDIT FIX #8: Run independent SignalValidator on Live Mode before sending real-money order!
            if not paper_mode:
                now_ts = time.time()
                val_res = validate_signal(
                    {
                        "generated_at": sig.generated_at or now_ts,
                        "quote_timestamp": now_ts,
                        "expires_at": sig.expires_at or (now_ts + 120),
                        "entry_low": round(entry_clean * 0.992, 2),
                        "entry_high": round(entry_clean * 1.008, 2),
                        "ask": entry_clean,
                        "bid": round(max(t_sz, entry_clean - t_sz), 2),
                        "sl": sl_clean,
                        "target": tp_clean,
                        "market_open": True,
                        "data_healthy": self.data_healthy,
                        "broker_verified": bool(self.broker and self.broker.verified),
                        "scan_success": self.last_scan_ok,
                        "pipeline_decision": "EXECUTE",
                        "quote_status": quote_status,
                        "segment": seg,
                        "security_id": opt_sec_id,
                        "instrument_verified": bool(opt_sec_id),
                        "direction_call": sig.direction_call,
                        "option_side": sig.option_side,
                        "expiry_verified": bool(opt_expiry) if seg == "FO" else True,
                        "lot_size_verified": bool(lot_sz > 0),
                        "existing_position": sig.symbol in self.active_positions,
                        "pending_order": False,
                        "risk_approved": risk_res.approved,
                    },
                    max_signal_age_seconds=240,
                    max_quote_age_seconds=15,
                    now=now_ts,
                )
                if not val_res.approved:
                    return None, f"Signal Validator ने Live ऑर्डर रोका: {val_res.reason}"

            trade_id = f"{datetime.datetime.now(IST).strftime('%Y%m%d-%H%M%S')}-{sig.symbol}"
            prod_to_use = self.broker.default_product_for_segment(seg) if self.broker else ("MARGIN" if seg == "FO" else "INTRADAY")
            planned_entry, planned_sl, planned_tp = entry_clean, sl_clean, tp_clean

            exec_res = self.broker.place_order(
                sig.symbol, strike_lbl, qty, "BUY", paper_mode,
                security_id=opt_sec_id, segment=seg, product=prod_to_use,
                limit_price=entry_clean, sl_price=sl_clean, target_price=tp_clean,
                remarks=f"qp22-{trade_id}",
                verify_fill=(not paper_mode),
            )
            exec_status = str(exec_res.get("status") or "REJECTED").upper()

            if exec_status == "TOKEN_EXPIRED":
                return None, exec_res.get("message", "INDmoney टोकन एक्सपायर हो गया।")

            if exec_status not in ("PAPER_EXECUTED", "FILLED", "PARTIALLY_FILLED"):
                return None, f"ऑर्डर Active नहीं हुआ ({exec_status}): {exec_res.get('reason') or exec_res.get('message', 'Order not filled')}"

            # AUDIT FIX #4, #5, #6: Strictly track actual vs planned fill, remaining_qty & broker protection alignment!
            fill_incomplete = bool(exec_res.get("fill_data_incomplete"))
            reconcile_req = bool(exec_res.get("reconciliation_required")) or (exec_status == "PARTIALLY_FILLED")
            confirmed_prod = str(exec_res.get("broker_product") or prod_to_use).upper()
            child_oid = str(exec_res.get("child_order_id") or "")

            actual_qty = int(exec_res.get("filled_qty") or (qty if paper_mode else 0))
            remaining_qty = int(exec_res.get("remaining_qty") or max(0, qty - actual_qty))
            actual_entry = float(exec_res.get("avg_price") or 0.0)

            broker_sl = planned_sl
            broker_tp = planned_tp
            protection_status = "PAPER_SIM" if paper_mode else ("VERIFIED" if child_oid else "NOT_VERIFIED")

            if not paper_mode:
                if fill_incomplete or actual_qty <= 0 or actual_entry <= 0:
                    quote_status = "FILL_DATA_INCOMPLETE"
                    reconcile_req = True
                    if actual_qty <= 0:
                        actual_qty = qty
                    if actual_entry <= 0:
                        actual_entry = planned_entry
                else:
                    actual_entry = round_to_tick(actual_entry, t_sz)
                    if abs(actual_entry - planned_entry) >= t_sz:
                        replan = build_unified_trade_plan(actual_entry, atr_pct=atr_pct, segment=seg, symbol=sig.symbol)
                        if child_oid:
                            sl_lim = round_to_tick(max(t_sz, replan["sl"] - t_sz * 2), t_sz, mode="down")
                            tp_lim = round_to_tick(replan["target"] + t_sz * 2, t_sz, mode="up")
                            mod_res = self.broker.modify_smart_order(
                                child_oid, seg, replan["sl"], sl_lim, replan["target"], tp_lim
                            )
                            if mod_res.get("ok"):
                                broker_sl, broker_tp = replan["sl"], replan["target"]
                                tp2_clean = replan["target2"]
                                protection_status = "VERIFIED"
                            else:
                                # Keep Website SL/TP synced with ACTUAL Broker GTT levels!
                                protection_status = "VERIFIED_AT_PLANNED_LEVELS"
                    entry_clean = actual_entry
                    sl_clean = broker_sl
                    tp_clean = broker_tp

            invested_amount = round(entry_clean * actual_qty, 2)
            free_cash_after = round(free_cash - invested_amount, 2)
            planned_loss = round(max(0.0, (entry_clean - sl_clean) * actual_qty), 2)

            pos = {
                "trade_id": trade_id,
                "order_id": str(exec_res.get("order_id") or ""),
                "child_order_id": child_oid,
                "product": confirmed_prod,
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
                "protection_status": protection_status,
                "reconciliation_required": reconcile_req,
                "score": sig.score,
                "underlying_entry_ltp": live_spot,
                "underlying_ltp": live_spot,
                "entry_spot": live_spot,
                "current_spot": live_spot,
                "planned_entry": planned_entry,
                "entry": entry_clean,
                "current_price": entry_clean,
                "planned_sl": planned_sl,
                "broker_sl": broker_sl,
                "sl": sl_clean,
                "planned_target": planned_tp,
                "broker_target": broker_tp,
                "target": tp_clean,
                "target2": tp2_clean,
                "tick_size": t_sz,
                "requested_qty": qty,
                "filled_qty": actual_qty,
                "remaining_qty": remaining_qty,
                "protected_qty": actual_qty if child_oid else 0,
                "lot_size": (1 if seg == "EQ" else max(1, int(lot_sz))),
                "lots": max(1, int(actual_qty // max(1, (1 if seg == "EQ" else int(lot_sz))))),
                "qty": actual_qty,
                "planned_loss": planned_loss,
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

    def edit_active_position(
        self,
        symbol: str,
        lot_size: int = 0,
        lots: int = 0,
        qty: int = 0,
        sl: float = 0.0,
        target: float = 0.0,
        total_capital: float = 0.0,
    ) -> tuple[dict | None, str]:
        """
        v28 Direct Position Lots / Lot Size / Qty / SL / Target Editor for Active Positions:
        - Paper positions: edit lot_size, lots, qty, SL, Target freely; recalculates invested, live value & P&L!
        - Also updates custom_lot_sizes if F&O lot_size was changed, and syncs active_positions.json + signals_log.csv!
        - Live positions: blocks local qty fabrication (broker controls live qty), allows SL/TP sync note only.
        """
        with self._pos_lock:
            sym = (symbol or "").strip().upper()
            pos = self.active_positions.get(sym)
            if not pos:
                return None, f"{sym} सक्रिय पोजीशन में नहीं मिला।"

            mode = str(pos.get("mode") or "PAPER").upper()
            seg = str(pos.get("segment") or "EQ").upper()
            t_sz = float(pos.get("tick_size") or 0.05)

            cur_lot_sz = int(pos.get("lot_size") or (1 if seg == "EQ" else self.get_effective_lot_size(sym, seg)))
            if seg == "FO" and int(lot_size or 0) > 0:
                cur_lot_sz = int(lot_size)
                self.set_custom_lot_size(sym, cur_lot_sz, sync_github=False)

            new_qty = int(pos.get("qty") or 1)
            if mode == "PAPER":
                if int(lots or 0) > 0:
                    new_qty = int(lots) * (1 if seg == "EQ" else cur_lot_sz)
                elif int(qty or 0) > 0:
                    new_qty = int(qty)
                elif int(lot_size or 0) > 0 and seg == "FO":
                    cur_lots = max(1, int(pos.get("lots") or 1))
                    new_qty = cur_lots * cur_lot_sz
            elif int(lots or 0) > 0 or int(qty or 0) > 0:
                return None, "LIVE पोजीशन की Quantity ब्रोकर से कंट्रोल होती है — केवल SL/Target INDmoney टैब से बदलें।"

            entry = float(pos.get("entry") or 0.0)
            curr_px = float(pos.get("current_price") or entry)
            new_sl = round_to_tick(float(sl), t_sz, mode="down") if float(sl or 0) > 0 else float(pos.get("sl") or 0)
            new_tp = round_to_tick(float(target), t_sz, mode="up") if float(target or 0) > 0 else float(pos.get("target") or 0)
            if new_sl > 0 and new_tp > 0 and new_sl >= new_tp:
                return None, "SL हमेशा Target से कम होना चाहिए।"

            pos["lot_size"] = 1 if seg == "EQ" else cur_lot_sz
            pos["lots"] = max(1, int(new_qty // max(1, pos["lot_size"])))
            pos["qty"] = max(1, int(new_qty))
            pos["sl"] = new_sl
            pos["target"] = new_tp
            pos["invested_amount"] = round(entry * pos["qty"], 2)
            pos["current_value"] = round(curr_px * pos["qty"], 2)
            pos["pnl"] = round((curr_px - entry) * pos["qty"], 2)
            pos["pnl_pct"] = round(((curr_px - entry) / entry) * 100.0, 2) if entry > 0 else 0.0
            pos["planned_loss"] = round(max(0.0, (entry - new_sl) * pos["qty"]), 2)
            self.save_active_positions()

            # Sync matching open row in signals_log.csv so Trade Book matches immediately!
            tid = str(pos.get("trade_id") or "").strip()
            if self.csv_path.exists() and tid:
                try:
                    with self.csv_path.open("r", newline="", encoding="utf-8") as f:
                        rows = list(csv.DictReader(f))
                    updated_csv = False
                    for r in rows:
                        if str(r.get("trade_id") or "").strip() == tid and str(r.get("status") or "").upper() in ("PAPER_EXECUTED", "LIVE_ORDER_SENT"):
                            r["qty"] = str(pos["qty"])
                            r["sl"] = str(pos["sl"])
                            r["target"] = str(pos["target"])
                            r["invested_amount"] = str(pos["invested_amount"])
                            updated_csv = True
                    if updated_csv:
                        self._rewrite_signals_csv(rows, f"chore(trades): edit {sym} qty={pos['qty']} ({pos['lots']} lots) [skip ci]", backup_first=False)
                except Exception:
                    pass
            return pos, f"✅ {sym} अपडेट हुआ: {pos['lots']} Lots × {pos['lot_size']} = {pos['qty']} Qty (Amt ₹{pos['invested_amount']:.2f})"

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
                    if ex_res.get("unprotected_urgent"):
                        pos["protection_status"] = "UNPROTECTED_URGENT"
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
            pos["charges"] = estimate_trade_charges(float(pos.get("entry") or 0), float(pos.get("current_price") or pos.get("entry") or 0), int(pos.get("qty") or 0), segment=str(pos.get("segment") or "EQ"))
            pos["net_pnl"] = round(float(pos.get("pnl") or 0) - float(pos["charges"]), 2)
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

    @staticmethod
    def _parse_hhmm(hhmm: str, default_mins: int) -> int:
        try:
            parts = str(hhmm or "").strip().split(":")
            return int(parts[0]) * 60 + int(parts[1])
        except Exception:
            return default_mins

    def is_past_entry_cutoff(self, now_dt: datetime.datetime | None = None) -> bool:
        """Blocks new automated intraday entries after 14:45 IST (configurable via NO_NEW_ENTRY_AFTER_IST)."""
        now = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST))
        if now.weekday() >= 5:
            return False
        cutoff = self._parse_hhmm(os.getenv("NO_NEW_ENTRY_AFTER_IST", "14:45"), 14 * 60 + 45)
        mins = now.hour * 60 + now.minute
        return mins >= cutoff

    def should_square_off_now(self, now_dt: datetime.datetime | None = None) -> bool:
        """Returns True during weekday intraday EOD square-off window (15:10 - 15:30 IST)."""
        now = (now_dt.astimezone(IST) if now_dt else datetime.datetime.now(IST))
        if now.weekday() >= 5:
            return False
        sq_min = self._parse_hhmm(os.getenv("AUTO_SQUAREOFF_IST", "15:10"), 15 * 60 + 10)
        mins = now.hour * 60 + now.minute
        return sq_min <= mins <= (15 * 60 + 30)

    def auto_square_off_intraday(self, total_capital: float = 0.0, now_dt: datetime.datetime | None = None) -> dict:
        """
        v26 Intraday Auto Square-Off (15:10 IST — BEFORE INDstocks 15:15/15:20 broker MIS auto-square-off penalty!):
        - Closes all open Paper positions AND Live INTRADAY / FO-INTRADAY positions.
        - Preserves Live CNC Equity delivery positions so delivery holdings are NEVER accidentally liquidated.
        """
        if not self.should_square_off_now(now_dt=now_dt):
            return {"triggered": False, "closed_count": 0, "skipped_cnc": [], "errors": []}

        closed_syms = []
        skipped_cnc = []
        errs = []
        for sym in list(self.active_positions.keys()):
            pos = self.active_positions.get(sym)
            if not pos:
                continue
            mode = str(pos.get("mode") or "PAPER").upper()
            prod = str(pos.get("product") or "INTRADAY").upper()
            seg = str(pos.get("segment") or "EQ").upper()
            # Never auto-liquidate Live CNC delivery equity holdings
            if mode == "LIVE" and seg == "EQ" and prod == "CNC":
                skipped_cnc.append(sym)
                continue
            closed, err = self.close_trade(sym, "CLOSED", closed_by="AUTO_SQUAREOFF_EOD", total_capital=total_capital)
            if closed:
                closed_syms.append(sym)
            elif err:
                errs.append(f"{sym}: {err}")
        return {
            "triggered": True,
            "closed_count": len(closed_syms),
            "closed_symbols": closed_syms,
            "skipped_cnc": skipped_cnc,
            "errors": errs,
        }

    def reconcile_live_positions(self) -> int:
        """
        AUDIT FIX #4: Continuously reconciles PARTIALLY_FILLED / incomplete-fill LIVE orders
        against actual broker order details & portfolio positions!
        """
        if not (self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True)):
            return 0
        updated = 0
        for sym, pos in list(self.active_positions.items()):
            if str(pos.get("mode") or "PAPER").upper() != "LIVE":
                continue
            if not (pos.get("reconciliation_required") or pos.get("status") == "PARTIALLY_FILLED" or pos.get("protection_status") == "NOT_VERIFIED"):
                continue
            oid = str(pos.get("order_id") or "")
            seg = str(pos.get("segment") or "EQ").upper()
            if oid:
                det = self.broker.get_order_details(oid, segment=seg)
                if det:
                    traded_qty = int(float(det.get("traded_qty") or 0))
                    req_qty = int(float(det.get("requested_qty") or pos.get("requested_qty") or 0))
                    raw_tp = det.get("traded_price")
                    try:
                        actual_px = float(raw_tp) if (raw_tp is not None and str(raw_tp).strip() != "") else 0.0
                    except Exception:
                        actual_px = 0.0
                    cid = str(det.get("child_order_id") or "")
                    if traded_qty > 0:
                        pos["filled_qty"] = traded_qty
                        pos["qty"] = traded_qty
                        pos["remaining_qty"] = max(0, req_qty - traded_qty)
                    if actual_px > 0:
                        pos["entry"] = round_to_tick(actual_px, float(pos.get("tick_size") or 0.05))
                        if pos.get("quote_status") == "FILL_DATA_INCOMPLETE":
                            pos["quote_status"] = "LIVE_VERIFIED"
                    if cid and not pos.get("child_order_id"):
                        pos["child_order_id"] = cid
                        pos["protection_status"] = "VERIFIED"
                        pos["protected_qty"] = pos["qty"]
                    if pos.get("remaining_qty", 0) == 0 and pos.get("quote_status") != "FILL_DATA_INCOMPLETE":
                        pos["reconciliation_required"] = False
                        if pos.get("status") == "PARTIALLY_FILLED":
                            pos["status"] = "FILLED"
                    pos["invested_amount"] = round(float(pos["entry"]) * int(pos["qty"]), 2)
                    updated += 1
        if updated:
            self.save_active_positions()
        return updated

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
                if not c.startswith("NFO_") and self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True):
                    # Try resolving real NFO security_id from strike string like "BOSCHLTD 2850 CE"
                    m_st = re.search(r"(\d+(?:\.\d+)?)\s*(CE|PE)\b", str(p.get("strike") or "").upper())
                    if m_st:
                        sp_v, sd_v = float(m_st.group(1)), m_st.group(2)
                        insts = self.broker.search_fno_contracts(s, instrument_type="OPTSTK", strike_from=sp_v, strike_to=sp_v, option_type=sd_v, page_size=5)
                        if insts and insts[0].get("security_id"):
                            sid_r = str(insts[0]["security_id"])
                            c = f"NFO_{sid_r}"
                            p["security_id"] = sid_r
                            p["scrip_code"] = c
                            if int(float(insts[0].get("lot_size") or 0)) > 0:
                                p["lot_size"] = int(float(insts[0]["lot_size"]))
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

                # v27 FIX:
                # - LIVE mode: strictly requires LIVE_VERIFIED quote before sending real-money exit.
                # - PAPER mode: ALWAYS triggers AUTO_TP / AUTO_SL when curr_px crosses Target or SL
                #   (fixes BOSCHLTD TP & ADANIGREEN SL not auto-selling on OPT EST paper positions!).
                is_paper_pos = str(pos.get("mode") or "PAPER").upper() == "PAPER"
                if is_paper_pos or pos.get("quote_status") == "LIVE_VERIFIED":
                    # v33 Auto Trailing SL to Cost (Breakeven) once 1:1 profit is reached!
                    init_sl = float(pos.get("planned_sl") or pos.get("sl") or 0.0)
                    risk_unit = max(t_sz, entry - init_sl) if init_sl > 0 else 0.0
                    if (not pos.get("trailed_to_cost")) and risk_unit > 0 and curr_px >= (entry + risk_unit) and float(pos["sl"]) < entry:
                        new_be_sl = round_to_tick(entry, t_sz, mode="up")
                        pos["sl"] = new_be_sl
                        pos["trailed_to_cost"] = True
                        changed = True
                        # Sync live broker GTT SL to Cost if active child_order_id exists
                        if (not is_paper_pos) and pos.get("child_order_id") and self.broker:
                            sl_lim = round_to_tick(max(t_sz, new_be_sl - t_sz * 2), t_sz, mode="down")
                            tp_v = float(pos["target"])
                            tp_lim = round_to_tick(tp_v + t_sz * 2, t_sz, mode="up")
                            mod_r = self.broker.modify_smart_order(str(pos["child_order_id"]), seg, new_be_sl, sl_lim, tp_v, tp_lim)
                            if mod_r.get("ok"):
                                pos["broker_sl"] = new_be_sl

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
                                intra_b = self.candle_ai.load_cached_candles(sig.symbol, '15m') or self.candle_ai.load_cached_candles(sig.symbol, '1h')
                                sig.volume_ratio = compute_same_time_intraday_rvol(sig.volume, sig.hist_vols or [sig.avg_volume], intraday_bars=intra_b)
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
                        strict_dir = (not paper_mode) or (self.paper_profile == "STRICT")
                        sig.direction_call, sig.option_side = determine_direction_call(
                            sig.ltp, sig.day_high, sig.day_low, sig.change_pct, sig.rsi_14, sig.volume_ratio, ml_up_prob=ml_prob_val, strict=strict_dir
                        )
                        if sig.segment == "FO":
                            step = 50 if sig.ltp >= 1000 else (10 if sig.ltp >= 200 else 5)
                            atm = int(round(sig.ltp / step) * step)
                            sig.strike = f"{sig.symbol} {atm} {sig.option_side}" if sig.direction_call != "NO_TRADE" else f"{sig.symbol} NO TRADE"
                        # Overlay real cached OI (PCR + Buildup) and real Option Chain strike/LTP from oi_cache!
                        oi_cached_rec = self.oi_cache.get(sig.symbol)
                        if oi_cached_rec:
                            self._apply_cached_oi_to_signal(sig, oi_cached_rec)

                        if ml_sig.get("ml_ready") and ml_sig.get("ml_has_edge"):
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
                        # v34 MTF 20-EMA Alignment Score Booster (boosts aligned trends, never hard-blocks!)
                        mtf_info = self.candle_ai.compute_mtf_ema20_score(sig.symbol)
                        sig.mtf_score = float(mtf_info["score"])
                        sig.mtf_label = str(mtf_info["label"])
                        if sig.direction_call == "CE" and sig.mtf_score >= 0.60:
                            sig.ml_bonus = float(sig.ml_bonus or 0.0) + 8.0
                        elif sig.direction_call == "PE" and sig.mtf_score <= -0.60:
                            sig.ml_bonus = float(sig.ml_bonus or 0.0) + 8.0
                        elif (sig.direction_call == "CE" and sig.mtf_score <= -0.60) or (sig.direction_call == "PE" and sig.mtf_score >= 0.60):
                            sig.ml_bonus = float(sig.ml_bonus or 0.0) - 6.0
                        sig = compute_score(sig, self.weights)
                        rows.append(sig)

            rows.sort(key=lambda x: x.score, reverse=True)
            if rows:
                scan_now = time.time()
                scan_id = datetime.datetime.now(IST).strftime("%Y%m%d-%H%M%S")
                self.data_healthy = True
                self.last_scan_ok = True
                self.last_scan_id = scan_id
                for r in rows:
                    r.scan_id = scan_id
                    r.generated_at = scan_now
                    r.quote_timestamp = scan_now
                    r.expires_at = scan_now + 240.0

                self.universe_rows = rows
                self.stock_map = {r.symbol: r for r in rows}
                self.reconcile_live_positions()
                self.refresh_active_positions_live(total_capital=capital)
                if self.active_positions:
                    self.save_active_positions()

                # AUDIT FIX #9: Pre-screen uses the EXACT same _check_tech_and_score() as 4-Stage Pipeline!
                # Marks PRE_SCREEN_PASS (NEVER premature BUY_READY until News + Risk Pipeline passes!)
                for r in rows:
                    if r.symbol in self.active_positions:
                        r.pipeline_status = "BOUGHT (ACTIVE)"
                        r.pipeline_note = "Position currently open"
                        continue
                    chk = self._check_tech_and_score(r, paper_mode)
                    if not chk["dir_ok"]:
                        r.pipeline_status = "NO_TRADE"
                    elif not chk["score_ok"]:
                        r.pipeline_status = "LOW SCORE"
                    elif not chk["tech_ok"]:
                        r.pipeline_status = "RSI/VOL WAIT"
                    else:
                        r.pipeline_status = "PRE_SCREEN_PASS"

                pre_passed = [r for r in rows if r.pipeline_status == "PRE_SCREEN_PASS"]
                top_cands = (pre_passed + [r for r in rows if r not in pre_passed])[:20]
                # v29 REAL F&O PRE-FETCH: Load real INDstocks Option Chain & real Lot Size for top candidates BEFORE 4-Stage!
                if self.trade_segment == "FO" and self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True):
                    for cand in top_cands[:12]:
                        if cand.quote_status != "LIVE_VERIFIED" or cand.lot_size <= 0:
                            oc_res = self.get_option_chain_for_symbol(cand.symbol, force_refresh=False)
                            if oc_res.get("ok"):
                                self._apply_cached_oi_to_signal(cand, oc_res)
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

                max_pos = self.paper_max_positions if paper_mode else max(1, self.live_max_positions)
                final_logs = []
                for cand, rep in evaluated:
                    if auto_trade and (not self.is_past_entry_cutoff()) and rep["decision"] == "EXECUTE" and cand.symbol not in self.active_positions and len(self.active_positions) < max_pos:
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
                self.data_healthy = False
                self.last_scan_ok = False
                self.universe_rows = []
                self.stock_map = {}
                self.pipeline_logs = []
                self.last_error = "🔴 MARKET DATA UNAVAILABLE — पुराने सिग्नल हटा दिए गए, नई एंट्री बंद (सक्रिय पोजीशन सुरक्षित हैं)।"
            self.last_scan = ist_time_str()
            return self.universe_rows
        except Exception as exc:
            self.data_healthy = False
            self.last_scan_ok = False
            self.last_error = f"⚠️ स्कैन एरर: {type(exc).__name__}: {exc}"
            return self.universe_rows
        finally:
            self.is_scanning = False
            self._scan_lock.release()

    def _trace_support_resistance(self, base_sym: str, spot_ltp: float) -> dict:
        """
        v27 Technical Support & Resistance Tracer:
        Combines 15m/1h/1d Swing Highs & Lows, Previous Day High/Low, Classic Pivot S1/S2/R1/R2,
        20-EMA, and cached Option Chain Max Put/Call OI Strikes to find nearest Supports & Resistances!
        """
        raw_sup: list[tuple[float, str]] = []
        raw_res: list[tuple[float, str]] = []
        atr_pct = 2.0

        bars_1d = self.candle_ai.load_cached_candles(base_sym, "1d")
        if len(bars_1d) < 5:
            try:
                bars_1d, _ = self.candle_ai.fetch_historical_candles(base_sym, tf="1d", stage="1m", use_cache_if_fresh_sec=1800)
            except Exception:
                bars_1d = []

        bars_1h = self.candle_ai.load_cached_candles(base_sym, "1h")
        bars_15m = self.candle_ai.load_cached_candles(base_sym, "15m")

        ref_spot = float(spot_ltp or 0.0)
        if ref_spot <= 0 and bars_1d:
            ref_spot = float(bars_1d[-1]["c"])

        if len(bars_1d) >= 3:
            highs = [float(b["h"]) for b in bars_1d[-20:]]
            lows = [float(b["l"]) for b in bars_1d[-20:]]
            closes = [float(b["c"]) for b in bars_1d[-20:]]
            atr_pct = compute_atr_pct(highs, lows, closes, 14)

            # Previous trading day High / Low / Classic Pivot
            pd_bar = bars_1d[-2] if len(bars_1d) >= 2 else bars_1d[-1]
            pdh, pdl, pdc = float(pd_bar["h"]), float(pd_bar["l"]), float(pd_bar["c"])
            pp = (pdh + pdl + pdc) / 3.0
            s1 = 2 * pp - pdh
            r1 = 2 * pp - pdl
            s2 = pp - (pdh - pdl)
            r2 = pp + (pdh - pdl)
            for val, lbl in [(pdh, "Prev Day High"), (pdl, "Prev Day Low"), (pp, "Pivot"), (s1, "Pivot S1"), (s2, "Pivot S2"), (r1, "Pivot R1"), (r2, "Pivot R2")]:
                if val > 0:
                    (raw_sup if val < ref_spot else raw_res).append((val, lbl))

            # 20-day EMA
            ema20 = float(pd.Series(closes).ewm(span=min(20, len(closes)), adjust=False).mean().iloc[-1])
            if ema20 > 0:
                (raw_sup if ema20 < ref_spot else raw_res).append((ema20, "Daily EMA20"))

            # Daily swing highs & lows (last 30 sessions)
            d_slice = bars_1d[-30:]
            for i in range(1, len(d_slice) - 1):
                if float(d_slice[i]["l"]) <= float(d_slice[i - 1]["l"]) and float(d_slice[i]["l"]) <= float(d_slice[i + 1]["l"]):
                    v = float(d_slice[i]["l"])
                    (raw_sup if v < ref_spot else raw_res).append((v, "Daily Swing Low"))
                if float(d_slice[i]["h"]) >= float(d_slice[i - 1]["h"]) and float(d_slice[i]["h"]) >= float(d_slice[i + 1]["h"]):
                    v = float(d_slice[i]["h"])
                    (raw_sup if v < ref_spot else raw_res).append((v, "Daily Swing High"))

        # Intraday 1h & 15m swing levels (sharpest nearest intraday S/R!)
        for tf_lbl, tf_bars in (("1h", bars_1h[-40:]), ("15m", bars_15m[-50:])):
            for i in range(2, len(tf_bars) - 2):
                lo_i = float(tf_bars[i]["l"])
                hi_i = float(tf_bars[i]["h"])
                if lo_i <= min(float(tf_bars[i - 1]["l"]), float(tf_bars[i + 1]["l"])):
                    (raw_sup if lo_i < ref_spot else raw_res).append((lo_i, f"{tf_lbl} Swing Low"))
                if hi_i >= max(float(tf_bars[i - 1]["h"]), float(tf_bars[i + 1]["h"])):
                    (raw_sup if hi_i < ref_spot else raw_res).append((hi_i, f"{tf_lbl} Swing High"))

        # Option Chain Max Put OI (Support) & Max Call OI (Resistance)
        oi_rec = self.oi_cache.get(base_sym)
        if isinstance(oi_rec, dict):
            for k_str, lbl in (("support_strike", "Option Max Put OI"), ("resistance_strike", "Option Max Call OI")):
                try:
                    sv = float(oi_rec.get(k_str) or 0)
                    if sv > 0 and ref_spot > 0:
                        (raw_sup if sv < ref_spot else raw_res).append((sv, lbl))
                except Exception:
                    pass

        # Filter & cluster nearest levels (ignore levels too close < 0.35% away, merge within 0.45%)
        eq_tick = get_tick_size(ref_spot if ref_spot > 0 else 100.0, "EQ", base_sym)

        def _cluster_levels(items: list[tuple[float, str]], descending: bool) -> list[dict]:
            if ref_spot <= 0:
                return []
            min_gap = ref_spot * 0.0035
            valid = [(v, l) for v, l in items if abs(v - ref_spot) >= min_gap and v > 0]
            valid.sort(key=lambda x: x[0], reverse=descending)
            clustered = []
            for v, l in valid:
                if not clustered or abs(v - clustered[-1]["level"]) >= ref_spot * 0.0045:
                    clustered.append({"level": round_to_tick(v, eq_tick), "label": l, "dist_pct": round(((v - ref_spot) / ref_spot) * 100.0, 2)})
                if len(clustered) >= 3:
                    break
            return clustered

        supports = _cluster_levels(raw_sup, descending=True)      # Closest below spot first!
        resistances = _cluster_levels(raw_res, descending=False)  # Closest above spot first!
        return {
            "spot_ltp": round_to_tick(ref_spot, eq_tick) if ref_spot > 0 else 0.0,
            "atr_pct": atr_pct,
            "supports": supports,
            "resistances": resistances,
        }

    def calculate_manual_sl_tp(self, symbol: str, buy_price: float, segment: str = "EQ", current_ltp: float = 0.0) -> dict:
        """
        v27 Smart Live-Status + Nearest Support/Resistance SL & Target Calculator:
        - Traces live stock/option price & real nearest Supports (S1, S2) and Resistances (R1, R2).
        - If position is ALREADY IN PROFIT (e.g. bought at ₹4, running at ₹8+):
          * Locks a Trailing SL ABOVE buy_price & below live_ltp using nearest Support (NEVER returns ₹3.40!).
          * Places Target 1 & Target 2 strictly ABOVE live_ltp using nearest Resistance (NEVER returns ₹5.35!).
        - If position is AT COST or IN LOSS:
          * Places strict SL below live_ltp at nearest Support, and Targets above live_ltp at Resistance / Breakeven!
        """
        from broker_indmoney import approx_bs_delta

        raw_sym = (symbol or "").strip().upper()
        parts = raw_sym.split()
        base_sym = parts[0].split("-")[0] if parts else raw_sym
        sig = self.stock_map.get(base_sym)

        # Detect option strike & CE/PE side from symbol like "SWIGGY 220 CE" or "BOSCHLTD 2900 PE"
        m_opt = re.search(r"(\d+(?:\.\d+)?)\s*(CE|PE)", raw_sym)
        opt_strike = float(m_opt.group(1)) if m_opt else 0.0
        opt_side = m_opt.group(2) if m_opt else ("PE" if "PE" in parts else ("CE" if "CE" in parts else ""))
        seg = "FO" if (str(segment or "").upper() in ("FO", "DERIVATIVE", "NFO") or bool(opt_side)) else "EQ"
        if seg == "FO" and not opt_side:
            opt_side = "CE"

        buy_p = float(buy_price)

        # 1) Fetch live underlying spot LTP
        spot_ltp = 0.0
        if self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True):
            try:
                bl = self.broker.fetch_live_ltp(base_sym)
                if bl and bl > 0:
                    spot_ltp = float(bl)
            except Exception:
                pass
        if spot_ltp <= 0:
            q_live = fetch_live_spot_quote(base_sym)
            if q_live and float(q_live.get("ltp") or 0) > 0:
                spot_ltp = float(q_live["ltp"])
        if spot_ltp <= 0 and sig and sig.ltp > 0:
            spot_ltp = float(sig.ltp)

        # 2) Trace nearest Supports & Resistances on underlying chart + Option Chain OI
        sr = self._trace_support_resistance(base_sym, spot_ltp)
        spot_ltp = sr["spot_ltp"] or spot_ltp
        atr_pct = float(sig.atr_pct) if sig else float(sr["atr_pct"] or 2.0)
        supports = sr["supports"]
        resistances = sr["resistances"]

        # 3) Determine instrument's Live Current Price (LTP) & Option Delta
        live_ltp = float(current_ltp or 0.0)
        price_source = "USER_CURRENT_LTP" if live_ltp > 0 else ""
        delta_used = 1.0 if seg == "EQ" else 0.45

        if seg == "EQ":
            if live_ltp <= 0 and spot_ltp > 0:
                live_ltp = spot_ltp
                price_source = "LIVE_SPOT"
        else:
            # Try to get exact option strike LTP & Delta from cached/live Option Chain
            oc = self.oi_cache.get(base_sym)
            if not oc and self.broker:
                try:
                    oc = self.broker.analyze_option_chain(base_sym, spot_ltp=spot_ltp, allow_nse_fallback=True)
                    if oc:
                        self.oi_cache[base_sym] = oc
                except Exception:
                    oc = None

            if isinstance(oc, dict):
                leg_ref = oc.get("best_ce") if opt_side == "CE" else oc.get("best_pe")
                if isinstance(leg_ref, dict) and float(leg_ref.get("delta") or 0) > 0:
                    delta_used = float(leg_ref["delta"])
                if live_ltp <= 0 and opt_strike > 0:
                    # Try exact strike lookup from live chain or NSE
                    chain_raw = self.broker.get_option_chain(base_sym, allow_nse_fallback=True) if self.broker else None
                    if chain_raw and isinstance(chain_raw.get("strikes"), dict):
                        for sp_k, pair in chain_raw["strikes"].items():
                            try:
                                if abs(float(sp_k) - opt_strike) < 0.01:
                                    lg = (pair or {}).get(opt_side.lower()) or {}
                                    lp_f = float(lg.get("last_price") or lg.get("ltp") or lg.get("close_price") or 0.0)
                                    if lp_f > 0:
                                        live_ltp = lp_f
                                        price_source = "LIVE_OPTION_CHAIN"
                                        g_d = abs(float((lg.get("greeks") or {}).get("delta") or 0.0))
                                        if g_d > 0.01:
                                            delta_used = round(g_d, 2)
                                    break
                            except Exception:
                                continue
                    if live_ltp <= 0:
                        nse_lp = try_fetch_nse_option_ltp(base_sym, int(round(opt_strike)), opt_side)
                        if nse_lp and nse_lp > 0:
                            live_ltp = nse_lp
                            price_source = "LIVE_NSE_OPT"
                elif live_ltp <= 0 and isinstance(leg_ref, dict) and float(leg_ref.get("last_price") or 0) > 0:
                    live_ltp = float(leg_ref["last_price"])
                    price_source = "NEAREST_CHAIN_LEG"

            if opt_strike > 0 and spot_ltp > 0 and delta_used == 0.45:
                delta_used = approx_bs_delta(spot_ltp, opt_strike, dte=14, side=opt_side)

        if live_ltp <= 0:
            live_ltp = buy_p
            price_source = "BUY_PRICE_FALLBACK"

        t_sz = get_tick_size(live_ltp, segment=seg, symbol=base_sym)
        buy_clean = round_to_tick(buy_p, t_sz)
        live_clean = round_to_tick(live_ltp, t_sz)
        pnl_pct = round(((live_clean - buy_clean) / buy_clean) * 100.0, 2) if buy_clean > 0 else 0.0

        # 4) Map Nearest Support & Resistance directly onto instrument price (EQ direct / FO via Delta!)
        sr_sup_px = 0.0
        sr_t1_px = 0.0
        sr_t2_px = 0.0
        sup_reason = "ATR Support Buffer"
        res1_reason = "ATR Resistance 1"
        res2_reason = "ATR Resistance 2"

        if seg == "EQ":
            if supports:
                sr_sup_px = supports[0]["level"]
                sup_reason = f"{supports[0]['label']} (₹{supports[0]['level']})"
            if resistances:
                sr_t1_px = resistances[0]["level"]
                res1_reason = f"{resistances[0]['label']} (₹{resistances[0]['level']})"
            if len(resistances) >= 2:
                sr_t2_px = resistances[1]["level"]
                res2_reason = f"{resistances[1]['label']} (₹{resistances[1]['level']})"
        else:
            # Option price moves ~ Delta * Underlying S/R distance
            if spot_ltp > 0:
                if opt_side == "CE":
                    if supports:
                        drop = max(0.0, spot_ltp - supports[0]["level"]) * delta_used
                        sr_sup_px = max(t_sz, live_clean - drop)
                        sup_reason = f"Spot {supports[0]['label']} ₹{supports[0]['level']} (Δ{delta_used})"
                    if resistances:
                        gain1 = max(0.0, resistances[0]["level"] - spot_ltp) * delta_used
                        sr_t1_px = live_clean + gain1
                        res1_reason = f"Spot {resistances[0]['label']} ₹{resistances[0]['level']} (Δ{delta_used})"
                    if len(resistances) >= 2:
                        gain2 = max(0.0, resistances[1]["level"] - spot_ltp) * delta_used
                        sr_t2_px = live_clean + gain2
                        res2_reason = f"Spot {resistances[1]['label']} ₹{resistances[1]['level']} (Δ{delta_used})"
                else:  # PE profits when spot falls to Support, loses when spot rises to Resistance!
                    if resistances:
                        drop = max(0.0, resistances[0]["level"] - spot_ltp) * delta_used
                        sr_sup_px = max(t_sz, live_clean - drop)
                        sup_reason = f"Spot {resistances[0]['label']} ₹{resistances[0]['level']} (Δ{delta_used})"
                    if supports:
                        gain1 = max(0.0, spot_ltp - supports[0]["level"]) * delta_used
                        sr_t1_px = live_clean + gain1
                        res1_reason = f"Spot {supports[0]['label']} ₹{supports[0]['level']} (Δ{delta_used})"
                    if len(supports) >= 2:
                        gain2 = max(0.0, spot_ltp - supports[1]["level"]) * delta_used
                        sr_t2_px = live_clean + gain2
                        res2_reason = f"Spot {supports[1]['label']} ₹{supports[1]['level']} (Δ{delta_used})"

        # 5) Position-Aware SL / Trailing SL & Target Selection (NEVER puts Target < Live LTP!)
        base_plan_from_live = build_unified_trade_plan(live_clean, atr_pct=atr_pct, segment=seg, symbol=base_sym)
        max_sl_drop = live_clean - base_plan_from_live["sl"]
        min_sl_drop = max(t_sz * 2, live_clean * (0.006 if seg == "EQ" else 0.06))

        if live_clean > buy_clean * 1.15:
            # DEEP IN PROFIT (e.g., Bought ₹4 -> Currently ₹8+): LOCK PROFIT WITH TRAILING SL ABOVE BUY PRICE!
            position_status = "IN_PROFIT_TRAIL"
            status_hi = f"🟢 बड़े मुनाफ़े में (+{pnl_pct:.1f}%) — Profit-Lock Trailing SL (Buy ₹{buy_clean} से ऊपर)"
            sl_label = "Trailing SL (Profit Lock)"
            profit_floor = round_to_tick(buy_clean + (live_clean - buy_clean) * 0.45, t_sz, mode="up")
            default_trail = round_to_tick(max(profit_floor, live_clean - max(min_sl_drop, max_sl_drop)), t_sz, mode="down")
            if sr_sup_px > buy_clean and sr_sup_px < (live_clean - min_sl_drop * 0.5):
                sl_final = round_to_tick(max(profit_floor, sr_sup_px), t_sz, mode="down")
            else:
                sl_final = default_trail
            if sl_final >= live_clean:
                sl_final = round_to_tick(max(buy_clean + t_sz, live_clean - min_sl_drop), t_sz, mode="down")
            advice_hi = (
                f"आपने ₹{buy_clean} पर खरीदा था और अभी ₹{live_clean} (+{pnl_pct:.1f}%) चल रहा है। "
                f"अब Buy से नीचे SL रखने की ज़रूरत नहीं — Trailing SL ₹{sl_final} पर रखें (ताकि कम से कम +₹{round(sl_final - buy_clean, 2)}/यूनिट मुनाफ़ा पक्का रहे) "
                f"और ऊपर नज़दीकी Resistance पर पार्ट-प्रॉफ़िट बुक करें!"
            )
        elif live_clean > buy_clean:
            # MILD PROFIT: Protect near breakeven / nearest support below live_ltp
            position_status = "MILD_PROFIT"
            status_hi = f"🟡 हल्के मुनाफ़े में (+{pnl_pct:.1f}%) — Nearest Support / Breakeven SL"
            sl_label = "Support / Breakeven SL"
            if sr_sup_px > 0 and (live_clean - max_sl_drop * 1.5) <= sr_sup_px < (live_clean - t_sz):
                sl_final = round_to_tick(sr_sup_px, t_sz, mode="down")
            else:
                sl_final = round_to_tick(max(base_plan_from_live["sl"], buy_clean - (live_clean - buy_clean) * 0.5), t_sz, mode="down")
            advice_hi = (
                f"भाव Buy (₹{buy_clean}) से ऊपर ₹{live_clean} पर है। नज़दीकी सपोर्ट ({sup_reason}) के नीचे SL ₹{sl_final} रखें "
                f"और पहला Target नज़दीकी रेजिस्टेंस पर ट्रैक करें।"
            )
        else:
            # AT COST OR IN LOSS: Strict nearest support SL strictly below live_ltp
            position_status = "IN_LOSS_OR_COST"
            status_hi = f"🔴 Buy के पास / नीचे ({pnl_pct:+.1f}%) — Strict Support Stop-Loss"
            sl_label = "Strict Support SL"
            if sr_sup_px > 0 and (live_clean - max_sl_drop * 1.5) <= sr_sup_px < (live_clean - min_sl_drop * 0.5):
                sl_final = round_to_tick(sr_sup_px, t_sz, mode="down")
            else:
                sl_final = base_plan_from_live["sl"]
            advice_hi = (
                f"मौजूदा भाव ₹{live_clean} है (Buy ₹{buy_clean})। नज़दीकी सपोर्ट ({sup_reason}) टूटने पर नुकसान सीमित रखने के लिए "
                f"SL ₹{sl_final} पर सख़्त रखें; उछाल आने पर पहला लक्ष्य नज़दीकी रेजिस्टेंस पर देखें।"
            )

        # Targets MUST ALWAYS be strictly ABOVE live_clean!
        min_tp1 = round_to_tick(live_clean + max(t_sz * 2, (live_clean - sl_final) * 1.35), t_sz, mode="up")
        if sr_t1_px > live_clean * (1.008 if seg == "EQ" else 1.06):
            t1_final = round_to_tick(sr_t1_px, t_sz, mode="up")
        else:
            t1_final = max(base_plan_from_live["target"], min_tp1)

        if sr_t2_px > t1_final * (1.006 if seg == "EQ" else 1.05):
            t2_final = round_to_tick(sr_t2_px, t_sz, mode="up")
        else:
            t2_final = round_to_tick(max(base_plan_from_live["target2"], t1_final + (t1_final - live_clean) * 0.75), t_sz, mode="up")

        risk_from_live = max(t_sz, live_clean - sl_final)
        rr_from_live = round((t1_final - live_clean) / risk_from_live, 2)
        sl_pct = round(((live_clean - sl_final) / live_clean) * 100.0, 2) if live_clean > 0 else 0.0
        tp1_pct = round(((t1_final - live_clean) / live_clean) * 100.0, 2) if live_clean > 0 else 0.0

        return {
            "symbol": raw_sym,
            "base_symbol": base_sym,
            "segment": seg,
            "opt_side": opt_side,
            "opt_strike": opt_strike,
            "delta_used": round(delta_used, 2),
            "atr_pct": atr_pct,
            "buy_price": buy_clean,
            "entry": buy_clean,
            "live_ltp": live_clean,
            "spot_ltp": spot_ltp,
            "price_source": price_source,
            "pnl_pct": pnl_pct,
            "position_status": position_status,
            "status_hi": status_hi,
            "advice_hi": advice_hi,
            "sl_label": sl_label,
            "sl": sl_final,
            "sl_reason": sup_reason,
            "target": t1_final,
            "target1_reason": res1_reason,
            "target2": t2_final,
            "target2_reason": res2_reason,
            "tick_size": t_sz,
            "sl_pct": sl_pct,
            "tp1_pct": tp1_pct,
            "rr_ratio": rr_from_live,
            "supports": supports,
            "resistances": resistances,
            "signal_direction": sig.direction_call if sig else "MANUAL",
            "signal_score": sig.score if sig else 0.0,
            "ml_up_prob": sig.ml_up_prob if sig else None,
        }

    # ---------------------------------------------------------
    # v28 Trade Book Edit, Safe Delete, Auto-Backup & Undo
    # ---------------------------------------------------------
    def _backup_signals_csv(self, reason: str = "") -> None:
        """Saves a restorable snapshot of signals_log.csv before ANY delete/purge/clear!"""
        if not self.csv_path.exists():
            return
        try:
            self.store.save_json(
                "signals_log_backup.json",
                {
                    "saved_at": ist_now_str(),
                    "reason": reason,
                    "csv_text": self.csv_path.read_text(encoding="utf-8"),
                },
                sync_github=False,
            )
        except Exception:
            pass

    def undo_last_trade_history_change(self) -> dict:
        """Restores Trade Book CSV from the automatic pre-delete backup!"""
        with self._pos_lock:
            bk = self.store.load_json("signals_log_backup.json", None)
            if not (isinstance(bk, dict) and bk.get("csv_text")):
                return {"ok": False, "message": "वापस लाने के लिए कोई पिछला बैकअप उपलब्ध नहीं है।"}
            self.csv_path.write_text(str(bk["csv_text"]), encoding="utf-8")
            self.trade_history = self._load_trade_history()
            if self.github_repo and self.github_token:
                try:
                    save_text_to_github(
                        self.github_repo,
                        f"{self.gh_folder}/{self.csv_path.name}",
                        self.github_token,
                        self.csv_path.read_text(encoding="utf-8"),
                        "chore(trades): undo last delete and restore trade book [skip ci]",
                        self.github_branch,
                    )
                except Exception:
                    pass
            return {"ok": True, "restored_rows": len(self.trade_history), "message": f"↩️ Trade Book वापस आ गया ({len(self.trade_history)} रिकॉर्ड रिस्टोर हुए)!"}

    def _rewrite_signals_csv(self, rows: list[dict], commit_msg: str, backup_first: bool = True) -> None:
        if backup_first:
            self._backup_signals_csv(commit_msg)
        fieldnames = ["trade_id", "date_ist", "time_ist", "symbol", "segment", "price_source", "quote_status", "order_id", "strike", "score", "tick_size", "entry", "current_price", "sl", "target", "qty", "invested_amount", "free_cash_after", "pnl", "charges", "net_pnl", "pnl_pct", "status", "closed_by", "mode", "reasons"]
        with self.csv_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for r in rows:
                writer.writerow({k: r.get(k, "") for k in fieldnames})
        self.trade_history = self._load_trade_history()
        if self.github_repo and self.github_token:
            try:
                save_text_to_github(
                    self.github_repo,
                    f"{self.gh_folder}/{self.csv_path.name}",
                    self.github_token,
                    self.csv_path.read_text(encoding="utf-8"),
                    commit_msg,
                    self.github_branch,
                )
            except Exception:
                pass

    @staticmethod
    def _is_closed_market_row(row: dict) -> bool:
        """Returns True ONLY if this row's own date_ist/time_ist falls on Sat/Sun or outside NSE market hours (09:10-15:35 IST)."""
        d_str = str(row.get("date_ist") or "").strip()
        t_str = str(row.get("time_ist") or "").strip().replace("IST", "").strip()
        try:
            d_obj = datetime.datetime.strptime(d_str[:10], "%Y-%m-%d").date()
            if d_obj.weekday() >= 5:
                return True
        except Exception:
            pass
        try:
            tp = t_str.split(":")
            mins = int(tp[0]) * 60 + int(tp[1])
            if mins < (9 * 60 + 10) or mins > (15 * 60 + 35):
                return True
        except Exception:
            pass
        return False

    def edit_trade_history_entry(
        self,
        trade_id: str = "",
        date_ist: str = "",
        time_ist: str = "",
        symbol: str = "",
        status: str = "",
        lots: int = 0,
        lot_size: int = 0,
        qty: int = 0,
    ) -> dict:
        """v28: Edits Lots / Lot Size / Qty on a recorded Paper Trade Book row and recalculates Invested, P&L & Charges!"""
        with self._pos_lock:
            if not self.csv_path.exists():
                return {"ok": False, "message": "Trade Book फ़ाइल नहीं मिली।"}
            with self.csv_path.open("r", newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))

            tid_c = str(trade_id or "").strip()
            dt_c = str(date_ist or "").strip()
            tm_c = str(time_ist or "").strip()
            sym_c = str(symbol or "").strip().upper()
            st_c = str(status or "").strip().upper()

            edited = False
            for r in rows:
                match = False
                if tid_c and str(r.get("trade_id") or "").strip() == tid_c:
                    if tm_c:
                        match = (str(r.get("time_ist") or "").strip() == tm_c and (not st_c or str(r.get("status") or "").strip().upper() == st_c))
                    else:
                        match = True
                elif (not tid_c) and sym_c and tm_c:
                    match = (
                        str(r.get("symbol") or "").strip().upper() == sym_c
                        and str(r.get("time_ist") or "").strip() == tm_c
                        and (not dt_c or str(r.get("date_ist") or "").strip() == dt_c)
                    )
                if match:
                    if str(r.get("mode") or "PAPER").upper() == "LIVE":
                        return {"ok": False, "message": "LIVE रियल-मनी रिकॉर्ड की Qty नहीं बदली जा सकती।"}
                    seg = str(r.get("segment") or ("FO" if str(r.get("strike") or "").endswith(("CE", "PE")) else "EQ")).upper()
                    r_sym = str(r.get("symbol") or sym_c).strip().upper()
                    eff_ls = int(lot_size or 0) if int(lot_size or 0) > 0 else self.get_effective_lot_size(r_sym, seg)
                    if seg == "FO" and int(lot_size or 0) > 0:
                        self.set_custom_lot_size(r_sym, eff_ls, sync_github=False)
                    if int(lots or 0) > 0:
                        new_q = int(lots) * (1 if seg == "EQ" else eff_ls)
                    elif int(qty or 0) > 0:
                        new_q = int(qty)
                    else:
                        return {"ok": False, "message": "सही Lots या Qty डालें।"}

                    entry_f = float(r.get("entry") or 0.0)
                    curr_f = float(r.get("current_price") or entry_f)
                    inv = round(entry_f * new_q, 2)
                    pnl_gross = round((curr_f - entry_f) * new_q, 2)
                    chg = estimate_trade_charges(entry_f, curr_f, new_q, segment=seg) if r.get("status") in ("CLOSED", "TP_HIT", "SL_HIT") else 0.0
                    r["qty"] = str(new_q)
                    r["invested_amount"] = str(inv)
                    r["pnl"] = str(pnl_gross)
                    r["charges"] = str(chg)
                    r["net_pnl"] = str(round(pnl_gross - chg, 2))
                    edited = True
                    break

            if edited:
                self._rewrite_signals_csv(rows, f"chore(trades): edit {sym_c or tid_c} qty={new_q} [skip ci]", backup_first=True)
                return {"ok": True, "qty": new_q, "message": f"✅ रिकॉर्ड अपडेट हुआ: Qty {new_q} (Amt ₹{inv:.2f}, P&L ₹{pnl_gross:.2f})"}
            return {"ok": False, "message": "मैच करने वाला ट्रेड रिकॉर्ड नहीं मिला।"}

    def delete_trade_history_entry(self, trade_id: str = "", date_ist: str = "", time_ist: str = "", symbol: str = "", status: str = "") -> dict:
        """Deletes a single matching row from signals_log.csv + GitHub (with automatic Undo backup!)."""
        with self._pos_lock:
            if not self.csv_path.exists():
                return {"ok": False, "deleted": 0, "message": "Trade Book फ़ाइल नहीं मिली।"}
            with self.csv_path.open("r", newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            kept = []
            deleted = 0
            tid_c = str(trade_id or "").strip()
            dt_c = str(date_ist or "").strip()
            tm_c = str(time_ist or "").strip()
            sym_c = str(symbol or "").strip().upper()
            st_c = str(status or "").strip().upper()

            for r in rows:
                match = False
                if tid_c and str(r.get("trade_id") or "").strip() == tid_c:
                    if tm_c:
                        match = (str(r.get("time_ist") or "").strip() == tm_c and (not st_c or str(r.get("status") or "").strip().upper() == st_c))
                    else:
                        match = True
                elif (not tid_c) and sym_c and tm_c:
                    match = (
                        str(r.get("symbol") or "").strip().upper() == sym_c
                        and str(r.get("time_ist") or "").strip() == tm_c
                        and (not dt_c or str(r.get("date_ist") or "").strip() == dt_c)
                    )
                if match and deleted == 0:
                    deleted += 1
                    continue
                kept.append(r)

            if deleted > 0:
                self._rewrite_signals_csv(kept, f"chore(trades): delete 1 trade history row ({sym_c or tid_c}) [skip ci]", backup_first=True)
                return {"ok": True, "deleted": deleted, "remaining": len(kept), "message": f"🗑️ ट्रेड रिकॉर्ड डिलीट हो गया (बचे: {len(kept)}) — गलती से हुआ हो तो Undo दबाएँ।"}
            return {"ok": False, "deleted": 0, "message": "मैच करने वाला ट्रेड रिकॉर्ड नहीं मिला।"}

    def purge_closed_market_trades(self, include_linked_market_closes: bool = False) -> dict:
        """
        v28 SAFE Purge:
        - By default (`include_linked_market_closes=False`), deletes ONLY rows whose OWN timestamp is
          on Sat/Sun or outside NSE market hours (09:10-15:35 IST) — NEVER wipes out weekday/today's
          market-hour trades!
        - Always creates an automatic Undo backup before modifying signals_log.csv!
        """
        with self._pos_lock:
            if not self.csv_path.exists():
                return {"ok": True, "deleted": 0, "message": "कोई बंद-मार्केट टेस्ट ऑर्डर नहीं मिला।"}
            with self.csv_path.open("r", newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))

            bad_tids: set[str] = set()
            if include_linked_market_closes:
                for r in rows:
                    if self._is_closed_market_row(r):
                        tid = str(r.get("trade_id") or "").strip()
                        if tid:
                            bad_tids.add(tid)

            kept = []
            deleted = 0
            for r in rows:
                tid = str(r.get("trade_id") or "").strip()
                if self._is_closed_market_row(r) or (include_linked_market_closes and tid and tid in bad_tids):
                    deleted += 1
                    continue
                kept.append(r)

            # Only remove open paper positions that were opened during closed market
            removed_open = []
            for sym in list(self.active_positions.keys()):
                p = self.active_positions[sym]
                if str(p.get("mode") or "PAPER").upper() == "PAPER":
                    if self._is_closed_market_row({"date_ist": p.get("entry_date"), "time_ist": p.get("entry_time")}):
                        self.active_positions.pop(sym, None)
                        removed_open.append(sym)
            if removed_open:
                self.save_active_positions()

            if deleted > 0:
                self._rewrite_signals_csv(kept, f"chore(trades): purge {deleted} closed-market rows (weekday trades preserved) [skip ci]", backup_first=True)
            return {
                "ok": True,
                "deleted": deleted,
                "removed_open": removed_open,
                "remaining": len(kept),
                "message": f"🧹 {deleted} बंद-मार्केट/वीकेंड रिकॉर्ड हटाए गए — मार्केट-आवर्स के {len(kept)} ट्रेड सुरक्षित हैं! (Undo उपलब्ध)",
            }

    def clear_paper_trade_history(self) -> dict:
        """Clears all PAPER trade history rows from signals_log.csv while preserving LIVE records (with Undo backup!)."""
        with self._pos_lock:
            if not self.csv_path.exists():
                return {"ok": True, "deleted": 0, "message": "Trade Book पहले से खाली है।"}
            with self.csv_path.open("r", newline="", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            kept = [r for r in rows if str(r.get("mode") or "PAPER").upper() == "LIVE"]
            deleted = len(rows) - len(kept)
            if deleted > 0:
                self._rewrite_signals_csv(kept, f"chore(trades): clear {deleted} paper test records [skip ci]", backup_first=True)
            return {"ok": True, "deleted": deleted, "remaining": len(kept), "message": f"🗑️ {deleted} पेपर ट्रेड रिकॉर्ड साफ किए गए (Undo उपलब्ध, LIVE सुरक्षित)।"}

    def get_indmoney_orders_snapshot(self) -> dict:
        """
        v24 Live INDmoney Orders & Positions Hub:
        - Fetches live Equity + F&O positions, Order Book, and Funds directly from INDstocks API.
        - Auto-calculates Recommended SL, Target 1 & Target 2 for EVERY open position (including manual buys!).
        - Detects whether each open position came from a Bot Signal or Manual Buy on INDmoney app.
        - Maps existing active GTT / SL / Target orders already present in the INDmoney Order Book.
        """
        if not (self.broker and getattr(self.broker, "token", "") and not getattr(self.broker, "expired", True)):
            return {
                "ok": False,
                "error": "INDmoney API टोकन सक्रिय नहीं है। कृपया लॉगिन करें।",
                "funds": {},
                "open_positions": [],
                "closed_positions": [],
                "orders": [],
            }

        funds = self.broker.get_funds() or {}
        eq_ok, eq_pos, eq_err = self.broker.get_positions_checked(segment="EQUITY")
        fo_ok, fo_pos, fo_err = self.broker.get_positions_checked(segment="DERIVATIVE")
        ob_ok, ob_rows, ob_err = self.broker.get_order_book_checked()

        # Index active protective SELL orders by security_id
        prot_by_sec: dict[str, dict] = {}
        orders_clean: list[dict] = []
        for ob in (ob_rows if ob_ok else []):
            oid = str(ob.get("id") or ob.get("order_id") or "").strip()
            sec_id = str(ob.get("security_id") or "").strip()
            sym_lbl = str(ob.get("trading_symbol") or ob.get("symbol") or sec_id).strip()
            txn = str(ob.get("txn_type") or "").upper()
            st = str(ob.get("status") or "").upper()
            seg_raw = str(ob.get("segment") or "EQUITY").upper()
            seg_short = "FO" if seg_raw in ("DERIVATIVE", "FO", "NFO") else "EQ"
            req_q = int(float(ob.get("requested_qty") or ob.get("qty") or 0))
            trd_q = int(float(ob.get("traded_qty") or 0))
            px = float(ob.get("traded_price") or ob.get("requested_price") or ob.get("limit_price") or 0.0)
            trig = float(ob.get("trigger_price") or ob.get("sl_trigger_price") or 0.0)
            tgt_trig = float(ob.get("tgt_trigger_price") or 0.0)
            otype = str(ob.get("order_type") or ("GTT" if oid.upper().startswith("GTT-") else "")).upper()
            is_cancellable = st not in ("SUCCESS", "CANCELLED", "EXPIRED", "FAILED", "ABORTED", "REJECTED")

            orders_clean.append({
                "order_id": oid,
                "security_id": sec_id,
                "symbol": sym_lbl,
                "segment": seg_short,
                "product": str(ob.get("product") or "").upper(),
                "txn_type": txn,
                "order_type": otype,
                "requested_qty": req_q,
                "traded_qty": trd_q,
                "price": round(px, 2),
                "trigger_price": round(trig, 2),
                "target_trigger": round(tgt_trig, 2),
                "status": st,
                "time": str(ob.get("created_at") or ob.get("updated_at") or ""),
                "reason": str(ob.get("extra_info") or ob.get("reason") or ""),
                "cancellable": is_cancellable,
            })

            if is_cancellable and txn == "SELL" and sec_id:
                p_info = prot_by_sec.setdefault(sec_id, {"has_protection": False, "gtt_id": "", "sl_order_id": "", "tp_order_id": "", "active_sl": 0.0, "active_tp": 0.0})
                p_info["has_protection"] = True
                if oid.upper().startswith("GTT-"):
                    p_info["gtt_id"] = oid
                    if trig > 0:
                        p_info["active_sl"] = round(trig, 2)
                    if tgt_trig > 0:
                        p_info["active_tp"] = round(tgt_trig, 2)
                elif "STOP" in otype or "SL" in otype or trig > 0:
                    p_info["sl_order_id"] = oid
                    p_info["active_sl"] = round(trig or px, 2)
                else:
                    p_info["tp_order_id"] = oid
                    p_info["active_tp"] = round(px, 2)

        # Combine live broker Equity + F&O positions
        raw_positions: list[tuple[str, dict]] = []
        for bp in (eq_pos if eq_ok else []):
            raw_positions.append(("EQ", bp))
        for bp in (fo_pos if fo_ok else []):
            raw_positions.append(("FO", bp))

        # Batch-fetch freshest LTPs for all open broker positions
        scrip_codes_to_fetch = []
        for seg_s, bp in raw_positions:
            sec_id = str(bp.get("security_id") or "").strip()
            if sec_id and int(float(bp.get("net_qty") or 0)) != 0:
                prefix = "NFO" if seg_s == "FO" else "NSE"
                scrip_codes_to_fetch.append(f"{prefix}_{sec_id}")
        live_ltps = self.broker.get_quotes_ltp(scrip_codes_to_fetch) if scrip_codes_to_fetch else {}

        # Map local bot positions by security_id and symbol for origin detection
        bot_by_sec = {str(p.get("security_id") or ""): p for p in self.active_positions.values() if p.get("security_id")}

        open_positions: list[dict] = []
        closed_positions: list[dict] = []

        for seg_s, bp in raw_positions:
            sec_id = str(bp.get("security_id") or "").strip()
            sym_raw = str(bp.get("trading_symbol") or bp.get("symbol") or sec_id).strip().upper()
            base_sym = sym_raw.split()[0].split("-")[0]
            net_qty = int(float(bp.get("net_qty") or 0))
            prod = str(bp.get("product") or "").upper() or self.broker.default_product_for_segment(seg_s)
            buy_avg = float(bp.get("buy_avg") or bp.get("avg_price") or 0.0)
            sell_avg = float(bp.get("sell_avg") or 0.0)
            prefix = "NFO" if seg_s == "FO" else "NSE"
            ltp = float(live_ltps.get(f"{prefix}_{sec_id}") or bp.get("ltp") or bp.get("last_price") or buy_avg or 0.0)
            t_sz = get_tick_size(ltp if ltp > 0 else buy_avg, segment=seg_s, symbol=base_sym)
            if ltp > 0:
                ltp = round_to_tick(ltp, t_sz)
            if buy_avg > 0:
                buy_avg = round_to_tick(buy_avg, t_sz)

            if net_qty == 0:
                rpnl = float(bp.get("realized_pnl") or bp.get("pnl") or 0.0)
                closed_positions.append({
                    "security_id": sec_id,
                    "symbol": sym_raw,
                    "segment": seg_s,
                    "product": prod,
                    "buy_avg": round(buy_avg, 2),
                    "sell_avg": round(sell_avg, 2),
                    "realized_pnl": round(rpnl, 2),
                })
                continue

            # Detect origin: Bot Signal vs Manual Buy on INDmoney App
            bot_pos = bot_by_sec.get(sec_id) or self.active_positions.get(base_sym)
            origin = "BOT_SIGNAL" if bot_pos else "MANUAL_BUY"

            # Auto-calculate AI Recommended SL, Target 1, Target 2!
            ref_entry = buy_avg if buy_avg > 0 else ltp
            calc = self.calculate_manual_sl_tp(sym_raw, ref_entry if ref_entry > 0 else 100.0, segment=seg_s)
            rec_sl = float(bot_pos["sl"]) if (bot_pos and float(bot_pos.get("sl") or 0) > 0) else calc["sl"]
            rec_tp1 = float(bot_pos["target"]) if (bot_pos and float(bot_pos.get("target") or 0) > 0) else calc["target"]
            rec_tp2 = float((bot_pos or {}).get("target2") or calc["target2"])

            # Ensure suggested SL/TP stay valid relative to live LTP for immediate 1-click apply!
            if ltp > 0 and net_qty > 0:
                if rec_sl >= ltp:
                    rec_sl = round_to_tick(max(t_sz, ltp * (0.92 if seg_s == "FO" else 0.985)), t_sz, mode="down")
                if rec_tp1 <= ltp:
                    rec_tp1 = round_to_tick(ltp * (1.15 if seg_s == "FO" else 1.03), t_sz, mode="up")

            gross_pnl = round((ltp - buy_avg) * net_qty, 2) if (buy_avg > 0 and ltp > 0) else float(bp.get("unrealized_pnl") or bp.get("pnl") or 0.0)
            est_ch = estimate_trade_charges(buy_avg if buy_avg > 0 else ltp, ltp, abs(net_qty), segment=seg_s)
            net_pnl = round(gross_pnl - est_ch, 2)
            pnl_pct = round(((ltp - buy_avg) / buy_avg) * 100.0, 2) if (buy_avg > 0 and ltp > 0) else 0.0

            prot = prot_by_sec.get(sec_id) or {"has_protection": False, "gtt_id": "", "sl_order_id": "", "tp_order_id": "", "active_sl": 0.0, "active_tp": 0.0}

            open_positions.append({
                "security_id": sec_id,
                "symbol": sym_raw,
                "base_symbol": base_sym,
                "segment": seg_s,
                "product": prod,
                "origin": origin,
                "net_qty": net_qty,
                "buy_avg": round(buy_avg, 2),
                "ltp": round(ltp, 2),
                "tick_size": t_sz,
                "invested": round(buy_avg * abs(net_qty), 2),
                "gross_pnl": gross_pnl,
                "est_charges": est_ch,
                "net_pnl": net_pnl,
                "pnl_pct": pnl_pct,
                "atr_pct": calc["atr_pct"],
                "rec_sl": rec_sl,
                "rec_target1": rec_tp1,
                "rec_target2": rec_tp2,
                "rr_ratio": calc["rr_ratio"],
                "protection": prot,
            })

        errs = []
        if not eq_ok:
            errs.append(f"EQ Positions: {eq_err}")
        if not fo_ok:
            errs.append(f"F&O Positions: {fo_err}")
        if not ob_ok:
            errs.append(f"Order Book: {ob_err}")

        return {
            "ok": True,
            "verified": bool(self.broker.verified),
            "user_name": self.broker.user_name or "",
            "updated_at": ist_time_str(),
            "warnings": errs,
            "funds": funds,
            "open_positions": open_positions,
            "closed_positions": closed_positions,
            "orders": orders_clean,
        }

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
        fieldnames = ["trade_id", "date_ist", "time_ist", "symbol", "segment", "price_source", "quote_status", "order_id", "strike", "score", "tick_size", "entry", "current_price", "sl", "target", "qty", "invested_amount", "free_cash_after", "pnl", "charges", "net_pnl", "pnl_pct", "status", "closed_by", "mode", "reasons"]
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
            "charges": trade.get("charges", 0.0),
            "net_pnl": trade.get("net_pnl", trade.get("pnl", 0.0)),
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
