import io
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import streamlit as st

from config import IST
from engine import closed_candles, indicators, detect
from market import Market
from audit import audit_signals, report
from ml_validation import validate


ROOT = Path(__file__).resolve().parent

DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

GITHUB_RAW = (
    "https://raw.githubusercontent.com/"
    "shyammishra001/smart-ai/main/data/"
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

ML_COLUMNS = [
    "symbol",
    "timestamp",
    "outcome_time",
    "direction",
    "entry",
    "stoploss",
    "target1",
    "atr",
    "rsi",
    "rvol",
    "compression",
    "gap_atr",
    "vwap_distance",
    "ema_slope",
    "body",
    "target_first",
    "outcome",
    "mfe_atr",
    "mae_atr",
    "label_type",
]


# ---------------------------------------------------
# Automatic GitHub CSV loading
# ---------------------------------------------------

@st.cache_data(ttl=300, show_spinner=False)
def load_public_csv(filename):
    allowed = {
        "signals_log.csv",
        "paper_trades.csv",
        "universe_cache.csv",
    }

    if filename not in allowed:
        raise ValueError("Unsupported file.")

    try:
        response = requests.get(
            GITHUB_RAW + filename,
            timeout=30,
        )

        response.raise_for_status()

        df = pd.read_csv(
            io.BytesIO(response.content)
        )

        if not df.empty:
            return df, "GitHub"

    except Exception:
        pass

    paths = [
        ROOT.parent / "data" / filename,
        ROOT / "data" / filename,
    ]

    for path in paths:
        if path.exists():
            try:
                df = pd.read_csv(path)

                if not df.empty:
                    return df, "Local backup"

            except Exception:
                continue

    return pd.DataFrame(), "Unavailable"


# ---------------------------------------------------
# Historical candle download
# ---------------------------------------------------

def download_history(api, codes, start, end):
    if not 1 <= len(codes) <= 5:
        raise ValueError("Use 1 to 5 instruments.")

    payload = api._get(
        "/market/historical/5minute",
        params={
            "scrip-codes": ",".join(codes),
            "start_time": int(start.timestamp() * 1000),
            "end_time": int(end.timestamp() * 1000),
        },
    ).json()

    if payload.get("success") is False:
        raise RuntimeError(
            "Historical data request was unsuccessful."
        )

    result = {}

    data = payload.get("data") or {}

    for code in codes:
        item = data.get(code) or {}

        candles = item.get("candles") or []

        if not candles:
            continue

        df = pd.DataFrame(candles)

        df = df.rename(columns={
            "o": "open",
            "h": "high",
            "l": "low",
            "c": "close",
            "v": "volume",
        })

        required = [
            "ts",
            "open",
            "high",
            "low",
            "close",
            "volume",
        ]

        if not all(c in df.columns for c in required):
            continue

        df["timestamp"] = (
            pd.to_datetime(
                df["ts"],
                unit="s",
                utc=True,
                errors="coerce",
            )
            .dt.tz_convert(IST)
        )

        df = df[
            [
                "timestamp",
                "open",
                "high",
                "low",
                "close",
                "volume",
            ]
        ]

        df = closed_candles(df)

        if not df.empty:
            result[code] = df

    return result


def fetch_all_history(api, stocks, days, progress):
    end = datetime.now(IST)

    start = (
        end - timedelta(days=days)
    ).replace(
        hour=0,
        minute=0,
        second=0,
        microsecond=0,
    )

    windows = []

    cursor = start

    while cursor < end:
        next_time = min(
            cursor + timedelta(days=6),
            end,
        )

        windows.append((cursor, next_time))

        cursor = next_time

    batches = [
        stocks[i:i + 5]
        for i in range(0, len(stocks), 5)
    ]

    total = max(len(batches) * len(windows), 1)

    completed = 0

    history = {}
    errors = []

    for batch in batches:

        codes = [
            str(row["scrip_code"])
            for row in batch
        ]

        mapping = {
            str(row["scrip_code"]): row["symbol"]
            for row in batch
        }

        for start_dt, end_dt in windows:

            try:
                data = download_history(
                    api,
                    codes,
                    start_dt,
                    end_dt,
                )

                for code, frame in data.items():

                    symbol = mapping[code]

                    history.setdefault(
                        symbol, []
                    ).append(frame)

            except Exception as exc:

                errors.append({
                    "symbols": ", ".join(codes),
                    "start": str(start_dt.date()),
                    "end": str(end_dt.date()),
                    "error": type(exc).__name__,
                })

                if "401" in str(exc) or "403" in str(exc):
                    raise RuntimeError(
                        "Access token expired or invalid."
                    ) from exc

            completed += 1

            progress.progress(
                min(completed / total, 1.0),
                text=(
                    f"Historical requests: "
                    f"{completed}/{total}"
                ),
            )

    combined = {}

    for symbol, frames in history.items():

        df = pd.concat(
            frames,
            ignore_index=True,
        )

        df = (
            df.drop_duplicates(
                "timestamp",
                keep="last",
            )
            .sort_values("timestamp")
            .reset_index(drop=True)
        )

        df = closed_candles(df)

        if len(df) >= 80:
            combined[symbol] = df

    return combined, errors


# ---------------------------------------------------
# Historical feature generation
# ---------------------------------------------------

def build_ml_samples(symbol, candles):

    if candles is None or len(candles) < 90:
        return pd.DataFrame(columns=ML_COLUMNS)

    d = indicators(candles.copy())

    rows = []

    horizon = 6

    next_allowed = None

    for i in range(79, len(d) - horizon):

        x = d.iloc[i]

        timestamp = x["timestamp"]

        decision_time = (
            timestamp + pd.Timedelta(minutes=5)
        )

        minutes = (
            decision_time.hour * 60
            + decision_time.minute
        )

        if not 585 <= minutes < 885:
            continue

        if (
            next_allowed is not None
            and decision_time < next_allowed
        ):
            continue

        required = [
            "atr",
            "vwap",
            "rsi",
            "rvol",
            "compression",
            "ema_slope",
            "body",
            "support",
            "resistance",
        ]

        if not np.isfinite(
            x[required].astype(float).to_numpy()
        ).all():
            continue

        atr = float(x["atr"])

        if atr <= 0:
            continue

        spot = float(x["close"])

        if spot <= 0:
            continue

        vwap = float(x["vwap"])

        if spot > vwap and x["ema_slope"] > 0:
            direction = "BULLISH"
            sign = 1
            level = float(x["resistance"])

        elif spot < vwap and x["ema_slope"] < 0:
            direction = "BEARISH"
            sign = -1
            level = float(x["support"])

        else:
            continue

        gap_atr = sign * (spot - level) / atr

        vwap_distance = abs(spot - vwap) / atr

        # Broader research candidates.
        # These are not automatic live entries.

        if not -1.0 <= gap_atr <= 0.50:
            continue

        if vwap_distance > 2.5:
            continue

        if x["compression"] > 3.5:
            continue

        if x["rvol"] < 0.60:
            continue

        if float(x["volume"]) <= 0:
            continue

        recent = d.iloc[i-5:i+1]

        if not (
            recent["timestamp"]
            .diff()
            .dropna()
            .eq(pd.Timedelta(minutes=5))
            .all()
        ):
            continue

        future = d.iloc[i+1:i+1+horizon]

        if len(future) != horizon:
            continue

        expected = pd.date_range(
            start=decision_time,
            periods=horizon,
            freq="5min",
        )

        if not pd.DatetimeIndex(
            future["timestamp"]
        ).equals(expected):
            continue

        if not (
            future["timestamp"].dt.date
            == decision_time.date()
        ).all():
            continue

        # Use next candle open, not the signal candle close.

        entry = float(future.iloc[0]["open"])

        stop = entry - sign * atr

        target = entry + sign * 1.5 * atr

        if min(entry, stop, target) <= 0:
            continue

        label = 0

        outcome = "TIMEOUT"

        outcome_time = (
            future.iloc[-1]["timestamp"]
            + pd.Timedelta(minutes=5)
        )

        mfe = 0.0
        mae = 0.0

        ambiguous = False

        for _, bar in future.iterrows():

            high = float(bar["high"])
            low = float(bar["low"])

            outcome_time = (
                bar["timestamp"]
                + pd.Timedelta(minutes=5)
            )

            if sign == 1:

                target_hit = high >= target
                stop_hit = low <= stop

                favorable = high - entry
                adverse = entry - low

            else:

                target_hit = low <= target
                stop_hit = high >= stop

                favorable = entry - low
                adverse = high - entry

            mfe = max(mfe, favorable / atr)
            mae = max(mae, adverse / atr)

            if target_hit and stop_hit:

                ambiguous = True
                break

            if stop_hit:

                outcome = "SL_FIRST"
                label = 0
                break

            if target_hit:

                outcome = "TARGET_FIRST"
                label = 1
                break

        # Same-bar TP/SL order cannot be established.
        # Do not invent an outcome.

        if ambiguous:
            next_allowed = (
                decision_time
                + pd.Timedelta(minutes=30)
            )
            continue

        rows.append({

            "symbol": symbol,

            "timestamp": decision_time,

            "outcome_time": outcome_time,

            "direction": direction,

            "entry": round(entry, 4),

            "stoploss": round(stop, 4),

            "target1": round(target, 4),

            "atr": round(atr, 5),

            "rsi": round(float(x["rsi"]), 4),

            "rvol": round(float(x["rvol"]), 4),

            "compression": round(
                float(x["compression"]), 4
            ),

            "gap_atr": round(gap_atr, 4),

            "vwap_distance": round(
                vwap_distance, 4
            ),

            "ema_slope": round(
                float(x["ema_slope"]), 5
            ),

            "body": round(float(x["body"]), 4),

            "target_first": label,

            "outcome": outcome,

            "mfe_atr": round(mfe, 4),

            "mae_atr": round(mae, 4),

            "label_type": "SPOT_30MIN_1.5ATR_1ATR",

        })

        # Prevent overlapping observations per stock.

        next_allowed = (
            decision_time + pd.Timedelta(minutes=30)
        )

    return pd.DataFrame(
        rows,
        columns=ML_COLUMNS,
    )


# ---------------------------------------------------
# Historical V7 scanner replay
# ---------------------------------------------------

def replay_last_session(history):

    records = []

    for symbol, df in history.items():

        if df.empty or len(df) < 80:
            continue

        daily = df["timestamp"].dt.date

        available_days = sorted(daily.unique())

        if not available_days:
            continue

        last_day = available_days[-1]

        day_rows = df.index[
            daily == last_day
        ]

        for i in day_rows:

            if i < 79:
                continue

            t = (
                df.iloc[i]["timestamp"]
                + pd.Timedelta(minutes=5)
            )

            minute = t.hour * 60 + t.minute

            if not 585 <= minute < 885:
                continue

            # Replay selected historical snapshots
            # at 15-minute intervals.

            if t.minute % 15 != 0:
                continue

            history_slice = df.iloc[
                max(0, i - 149):i + 1
            ].copy()

            setup = detect(
                history_slice,
                now=t,
            )

            if setup:

                records.append({
                    "symbol": symbol,
                    "historical_time": str(t),
                    "direction": setup["direction"],
                    "technical_score": setup["score"],
                    "historical_status": setup["status"],
                    "spot": setup["spot"],
                    "trigger": setup["trigger"],
                    "rsi": setup["rsi"],
                    "rvol": setup["rvol"],
                    "compression": setup["compression"],
                    "mtf": setup["mtf_15m"],
                    "mode": "HISTORICAL_REPLAY_ONLY",
                })

    result = pd.DataFrame(records)

    if not result.empty:

        result = result.sort_values(
            ["historical_time", "technical_score"],
            ascending=[False, False],
        )

    return result


# ---------------------------------------------------
# Automatic Old Strategy Audit UI
# ---------------------------------------------------

def render_auto_audit():

    st.subheader("📊 Automatic Old Strategy Audit")

    if st.button(
        "🔄 Refresh historical GitHub records",
        key="refresh_old_strategy_v71",
    ):
        load_public_csv.clear()

    df, source = load_public_csv(
        "signals_log.csv"
    )

    if df.empty:

        st.warning(
            "Historical signals CSV unavailable."
        )

        return

    st.success(
        f"{len(df)} historical records loaded "
        f"automatically from {source}."
    )

    try:

        audited = audit_signals(df)

        stats = report(df)

        c1, c2, c3, c4 = st.columns(4)

        c1.metric(
            "Total records",
            stats["Total records"],
        )

        c2.metric(
            "Duplicate candidates",
            stats["Duplicate candidates"],
        )

        c3.metric(
            "Risk exceeded",
            stats["Risk exceeded"],
        )

        c4.metric(
            "Eligible for review",
            stats["Eligible for further review"],
        )

        valid = audited[
            audited["eligible_for_review"]
        ].copy()

        if not valid.empty:

            a, b, c = st.columns(3)

            a.metric(
                "Review win rate",
                f"{(valid['pnl'] > 0).mean() * 100:.1f}%",
            )

            b.metric(
                "Review P&L",
                f"₹{valid['pnl'].sum():,.2f}",
            )

            c.metric(
                "Average P&L",
                f"₹{valid['pnl'].mean():,.2f}",
            )

            summary = (
                valid.groupby("symbol")
                .agg(
                    trades=("symbol", "size"),
                    total_pnl=("pnl", "sum"),
                    average_pnl=("pnl", "mean"),
                    win_rate=(
                        "pnl",
                        lambda x: (x > 0).mean() * 100,
                    ),
                )
                .reset_index()
                .round(2)
                .sort_values(
                    "total_pnl",
                    ascending=False,
                )
            )

            st.write("### Stock-wise performance")

            st.dataframe(
                summary,
                hide_index=True,
                use_container_width=True,
            )

        else:

            st.warning(
                "No records passed all audit checks."
            )

        with st.expander(
            "View complete historical records",
            expanded=False,
        ):

            st.dataframe(
                audited,
                hide_index=True,
                use_container_width=True,
            )

        col1, col2 = st.columns(2)

        with col1:

            st.download_button(
                "⬇️ Historical Signals CSV",
                data=df.to_csv(
                    index=False
                ).encode("utf-8"),
                file_name="historical_signals.csv",
                mime="text/csv",
                key="old_raw_v71",
            )

        with col2:

            st.download_button(
                "⬇️ Clean Audit Report",
                data=audited.to_csv(
                    index=False
                ).encode("utf-8"),
                file_name="old_strategy_audit.csv",
                mime="text/csv",
                key="old_audit_v71",
            )

        st.caption(
            "Historical paper records only. "
            "Audit eligibility does not establish "
            "correct fills or verified trading outcomes."
        )

    except Exception as exc:

        st.error(f"Audit error: {exc}")


# ---------------------------------------------------
# Automatic historical ML UI
# ---------------------------------------------------

def render_auto_ml(token):

    st.subheader(
        "🧠 Automatic Historical Data & ML Validation"
    )

    st.info(
        "Available during market hours, after market "
        "close and weekends. No manual CSV required."
    )

    universe, source = load_public_csv(
        "universe_cache.csv"
    )

    if universe.empty:

        st.error("Stock universe could not be loaded.")
        return

    universe = universe.dropna(
        subset=["symbol", "scrip_code"]
    ).drop_duplicates("symbol")

    symbols = sorted(
        universe["symbol"].astype(str).tolist()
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
        "MARUTI",
        "TATASTEEL",
        "HINDALCO",
        "BAJFINANCE",
        "KOTAKBANK",
        "ONGC",
        "COALINDIA",
        "SUNPHARMA",
        "ADANIPORTS",
        "NTPC",
    ]

    defaults = [
        x for x in preferred
        if x in symbols
    ]

    if not defaults:
        defaults = symbols[:10]

    st.caption(
        f"Universe: {len(symbols)} stocks | "
        f"Source: {source}"
    )

    days = st.selectbox(
        "Historical calendar days",
        options=[60, 90, 120, 180, 365],
        index=1,
        key="research_days_v71",
    )

    selected = st.multiselect(
        "Select stocks for historical research",
        options=symbols,
        default=defaults,
        key="research_symbols_v71",
    )

    use_all = st.checkbox(
        "Use complete F&O universe (slower)",
        value=False,
        key="research_all_v71",
    )

    if use_all:
        selected = symbols

    generate = st.button(
        "🚀 Generate Real Historical ML Dataset",
        type="primary",
        use_container_width=True,
        key="generate_dataset_v71",
    )

    if generate:

        if not token.strip():

            st.error(
                "Please enter your INDstocks token "
                "in the sidebar."
            )

            return

        if not selected:

            st.warning("Select at least one stock.")

            return

        try:

            api = Market(token.strip())

            stocks = universe[
                universe["symbol"].isin(selected)
            ][
                ["symbol", "scrip_code"]
            ].to_dict("records")

            progress = st.progress(0.0)

            with st.spinner(
                "Downloading historical candles..."
            ):

                history, errors = fetch_all_history(
                    api,
                    stocks,
                    days,
                    progress,
                )

            if not history:

                st.error(
                    "No usable historical candles received. "
                    "Check token, access and instrument codes."
                )

                if errors:
                    st.dataframe(
                        pd.DataFrame(errors)
                    )

                return

            samples = []

            total = len(history)

            for number, (
                symbol, candles
            ) in enumerate(history.items(), start=1):

                frame = build_ml_samples(
                    symbol,
                    candles,
                )

                if not frame.empty:
                    samples.append(frame)

                progress.progress(
                    number / total,
                    text=(
                        f"Generating ML features: "
                        f"{number}/{total}"
                    ),
                )

            st.session_state["research_errors_v71"] = errors

            st.session_state["research_history_v71"] = history

            if not samples:

                st.warning(
                    "Historical data received, "
                    "but no valid research samples found."
                )

                st.session_state.pop(
                    "research_samples_v71",
                    None,
                )

                return

            dataset = pd.concat(
                samples,
                ignore_index=True,
            )

            dataset = (
                dataset.drop_duplicates(
                    [
                        "symbol",
                        "timestamp",
                        "direction",
                    ],
                    keep="last",
                )
                .sort_values("timestamp")
                .reset_index(drop=True)
            )

            st.session_state[
                "research_samples_v71"
            ] = dataset

            st.session_state[
                "research_generated_v71"
            ] = datetime.now(IST).isoformat()

            st.session_state.pop(
                "research_replay_v71",
                None,
            )

            st.success(
                f"Generated {len(dataset):,} "
                f"historical observations from "
                f"{len(history)} stocks."
            )

        except Exception as exc:

            st.error(
                f"Historical generation failed: "
                f"{type(exc).__name__}: {exc}"
            )

    dataset = st.session_state.get(
        "research_samples_v71"
    )

    if dataset is None or dataset.empty:

        st.info(
            "Click Generate Real Historical ML Dataset "
            "to start research."
        )

        return

    sessions = (
        pd.to_datetime(dataset["timestamp"])
        .dt.date.nunique()
    )

    a, b, c, d = st.columns(4)

    a.metric(
        "ML observations",
        f"{len(dataset):,}",
    )

    b.metric(
        "Trading sessions",
        sessions,
    )

    c.metric(
        "Stocks",
        dataset["symbol"].nunique(),
    )

    d.metric(
        "Historical target-first rate",
        f"{dataset['target_first'].mean()*100:.2f}%",
    )

    st.caption(
        "These are historical underlying-stock outcomes, "
        "not option profitability or live AI accuracy."
    )

    st.write("### Historical outcome distribution")

    distribution = (
        dataset["outcome"]
        .value_counts()
        .rename_axis("Outcome")
        .reset_index(name="Count")
    )

    st.dataframe(
        distribution,
        hide_index=True,
        use_container_width=True,
    )

    st.write("### Walk-Forward ML Validation")

    try:

        result = validate(dataset)

        status = result.get("status", "")

        if status == "INSUFFICIENT_DATA":

            st.warning(
                "Insufficient data. Increase history "
                "or select more stocks."
            )

            st.json(result)

        elif status == "RESEARCH_ONLY":

            col1, col2, col3 = st.columns(3)

            col1.metric(
                "ROC AUC",
                result["roc_auc"],
            )

            col2.metric(
                "Model Brier score",
                result["brier_score"],
            )

            col3.metric(
                "Baseline Brier score",
                result["baseline_brier"],
            )

            if (
                result["brier_score"]
                < result["baseline_brier"]
                and result["roc_auc"] > 0.5
            ):

                st.success(
                    "Model performed better than its "
                    "historical baseline on these metrics. "
                    "Further independent testing required."
                )

            else:

                st.warning(
                    "No demonstrated improvement over "
                    "baseline. Do not deploy this model."
                )

            st.json(result)

        else:

            st.warning(
                "Walk-forward validation unavailable."
            )

            st.json(result)

    except Exception as exc:

        st.error(
            f"ML validation failed: {exc}"
        )

    st.write("### Stock-wise research statistics")

    stock_stats = (
        dataset.groupby("symbol")
        .agg(
            observations=("symbol", "size"),
            target_first_rate=(
                "target_first",
                "mean",
            ),
            average_mfe_atr=("mfe_atr", "mean"),
            average_mae_atr=("mae_atr", "mean"),
        )
        .reset_index()
    )

    stock_stats["target_first_rate"] *= 100

    stock_stats = (
        stock_stats.round(3)
        .sort_values(
            "target_first_rate",
            ascending=False,
        )
    )

    st.dataframe(
        stock_stats,
        hide_index=True,
        use_container_width=True,
    )

    st.download_button(
        "⬇️ Download Walk-Forward ML CSV",
        data=dataset.to_csv(
            index=False
        ).encode("utf-8"),
        file_name="walk_forward_ml_samples.csv",
        mime="text/csv",
        use_container_width=True,
        key="download_ml_v71",
    )

    with st.expander(
        "View historical labelled observations"
    ):

        st.dataframe(
            dataset.tail(500),
            hide_index=True,
            use_container_width=True,
        )

    errors = st.session_state.get(
        "research_errors_v71", []
    )

    if errors:

        with st.expander(
            f"Historical download errors: {len(errors)}"
        ):

            st.dataframe(
                pd.DataFrame(errors),
                hide_index=True,
            )


# ---------------------------------------------------
# After-market historical replay UI
# ---------------------------------------------------

def render_historical_replay():

    st.subheader(
        "🌙 After-Market Historical Signal Replay"
    )

    st.caption(
        "Historical opportunities only. "
        "Not current buy or sell recommendations."
    )

    history = st.session_state.get(
        "research_history_v71"
    )

    if not history:

        st.info(
            "First generate historical candles "
            "in the ML Validation tab."
        )

        return

    if st.button(
        "🔍 Replay Latest Available Trading Session",
        key="replay_session_v71",
        type="primary",
    ):

        with st.spinner(
            "Replaying historical scanner decisions..."
        ):

            replay = replay_last_session(history)

            st.session_state[
                "research_replay_v71"
            ] = replay

    replay = st.session_state.get(
        "research_replay_v71"
    )

    if replay is None:
        return

    if replay.empty:

        st.warning(
            "No setup passed the V7 filters "
            "at the sampled historical times."
        )

        return

    watch = replay[
        replay["historical_status"] == "WATCH"
    ]

    triggers = replay[
        replay["historical_status"] == "PAPER_TRIGGER"
    ]

    a, b, c = st.columns(3)

    a.metric(
        "Historical setups",
        len(replay),
    )

    b.metric(
        "Historical watches",
        len(watch),
    )

    c.metric(
        "Historical triggers",
        len(triggers),
    )

    st.dataframe(
        replay,
        hide_index=True,
        use_container_width=True,
    )

    st.download_button(
        "⬇️ Download Historical Replay CSV",
        data=replay.to_csv(
            index=False
        ).encode("utf-8"),
        file_name="historical_replay.csv",
        mime="text/csv",
        key="download_replay_v71",
    )
