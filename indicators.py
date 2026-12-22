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


def add_indicators(df):
    df = df.copy()

    if len(df) < 40:
        return pd.DataFrame()

    df["ema20"] = ema(df["close"], 20)
    df["ema50"] = ema(df["close"], 50)
    df["rsi"] = rsi(df["close"], 14)
    df["atr"] = atr(df, 14)

    typical = (df["high"] + df["low"] + df["close"]) / 3
    day_key = df["timestamp"].dt.date
    df["vwap"] = (
        (typical * df["volume"]).groupby(day_key).cumsum()
        / df["volume"].groupby(day_key).cumsum().replace(0, np.nan)
    )

    df["avg_volume20"] = df["volume"].rolling(20).mean()
    df["high20"] = df["high"].rolling(20).max().shift(1)
    df["low20"] = df["low"].rolling(20).min().shift(1)

    return df.dropna().reset_index(drop=True)


def score_setup(df):
    if df.empty or len(df) < 5:
        return None

    last = df.iloc[-1]
    previous = df.iloc[-2]

    close = float(last["close"])
    atr_value = float(last["atr"])

    if atr_value <= 0:
        return None

    bullish_score = 0
    bearish_score = 0
    bullish_reasons = []
    bearish_reasons = []

    if close > last["ema20"] > last["ema50"]:
        bullish_score += 20
        bullish_reasons.append("EMA20 > EMA50 and price above EMA20")

    if close < last["ema20"] < last["ema50"]:
        bearish_score += 20
        bearish_reasons.append("EMA20 < EMA50 and price below EMA20")

    if close > last["vwap"]:
        bullish_score += 15
        bullish_reasons.append("Price above VWAP")

    if close < last["vwap"]:
        bearish_score += 15
        bearish_reasons.append("Price below VWAP")

    if last["rsi"] >= 55 and last["rsi"] <= 78:
        bullish_score += 12
        bullish_reasons.append("Positive RSI momentum")

    if last["rsi"] <= 45 and last["rsi"] >= 22:
        bearish_score += 12
        bearish_reasons.append("Negative RSI momentum")

    if last["volume"] > last["avg_volume20"] * 1.25:
        if close >= previous["close"]:
            bullish_score += 15
            bullish_reasons.append("Volume expansion on positive candle")
        else:
            bearish_score += 15
            bearish_reasons.append("Volume expansion on negative candle")

    if pd.notna(last["high20"]) and close > last["high20"]:
        bullish_score += 18
        bullish_reasons.append("20-candle breakout")

    if pd.notna(last["low20"]) and close < last["low20"]:
        bearish_score += 18
        bearish_reasons.append("20-candle breakdown")

    if bullish_score >= bearish_score:
        direction = "BULLISH"
        score = bullish_score
        reasons = bullish_reasons
    else:
        direction = "BEARISH"
        score = bearish_score
        reasons = bearish_reasons

    if score < 45:
        return None

    return {
        "direction": direction,
        "score": int(min(score, 100)),
        "spot": close,
        "atr": atr_value,
        "rsi": float(last["rsi"]),
        "vwap": float(last["vwap"]),
        "reasons": reasons,
        "timestamp": str(last["timestamp"]),
    }
