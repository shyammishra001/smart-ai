import numpy as np
import pandas as pd


def ema(series, period):
    return series.ewm(span=period, adjust=False).mean()


def rsi(series, period=14):
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)
    result = 100 - (100 / (1 + rs))
    return result.fillna(50)


def atr(df, period=14):
    prev_close = df["close"].shift(1)

    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)

    return tr.ewm(alpha=1 / period, adjust=False).mean()


def adx(df, period=14):
    up_move = df["high"].diff()
    down_move = -df["low"].diff()

    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)

    atr_val = atr(df, period).replace(0, np.nan)
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / period, adjust=False).mean() / atr_val
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / period, adjust=False).mean() / atr_val

    di_sum = (plus_di + minus_di).replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / di_sum
    return dx.ewm(alpha=1 / period, adjust=False).mean().fillna(0)


def _compute_15m_bias(df):
    """Zero-API-call 15-minute trend confirmation by resampling 5-min candles."""
    try:
        temp = df[["timestamp", "open", "high", "low", "close", "volume"]].copy()
        temp["timestamp"] = pd.to_datetime(temp["timestamp"])
        temp = temp.set_index("timestamp").sort_index()
        df15 = temp.resample("15min", origin="start_day", offset="15min").agg({
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
        }).dropna()

        if len(df15) < 12:
            return "NEUTRAL"

        ema9_15 = ema(df15["close"], 9)
        ema20_15 = ema(df15["close"], 20)
        last_close = float(df15["close"].iloc[-1])
        e9 = float(ema9_15.iloc[-1])
        e20 = float(ema20_15.iloc[-1])

        if last_close > e9 > e20:
            return "BULLISH"
        if last_close < e9 < e20:
            return "BEARISH"
        return "NEUTRAL"
    except Exception:
        return "NEUTRAL"


def add_indicators(df):
    if df is None or df.empty:
        return pd.DataFrame()

    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").drop_duplicates(subset=["timestamp"]).reset_index(drop=True)

    if len(df) < 35:
        return pd.DataFrame()

    df["ema9"] = ema(df["close"], 9)
    df["ema20"] = ema(df["close"], 20)
    df["ema50"] = ema(df["close"], 50)
    df["rsi"] = rsi(df["close"], 14)
    df["atr"] = atr(df, 14)
    df["adx"] = adx(df, 14)

    typical = (df["high"] + df["low"] + df["close"]) / 3
    day_key = df["timestamp"].dt.date
    cum_vol = df["volume"].groupby(day_key).cumsum().replace(0, np.nan)
    df["vwap"] = (typical * df["volume"]).groupby(day_key).cumsum() / cum_vol
    df["vwap"] = df["vwap"].fillna(df["close"])

    df["avg_volume20"] = df["volume"].rolling(20).mean()
    df["high20"] = df["high"].rolling(20).max().shift(1)
    df["low20"] = df["low"].rolling(20).min().shift(1)

    candle_range = (df["high"] - df["low"]).replace(0, np.nan)
    df["body_ratio"] = ((df["close"] - df["open"]).abs() / candle_range).fillna(0)

    return df.dropna(subset=["ema20", "ema50", "rsi", "atr", "avg_volume20"]).reset_index(drop=True)


def score_setup(df, learned_weights=None):
    if df is None or df.empty or len(df) < 5:
        return None

    weights = learned_weights or {}
    w = lambda key, default: float(weights.get(key, default))

    last = df.iloc[-1]
    previous = df.iloc[-2]

    close = float(last["close"])
    atr_value = float(last["atr"])
    vwap_val = float(last["vwap"])
    adx_val = float(last["adx"])
    body_ratio = float(last["body_ratio"])

    if atr_value <= 0 or close <= 0:
        return None

    mtf_bias = _compute_15m_bias(df)
    vwap_dist_atr = abs(close - vwap_val) / atr_value if atr_value > 0 else 0.0

    bullish_score = 0.0
    bearish_score = 0.0
    bullish_reasons = []
    bearish_reasons = []
    bullish_factors = []
    bearish_factors = []

    # 1. EMA Trend Alignment (9/20/50)
    if close > last["ema9"] > last["ema20"] > last["ema50"]:
        bullish_score += w("EMA_TREND", 18)
        bullish_reasons.append("Strong EMA 9>20>50 uptrend")
        bullish_factors.append("EMA_TREND")
    elif close > last["ema20"] > last["ema50"]:
        bullish_score += w("EMA_TREND", 18) * 0.75
        bullish_reasons.append("EMA20 > EMA50 uptrend")
        bullish_factors.append("EMA_TREND")

    if close < last["ema9"] < last["ema20"] < last["ema50"]:
        bearish_score += w("EMA_TREND", 18)
        bearish_reasons.append("Strong EMA 9<20<50 downtrend")
        bearish_factors.append("EMA_TREND")
    elif close < last["ema20"] < last["ema50"]:
        bearish_score += w("EMA_TREND", 18) * 0.75
        bearish_reasons.append("EMA20 < EMA50 downtrend")
        bearish_factors.append("EMA_TREND")

    # 2. VWAP Alignment (avoid overextended > 2.8 ATR chases)
    if close > vwap_val and vwap_dist_atr <= 2.8:
        bullish_score += w("VWAP_ALIGN", 14)
        bullish_reasons.append("Price above VWAP (healthy zone)")
        bullish_factors.append("VWAP_ALIGN")
    elif close < vwap_val and vwap_dist_atr <= 2.8:
        bearish_score += w("VWAP_ALIGN", 14)
        bearish_reasons.append("Price below VWAP (healthy zone)")
        bearish_factors.append("VWAP_ALIGN")

    # 3. RSI Momentum Zone
    if 55 <= last["rsi"] <= 74:
        bullish_score += w("RSI_MOMO", 12)
        bullish_reasons.append("Healthy Bullish RSI")
        bullish_factors.append("RSI_MOMO")
    if 26 <= last["rsi"] <= 45:
        bearish_score += w("RSI_MOMO", 12)
        bearish_reasons.append("Healthy Bearish RSI")
        bearish_factors.append("RSI_MOMO")

    # 4. Volume Expansion + Strong Candle Body
    if last["volume"] > last["avg_volume20"] * 1.35:
        if close >= previous["close"] and body_ratio >= 0.40:
            bullish_score += w("VOL_SURGE", 15)
            bullish_reasons.append("Volume surge on strong green candle")
            bullish_factors.append("VOL_SURGE")
        elif close < previous["close"] and body_ratio >= 0.40:
            bearish_score += w("VOL_SURGE", 15)
            bearish_reasons.append("Volume surge on strong red candle")
            bearish_factors.append("VOL_SURGE")

    # 5. 20-Candle Breakout / Breakdown
    if pd.notna(last["high20"]) and close > last["high20"]:
        bullish_score += w("BREAKOUT_20", 16)
        bullish_reasons.append("20-candle breakout")
        bullish_factors.append("BREAKOUT_20")
    if pd.notna(last["low20"]) and close < last["low20"]:
        bearish_score += w("BREAKOUT_20", 16)
        bearish_reasons.append("20-candle breakdown")
        bearish_factors.append("BREAKOUT_20")

    # 6. Multi-Timeframe 15-min Confirmation (zero extra API call)
    if mtf_bias == "BULLISH":
        bullish_score += w("MTF_15M", 15)
        bullish_reasons.append("15m trend confirmed bullish")
        bullish_factors.append("MTF_15M")
    elif mtf_bias == "BEARISH":
        bearish_score += w("MTF_15M", 15)
        bearish_reasons.append("15m trend confirmed bearish")
        bearish_factors.append("MTF_15M")

    # 7. ADX Trend Strength (filter choppy sideways stocks)
    if adx_val >= 22:
        if bullish_score >= bearish_score:
            bullish_score += w("ADX_TREND", 10)
            bullish_reasons.append(f"Strong ADX ({adx_val:.1f})")
            bullish_factors.append("ADX_TREND")
        else:
            bearish_score += w("ADX_TREND", 10)
            bearish_reasons.append(f"Strong ADX ({adx_val:.1f})")
            bearish_factors.append("ADX_TREND")
    elif adx_val < 16:
        bullish_score -= 8
        bearish_score -= 8

    if bullish_score >= bearish_score:
        direction = "BULLISH"
        score = bullish_score
        reasons = bullish_reasons
        factors = bullish_factors
    else:
        direction = "BEARISH"
        score = bearish_score
        reasons = bearish_reasons
        factors = bearish_factors

    if score < 50:
        return None

    return {
        "direction": direction,
        "score": int(max(0, min(round(score), 100))),
        "spot": round(close, 2),
        "atr": round(atr_value, 4),
        "rsi": round(float(last["rsi"]), 2),
        "adx": round(adx_val, 2),
        "vwap": round(vwap_val, 2),
        "mtf_15m": mtf_bias,
        "reasons": reasons,
        "factors": factors,
        "timestamp": str(last["timestamp"]),
    }
