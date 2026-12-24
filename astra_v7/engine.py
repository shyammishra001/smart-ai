import numpy as np
import pandas as pd

from config import (
    IST,
    MIN_BARS,
    MAX_CHASE_ATR,
    MAX_VWAP_DISTANCE,
)


def closed_candles(df, now=None):
    if df is None or df.empty:
        return pd.DataFrame()

    d = df.copy()

    t = pd.to_datetime(
        d["timestamp"],
        errors="coerce",
    )

    if t.dt.tz is None:
        t = t.dt.tz_localize(IST)
    else:
        t = t.dt.tz_convert(IST)

    d["timestamp"] = t

    current = (
        pd.Timestamp.now(tz=IST)
        if now is None else pd.Timestamp(now)
    )

    if current.tzinfo is None:
        current = current.tz_localize(IST)
    else:
        current = current.tz_convert(IST)

    cols = ["open", "high", "low", "close", "volume"]

    for col in cols:
        d[col] = pd.to_numeric(d[col], errors="coerce")

    d = d.replace([np.inf, -np.inf], np.nan)
    d = d.dropna(subset=["timestamp"] + cols)

    d = d[
        (d["timestamp"] + pd.Timedelta(minutes=5) <= current)
        & (d["open"] > 0)
        & (d["close"] > 0)
        & (d["low"] > 0)
        & (d["high"] >= d[["open", "close"]].max(axis=1))
        & (d["low"] <= d[["open", "close"]].min(axis=1))
        & (d["volume"] >= 0)
    ]

    return (
        d.drop_duplicates("timestamp", keep="last")
        .sort_values("timestamp")
        .reset_index(drop=True)
    )


def indicators(df):
    d = df.copy()

    c = d["close"]
    h = d["high"]
    l = d["low"]
    v = d["volume"]

    d["ema9"] = c.ewm(span=9, adjust=False).mean()
    d["ema20"] = c.ewm(span=20, adjust=False).mean()
    d["ema50"] = c.ewm(span=50, adjust=False).mean()

    prev = c.shift()

    tr = pd.concat([
        h - l,
        (h - prev).abs(),
        (l - prev).abs(),
    ], axis=1).max(axis=1)

    d["atr"] = tr.ewm(
        alpha=1/14,
        adjust=False,
    ).mean()

    change = c.diff()

    gain = change.clip(lower=0).ewm(
        alpha=1/14,
        adjust=False,
    ).mean()

    loss = (-change.clip(upper=0)).ewm(
        alpha=1/14,
        adjust=False,
    ).mean()

    d["rsi"] = (
        100 * gain / (gain + loss).replace(0, np.nan)
    ).fillna(50)

    date = d["timestamp"].dt.date
    typical = (h + l + c) / 3

    d["vwap"] = (
        (typical * v).groupby(date).cumsum()
        / v.groupby(date).cumsum().replace(0, np.nan)
    )

    d["rvol"] = (
        v / v.shift(1).rolling(20).mean().replace(0, np.nan)
    )

    d["resistance"] = h.shift(1).rolling(12).max()
    d["support"] = l.shift(1).rolling(12).min()

    d["box_high"] = h.shift(1).rolling(5).max()
    d["box_low"] = l.shift(1).rolling(5).min()

    d["compression"] = (
        (d["box_high"] - d["box_low"])
        / d["atr"].shift(1).replace(0, np.nan)
    )

    d["body"] = (
        (c - d["open"]).abs()
        / (h - l).replace(0, np.nan)
    ).fillna(0)

    d["close_position"] = (
        (c - l) / (h - l).replace(0, np.nan)
    ).fillna(0.5)

    d["ema_slope"] = (
        (d["ema20"] - d["ema20"].shift(3))
        / d["atr"].replace(0, np.nan)
    )

    return d


def bias15(df):
    d = df.set_index("timestamp")

    bars = d.resample(
        "15min",
        origin="start_day",
    ).agg(
        close=("close", "last"),
        count=("close", "count"),
    )

    bars = bars[bars["count"] == 3]

    if len(bars) < 20:
        return "NEUTRAL"

    close = bars["close"]

    e9 = close.ewm(span=9, adjust=False).mean().iloc[-1]
    e20 = close.ewm(span=20, adjust=False).mean().iloc[-1]

    if close.iloc[-1] > e9 > e20:
        return "BULLISH"

    if close.iloc[-1] < e9 < e20:
        return "BEARISH"

    return "NEUTRAL"


def detect(df, now=None):
    d = closed_candles(df, now)

    if len(d) < MIN_BARS:
        return None

    current = (
        pd.Timestamp.now(tz=IST)
        if now is None else pd.Timestamp(now)
    )

    if current.tzinfo is None:
        current = current.tz_localize(IST)
    else:
        current = current.tz_convert(IST)

    expected = (
        current.floor("5min") - pd.Timedelta(minutes=5)
    )

    if d["timestamp"].iloc[-1] != expected:
        return None

    recent = d.tail(6)["timestamp"]

    if not recent.diff().dropna().eq(
        pd.Timedelta(minutes=5)
    ).all():
        return None

    d = indicators(d)

    x = d.iloc[-1]
    p = d.iloc[-2]

    required = [
        "atr", "vwap", "rvol", "compression",
        "resistance", "support", "ema_slope",
    ]

    if not np.isfinite(
        x[required].astype(float).to_numpy()
    ).all():
        return None

    a = float(x.atr)

    if a <= 0:
        return None

    close = float(x.close)

    distance = abs(close - x.vwap) / a

    if distance > MAX_VWAP_DISTANCE:
        return None

    if x.compression > 2.8:
        return None

    if (x.high - x.low) / a > 1.8:
        return None

    trend = bias15(d)

    candidates = []

    for direction in ["BULLISH", "BEARISH"]:
        bull = direction == "BULLISH"

        sign = 1 if bull else -1

        level = (
            float(x.resistance)
            if bull else float(x.support)
        )

        gap = sign * (close - level) / a

        if gap < -0.65 or gap > MAX_CHASE_ATR:
            continue

        if sign * (close - x.vwap) <= 0:
            continue

        if sign * x.ema_slope <= 0:
            continue

        if trend not in [direction, "NEUTRAL"]:
            continue

        if bull and not 48 <= x.rsi <= 70:
            continue

        if not bull and not 30 <= x.rsi <= 52:
            continue

        score = 0
        reasons = []

        def add(points, reason):
            nonlocal score
            score += points
            reasons.append(reason)

        add(15, "VWAP aligned")
        add(10, "EMA slope aligned")

        if x.compression <= 2.0:
            add(20, "Tight compression")
        else:
            add(10, "Moderate compression")

        if trend == direction:
            add(15, "Closed 15m confirmation")

        if x.rvol >= 1.15:
            add(10, "Volume building")

        if sign * (x.rsi - p.rsi) > 0:
            add(10, "RSI acceleration")

        if abs(gap) <= 0.25:
            add(10, "Near trigger")

        if sign * (x.ema9 - x.ema20) > 0:
            add(10, "EMA alignment")

        status = "WATCH"

        strong_close = (
            x.close_position >= 0.70
            if bull else x.close_position <= 0.30
        )

        confirmed = (
            0 < gap <= MAX_CHASE_ATR
            and x.rvol >= 1.35
            and x.body >= 0.50
            and strong_close
            and sign * (x.close - x.open) > 0
            and trend == direction
            and score >= 75
        )

        if confirmed:
            status = "PAPER_TRIGGER"

        if score < 60:
            continue

        candidates.append({
            "direction": direction,
            "status": status,
            "score": min(score, 100),
            "spot": round(close, 2),
            "trigger": round(level, 2),
            "atr": round(a, 4),
            "rsi": round(float(x.rsi), 2),
            "rvol": round(float(x.rvol), 2),
            "compression": round(float(x.compression), 2),
            "vwap": round(float(x.vwap), 2),
            "mtf_15m": trend,
            "gap_atr": round(float(gap), 3),
            "swing_low": float(x.box_low),
            "swing_high": float(x.box_high),
            "timestamp": str(x.timestamp),
            "reasons": reasons,
        })

    if not candidates:
        return None

    return max(candidates, key=lambda z: z["score"])
