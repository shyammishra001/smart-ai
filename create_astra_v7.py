from pathlib import Path
import shutil
import textwrap

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "astra_v7"

if DEST.exists():
    raise SystemExit(
        "astra_v7 already exists. Back it up or rename it first."
    )

if not (ROOT / "ind_api.py").exists():
    raise SystemExit("Existing ind_api.py not found.")

if not (ROOT / "scanner.py").exists():
    raise SystemExit("Existing scanner.py not found.")

DEST.mkdir(parents=True)
(DEST / "data").mkdir()
(DEST / "tests").mkdir()

shutil.copy2(
    ROOT / "ind_api.py",
    DEST / "ind_api.py",
)


def write(name, content):
    path = DEST / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        textwrap.dedent(content).strip() + "\n",
        encoding="utf-8",
    )
    print("Created:", path)


write("requirements.txt", """
streamlit>=1.40
pandas>=2.2
numpy>=2.0
requests>=2.32
python-dotenv>=1.0
scikit-learn>=1.5
pytest>=8.0
tzdata
""")


write("config.py", '''
from datetime import time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

WATCH_START = time(9, 30)
ENTRY_START = time(9, 45)
ENTRY_END = time(14, 45)
EXIT_TIME = time(15, 15)

MIN_BARS = 80
MAX_SPREAD = 0.025

MIN_DELTA = 0.40
MAX_DELTA = 0.70

MIN_RR = 1.50
MAX_OPTIONS = 5

MAX_CHASE_ATR = 0.35
MAX_VWAP_DISTANCE = 2.0

LOOKBACK_MINUTES = 6 * 24 * 60
''')


write("engine.py", '''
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
''')


write("risk.py", '''
import math

from config import (
    MIN_DELTA,
    MAX_DELTA,
    MAX_SPREAD,
    MIN_RR,
)


def valid_option(bid, ask, delta, volume, oi):
    values = [bid, ask, delta, volume, oi]

    if not all(math.isfinite(x) for x in values):
        return False

    if bid <= 0 or ask < bid:
        return False

    if volume <= 0 or oi <= 0:
        return False

    if not MIN_DELTA <= abs(delta) <= MAX_DELTA:
        return False

    mid = (bid + ask) / 2

    return (ask - bid) / mid <= MAX_SPREAD


def size_trade(entry, stop, lot, capital, risk, fees=0):
    if not all(
        math.isfinite(x)
        for x in [entry, stop, lot, capital, risk, fees]
    ):
        return 0

    if lot <= 0 or int(lot) != lot:
        return 0

    if not 0 < stop < entry:
        return 0

    if fees < 0 or capital <= fees or risk <= fees:
        return 0

    lot = int(lot)

    risk_lot = (entry - stop) * lot
    cost_lot = entry * lot

    lots = min(
        math.floor((capital - fees) / cost_lot),
        math.floor((risk - fees) / risk_lot),
    )

    return max(0, lots) * lot


def build_plan(setup, option, capital, risk, fees):
    entry = float(option["ask"])
    delta = abs(float(option["delta"]))
    tick = float(option["tick_size"])
    lot = int(option["lot_size"])

    if tick <= 0 or lot <= 0:
        return None

    atr = float(setup["atr"])
    spot = float(setup["spot"])

    if setup["direction"] == "BULLISH":
        invalidation = float(setup["swing_low"]) - 0.1 * atr
        distance = spot - invalidation
    else:
        invalidation = float(setup["swing_high"]) + 0.1 * atr
        distance = invalidation - spot

    if not 0.3 * atr <= distance <= 2.0 * atr:
        return None

    spread = option["ask"] - option["bid"]

    risk_unit = delta * distance + spread

    stop = math.floor(
        (entry - risk_unit) / tick
    ) * tick

    target1 = math.floor(
        (entry + delta * atr * 1.8 - spread) / tick
    ) * tick

    target2 = math.floor(
        (entry + delta * atr * 2.8 - spread) / tick
    ) * tick

    stop = round(stop, 2)
    target1 = round(target1, 2)
    target2 = round(target2, 2)

    if not 0 < stop < entry < target1 < target2:
        return None

    if stop >= option["bid"]:
        return None

    qty = size_trade(
        entry, stop, lot, capital, risk, fees
    )

    available = int(option.get("ask_quantity", 0))

    qty = min(qty, (available // lot) * lot)

    if qty <= 0:
        return None

    planned_risk = (entry - stop) * qty + fees
    reward = (target1 - entry) * qty - fees

    if planned_risk <= 0:
        return None

    rr = reward / planned_risk

    if rr < MIN_RR:
        return None

    return {
        **setup,
        **option,
        "entry": entry,
        "stoploss": stop,
        "target1": target1,
        "target2": target2,
        "quantity": qty,
        "lots": qty // lot,
        "capital_required": round(entry * qty + fees, 2),
        "planned_risk": round(planned_risk, 2),
        "estimated_reward": round(reward, 2),
        "risk_reward": round(rr, 2),
        "underlying_invalidation": round(invalidation, 2),
        "status": "PAPER_PLAN_ONLY",
    }
''')


write("audit.py", '''
from pathlib import Path

import pandas as pd


def audit_signals(df):
    d = df.copy()

    d["created_at"] = pd.to_datetime(
        d["created_at"],
        errors="coerce",
    )

    d["updated_at"] = pd.to_datetime(
        d["updated_at"],
        errors="coerce",
    )

    for col in [
        "entry", "pnl", "max_loss",
        "exit_price", "stoploss",
    ]:
        d[col] = pd.to_numeric(
            d[col],
            errors="coerce",
        )

    d["status"] = (
        d["status"].astype(str).str.upper().str.strip()
    )

    d["date"] = d["created_at"].dt.date

    clock = (
        d["created_at"].dt.hour * 60
        + d["created_at"].dt.minute
    )

    d["outside_window"] = ~clock.between(
        9 * 60 + 15,
        15 * 60 + 29,
    )

    d["same_day_exit"] = (
        d["date"] == d["updated_at"].dt.date
    )

    d["duplicate_candidate"] = (
        d.sort_values("created_at")
        .duplicated(
            ["date", "option_symbol", "entry", "direction"],
            keep="first",
        )
        .reindex(d.index)
    )

    d["closed"] = d["status"].isin(
        ["SL_HIT", "TP1_HIT", "TP2_HIT", "MANUAL_EXIT"]
    )

    d["inconsistent"] = (
        ((d["status"] == "SL_HIT")
         & (d["exit_price"] > d["stoploss"]))
        | (
            d["status"].isin(["TP1_HIT", "TP2_HIT"])
            & (d["pnl"] <= 0)
        )
    )

    d["risk_exceeded"] = (
        d["pnl"] < -d["max_loss"]
    )

    d["eligible_for_review"] = (
        d["closed"]
        & ~d["outside_window"]
        & d["same_day_exit"]
        & ~d["duplicate_candidate"]
        & ~d["inconsistent"]
        & d["pnl"].notna()
    )

    return d


def report(df):
    d = audit_signals(df)

    eligible = d[d["eligible_for_review"]]

    return {
        "Total records": len(d),
        "Closed records": int(d["closed"].sum()),
        "Outside review window": int(
            d["outside_window"].sum()
        ),
        "Duplicate candidates": int(
            d["duplicate_candidate"].sum()
        ),
        "Risk exceeded": int(
            d["risk_exceeded"].sum()
        ),
        "Inconsistent outcomes": int(
            d["inconsistent"].sum()
        ),
        "Eligible for further review": len(eligible),
        "Review sample P&L": round(
            float(eligible["pnl"].sum()), 2
        ),
        "Review sample win rate": (
            round(
                float((eligible["pnl"] > 0).mean() * 100),
                2,
            )
            if len(eligible) else None
        ),
    }


if __name__ == "__main__":
    path = Path(__file__).parent.parent / "data/signals_log.csv"

    if not path.exists():
        raise SystemExit("Old signals CSV not found.")

    df = pd.read_csv(path)

    print(report(df))

    audit_signals(df).to_csv(
        Path(__file__).parent / "data/audit_report.csv",
        index=False,
    )
''')


write("market.py", '''
import time
import math
from datetime import datetime, timedelta

import pandas as pd

from config import IST, LOOKBACK_MINUTES
from ind_api import INDStocksAPI


class Market(INDStocksAPI):
    def __init__(self, token):
        super().__init__(token)
        self.last_request = 0.0

    def _get(self, path, params=None, timeout=None):
        gap = time.monotonic() - self.last_request

        if gap < 0.23:
            time.sleep(0.23 - gap)

        self.last_request = time.monotonic()

        return super()._get(
            path,
            params=params,
            timeout=timeout,
        )

    def batch_candles(self, codes):
        if not codes or len(codes) > 5:
            raise ValueError("Use 1 to 5 instruments.")

        now = datetime.now(IST)
        start = now - timedelta(minutes=LOOKBACK_MINUTES)

        payload = self._get(
            "/market/historical/5minute",
            params={
                "scrip-codes": ",".join(codes),
                "start_time": int(start.timestamp() * 1000),
                "end_time": int(now.timestamp() * 1000),
            },
        ).json()

        result = {}

        for code in codes:
            item = payload.get("data", {}).get(code, {})
            rows = item.get("candles") or []

            if not rows:
                continue

            df = pd.DataFrame(rows).rename(columns={
                "o": "open",
                "h": "high",
                "l": "low",
                "c": "close",
                "v": "volume",
            })

            df["timestamp"] = pd.to_datetime(
                df["ts"],
                unit="s",
                utc=True,
                errors="coerce",
            ).dt.tz_convert(IST)

            result[code] = df[
                ["timestamp", "open", "high",
                 "low", "close", "volume"]
            ]

        return result


def universe_and_contracts(api):
    fno = api.instruments("fno")
    equity = api.instruments("equity")

    for d in [fno, equity]:
        d.columns = d.columns.str.strip().str.upper()

    fno = fno[
        fno["EXCH"].astype(str).str.upper().eq("NSE")
        & fno["OPTION_TYPE"].astype(str).str.upper().isin(
            ["CE", "PE"]
        )
    ].copy()

    equity = equity[
        equity["EXCH"].astype(str).str.upper().eq("NSE")
        & equity["SERIES"].astype(str).str.upper().eq("EQ")
    ].copy()

    fno["SYMBOL_NAME"] = (
        fno["SYMBOL_NAME"].astype(str).str.strip().str.upper()
    )

    equity["symbol"] = (
        equity["TRADING_SYMBOL"].astype(str)
        .str.upper().str.strip()
        .str.replace(r"-EQ$", "", regex=True)
    )

    equity = equity[
        equity["symbol"].isin(set(fno["SYMBOL_NAME"]))
    ].copy()

    equity = equity.drop_duplicates("symbol")

    equity["equity_security_id"] = (
        equity["SECURITY_ID"].astype(str)
        .str.replace(r"\\.0$", "", regex=True)
    )

    equity["scrip_code"] = (
        "NSE_" + equity["equity_security_id"]
    )

    fno["sid"] = (
        fno["SECURITY_ID"].astype(str)
        .str.replace(r"\\.0$", "", regex=True)
    )

    contracts = {}

    for row in fno.to_dict("records"):
        try:
            sid = row["sid"]
            lot = float(row["LOT_UNITS"])
            tick = float(row["TICK_SIZE"]) / 100

            if (
                not math.isfinite(lot)
                or not math.isfinite(tick)
                or lot <= 0
                or not lot.is_integer()
                or tick <= 0
            ):
                continue

            contracts[sid] = {
                "lot_size": int(lot),
                "tick_size": tick,
                "symbol": row["SYMBOL_NAME"],
                "option_type": str(row["OPTION_TYPE"]).upper(),
                "trading_symbol": str(row["TRADING_SYMBOL"]),
            }
        except (ValueError, TypeError, KeyError):
            continue

    if equity.empty or not contracts:
        raise RuntimeError(
            "Instrument mapping failed. Check instrument CSV."
        )

    return (
        equity[
            ["symbol", "equity_security_id", "scrip_code"]
        ].to_dict("records"),
        contracts,
    )
''')


write("options.py", '''
from datetime import datetime

import pandas as pd

from config import IST
from risk import valid_option, build_plan


def select_contract(api, setup, contracts, capital, risk, fees):
    raw = api.expiries(setup["symbol"])

    today = datetime.now(IST).date()

    expiries = []

    for item in raw:
        if isinstance(item, dict):
            item = item.get("expiry") or item.get("expiry_date")

        try:
            date = pd.Timestamp(item).date()

            if date > today:
                expiries.append(date)
        except Exception:
            continue

    if not expiries:
        return None

    expiry = min(expiries).isoformat()

    chain = api.option_chain(
        setup["equity_security_id"],
        expiry,
        strike_count=6,
    )

    spot = float(chain.get("underlying_ltp") or 0)

    if not spot > 0:
        return None

    direction = setup["direction"]

    sign = 1 if direction == "BULLISH" else -1

    gap = sign * (
        spot - setup["trigger"]
    ) / setup["atr"]

    if not 0 < gap <= 0.35:
        return None

    key = "ce" if direction == "BULLISH" else "pe"

    plans = []

    for strike, legs in chain.get("strikes", {}).items():
        try:
            leg = legs.get(key) or {}

            sid = str(
                leg.get("security_id") or ""
            ).removesuffix(".0")

            meta = contracts.get(sid)

            if not meta:
                continue

            if meta["symbol"] != setup["symbol"]:
                continue

            if meta["option_type"] != key.upper():
                continue

            if (
                str(leg.get("trading_symbol"))
                != meta["trading_symbol"]
            ):
                continue

            bid = float(leg.get("top_bid_price") or 0)
            ask = float(leg.get("top_ask_price") or 0)
            volume = float(leg.get("volume") or 0)
            oi = float(leg.get("oi") or 0)

            delta = float(
                (leg.get("greeks") or {}).get("delta") or 0
            )

            if sign * delta <= 0:
                continue

            if not valid_option(bid, ask, delta, volume, oi):
                continue

            spread = (ask - bid) / ((ask + bid) / 2)

            option = {
                **meta,
                "security_id": sid,
                "strike": float(strike),
                "expiry": expiry,
                "bid": bid,
                "ask": ask,
                "ask_quantity": int(
                    float(leg.get("top_ask_quantity") or 0)
                ),
                "delta": delta,
                "volume": volume,
                "oi": oi,
                "iv": leg.get("iv"),
                "spread_pct": round(spread * 100, 2),
            }

            plan = build_plan(
                {**setup, "spot": spot},
                option,
                capital,
                risk,
                fees,
            )

            if not plan:
                continue

            rank = (
                abs(abs(delta) - 0.55) * 10
                + spread * 30
                + abs(float(strike) - spot) / spot * 10
            )

            plans.append((rank, plan))

        except (KeyError, ValueError, TypeError, OverflowError):
            continue

    if not plans:
        return None

    return min(plans, key=lambda x: x[0])[1]
''')


write("ml_validation.py", '''
import numpy as np
import pandas as pd

from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    brier_score_loss,
    roc_auc_score,
)


FEATURES = [
    "rsi",
    "rvol",
    "compression",
    "gap_atr",
    "vwap_distance",
    "ema_slope",
    "body",
]


def validate(samples):
    d = samples.copy()

    d["timestamp"] = pd.to_datetime(
        d["timestamp"],
        errors="coerce",
    )

    d["outcome_time"] = pd.to_datetime(
        d["outcome_time"],
        errors="coerce",
    )

    for col in FEATURES + ["target_first"]:
        d[col] = pd.to_numeric(
            d[col], errors="coerce"
        )

    d = d.replace([np.inf, -np.inf], np.nan)

    d = d.dropna(
        subset=FEATURES + [
            "timestamp", "outcome_time", "target_first",
        ]
    )

    d = d[
        d["target_first"].isin([0, 1])
        & (d["outcome_time"] > d["timestamp"])
    ]

    d = d.sort_values("timestamp")

    d = d.drop_duplicates(
        ["symbol", "timestamp", "direction"]
    )

    d["session"] = d["timestamp"].dt.date

    dates = sorted(d["session"].unique())

    if len(dates) < 30 or len(d) < 300:
        return {
            "status": "INSUFFICIENT_DATA",
            "samples": len(d),
            "sessions": len(dates),
        }

    predictions = []

    for i in range(20, len(dates), 5):
        test_dates = dates[i:i+5]

        test = d[d["session"].isin(test_dates)]

        cutoff = test["timestamp"].min()

        train = d[
            (d["timestamp"] < cutoff)
            & (d["outcome_time"] < cutoff)
        ]

        if len(train) < 100:
            continue

        if train["target_first"].nunique() < 2:
            continue

        model = make_pipeline(
            StandardScaler(),
            LogisticRegression(
                C=0.3,
                max_iter=1000,
            ),
        )

        model.fit(
            train[FEATURES],
            train["target_first"].astype(int),
        )

        p = model.predict_proba(test[FEATURES])[:, 1]

        baseline = float(train["target_first"].mean())

        for actual, probability in zip(
            test["target_first"], p
        ):
            predictions.append({
                "actual": int(actual),
                "probability": float(probability),
                "baseline": baseline,
            })

    result = pd.DataFrame(predictions)

    if result.empty or result["actual"].nunique() < 2:
        return {"status": "VALIDATION_UNAVAILABLE"}

    return {
        "status": "RESEARCH_ONLY",
        "out_of_sample_predictions": len(result),
        "brier_score": round(
            brier_score_loss(
                result["actual"], result["probability"]
            ), 4
        ),
        "baseline_brier": round(
            brier_score_loss(
                result["actual"], result["baseline"]
            ), 4
        ),
        "roc_auc": round(
            roc_auc_score(
                result["actual"], result["probability"]
            ), 4
        ),
    }
''')


write("app.py", '''
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from audit import report, audit_signals
from config import IST, ENTRY_START, ENTRY_END, WATCH_START
from engine import detect
from market import Market, universe_and_contracts
from options import select_contract
from ml_validation import validate


st.set_page_config(
    page_title="ASTRA AI V7",
    page_icon="📡",
    layout="wide",
)

st.title("📡 ASTRA AI V7")
st.caption(
    "Pre-Movement Research Scanner | Paper Plans Only"
)

st.warning(
    "Experimental strategy. No verified prediction accuracy. "
    "No real orders are placed."
)

ROOT = Path(__file__).resolve().parent

with st.sidebar:
    st.header("Scanner settings")

    token = st.text_input(
        "INDstocks access token",
        type="password",
    )

    capital = st.number_input(
        "Capital (₹)",
        min_value=1000.0,
        value=10000.0,
        step=1000.0,
    )

    risk = st.number_input(
        "Planned risk per trade (₹)",
        min_value=10.0,
        value=150.0,
        step=50.0,
    )

    fees = st.number_input(
        "Estimated round-trip charges (₹)",
        min_value=0.0,
        value=50.0,
        step=10.0,
    )

    run = st.button(
        "Scan F&O Universe",
        type="primary",
        use_container_width=True,
    )

    st.caption(
        "Risk and charges are research inputs. "
        "Actual loss may exceed planned risk."
    )


radar, plans_tab, audit_tab, ml_tab = st.tabs([
    "📡 Pre-Move Radar",
    "🎯 Paper Plans",
    "📊 Old Strategy Audit",
    "🧠 ML Validation",
])


if run:
    st.session_state["radar_v7"] = []
    st.session_state["plans_v7"] = []
    st.session_state["errors_v7"] = []
    st.session_state["scan_time_v7"] = ""

    now = datetime.now(IST)

    if not token.strip():
        st.error("Access token required.")

    elif now.weekday() >= 5:
        st.warning("Weekend: live scan disabled.")

    elif not WATCH_START <= now.time() < ENTRY_END:
        st.warning(
            "Outside research scan window. "
            "No new paper signals."
        )

    else:
        try:
            market = Market(token)

            ok, message = market.verify_token()

            if not ok:
                raise RuntimeError("Token validation failed.")

            stocks, contracts = universe_and_contracts(market)

            progress = st.progress(0.0)

            watch = []
            plans = []
            errors = []

            for index in range(0, len(stocks), 5):
                batch = stocks[index:index+5]

                codes = [x["scrip_code"] for x in batch]

                try:
                    candles = market.batch_candles(codes)

                    for stock in batch:
                        code = stock["scrip_code"]

                        if code not in candles:
                            errors.append({
                                "symbol": stock["symbol"],
                                "error": "Missing candles",
                            })
                            continue

                        try:
                            result = detect(candles[code])

                            if result:
                                watch.append({
                                    **stock,
                                    **result,
                                })

                        except Exception as exc:
                            errors.append({
                                "symbol": stock["symbol"],
                                "error": type(exc).__name__,
                            })

                except Exception as exc:
                    errors.append({
                        "symbol": ",".join(codes),
                        "error": type(exc).__name__,
                    })

                progress.progress(
                    min((index + len(batch)) / len(stocks), 1.0)
                )

            watch.sort(
                key=lambda x: (
                    x["status"] == "PAPER_TRIGGER",
                    x["score"],
                ),
                reverse=True,
            )

            seen = set()

            for item in watch:
                now = datetime.now(IST)

                if not ENTRY_START <= now.time() < ENTRY_END:
                    break

                if item["status"] != "PAPER_TRIGGER":
                    continue

                if item["symbol"] in seen:
                    continue

                bar = pd.Timestamp(item["timestamp"])

                expected = (
                    pd.Timestamp(now).floor("5min")
                    - pd.Timedelta(minutes=5)
                )

                if bar != expected:
                    continue

                try:
                    plan = select_contract(
                        market,
                        item,
                        contracts,
                        capital,
                        risk,
                        fees,
                    )

                    if plan:
                        plan["observed_at"] = (
                            datetime.now(IST).isoformat()
                        )

                        plans.append(plan)
                        seen.add(item["symbol"])

                    if len(plans) >= 5:
                        break

                except Exception as exc:
                    errors.append({
                        "symbol": item["symbol"],
                        "error": type(exc).__name__,
                    })

            st.session_state["radar_v7"] = watch
            st.session_state["plans_v7"] = plans
            st.session_state["errors_v7"] = errors
            st.session_state["scan_time_v7"] = (
                datetime.now(IST).isoformat()
            )

            st.success(
                f"Checked {len(stocks)} stocks | "
                f"Watch: {len(watch)} | "
                f"Paper plans: {len(plans)}"
            )

        except Exception as exc:
            st.error(f"Scan failed: {type(exc).__name__}")


with radar:
    rows = st.session_state.get("radar_v7", [])

    st.caption(
        "WATCH = preparation detected. "
        "PAPER_TRIGGER = experimental confirmation."
    )

    if rows:
        d = pd.DataFrame(rows)

        st.dataframe(
            d[[
                "symbol", "direction", "status", "score",
                "spot", "trigger", "rvol", "compression",
                "rsi", "mtf_15m", "timestamp",
            ]],
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.info("No current watchlist.")

    errors = st.session_state.get("errors_v7", [])

    if errors:
        with st.expander(f"Scan errors: {len(errors)}"):
            st.dataframe(pd.DataFrame(errors))


with plans_tab:
    plans = st.session_state.get("plans_v7", [])

    if not plans:
        st.info("NO TRADE — no qualifying paper plan.")

    for item in plans:
        age = (
            pd.Timestamp.now(tz=IST)
            - pd.Timestamp(item["observed_at"])
        ).total_seconds()

        if age > 60:
            st.warning(
                f"{item['symbol']}: expired snapshot. Rescan."
            )
            continue

        st.subheader(
            f"{item['symbol']} — {item['direction']}"
        )

        a, b, c, d = st.columns(4)

        a.metric("Entry estimate", f"₹{item['entry']:.2f}")
        b.metric("Planned SL", f"₹{item['stoploss']:.2f}")
        c.metric("Target 1", f"₹{item['target1']:.2f}")
        d.metric("Target 2", f"₹{item['target2']:.2f}")

        fields = [
            "trading_symbol",
            "expiry",
            "strike",
            "lot_size",
            "quantity",
            "lots",
            "delta",
            "spread_pct",
            "risk_reward",
            "planned_risk",
            "capital_required",
            "estimated_reward",
            "underlying_invalidation",
            "observed_at",
        ]

        st.dataframe(
            pd.DataFrame([
                {"Field": key, "Value": str(item.get(key))}
                for key in fields
            ]),
            hide_index=True,
            use_container_width=True,
        )

        st.write("Reasons:", " • ".join(item["reasons"]))

        st.caption(
            "Delta-based hypothetical premium projection. "
            "Not a guaranteed fill or price forecast."
        )


with audit_tab:
    old_path = ROOT.parent / "data/signals_log.csv"

    uploaded = st.file_uploader(
        "Upload historical signals CSV",
        type=["csv"],
    )

    if uploaded is not None or old_path.exists():
        try:
            source = uploaded if uploaded is not None else old_path

            df = pd.read_csv(source)

            stats = report(df)

            st.json(stats)

            audited = audit_signals(df)

            st.dataframe(
                audited,
                hide_index=True,
                use_container_width=True,
            )

            st.download_button(
                "Download audit report",
                audited.to_csv(index=False).encode("utf-8"),
                "audit_report.csv",
                "text/csv",
            )

        except Exception as exc:
            st.error(f"Audit failed: {exc}")

    else:
        st.info("Upload your old signals_log.csv.")


with ml_tab:
    st.subheader("Walk-forward ML validation")

    st.info(
        "Old score-based accuracy is not used. "
        "Upload independently labelled historical samples."
    )

    samples = st.file_uploader(
        "Historical feature and outcome CSV",
        type=["csv"],
        key="ml_samples",
    )

    if samples is not None:
        try:
            df = pd.read_csv(samples)

            st.json(validate(df))

        except Exception as exc:
            st.error(f"Validation failed: {exc}")

    st.caption(
        "Validation is separate from live ranking. "
        "No unvalidated ML model is deployed."
    )
''')


write("tests/test_engine.py", '''
import pandas as pd

from engine import closed_candles
from risk import size_trade, valid_option


def test_invalid_lot():
    assert size_trade(20, 16, 500, 10000, 150) == 0


def test_valid_lot():
    assert size_trade(20, 16, 500, 10000, 2000) == 500


def test_zero_bid():
    assert not valid_option(0, 20, 0.5, 100, 100)


def test_wide_spread():
    assert not valid_option(18, 20, 0.5, 100, 100)


def test_valid_spread():
    assert valid_option(19.9, 20, 0.5, 100, 100)


def test_incomplete_candle():
    df = pd.DataFrame({
        "timestamp": [
            "2026-12-23 10:10:00",
            "2026-12-23 10:15:00",
        ],
        "open": [100, 101],
        "high": [102, 103],
        "low": [99, 100],
        "close": [101, 102],
        "volume": [100, 200],
    })

    result = closed_candles(
        df,
        now="2026-12-23 10:17:00",
    )

    assert len(result) == 1
    assert result.iloc[0]["close"] == 101


def test_updated_candle():
    df = pd.DataFrame({
        "timestamp": [
            "2026-12-23 10:10:00",
            "2026-12-23 10:10:00",
        ],
        "open": [100, 100],
        "high": [102, 105],
        "low": [99, 99],
        "close": [101, 104],
        "volume": [100, 500],
    })

    result = closed_candles(
        df,
        now="2026-12-23 10:17:00",
    )

    assert len(result) == 1
    assert result.iloc[0]["close"] == 104
    assert result.iloc[0]["volume"] == 500


def test_invalid_delta():
    assert not valid_option(19.9, 20, 0.12, 100, 100)


def test_charges_reduce_quantity():
    assert size_trade(
        20, 16, 500, 10000, 2000, 50
    ) == 0
''')


write(".gitignore", """
.env
.streamlit/secrets.toml
__pycache__/
.pytest_cache/
*.pyc
data/*.csv
data/*.db
data/*.json
models/
""")


write("README.md", """
# ASTRA AI V7 Research Build

This is a separate paper-research scanner.

## Install

python -m pip install -r requirements.txt

## Run tests

python -m pytest -q

## Audit legacy results

python audit.py

## Start app

python -m streamlit run app.py

## Important

- No real order placement.
- No guaranteed prediction accuracy.
- No automatic use of old learned weights.
- Trading thresholds are experimental.
- Historical ML validation is separate from live scoring.
- The original project is not overwritten.
""")


print()
print("ASTRA V7 research project created.")
print("Location:", DEST)
print()
print("Next commands:")
print("cd astra_v7")
print("python -m pip install -r requirements.txt")
print("python -m pytest -q")
print("python audit.py")
print("python -m streamlit run app.py")
