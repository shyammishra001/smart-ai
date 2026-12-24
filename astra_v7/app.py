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
from research import ( render_auto_audit, render_auto_ml, render_historical_replay,)

st.set_page_config(
    page_title="ASTRA AI V7",
    page_icon="📡",
    layout="wide",
)

st.title("📡 ASTRA AI V7.1")

st.caption(
    "Live Scanner | Historical Replay | "
    "Automatic ML Dataset | Walk-Forward Validation"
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

    st.info(
        "Weekend research mode active. "
        "Use historical replay and ML validation."
    )

    st.session_state["after_hours_v71"] = True

   elif not WATCH_START <= now.time() < ENTRY_END:

    st.info(
        "🌙 Live market scanning is currently closed. "
        "Historical Research and ML Validation "
        "are available below."
    )

    st.session_state["after_hours_v71"] = True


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
