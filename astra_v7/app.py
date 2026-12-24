import os
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from background_worker import BackgroundLearningWorker
from ind_api import INDStocksAPI
from learning import train_from_signals
from paper import (
    GitHubCSVStore,
    calculate_pnl_summary,
    close_record_manually,
    refresh_live_pnl,
)
from scanner import (
    build_trade,
    choose_option,
    get_stock_universe,
    scan_stocks,
)

try:
    from research import (
        render_auto_audit,
        render_auto_ml,
        render_historical_replay,
    )

    HAS_RESEARCH_V71 = True
except Exception:
    HAS_RESEARCH_V71 = False

IST = ZoneInfo("Asia/Kolkata")

load_dotenv()

st.set_page_config(
    page_title="F&O Paper Scanner",
    page_icon="📊",
    layout="wide",
)


def get_secret(key: str, default: str = "") -> str:
    """Reads secrets silently from Streamlit secrets.toml first, then .env."""
    try:
        if key in st.secrets:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return os.getenv(key, default).strip()


@st.cache_resource
def get_bg_worker(interval_seconds: int) -> BackgroundLearningWorker:
    return BackgroundLearningWorker(interval_seconds=interval_seconds)


def build_store() -> GitHubCSVStore:
    """GitHub credentials strictly come from Streamlit secrets.toml / .env — NEVER shown in UI."""
    return GitHubCSVStore(
        github_token=get_secret("GITHUB_TOKEN", ""),
        github_repo=get_secret("GITHUB_REPO", ""),
        branch=get_secret("GITHUB_BRANCH", "main") or "main",
        signals_path=get_secret("SIGNALS_CSV_PATH", "data/signals_log.csv") or "data/signals_log.csv",
        trades_path=get_secret("TRADES_CSV_PATH", "data/paper_trades.csv") or "data/paper_trades.csv",
    )


@st.cache_data(ttl=90, show_spinner=False)
def cached_initial_load(_store: GitHubCSVStore):
    """Loads all saved GitHub data once per 90s so dashboard opens instantly."""
    signals_df, sig_msg = _store.load_signals()
    trades_df, trd_msg = _store.load_trades()
    last_scan = _store.load_last_scan()
    learning_model = _store.load_learning_model()
    return signals_df, sig_msg, trades_df, trd_msg, last_scan, learning_model


def is_market_open_ist(now_ist: datetime) -> bool:
    if now_ist.weekday() >= 5:
        return False
    mins = now_ist.hour * 60 + now_ist.minute
    return (9 * 60 + 15) <= mins <= (15 * 60 + 30)


# Session State Initialization
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "ind_token" not in st.session_state:
    st.session_state.ind_token = ""
if "last_recommendations" not in st.session_state:
    st.session_state.last_recommendations = None
if "last_scanned_at" not in st.session_state:
    st.session_state.last_scanned_at = ""
if "scan_stats" not in st.session_state:
    st.session_state.scan_stats = None
if "after_hours_v71" not in st.session_state:
    st.session_state.after_hours_v71 = False


def render_login_page():
    st.title("🔐 Login — NSE F&O Paper Scanner")
    st.info("Bas apna INDmoney / INDstocks Access Token daalein aur seedha Dashboard kholein.")

    with st.form("indmoney_login_form"):
        token_input = st.text_input(
            "INDmoney / INDstocks Access Token",
            value="",
            type="password",
            placeholder="Paste your INDmoney / INDstocks token here",
        )

        skip_verify = st.checkbox(
            "After-hours / Fast open (Skip live token check)",
            value=False,
        )

        submitted = st.form_submit_button(
            "🚀 Login & Open Dashboard",
            type="primary",
            use_container_width=True,
        )

    if submitted:
        cleaned_token = token_input.strip()
        if not cleaned_token:
            st.error("Please apna INDmoney / INDstocks token enter karein.")
            return

        if not skip_verify:
            with st.spinner("INDmoney token verify ho raha hai..."):
                api = INDStocksAPI(cleaned_token)
                ok, msg = api.verify_token()
            if not ok:
                st.error(f"Login failed: {msg}")
                st.caption("Market band hone par 'After-hours / Fast open' tick karke login karein.")
                return

        st.session_state.ind_token = cleaned_token
        st.session_state.logged_in = True
        st.rerun()


if not st.session_state.logged_in:
    render_login_page()
    st.stop()


# ---------------- DASHBOARD (After Login) ----------------
store = build_store()
bg_interval = int(get_secret("BG_REFRESH_SECONDS", "180") or "180")
bg_worker = get_bg_worker(bg_interval)
bg_worker.configure_and_start(st.session_state.ind_token, store)

signals_df, sig_status, trades_df, trd_status, saved_scan, learning_model = cached_initial_load(store)

# Load previous saved scan immediately on open (zero waiting!)
if st.session_state.last_recommendations is None:
    st.session_state.last_recommendations = saved_scan.get("recommendations", [])
    st.session_state.last_scanned_at = saved_scan.get("scanned_at", "")

default_capital = float(get_secret("CAPITAL", "10000") or "10000")
default_risk = float(get_secret("RISK_PER_TRADE", "150") or "150")
max_workers = int(get_secret("MAX_WORKERS", "8") or "8")
top_n = int(get_secret("MAX_TOP_RESULTS", "5") or "5")

now_ist = datetime.now(IST)
market_open = is_market_open_ist(now_ist)
st.session_state.after_hours_v71 = not market_open

st.title("📊 NSE F&O Top 5 Paper Scanner (V7.1)")
st.caption("Fast Incremental Cache + Background Auto-Learning Engine | Paper Research Only")

with st.sidebar:
    st.header("Settings")
    capital = st.number_input("Capital (₹)", min_value=1000.0, value=default_capital, step=1000.0)
    risk_per_trade = st.number_input("Risk / Trade (₹)", min_value=50.0, value=default_risk, step=50.0)

    st.success("INDmoney Token: Active")
    if store.github_enabled:
        st.success("GitHub Auto-Sync: Connected")
    else:
        st.warning("GitHub Secrets not found (Local CSV mode)")

    bg_info = bg_worker.get_status()
    st.info(
        f"🧠 Background AI Learner: {'Active' if bg_info['running'] else 'Idle'}\n\n"
        f"Cycles: {bg_info['cycles']} | Learned: {learning_model.get('samples_learned', 0)} trades"
    )

    scan_button = st.button(
        "⚡ Fast Incremental Scan",
        type="primary",
        use_container_width=True,
    )

    force_full_refresh = st.checkbox("Force fresh universe download", value=False)

    if st.button("🚪 Logout", use_container_width=True):
        st.session_state.logged_in = False
        st.session_state.ind_token = ""
        st.session_state.last_recommendations = None
        st.rerun()


def show_trade(trade, rank):
    st.subheader(f"#{rank} {trade['symbol']} — {trade['direction']}")

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("AI Score", f"{trade.get('score', 0)}/100")
    c2.metric("Est. Accuracy", f"{trade.get('est_accuracy', 50)}%")
    c3.metric("Option", trade.get("option_type", "-"))
    c4.metric("Entry", f"₹{float(trade['entry']):.2f}")
    c5.metric("R:R", f"1:{float(trade['risk_reward']):.2f}")

    data = {
        "Contract": trade.get("trading_symbol"),
        "Expiry": trade.get("expiry"),
        "Option type": trade.get("option_type"),
        "Strike": trade.get("strike"),
        "15m Trend": trade.get("mtf_15m", "-"),
        "ADX": trade.get("adx", "-"),
        "Entry": trade.get("entry"),
        "Stop-loss": trade.get("stoploss"),
        "Target 1": trade.get("target1"),
        "Target 2": trade.get("target2"),
        "Quantity": trade.get("quantity"),
        "Maximum loss": trade.get("max_loss"),
        "Target 1 profit": trade.get("target1_profit"),
        "IV": trade.get("iv"),
        "Delta": trade.get("delta"),
    }

    st.dataframe(
        pd.DataFrame(list(data.items()), columns=["Field", "Value"]),
        hide_index=True,
        use_container_width=True,
    )

    reasons = trade.get("reasons", [])
    if reasons:
        st.write("**Reasons:** " + " • ".join(reasons))

    if st.button(
        f"Save paper trade: {trade['symbol']} {trade['option_type']}",
        key=f"save_{rank}_{trade['symbol']}_{trade.get('strike')}",
    ):
        ok, msg = store.save_trade(trade)
        cached_initial_load.clear()
        if ok:
            st.success(f"Paper trade saved! ({msg})")
        else:
            st.warning(msg)


tab_names = [
    "⚡ Live Scanner",
    "📈 Signals CSV & P&L",
    "📒 Paper Trade Journal",
    "🧠 AI Learning & Accuracy",
]
if HAS_RESEARCH_V71:
    tab_names.extend(["📊 Auto Audit (V7.1)", "🔬 Auto ML (V7.1)", "🌙 Replay (V7.1)"])

tabs = st.tabs(tab_names)
tab_scan, tab_signals, tab_journal, tab_ai = tabs[:4]


with tab_scan:
    if now_ist.weekday() >= 5:
        st.info("Weekend research mode active. Live entries are disabled; cached scan & historical tabs are available.")
    elif not market_open:
        st.info("🌙 Live market scanning is currently closed. Cached scan, Signals CSV, and Research tabs are available.")

    if scan_button:
        api = INDStocksAPI(st.session_state.ind_token)

        try:
            with st.status("1/3 Universe aur purana data cache load ho raha hai...", expanded=True):
                universe = pd.DataFrame() if force_full_refresh else store.load_universe_cache()
                if universe.empty:
                    fno_df = api.instruments("fno")
                    equity_df = api.instruments("equity")
                    universe = get_stock_universe(fno_df, equity_df)
                    store.save_universe_cache(universe)
                    st.write(f"Fresh F&O universe downloaded & cached: {len(universe)} stocks")
                else:
                    st.write(f"⚡ Cached F&O universe loaded instantly: {len(universe)} stocks")

                candles_cache = store.load_candles_cache()
                st.write(f"📦 Purane candles cache mein mile: {len(candles_cache)} stocks")

            if universe.empty:
                st.error("F&O universe khali mila.")
                st.stop()

            with st.status(f"2/3 Sirf aaj ke / naye candles download & scan ({len(universe)} stocks)...", expanded=True):
                setups, errors, updated_cache, stats = scan_stocks(
                    api,
                    universe,
                    candles_cache=candles_cache,
                    learning_model=learning_model,
                    max_workers=max_workers,
                )
                st.session_state.scan_stats = stats
                st.write(
                    f"⚡ Cache hits (0 API call): {stats['cache_hits']} | "
                    f"Incremental updates: {stats['api_calls']} | "
                    f"Strong setups: {len(setups)}"
                )

                store.save_candles_cache(updated_cache)

            if setups.empty:
                st.warning("Abhi koi high-accuracy setup nahi mila. Forced trade na lein.")
            else:
                recommendations = []
                with st.status("3/3 Option chain (Delta >= 0.30 & liquidity filter) check ho rahi hai..."):
                    for _, setup in setups.head(25).iterrows():
                        option = choose_option(api, setup.to_dict())
                        if not option:
                            continue

                        trade = build_trade(
                            setup.to_dict(),
                            option,
                            capital=capital,
                            risk_per_trade=risk_per_trade,
                        )
                        if trade:
                            recommendations.append(trade)

                        if len(recommendations) >= top_n:
                            break

                if not recommendations:
                    st.warning("Technical setups mile, par Delta/Spread filter pass nahi hua.")
                else:
                    st.session_state.last_recommendations = recommendations
                    saved_ok, save_msg = store.save_signals_batch(recommendations)
                    store.save_last_scan(recommendations)
                    cached_initial_load.clear()

                    st.success(f"Top {len(recommendations)} high-accuracy setups taiyar hain!")
                    if saved_ok:
                        st.info(f"✅ Signals + Cache GitHub par sync ho gaye ({save_msg})")
                    else:
                        st.warning(save_msg)

        except Exception as exc:
            st.error(f"Scan failed: {exc}")

    if st.session_state.last_scanned_at:
        st.caption(f"Last saved scan: {st.session_state.last_scanned_at} (Turant load hua cache se)")

    if st.session_state.last_recommendations:
        for i, trade in enumerate(st.session_state.last_recommendations, start=1):
            show_trade(trade, i)
    elif not scan_button:
        st.info("Sidebar se '⚡ Fast Incremental Scan' click karein.")


with tab_signals:
    st.subheader("📈 Live Signals Log (Entry, SL, TP) & P&L Analysis")
    st.caption(f"Storage status: {sig_status}")

    summary = calculate_pnl_summary(signals_df)
    m1, m2, m3, m4, m5, m6 = st.columns(6)
    m1.metric("Total Signals", summary["total"])
    m2.metric("Open", summary["open_count"])
    m3.metric("Wins (TP)", summary["wins"])
    m4.metric("Losses (SL)", summary["losses"])
    m5.metric("Win Rate", f"{summary['win_rate']}%")
    m6.metric("Net P&L", f"₹{summary['total_pnl']:,.2f}")

    col_btn1, col_btn2 = st.columns([1, 1])
    with col_btn1:
        if st.button("🔄 Update Live LTP & Retrain AI", use_container_width=True):
            try:
                api = INDStocksAPI(st.session_state.ind_token)
                updated_df, count = refresh_live_pnl(api, signals_df)
                if count > 0:
                    ok, msg = store.save_signals_df(updated_df, "Refresh live LTP & P&L")
                    new_model = train_from_signals(updated_df)
                    store.save_learning_model(new_model)
                    cached_initial_load.clear()
                    st.success(f"{count} signals update + AI model retrain ho gaya! ({msg})")
                    st.rerun()
                else:
                    st.info("Koi open signal update nahi hua.")
            except Exception as exc:
                st.error(f"Live LTP refresh failed: {exc}")

    with col_btn2:
        if not signals_df.empty:
            st.download_button(
                "⬇️ Download Signals CSV",
                data=signals_df.to_csv(index=False).encode("utf-8"),
                file_name="signals_log.csv",
                mime="text/csv",
                use_container_width=True,
            )

    if signals_df.empty:
        st.info("Abhi koi signal CSV mein save nahi hai.")
    else:
        st.dataframe(signals_df, hide_index=True, use_container_width=True)

        open_signals = signals_df[signals_df["status"].astype(str).str.upper() == "OPEN"]
        if not open_signals.empty:
            with st.expander("✏️ Manual Close Signal (Exit Price set karke P&L & AI update karein)"):
                selected_sig = st.selectbox(
                    "Signal select karein",
                    options=open_signals["signal_id"].tolist(),
                    format_func=lambda sid: (
                        f"{sid} — "
                        f"{open_signals.loc[open_signals['signal_id'] == sid, 'symbol'].values[0]} "
                        f"({open_signals.loc[open_signals['signal_id'] == sid, 'option_symbol'].values[0]})"
                    ),
                )
                row_sel = open_signals[open_signals["signal_id"] == selected_sig].iloc[0]
                exit_px = st.number_input(
                    "Exit Price (₹)",
                    min_value=0.05,
                    value=float(row_sel["live_ltp"] or row_sel["entry"] or 1.0),
                    step=0.5,
                    key="sig_exit_px",
                )
                exit_rsn = st.selectbox(
                    "Exit Reason",
                    ["TP1_HIT", "TP2_HIT", "SL_HIT", "MANUAL_EXIT"],
                    key="sig_exit_rsn",
                )
                if st.button("Save Signal Exit & Retrain AI", type="primary"):
                    updated_df, changed = close_record_manually(
                        signals_df, "signal_id", selected_sig, exit_px, exit_rsn
                    )
                    if changed:
                        ok, msg = store.save_signals_df(updated_df, f"Close signal {selected_sig} ({exit_rsn})")
                        new_model = train_from_signals(updated_df)
                        store.save_learning_model(new_model)
                        cached_initial_load.clear()
                        st.success(f"Signal closed & AI updated! ({msg})")
                        st.rerun()


with tab_journal:
    st.subheader("📒 Paper Trade Journal (GitHub CSV)")
    st.caption(f"Storage status: {trd_status}")

    t_summary = calculate_pnl_summary(trades_df)
    t1, t2, t3, t4 = st.columns(4)
    t1.metric("Saved Trades", t_summary["total"])
    t2.metric("Open", t_summary["open_count"])
    t3.metric("Win Rate", f"{t_summary['win_rate']}%")
    t4.metric("Net P&L", f"₹{t_summary['total_pnl']:,.2f}")

    c_tr1, c_tr2 = st.columns([1, 1])
    with c_tr1:
        if st.button("🔄 Update Live LTP & P&L (Trades)", use_container_width=True):
            try:
                api = INDStocksAPI(st.session_state.ind_token)
                updated_df, count = refresh_live_pnl(api, trades_df)
                if count > 0:
                    ok, msg = store.save_trades_df(updated_df, "Refresh live LTP & P&L for paper trades")
                    cached_initial_load.clear()
                    st.success(f"{count} open trades update ho gaye. ({msg})")
                    st.rerun()
                else:
                    st.info("Koi open paper trade update nahi hua.")
            except Exception as exc:
                st.error(f"Live LTP refresh failed: {exc}")

    with c_tr2:
        if not trades_df.empty:
            st.download_button(
                "⬇️ Download Paper Trades CSV",
                data=trades_df.to_csv(index=False).encode("utf-8"),
                file_name="paper_trades.csv",
                mime="text/csv",
                use_container_width=True,
            )

    if trades_df.empty:
        st.info("Abhi koi paper trade save nahi kiya gaya hai.")
    else:
        st.dataframe(trades_df, hide_index=True, use_container_width=True)

        open_trades = trades_df[trades_df["status"].astype(str).str.upper().isin(["OPEN", "OPEN_PAPER"])]
        if not open_trades.empty:
            with st.expander("✏️ Manual Close Paper Trade"):
                selected_trd = st.selectbox(
                    "Trade select karein",
                    options=open_trades["trade_id"].tolist(),
                    format_func=lambda tid: (
                        f"{tid} — "
                        f"{open_trades.loc[open_trades['trade_id'] == tid, 'symbol'].values[0]} "
                        f"({open_trades.loc[open_trades['trade_id'] == tid, 'option_symbol'].values[0]})"
                    ),
                )
                row_t = open_trades[open_trades["trade_id"] == selected_trd].iloc[0]
                t_exit_px = st.number_input(
                    "Exit Price (₹)",
                    min_value=0.05,
                    value=float(row_t["live_ltp"] or row_t["entry"] or 1.0),
                    step=0.5,
                    key="trd_exit_px",
                )
                t_exit_rsn = st.selectbox(
                    "Exit Reason",
                    ["TP1_HIT", "TP2_HIT", "SL_HIT", "MANUAL_EXIT"],
                    key="trd_exit_rsn",
                )
                if st.button("Save Trade Exit & Update CSV", type="primary"):
                    updated_df, changed = close_record_manually(
                        trades_df, "trade_id", selected_trd, t_exit_px, t_exit_rsn
                    )
                    if changed:
                        ok, msg = store.save_trades_df(updated_df, f"Close trade {selected_trd} ({t_exit_rsn})")
                        cached_initial_load.clear()
                        st.success(f"Trade closed! ({msg})")
                        st.rerun()


with tab_ai:
    st.subheader("🧠 Background Auto-Learning & Accuracy Engine")

    bg_stat = bg_worker.get_status()
    a1, a2, a3, a4 = st.columns(4)
    a1.metric("Learned Closed Signals", learning_model.get("samples_learned", 0))
    a2.metric("Historical Win Rate", f"{learning_model.get('overall_win_rate', 50.0)}%")
    a3.metric("BG Sync Cycles", bg_stat["cycles"])
    a4.metric("Last BG Sync", bg_stat["last_run"])

    st.caption(f"Background status: {bg_stat['last_message']}")

    if st.button("🧠 Run Learning Cycle Now", type="primary"):
        with st.spinner("Signals se learning aur weights update ho rahe hain..."):
            bg_worker.run_once_now()
            cached_initial_load.clear()
        st.success("AI Learning cycle complete!")
        st.rerun()

    f_stats = learning_model.get("factor_stats", {})
    if f_stats:
        st.write("**Adaptive Indicator Weights (Auto-Adjusted from Win/Loss History):**")
        st.dataframe(
            pd.DataFrame.from_dict(f_stats, orient="index").reset_index().rename(columns={"index": "Factor"}),
            hide_index=True,
            use_container_width=True,
        )
    else:
        st.info("Jaise hi signals TP ya SL hit karenge, ye engine automatically indicator weights aur stock accuracy improve karta jayega.")

    s_stats = learning_model.get("symbol_stats", {})
    if s_stats:
        st.write("**Stock-wise Learned Accuracy:**")
        st.dataframe(
            pd.DataFrame.from_dict(s_stats, orient="index").reset_index().rename(columns={"index": "Symbol"}),
            hide_index=True,
            use_container_width=True,
        )

if HAS_RESEARCH_V71:
    tab_audit, tab_ml, tab_replay = tabs[4:]
    with tab_audit:
        render_auto_audit()
    with tab_ml:
        render_auto_ml(st.session_state.ind_token)
    with tab_replay:
        render_historical_replay()
