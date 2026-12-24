import math
from datetime import datetime

import pandas as pd
import streamlit as st

from config import (
    IST,
    ENTRY_START,
    ENTRY_END,
    WATCH_START,
    MIN_BARS,
    MIN_RR,
    MAX_OPTIONS,
)

from engine import (
    detect,
    closed_candles,
    indicators,
)

from market import (
    Market,
    universe_and_contracts,
)

from options import select_contract

from research import (
    render_auto_audit,
    render_auto_ml,
    render_historical_replay,
    replay_last_session,
    load_public_csv,
)


# =====================================================
# PAGE SETTINGS
# =====================================================

st.set_page_config(
    page_title="ASTRA AI V7.2",
    page_icon="📡",
    layout="wide",
    initial_sidebar_state="expanded",
)


# =====================================================
# CONSTANTS
# =====================================================

APP_VERSION = "7.2"

PLAN_VALID_SECONDS = 60

AUTO_REFRESH_SECONDS = 15

MAX_OPTION_CHECKS = 25

MAX_EARLY_WATCH = 20

QUICK_REPLAY_STOCKS = 10


# =====================================================
# SESSION STATE
# =====================================================

DEFAULT_STATE = {
    "v72_radar": [],
    "v72_early": [],
    "v72_plans": [],
    "v72_errors": [],
    "v72_rejections": [],
    "v72_stats": {},
    "v72_last_scan": "",
    "v72_last_bar": "",
    "v72_settings": None,
    "v72_quick_replay": None,
    "v72_replay_message": "",
    "v72_scan_message": "",
    "v72_scan_failed": False,
}

for key, default in DEFAULT_STATE.items():
    if key not in st.session_state:
        st.session_state[key] = default


# =====================================================
# CUSTOM DASHBOARD STYLE
# =====================================================

st.markdown(
    """
    <style>

    [data-testid="stMetric"] {
        background: rgba(100, 130, 160, 0.08);
        border: 1px solid rgba(120, 140, 170, 0.20);
        border-radius: 14px;
        padding: 14px;
    }

    .astra-header {
        background: linear-gradient(
            120deg,
            #071426,
            #102b46,
            #064e3b
        );
        border-radius: 18px;
        padding: 23px;
        margin-bottom: 15px;
    }

    .astra-title {
        color: white;
        font-size: 30px;
        font-weight: 800;
    }

    .astra-subtitle {
        color: #b8d9ed;
        font-size: 15px;
        margin-top: 7px;
    }

    </style>
    """,
    unsafe_allow_html=True,
)


st.markdown(
    """
    <div class="astra-header">
        <div class="astra-title">
            📡 ASTRA AI V7.2
        </div>
        <div class="astra-subtitle">
            Pre-Movement Radar • Intraday Research •
            Risk Management • Walk-Forward ML
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)


st.caption(
    "Paper research only | No real orders | "
    "Technical score is not a guaranteed probability."
)


# =====================================================
# TIME HELPERS
# =====================================================

def now_ist():
    return datetime.now(IST)


def market_mode(current=None):

    current = current or now_ist()

    if current.weekday() >= 5:
        return "WEEKEND"

    if current.time() < WATCH_START:
        return "PRE_MARKET"

    if WATCH_START <= current.time() < ENTRY_START:
        return "OBSERVATION"

    if ENTRY_START <= current.time() < ENTRY_END:
        return "ENTRY_WINDOW"

    return "AFTER_HOURS"


def expected_bar(current=None):

    current = current or now_ist()

    return (
        pd.Timestamp(current).floor("5min")
        - pd.Timedelta(minutes=5)
    )


def bar_key(current=None):

    return expected_bar(current).isoformat()


def as_ist(value):

    result = pd.Timestamp(value)

    if result.tzinfo is None:
        return result.tz_localize(IST)

    return result.tz_convert(IST)


def is_current_bar(value, current=None):

    try:

        return as_ist(value) == expected_bar(current)

    except Exception:

        return False


def clear_live_results():

    st.session_state["v72_radar"] = []
    st.session_state["v72_early"] = []
    st.session_state["v72_plans"] = []
    st.session_state["v72_errors"] = []
    st.session_state["v72_rejections"] = []
    st.session_state["v72_stats"] = {}
    st.session_state["v72_last_scan"] = ""
    st.session_state["v72_last_bar"] = ""
    st.session_state["v72_scan_message"] = ""
    st.session_state["v72_scan_failed"] = False


def token_changed():

    clear_live_results()

    st.session_state["v72_quick_replay"] = None
    st.session_state["v72_replay_message"] = ""


# =====================================================
# SAFE ERROR DISPLAY
# =====================================================

def error_text(exc):

    text = str(exc).lower()

    if "401" in text or "403" in text:
        return "Invalid or expired access token"

    if "429" in text or "rate limit" in text:
        return "Request limit reached"

    if "timeout" in text:
        return "Connection timeout"

    if isinstance(exc, KeyError):
        return f"Missing data column: {exc}"

    if isinstance(exc, ConnectionError):
        return "Network connection error"

    return type(exc).__name__


# =====================================================
# CSV DOWNLOAD
# =====================================================

def dataframe_download(df, filename, label, key):

    if df is None or df.empty:
        return

    st.download_button(
        label=label,
        data=df.to_csv(index=False).encode("utf-8-sig"),
        file_name=filename,
        mime="text/csv",
        key=key,
        use_container_width=True,
    )


# =====================================================
# EARLY PRE-MOVEMENT WATCHLIST
# =====================================================

def early_movement_watch(candles, current):

    if candles is None or len(candles) < MIN_BARS:
        return None

    if not is_current_bar(
        candles["timestamp"].iloc[-1],
        current,
    ):
        return None

    recent = candles.tail(6)

    gaps = recent["timestamp"].diff().dropna()

    if not gaps.eq(pd.Timedelta(minutes=5)).all():
        return None

    d = indicators(candles.copy())

    if d.empty or len(d) < MIN_BARS:
        return None

    x = d.iloc[-1]

    previous = d.iloc[-2]

    required = [
        "close",
        "atr",
        "vwap",
        "rsi",
        "rvol",
        "compression",
        "ema_slope",
        "resistance",
        "support",
        "ema9",
        "ema20",
    ]

    values = [
        float(x[key])
        for key in required
    ]

    if not all(math.isfinite(v) for v in values):
        return None

    atr = float(x["atr"])

    spot = float(x["close"])

    if atr <= 0 or spot <= 0:
        return None

    if float(x["volume"]) <= 0:
        return None

    if float(x["compression"]) > 3.2:
        return None

    if float(x["rvol"]) < 0.75:
        return None

    distance = abs(
        spot - float(x["vwap"])
    ) / atr

    if distance > 2.2:
        return None

    if (
        spot > float(x["vwap"])
        and float(x["ema_slope"]) > 0
    ):

        direction = "BULLISH"
        sign = 1
        level = float(x["resistance"])

        if not 46 <= float(x["rsi"]) <= 68:
            return None

    elif (
        spot < float(x["vwap"])
        and float(x["ema_slope"]) < 0
    ):

        direction = "BEARISH"
        sign = -1
        level = float(x["support"])

        if not 32 <= float(x["rsi"]) <= 54:
            return None

    else:

        return None

    gap = sign * (spot - level) / atr

    # Pre-breakout only.
    # Never converted directly into an option entry.

    if not -0.90 <= gap <= 0:
        return None

    score = 0

    reasons = []

    if float(x["compression"]) <= 2.0:

        score += 25
        reasons.append("Tight compression")

    else:

        score += 15
        reasons.append("Moderate compression")

    if float(x["rvol"]) >= 1.20:

        score += 20
        reasons.append("Volume building")

    elif float(x["rvol"]) >= 0.95:

        score += 10
        reasons.append("Volume stable")

    if sign * (
        float(x["rsi"])
        - float(previous["rsi"])
    ) > 0:

        score += 15
        reasons.append("RSI improving")

    if sign * (
        float(x["ema9"])
        - float(x["ema20"])
    ) > 0:

        score += 15
        reasons.append("EMA aligned")

    if abs(gap) <= 0.35:

        score += 15
        reasons.append("Near breakout level")

    else:

        score += 5

    if distance <= 1.50:

        score += 10
        reasons.append("Not overextended")

    if score < 55:
        return None

    return {
        "direction": direction,
        "status": "EARLY_WATCH",
        "score": min(score, 100),
        "spot": round(spot, 2),
        "trigger": round(level, 2),
        "distance_atr": round(abs(gap), 3),
        "atr": round(atr, 4),
        "rsi": round(float(x["rsi"]), 2),
        "rvol": round(float(x["rvol"]), 2),
        "compression": round(
            float(x["compression"]),
            2,
        ),
        "timestamp": str(x["timestamp"]),
        "reasons": reasons,
    }


# =====================================================
# ADDITIONAL PAPER PLAN SAFETY CHECKS
# =====================================================

def verify_paper_plan(
    plan,
    capital,
    risk,
    fees,
):

    if not plan:
        return False, "No option plan"

    try:

        numeric_fields = [
            "entry",
            "stoploss",
            "target1",
            "target2",
            "quantity",
            "lot_size",
            "bid",
            "ask",
            "risk_reward",
            "delta",
        ]

        if not all(
            math.isfinite(float(plan[key]))
            for key in numeric_fields
        ):
            return False, "Invalid price data"

        entry = float(plan["entry"])

        stop = float(plan["stoploss"])

        target1 = float(plan["target1"])

        target2 = float(plan["target2"])

        quantity = int(plan["quantity"])

        lot = int(plan["lot_size"])

        bid = float(plan["bid"])

        ask = float(plan["ask"])

        if not 0 < stop < entry < target1 < target2:
            return False, "Invalid target structure"

        if lot <= 0 or quantity <= 0:
            return False, "Invalid lot size"

        if quantity % lot != 0:
            return False, "Quantity not lot multiple"

        if bid <= 0 or ask < bid:
            return False, "Invalid bid/ask"

        if stop >= bid:
            return False, "Stop too close to bid"

        actual_risk = (
            (entry - stop) * quantity
            + fees
        )

        actual_cost = (
            entry * quantity
            + fees
        )

        actual_reward = (
            (target1 - entry) * quantity
            - fees
        )

        if actual_cost > capital + 0.001:
            return False, "Capital limit exceeded"

        if actual_risk > risk + 0.001:
            return False, "Risk limit exceeded"

        if actual_risk <= 0:
            return False, "Invalid planned risk"

        if actual_reward / actual_risk < MIN_RR:
            return False, "Insufficient risk reward"

        return True, "Passed"

    except (
        KeyError,
        ValueError,
        TypeError,
        OverflowError,
    ):

        return False, "Incomplete option information"


# =====================================================
# LIVE SCANNER
# =====================================================

def run_live_scan(
    token,
    capital,
    risk,
    fees,
    combined_risk,
):

    clear_live_results()

    current = now_ist()

    mode = market_mode(current)

    if not token.strip():

        st.session_state["v72_scan_message"] = (
            "Please enter your INDstocks access token."
        )

        st.session_state["v72_scan_failed"] = True

        return

    if mode not in [
        "OBSERVATION",
        "ENTRY_WINDOW",
    ]:

        st.session_state["v72_scan_message"] = (
            "Live scan window is closed. "
            "Use Historical Replay."
        )

        return

    watch = []

    early = []

    plans = []

    errors = []

    rejections = []

    scan_bar = bar_key(current)

    stats = {
        "universe": 0,
        "received": 0,
        "valid": 0,
        "missing": 0,
        "stale": 0,
        "insufficient": 0,
        "filtered": 0,
        "triggers": 0,
        "option_checks": 0,
        "option_rejected": 0,
        "used_capital": 0.0,
        "used_risk": 0.0,
    }

    progress = st.progress(
        0.0,
        text="Connecting to market data...",
    )

    try:

        api = Market(token.strip())

        ok, message = api.verify_token()

        if not ok:

            st.session_state["v72_scan_failed"] = True

            st.session_state["v72_scan_message"] = (
                "Token verification failed. "
                "Check your access token and connection."
            )

            return

        progress.progress(
            0.03,
            text="Loading F&O instruments...",
        )

        stocks, contracts = universe_and_contracts(api)

        if not stocks:
            raise RuntimeError("Empty stock universe")

        stats["universe"] = len(stocks)

        for index in range(
            0,
            len(stocks),
            5,
        ):

            batch = stocks[index:index + 5]

            codes = [
                item["scrip_code"]
                for item in batch
            ]

            try:

                candle_map = api.batch_candles(
                    codes
                )

            except Exception as exc:

                stats["missing"] += len(batch)

                errors.append({
                    "symbol": ", ".join(codes),
                    "stage": "Historical download",
                    "error": error_text(exc),
                })

                continue

            for stock in batch:

                symbol = stock["symbol"]

                code = stock["scrip_code"]

                try:

                    raw_df = candle_map.get(code)

                    if raw_df is None or raw_df.empty:

                        stats["missing"] += 1

                        errors.append({
                            "symbol": symbol,
                            "stage": "Candles",
                            "error": "No candles received",
                        })

                        continue

                    stats["received"] += 1

                    candles = closed_candles(
                        raw_df,
                        now=current,
                    )

                    if len(candles) < MIN_BARS:

                        stats["insufficient"] += 1

                        continue

                    last_time = candles[
                        "timestamp"
                    ].iloc[-1]

                    if not is_current_bar(
                        last_time,
                        current,
                    ):

                        stats["stale"] += 1

                        continue

                    stats["valid"] += 1

                    setup = detect(
                        candles,
                        now=current,
                    )

                    if setup:

                        watch.append({
                            **stock,
                            **setup,
                        })

                        if (
                            setup["status"]
                            == "PAPER_TRIGGER"
                        ):

                            stats["triggers"] += 1

                    else:

                        stats["filtered"] += 1

                        early_setup = early_movement_watch(
                            candles,
                            current,
                        )

                        if early_setup:

                            early.append({
                                **stock,
                                **early_setup,
                            })

                except Exception as exc:

                    errors.append({
                        "symbol": symbol,
                        "stage": "Technical analysis",
                        "error": error_text(exc),
                    })

            fraction = (
                index + len(batch)
            ) / len(stocks)

            progress.progress(
                min(0.80 * fraction + 0.03, 0.83),
                text=(
                    f"Scanning stocks: "
                    f"{index + len(batch)}/{len(stocks)}"
                ),
            )

        watch.sort(
            key=lambda x: (
                x["status"] == "PAPER_TRIGGER",
                float(x["score"]),
            ),
            reverse=True,
        )

        early.sort(
            key=lambda x: (
                -float(x["score"]),
                float(x["distance_atr"]),
            ),
        )

        early = early[:MAX_EARLY_WATCH]

        triggers = [
            item
            for item in watch
            if item["status"] == "PAPER_TRIGGER"
        ]

        available_capital = float(capital)

        remaining_risk = float(combined_risk)

        seen_symbols = set()

        if (
            mode == "ENTRY_WINDOW"
            and fees < risk
            and fees < capital
        ):

            for number, setup in enumerate(
                triggers[:MAX_OPTION_CHECKS],
                start=1,
            ):

                latest = now_ist()

                if market_mode(latest) != "ENTRY_WINDOW":
                    break

                if bar_key(latest) != scan_bar:
                    break

                if len(plans) >= MAX_OPTIONS:
                    break

                symbol = setup["symbol"]

                if symbol in seen_symbols:
                    continue

                seen_symbols.add(symbol)

                if remaining_risk <= fees:

                    rejections.append({
                        "symbol": symbol,
                        "reason": (
                            "Combined planned risk "
                            "budget exhausted"
                        ),
                    })

                    break

                allowed_risk = min(
                    risk,
                    remaining_risk,
                )

                if available_capital <= fees:
                    break

                stats["option_checks"] += 1

                progress.progress(
                    min(
                        0.83 + 0.16 * number
                        / max(
                            min(
                                len(triggers),
                                MAX_OPTION_CHECKS,
                            ),
                            1,
                        ),
                        0.99,
                    ),
                    text=f"Checking options: {symbol}",
                )

                try:

                    plan = select_contract(
                        api,
                        setup,
                        contracts,
                        available_capital,
                        allowed_risk,
                        fees,
                    )

                    if not plan:

                        stats["option_rejected"] += 1

                        rejections.append({
                            "symbol": symbol,
                            "reason": (
                                "No eligible option: "
                                "price, expiry, liquidity, "
                                "Delta, lot size or risk"
                            ),
                        })

                        continue

                    valid, reason = verify_paper_plan(
                        plan,
                        available_capital,
                        allowed_risk,
                        fees,
                    )

                    if not valid:

                        stats["option_rejected"] += 1

                        rejections.append({
                            "symbol": symbol,
                            "reason": reason,
                        })

                        continue

                    observed = now_ist()

                    if (
                        market_mode(observed)
                        != "ENTRY_WINDOW"
                        or bar_key(observed) != scan_bar
                    ):

                        break

                    plan["observed_at"] = (
                        observed.isoformat()
                    )

                    plan["signal_bar"] = scan_bar

                    plan["signal_id"] = (
                        f"{symbol}_"
                        f"{setup['direction']}_"
                        f"{scan_bar}"
                    )

                    used_cost = (
                        float(plan["entry"])
                        * int(plan["quantity"])
                        + fees
                    )

                    used_risk = (
                        (
                            float(plan["entry"])
                            - float(plan["stoploss"])
                        )
                        * int(plan["quantity"])
                        + fees
                    )

                    available_capital -= used_cost

                    remaining_risk -= used_risk

                    stats["used_capital"] += used_cost

                    stats["used_risk"] += used_risk

                    plans.append(plan)

                except Exception as exc:

                    errors.append({
                        "symbol": symbol,
                        "stage": "Option selection",
                        "error": error_text(exc),
                    })

        finished = now_ist()

        if bar_key(finished) != scan_bar:

            plans = []

            st.session_state["v72_scan_message"] = (
                "A new candle closed during scanning. "
                "Previous paper plans discarded. "
                "Please rescan."
            )

            stats["used_capital"] = 0.0
            stats["used_risk"] = 0.0

        elif stats["valid"] == 0:

            st.session_state["v72_scan_message"] = (
                "No fresh usable candles found. "
                "Check market holiday, data access "
                "and candle timestamps."
            )

        else:

            st.session_state["v72_scan_message"] = (
                f"Scan complete: {stats['valid']} valid "
                f"stocks, {len(watch)} technical setups, "
                f"{len(early)} early watches, "
                f"{len(plans)} paper plans."
            )

        st.session_state["v72_radar"] = watch

        st.session_state["v72_early"] = early

        st.session_state["v72_plans"] = plans

        st.session_state["v72_errors"] = errors

        st.session_state["v72_rejections"] = rejections

        st.session_state["v72_stats"] = stats

        st.session_state["v72_last_scan"] = (
            finished.isoformat()
        )

        st.session_state["v72_last_bar"] = scan_bar

    except Exception as exc:

        st.session_state["v72_scan_failed"] = True

        st.session_state["v72_scan_message"] = (
            f"Scan failed: {error_text(exc)}"
        )

        st.session_state["v72_errors"] = [
            {
                "symbol": "SYSTEM",
                "stage": "Scanner",
                "error": error_text(exc),
            }
        ]

    finally:

        progress.empty()


# =====================================================
# QUICK AFTER-MARKET REPLAY
# =====================================================

def run_quick_replay(token):

    st.session_state["v72_quick_replay"] = None

    st.session_state["v72_replay_message"] = ""

    if not token.strip():

        st.session_state["v72_replay_message"] = (
            "Enter your INDstocks token for replay."
        )

        return

    try:

        api = Market(token.strip())

        universe, source = load_public_csv(
            "universe_cache.csv"
        )

        if universe.empty:

            stocks, contracts = universe_and_contracts(
                api
            )

            universe = pd.DataFrame(stocks)

        if universe.empty:

            st.session_state["v72_replay_message"] = (
                "Historical universe unavailable."
            )

            return

        universe = (
            universe.dropna(
                subset=["symbol", "scrip_code"]
            )
            .drop_duplicates("symbol")
            .copy()
        )

        preferred = [
            "RELIANCE",
            "HDFCBANK",
            "ICICIBANK",
            "SBIN",
            "INFY",
            "TCS",
            "AXISBANK",
            "LT",
            "BHARTIARTL",
            "ITC",
        ]

        selected = universe[
            universe["symbol"].isin(preferred)
        ].copy()

        if len(selected) < QUICK_REPLAY_STOCKS:

            remaining = universe[
                ~universe["symbol"].isin(
                    selected["symbol"]
                )
            ]

            selected = pd.concat(
                [selected, remaining],
                ignore_index=True,
            )

        selected = selected.head(
            QUICK_REPLAY_STOCKS
        )

        stocks = selected[
            ["symbol", "scrip_code"]
        ].to_dict("records")

        history = {}

        errors = []

        progress = st.progress(
            0.0,
            text="Downloading recent historical candles...",
        )

        try:

            for index in range(
                0,
                len(stocks),
                5,
            ):

                batch = stocks[index:index + 5]

                codes = [
                    str(row["scrip_code"])
                    for row in batch
                ]

                try:

                    data = api.batch_candles(codes)

                    for row in batch:

                        code = str(row["scrip_code"])

                        raw = data.get(code)

                        if raw is None or raw.empty:
                            continue

                        candles = closed_candles(raw)

                        if len(candles) >= MIN_BARS:

                            history[
                                row["symbol"]
                            ] = candles

                except Exception as exc:

                    errors.append(error_text(exc))

                progress.progress(
                    min(
                        (index + len(batch))
                        / max(len(stocks), 1),
                        1.0,
                    ),
                    text="Preparing historical replay...",
                )

            if not history:

                st.session_state[
                    "v72_replay_message"
                ] = (
                    "No historical candles received. "
                    + (
                        errors[0]
                        if errors
                        else "Check token and data."
                    )
                )

                return

            with st.spinner(
                "Finding previous trading opportunities..."
            ):

                replay = replay_last_session(history)

            st.session_state[
                "v72_quick_replay"
            ] = replay

            st.session_state[
                "v72_replay_message"
            ] = (
                f"Historical replay complete: "
                f"{len(history)} stocks checked, "
                f"{len(replay)} setup observations. "
                f"Download errors: {len(errors)}."
            )

        finally:

            progress.empty()

    except Exception as exc:

        st.session_state["v72_replay_message"] = (
            f"Replay failed: {error_text(exc)}"
        )


# =====================================================
# SIDEBAR
# =====================================================

with st.sidebar:

    st.header("⚙️ Scanner Settings")

    token = st.text_input(
        "INDstocks Access Token",
        type="password",
        placeholder="Paste your token",
        key="v72_token",
        on_change=token_changed,
    )

    capital = st.number_input(
        "Available paper capital (₹)",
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

    combined_risk = st.number_input(
        "Combined planned risk per scan (₹)",
        min_value=10.0,
        value=300.0,
        step=50.0,
    )

    fees = st.number_input(
        "Estimated round-trip charges (₹)",
        min_value=0.0,
        value=50.0,
        step=10.0,
    )

    st.divider()

    auto_scan = st.checkbox(
        "🔄 Auto-scan new 5m candles",
        value=False,
    )

    st.caption(
        "Auto-scan works while the Live Scanner "
        "page is active."
    )

    if risk <= fees:

        st.warning(
            "Risk budget is not greater than "
            "estimated charges. No option plans."
        )

    if combined_risk < risk:

        st.info(
            "Combined risk is smaller than "
            "individual risk. Smaller limit applies."
        )

    st.divider()

    if st.button(
        "🗑️ Clear scanner results",
        use_container_width=True,
    ):

        clear_live_results()

        st.session_state[
            "v72_quick_replay"
        ] = None

        st.session_state[
            "v72_replay_message"
        ] = ""

        st.rerun()

    st.caption(
        "Planned risk is not guaranteed maximum loss. "
        "Gaps and slippage may increase losses."
    )


# =====================================================
# INVALIDATE OLD PLANS IF SETTINGS CHANGE
# =====================================================

settings_signature = (
    capital,
    risk,
    combined_risk,
    fees,
)

if (
    st.session_state["v72_settings"]
    != settings_signature
):

    clear_live_results()

    st.session_state[
        "v72_settings"
    ] = settings_signature


# =====================================================
# NAVIGATION
# =====================================================

page = st.radio(
    "Dashboard",
    options=[
        "📡 Live Scanner",
        "🌙 Historical Replay",
        "🧠 ML Validation",
        "📊 Old Strategy Audit",
        "🔍 Diagnostics",
    ],
    horizontal=True,
    label_visibility="collapsed",
)


# =====================================================
# ACTIVE PAPER PLANS
# =====================================================

def active_paper_plans():

    current = now_ist()

    if market_mode(current) != "ENTRY_WINDOW":
        return []

    active = []

    for plan in st.session_state["v72_plans"]:

        try:

            observed = as_ist(
                plan["observed_at"]
            )

            age = (
                pd.Timestamp(current) - observed
            ).total_seconds()

            if not 0 <= age <= PLAN_VALID_SECONDS:
                continue

            if plan["signal_bar"] != bar_key(current):
                continue

            active.append(plan)

        except (
            KeyError,
            ValueError,
            TypeError,
        ):

            continue

    return active


# =====================================================
# PAPER PLAN DISPLAY
# =====================================================

def show_plan(plan, number):

    st.divider()

    direction = plan["direction"]

    icon = (
        "🟢"
        if direction == "BULLISH"
        else "🔴"
    )

    st.subheader(
        f"{icon} #{number} {plan['symbol']} "
        f"— {direction}"
    )

    st.write(
        f"**Contract:** "
        f"{plan.get('trading_symbol', '-')}"
    )

    c1, c2, c3, c4 = st.columns(4)

    c1.metric(
        "Entry estimate",
        f"₹{float(plan['entry']):.2f}",
    )

    c2.metric(
        "Planned SL",
        f"₹{float(plan['stoploss']):.2f}",
    )

    c3.metric(
        "Target 1",
        f"₹{float(plan['target1']):.2f}",
    )

    c4.metric(
        "Target 2",
        f"₹{float(plan['target2']):.2f}",
    )

    d1, d2, d3, d4 = st.columns(4)

    d1.metric(
        "Technical score",
        f"{plan.get('score', 0)}/100",
    )

    d2.metric(
        "Risk / Reward",
        f"1:{float(plan['risk_reward']):.2f}",
    )

    d3.metric(
        "Planned risk",
        f"₹{float(plan['planned_risk']):,.2f}",
    )

    d4.metric(
        "TP1 estimated reward",
        f"₹{float(plan['estimated_reward']):,.2f}",
    )

    details = {
        "Option type": plan.get("option_type"),
        "Expiry": plan.get("expiry"),
        "Strike": plan.get("strike"),
        "Underlying price": plan.get("spot"),
        "Underlying trigger": plan.get("trigger"),
        "Underlying invalidation": plan.get(
            "underlying_invalidation"
        ),
        "Lot size": plan.get("lot_size"),
        "Lots": plan.get("lots"),
        "Quantity": plan.get("quantity"),
        "Capital required": plan.get("capital_required"),
        "Delta": plan.get("delta"),
        "IV": plan.get("iv"),
        "Spread %": plan.get("spread_pct"),
        "Bid": plan.get("bid"),
        "Ask": plan.get("ask"),
        "15m trend": plan.get("mtf_15m"),
        "Relative volume": plan.get("rvol"),
        "RSI": plan.get("rsi"),
        "Observed at": plan.get("observed_at"),
    }

    with st.expander(
        "View complete contract details"
    ):

        details_df = pd.DataFrame([
            {
                "Field": key,
                "Value": str(value),
            }
            for key, value in details.items()
        ])

        st.dataframe(
            details_df,
            hide_index=True,
            use_container_width=True,
        )

    reasons = plan.get("reasons", [])

    if reasons:

        st.write(
            "**Technical reasons:** "
            + " • ".join(str(r) for r in reasons)
        )

    st.caption(
        "Hypothetical paper plan. Estimated targets "
        "use the current strategy's Delta approximation. "
        "This is not a confirmed trade fill."
    )


# =====================================================
# SCANNER STATISTICS
# =====================================================

def show_scan_statistics():

    stats = st.session_state["v72_stats"]

    if not stats:
        return

    rows = st.session_state["v72_radar"]

    early = st.session_state["v72_early"]

    bullish = sum(
        row["direction"] == "BULLISH"
        for row in rows
    )

    bearish = sum(
        row["direction"] == "BEARISH"
        for row in rows
    )

    a, b, c, d, e = st.columns(5)

    a.metric(
        "Universe",
        stats.get("universe", 0),
    )

    b.metric(
        "Valid stocks",
        stats.get("valid", 0),
    )

    c.metric(
        "Early watch",
        len(early),
    )

    d.metric(
        "Technical triggers",
        stats.get("triggers", 0),
    )

    e.metric(
        "Active plans",
        len(active_paper_plans()),
    )

    a2, b2, c2, d2 = st.columns(4)

    a2.metric(
        "Bullish setups",
        bullish,
    )

    b2.metric(
        "Bearish setups",
        bearish,
    )

    c2.metric(
        "Stale candles",
        stats.get("stale", 0),
    )

    d2.metric(
        "Missing data",
        stats.get("missing", 0),
    )

    if stats.get("missing", 0) > 0:

        st.warning(
            "Some instruments did not return data. "
            "Check Diagnostics."
        )


# =====================================================
# LIVE SCANNER VIEW
# =====================================================

@st.fragment(run_every=AUTO_REFRESH_SECONDS)
def live_scanner_view():

    current = now_ist()

    mode = market_mode(current)

    time_text = current.strftime(
        "%d %b %Y | %I:%M:%S %p IST"
    )

    st.caption(f"🕒 {time_text}")

    if mode == "ENTRY_WINDOW":

        st.success(
            "🟢 Research entry window active. "
            "Fresh market candles are still required."
        )

    elif mode == "OBSERVATION":

        st.info(
            "🟡 Observation mode. "
            "Early watchlist enabled. "
            "Option plans start at 09:45 IST."
        )

    elif mode == "WEEKEND":

        st.info(
            "🌙 Weekend research mode. "
            "Open Historical Replay or ML Validation."
        )

    elif mode == "PRE_MARKET":

        st.info(
            "🌅 Before research window. "
            "Historical analysis is available."
        )

    else:

        st.info(
            "🌙 Live scanning window closed. "
            "Use Historical Replay to see previous setups."
        )

    st.caption(
        "Time-based session check only. "
        "Fresh-data checks prevent stale holiday entries."
    )

    live_allowed = mode in [
        "OBSERVATION",
        "ENTRY_WINDOW",
    ]

    manual_scan = st.button(
        "⚡ Scan Complete F&O Universe",
        type="primary",
        use_container_width=True,
        disabled=not live_allowed,
        key="v72_manual_scan",
    )

    current_key = bar_key(current)

    previous_key = st.session_state[
        "v72_last_bar"
    ]

    auto_required = (
        auto_scan
        and live_allowed
        and bool(token.strip())
        and previous_key != current_key
        and current.second >= 5
    )

    last_attempt = st.session_state.get(
        "v72_auto_attempt",
        "",
    )

    if manual_scan or (
        auto_required
        and last_attempt != current_key
    ):

        st.session_state[
            "v72_auto_attempt"
        ] = current_key

        run_live_scan(
            token=token,
            capital=capital,
            risk=risk,
            fees=fees,
            combined_risk=combined_risk,
        )

    message = st.session_state[
        "v72_scan_message"
    ]

    if message:

        if st.session_state["v72_scan_failed"]:

            st.error(message)

        else:

            st.info(message)

    last_scan = st.session_state[
        "v72_last_scan"
    ]

    if last_scan:

        st.caption(
            "Last completed scan: "
            + as_ist(last_scan).strftime(
                "%d-%m-%Y %H:%M:%S IST"
            )
        )

    if not live_allowed:

        st.subheader(
            "After-market research available"
        )

        st.write(
            "Select **🌙 Historical Replay** above "
            "and run Quick Historical Replay."
        )

        st.write(
            "For long-term analysis select "
            "**🧠 ML Validation**."
        )

        return

    if auto_scan and not token.strip():

        st.warning(
            "Access token required for auto-scan."
        )

    if not last_scan:

        st.info(
            "Enter your INDstocks token and click "
            "Scan Complete F&O Universe."
        )

        return

    show_scan_statistics()

    latest = now_ist()

    snapshot_is_fresh = (
        st.session_state["v72_last_bar"]
        == bar_key(latest)
        and market_mode(latest) in [
            "OBSERVATION",
            "ENTRY_WINDOW",
        ]
    )

    if not snapshot_is_fresh:

        st.warning(
            "Previous scan is outdated. "
            "Run a fresh scan."
        )

        return

    rows = st.session_state.get(
        "v72_radar",
        [],
    )

    early_rows = st.session_state.get(
        "v72_early",
        [],
    )

    plans = active_paper_plans()

    st.divider()

    st.subheader(
        "🎯 Eligible Option Paper Plans"
    )

    if plans:

        total_risk = sum(
            float(item["planned_risk"])
            for item in plans
        )

        total_capital = sum(
            float(item["capital_required"])
            for item in plans
        )

        x1, x2 = st.columns(2)

        x1.metric(
            "Combined planned risk",
            f"₹{total_risk:,.2f}",
        )

        x2.metric(
            "Combined estimated capital",
            f"₹{total_capital:,.2f}",
        )

        for number, plan in enumerate(
            plans,
            start=1,
        ):

            show_plan(plan, number)

        dataframe_download(
            pd.DataFrame(plans),
            "astra_paper_plans.csv",
            "⬇️ Download Paper Plans",
            "v72_download_plans",
        )

    else:

        if st.session_state["v72_plans"]:

            st.warning(
                "Previous option plans expired. "
                "Refresh before considering a new "
                "paper observation."
            )

        elif mode == "OBSERVATION":

            st.info(
                "Observation only. "
                "Option plans are not enabled yet."
            )

        elif not rows:

            st.info(
                "NO TRADE — no confirmed technical "
                "setup passed the scanner."
            )

        else:

            st.info(
                "Technical candidates found, but no "
                "eligible option plan. Review option "
                "and risk diagnostics."
            )

    st.divider()

    st.subheader(
        "📈 Technical Movement Radar"
    )

    if rows:

        radar_df = pd.DataFrame(rows)

        columns = [
            "symbol",
            "direction",
            "status",
            "score",
            "spot",
            "trigger",
            "rsi",
            "rvol",
            "compression",
            "gap_atr",
            "mtf_15m",
            "timestamp",
        ]

        columns = [
            col for col in columns
            if col in radar_df.columns
        ]

        st.dataframe(
            radar_df[columns],
            hide_index=True,
            use_container_width=True,
        )

        dataframe_download(
            radar_df,
            "astra_technical_radar.csv",
            "⬇️ Download Technical Signals",
            "v72_download_radar",
        )

        st.caption(
            "WATCH = movement preparation. "
            "PAPER_TRIGGER = technical confirmation. "
            "Neither implies an executable option trade."
        )

    else:

        st.info(
            "No standard V7 technical setup "
            "passed the current filters."
        )

    st.divider()

    st.subheader(
        "🟡 Early Pre-Movement Watchlist"
    )

    st.caption(
        "Experimental early observations only. "
        "Do not treat these as entry signals."
    )

    if early_rows:

        early_df = pd.DataFrame(early_rows)

        early_columns = [
            "symbol",
            "direction",
            "score",
            "spot",
            "trigger",
            "distance_atr",
            "rsi",
            "rvol",
            "compression",
            "timestamp",
        ]

        st.dataframe(
            early_df[early_columns],
            hide_index=True,
            use_container_width=True,
        )

        dataframe_download(
            early_df,
            "astra_early_watchlist.csv",
            "⬇️ Download Early Watchlist",
            "v72_download_early",
        )

    else:

        st.info(
            "No qualifying pre-breakout "
            "compression setup currently detected."
        )

    rejections = st.session_state[
        "v72_rejections"
    ]

    if rejections:

        with st.expander(
            f"⚠️ Option rejections: {len(rejections)}"
        ):

            st.dataframe(
                pd.DataFrame(rejections),
                hide_index=True,
                use_container_width=True,
            )


# =====================================================
# HISTORICAL REPLAY PAGE
# =====================================================

def historical_page():

    st.header(
        "🌙 Historical Signal Replay"
    )

    st.info(
        "Available during normal hours, "
        "after market close and weekends."
    )

    st.warning(
        "Historical observations are not current "
        "buy or sell signals."
    )

    st.subheader(
        "⚡ Quick Historical Replay"
    )

    st.write(
        "Download recent historical candles for "
        "up to 10 stocks and inspect the latest "
        "available trading session."
    )

    st.caption(
        "No full ML dataset generation required "
        "for this quick replay."
    )

    if st.button(
        "🔍 Run Quick Historical Replay",
        type="primary",
        use_container_width=True,
        key="v72_quick_replay_button",
    ):

        run_quick_replay(token)

    message = st.session_state.get(
        "v72_replay_message",
        "",
    )

    if message:

        st.info(message)

    replay = st.session_state.get(
        "v72_quick_replay"
    )

    if replay is not None:

        if replay.empty:

            st.warning(
                "No historical setup passed the "
                "existing V7 filters at the sampled "
                "times. No artificial signal generated."
            )

        else:

            watch_count = int(
                (
                    replay["historical_status"]
                    == "WATCH"
                ).sum()
            )

            trigger_count = int(
                (
                    replay["historical_status"]
                    == "PAPER_TRIGGER"
                ).sum()
            )

            a, b, c = st.columns(3)

            a.metric(
                "Historical observations",
                len(replay),
            )

            b.metric(
                "Historical watches",
                watch_count,
            )

            c.metric(
                "Historical triggers",
                trigger_count,
            )

            st.dataframe(
                replay,
                hide_index=True,
                use_container_width=True,
            )

            dataframe_download(
                replay,
                "astra_quick_replay.csv",
                "⬇️ Download Historical Signals",
                "v72_quick_replay_csv",
            )

    st.divider()

    st.subheader(
        "Extended Historical Replay"
    )

    st.caption(
        "Uses the complete dataset generated "
        "in ML Validation."
    )

    try:

        render_historical_replay()

    except Exception as exc:

        st.error(
            "Extended replay failed: "
            + error_text(exc)
        )


# =====================================================
# DIAGNOSTICS PAGE
# =====================================================

def diagnostics_page():

    st.header(
        "🔍 Scanner Diagnostics"
    )

    stats = st.session_state.get(
        "v72_stats",
        {},
    )

    if not stats:

        st.info(
            "Run a live scan to generate diagnostics."
        )

    else:

        diagnostics = {
            "Total universe": stats.get(
                "universe", 0
            ),
            "Candles received": stats.get(
                "received", 0
            ),
            "Valid instruments": stats.get(
                "valid", 0
            ),
            "Missing candle data": stats.get(
                "missing", 0
            ),
            "Stale candles": stats.get(
                "stale", 0
            ),
            "Insufficient history": stats.get(
                "insufficient", 0
            ),
            "Standard setup filters not passed": stats.get(
                "filtered", 0
            ),
            "Technical entry triggers": stats.get(
                "triggers", 0
            ),
            "Option chains checked": stats.get(
                "option_checks", 0
            ),
            "Option plans rejected": stats.get(
                "option_rejected", 0
            ),
            "Original planned capital": round(
                stats.get("used_capital", 0),
                2,
            ),
            "Original planned risk": round(
                stats.get("used_risk", 0),
                2,
            ),
        }

        diagnostics_df = pd.DataFrame([
            {
                "Check": key,
                "Value": str(value),
            }
            for key, value in diagnostics.items()
        ])

        st.dataframe(
            diagnostics_df,
            hide_index=True,
            use_container_width=True,
        )

        if stats.get("received", 0) == 0:

            st.error(
                "Market data was not received. "
                "Check instrument mapping, token "
                "and data access."
            )

        elif stats.get("valid", 0) == 0:

            st.warning(
                "No valid recent candles. "
                "Check data timestamps or market holiday."
            )

        elif stats.get("triggers", 0) == 0:

            st.info(
                "Market data received, but no "
                "confirmed technical entry trigger."
            )

        elif (
            stats.get("option_checks", 0) > 0
            and not st.session_state["v72_plans"]
        ):

            st.warning(
                "Technical triggers were found, but "
                "no option plan passed all requirements."
            )

    errors = st.session_state.get(
        "v72_errors",
        [],
    )

    if errors:

        st.subheader(
            "Scanner Errors"
        )

        error_df = pd.DataFrame(errors)

        st.dataframe(
            error_df,
            hide_index=True,
            use_container_width=True,
        )

        dataframe_download(
            error_df,
            "astra_scan_errors.csv",
            "⬇️ Download Error Report",
            "v72_error_csv",
        )

    rejections = st.session_state.get(
        "v72_rejections",
        [],
    )

    if rejections:

        st.subheader(
            "Rejected Option Opportunities"
        )

        st.dataframe(
            pd.DataFrame(rejections),
            hide_index=True,
            use_container_width=True,
        )

    st.divider()

    st.subheader(
        "Current Configuration"
    )

    st.json({
        "version": APP_VERSION,
        "mode": market_mode(),
        "capital": capital,
        "risk_per_trade": risk,
        "combined_risk_per_scan": combined_risk,
        "estimated_charges": fees,
        "minimum_candles": MIN_BARS,
        "minimum_RR": MIN_RR,
        "auto_scan": auto_scan,
        "watch_start": str(WATCH_START),
        "entry_start": str(ENTRY_START),
        "entry_end": str(ENTRY_END),
        "paper_plan_valid_seconds": PLAN_VALID_SECONDS,
    })


# =====================================================
# MAIN PAGE ROUTING
# =====================================================

if page == "📡 Live Scanner":

    live_scanner_view()


elif page == "🌙 Historical Replay":

    historical_page()


elif page == "🧠 ML Validation":

    try:

        render_auto_ml(token)

    except Exception as exc:

        st.error(
            "ML research module failed: "
            + error_text(exc)
        )


elif page == "📊 Old Strategy Audit":

    try:

        render_auto_audit()

    except Exception as exc:

        st.error(
            "Historical audit failed: "
            + error_text(exc)
        )


elif page == "🔍 Diagnostics":

    diagnostics_page()


# =====================================================
# FOOTER
# =====================================================

st.divider()

st.caption(
    "ASTRA AI V7.2 | Paper Research System | "
    "No automatic order placement | "
    "No guaranteed trading accuracy"
)
