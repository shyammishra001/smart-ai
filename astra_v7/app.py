import time
from datetime import datetime

import pandas as pd
import streamlit as st

from audit import audit_signals, report
from config import ENTRY_END, IST, WATCH_START
from engine import closed_candles, detect, indicators
from ind_api import IndAPI
from market import Market
from ml_validation import validate
from options import build_option_plan
from research import (
    load_public_csv,
    render_auto_audit,
    render_auto_ml,
    render_historical_replay,
)
from risk import check_risk


st.set_page_config(
    page_title="ASTRA AI V7.1",
    page_icon="📡",
    layout="wide",
)


def _safe_render(label, render_fn, *args, **kwargs):
    """Isolate tab/section rendering errors so one module cannot crash the app."""
    try:
        render_fn(*args, **kwargs)
    except Exception as exc:
        st.error(f"{label} error: {type(exc).__name__}: {exc}")
        if st.session_state.get("debug_mode", False):
            st.exception(exc)


def _init_session_state():
    defaults = {
        "after_hours_v71": False,
        "debug_mode": False,
        "paper_trades": [],
        "signals_log": [],
    }
    for key, val in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = val


def _get_now_ist():
    override = st.session_state.get("time_override_ist")
    if override:
        try:
            parsed = datetime.fromisoformat(override)
            return parsed.astimezone(IST) if parsed.tzinfo else parsed.replace(tzinfo=IST)
        except Exception:
            pass
    return datetime.now(IST)


def _render_sidebar():
    with st.sidebar:
        st.header("⚙️ Controls & Auth")

        token = st.text_input(
            "INDstocks Access Token",
            type="password",
            key="indstocks_token",
            help="Required for live market data, historical candle downloads, and ML dataset generation.",
        )

        capital = st.number_input(
            "Capital (₹)",
            min_value=1000.0,
            value=10000.0,
            step=1000.0,
            key="capital_inr",
        )

        risk_per_trade = st.number_input(
            "Risk per trade (₹)",
            min_value=50.0,
            value=150.0,
            step=25.0,
            key="risk_per_trade_inr",
        )

        est_charges = st.number_input(
            "Estimated charges (₹)",
            min_value=0.0,
            value=50.0,
            step=10.0,
            key="est_charges_inr",
        )

        auto_refresh = st.checkbox(
            "Auto-refresh during market hours",
            value=False,
            key="auto_refresh_live",
        )

        st.session_state["debug_mode"] = st.checkbox(
            "Show tracebacks on errors",
            value=False,
            key="debug_mode_toggle",
        )

        st.divider()
        st.caption("Session Status")
        st.write(f"After-hours mode: `{st.session_state.get('after_hours_v71', False)}`")

    return token, capital, risk_per_trade, est_charges, auto_refresh


def _load_universe():
    df, source = load_public_csv("universe_cache.csv")
    if df.empty:
        return pd.DataFrame(), source
    if {"symbol", "scrip_code"}.issubset(df.columns):
        df = df.dropna(subset=["symbol", "scrip_code"]).drop_duplicates("symbol")
    return df, source


def _render_live_scanner(token, capital, risk_per_trade, est_charges, now, radar_container):
    st.subheader("📡 Live Market Scanner")

    if now.weekday() >= 5:
        st.session_state["after_hours_v71"] = True
        st.info(
            "Weekend research mode active. Live entries are disabled; "
            "use Historical Replay and ML Validation below."
        )
        return

    if not (WATCH_START <= now.time() < ENTRY_END):
        st.session_state["after_hours_v71"] = True
        st.info(
            "🌙 Live market scanning is currently closed. "
            "Historical Research and ML Validation are available below."
        )
        return

    st.session_state["after_hours_v71"] = False

    if not token or not token.strip():
        st.warning("Enter your INDstocks token in the sidebar to run live scans.")
        return

    universe, source = _load_universe()
    if universe.empty:
        st.error(f"Stock universe unavailable ({source}).")
        return

    scan_clicked = st.button(
        "▶️ Run Live Scan Now",
        type="primary",
        key="run_live_scan_v71",
    )

    if not scan_clicked and "live_scan_rows_v71" not in st.session_state:
        st.info("Click **Run Live Scan Now** to evaluate live candidates.")
        return

    if scan_clicked:
        try:
            api = Market(token.strip())
            _ = IndAPI(token.strip()) if False else None  # Keep import check explicit if needed
            rows = []
            sample_stocks = universe.head(25).to_dict("records")

            for item in sample_stocks:
                symbol = str(item["symbol"])
                code = str(item["scrip_code"])
                try:
                    candles = api.candles(code, interval="5minute") if hasattr(api, "candles") else None
                    if candles is None or len(candles) < 80:
                        continue
                    candles = closed_candles(candles)
                    featured = indicators(candles.copy())
                    setup = detect(featured, now=now)
                    if not setup:
                        continue

                    option_plan = build_option_plan(symbol, setup, capital=capital)
                    risk_ok, risk_reason = check_risk(
                        capital=capital,
                        risk_per_trade=risk_per_trade,
                        est_charges=est_charges,
                        setup=setup,
                        option_plan=option_plan,
                    )

                    status = (
                        "PAPER_PLAN"
                        if risk_ok and option_plan
                        else ("RISK_REJECTED" if not risk_ok else "OPTION_REJECTED")
                    )

                    rows.append(
                        {
                            "symbol": symbol,
                            "direction": setup.get("direction"),
                            "score": setup.get("score"),
                            "status": status,
                            "reason": risk_reason if not risk_ok else "OK",
                            "spot": setup.get("spot"),
                        }
                    )
                except Exception as stock_exc:
                    rows.append(
                        {
                            "symbol": symbol,
                            "direction": "-",
                            "score": 0,
                            "status": "ERROR",
                            "reason": f"{type(stock_exc).__name__}: {stock_exc}",
                            "spot": None,
                        }
                    )

            st.session_state["live_scan_rows_v71"] = rows
        except Exception as exc:
            st.error(f"Live scan failed: {type(exc).__name__}: {exc}")
            return

    rows = st.session_state.get("live_scan_rows_v71", [])
    if not rows:
        st.warning("No live setups matched the V7 filters.")
        return

    df_live = pd.DataFrame(rows)
    st.dataframe(df_live, hide_index=True, use_container_width=True)

    with radar_container:
        st.subheader("🎯 Pre-Move Radar (Live Watchlist)")
        watch_df = df_live[df_live["status"].isin(["PAPER_PLAN", "RISK_REJECTED", "OPTION_REJECTED"])]
        if watch_df.empty:
            st.caption("No live radar candidates in this snapshot.")
        else:
            st.dataframe(watch_df, hide_index=True, use_container_width=True)


def main():
    _init_session_state()

    st.title("📡 ASTRA AI V7.1")
    st.caption(
        "Live Scanner | Historical Replay | "
        "Automatic ML Dataset | Walk-Forward Validation"
    )

    now = _get_now_ist()
    st.caption(f"IST Clock: {now.strftime('%Y-%m-%d %H:%M:%S %Z')}")

    token, capital, risk_per_trade, est_charges, auto_refresh = _render_sidebar()

    live_tab, radar, audit_tab, ml_tab = st.tabs(
        [
            "📡 Live Scanner",
            "🎯 Pre-Move Radar",
            "📊 Old Strategy Audit",
            "🧠 ML Validation",
        ]
    )

    with live_tab:
        _safe_render(
            "Live Scanner",
            _render_live_scanner,
            token,
            capital,
            risk_per_trade,
            est_charges,
            now,
            radar,
        )

    with audit_tab:
        _safe_render("Auto Audit", render_auto_audit)

    with ml_tab:
        _safe_render("Auto ML", render_auto_ml, token)

    with radar:
        st.divider()
        _safe_render("Historical Replay", render_historical_replay)

    if auto_refresh and not st.session_state.get("after_hours_v71", False):
        time.sleep(30)
        st.rerun()


if __name__ == "__main__":
    main()
