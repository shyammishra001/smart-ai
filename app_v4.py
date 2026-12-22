import os

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from ind_api import INDStocksAPI
from scanner import (
    get_stock_universe,
    scan_stocks,
    choose_option,
    build_trade,
)
from paper import (
    GitHubCSVStore,
    refresh_live_pnl,
    close_record_manually,
    calculate_pnl_summary,
)

load_dotenv()

st.set_page_config(
    page_title="F&O Paper Scanner",
    page_icon="📊",
    layout="wide",
)


def get_config(key: str, default: str = "") -> str:
    try:
        if key in st.secrets:
            return str(st.secrets[key]).strip()
    except Exception:
        pass
    return os.getenv(key, default).strip()


# Initialize session state
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "ind_token" not in st.session_state:
    st.session_state.ind_token = get_config("INDSTOCKS_TOKEN", "")
if "github_token" not in st.session_state:
    st.session_state.github_token = get_config("GITHUB_TOKEN", "")
if "github_repo" not in st.session_state:
    st.session_state.github_repo = get_config("GITHUB_REPO", "")
if "github_branch" not in st.session_state:
    st.session_state.github_branch = get_config("GITHUB_BRANCH", "main") or "main"
if "last_recommendations" not in st.session_state:
    st.session_state.last_recommendations = []


def render_login_page():
    st.title("🔐 Login — NSE F&O Paper Scanner")
    st.info(
        "Dashboard kholne ke liye apna INDmoney / INDstocks Access Token daalein. "
        "Sabhi signals aur paper trades GitHub CSV file mein store honge."
    )

    with st.form("indmoney_login_form"):
        token_input = st.text_input(
            "INDmoney / INDstocks Access Token",
            value=st.session_state.ind_token,
            type="password",
            placeholder="Paste your INDmoney / INDstocks API token",
        )

        with st.expander("⚙️ GitHub CSV Storage Settings (Optional agar .env / Secrets mein set hai)", expanded=False):
            gh_token_input = st.text_input(
                "GitHub Personal Access Token",
                value=st.session_state.github_token,
                type="password",
                placeholder="ghp_xxxxxxxxxxxx",
            )
            gh_repo_input = st.text_input(
                "GitHub Repository (username/repo)",
                value=st.session_state.github_repo,
                placeholder="username/fno-paper-scanner",
            )
            gh_branch_input = st.text_input(
                "GitHub Branch",
                value=st.session_state.github_branch,
                placeholder="main",
            )

        skip_verify = st.checkbox(
            "Skip live token verification (after-hours / P&L analysis ke liye)",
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
                st.caption("Agar sirf P&L dekhna hai to 'Skip live token verification' tick karein.")
                return

        st.session_state.ind_token = cleaned_token
        st.session_state.github_token = gh_token_input.strip()
        st.session_state.github_repo = gh_repo_input.strip()
        st.session_state.github_branch = gh_branch_input.strip() or "main"
        st.session_state.logged_in = True
        st.rerun()


if not st.session_state.logged_in:
    render_login_page()
    st.stop()


# ---------------- DASHBOARD (After Login) ----------------
store = GitHubCSVStore(
    github_token=st.session_state.github_token,
    github_repo=st.session_state.github_repo,
    branch=st.session_state.github_branch,
    signals_path=get_config("SIGNALS_CSV_PATH", "data/signals_log.csv") or "data/signals_log.csv",
    trades_path=get_config("TRADES_CSV_PATH", "data/paper_trades.csv") or "data/paper_trades.csv",
)

default_capital = float(get_config("CAPITAL", "10000") or "10000")
default_risk = float(get_config("RISK_PER_TRADE", "150") or "150")
max_workers = int(get_config("MAX_WORKERS", "5") or "5")
top_n = int(get_config("MAX_TOP_RESULTS", "5") or "5")

st.title("📊 NSE F&O Top 5 Paper Scanner")
st.warning(
    "यह केवल paper trading/research tool है। "
    "यह guaranteed profit नहीं देता और live order नहीं लगाता।"
)

with st.sidebar:
    st.header("Settings")
    capital = st.number_input("Capital (₹)", min_value=1000.0, value=default_capital, step=1000.0)
    risk_per_trade = st.number_input("Risk / Trade (₹)", min_value=50.0, value=default_risk, step=50.0)
    st.metric("Mode", "PAPER ONLY")

    st.success("INDmoney Token: Active")
    if store.github_enabled:
        st.success(f"GitHub CSV: {store.github_repo}")
    else:
        st.warning("GitHub not set (Local CSV mode)")

    scan_button = st.button(
        "🔍 Scan 200+ F&O Stocks",
        type="primary",
        use_container_width=True,
    )

    if st.button("🚪 Logout", use_container_width=True):
        st.session_state.logged_in = False
        st.session_state.last_recommendations = []
        st.rerun()

    st.caption(
        "Har signal automatically CSV mein Entry, SL aur TP ke sath save hoga."
    )


def show_trade(trade, rank):
    st.subheader(f"#{rank} {trade['symbol']} — {trade['direction']}")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Score", f"{trade['score']}/100")
    c2.metric("Option", trade.get("option_type", "-"))
    c3.metric("Entry", f"₹{trade['entry']:.2f}")
    c4.metric("R:R", f"1:{trade['risk_reward']:.2f}")

    data = {
        "Contract": trade.get("trading_symbol"),
        "Expiry": trade.get("expiry"),
        "Option type": trade.get("option_type"),
        "Strike": trade.get("strike"),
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
        pd.DataFrame(
            list(data.items()),
            columns=["Field", "Value"],
        ),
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
        if ok:
            st.success(f"Paper trade saved! ({msg})")
        else:
            st.warning(msg)


tab_scan, tab_signals, tab_journal = st.tabs([
    "🔍 Live Scanner",
    "📈 Signals CSV & P&L Analysis",
    "📒 Paper Trade Journal",
])


with tab_scan:
    if scan_button:
        api = INDStocksAPI(st.session_state.ind_token)

        try:
            with st.status("Instrument master download हो रहा है...", expanded=True):
                fno_df = api.instruments("fno")
                equity_df = api.instruments("equity")
                universe = get_stock_universe(fno_df, equity_df)
                st.write(f"Eligible F&O underlyings found: {len(universe)}")

            if universe.empty:
                st.error("F&O universe खाली मिला। API instrument columns जाँचें।")
                st.stop()

            with st.status(f"{len(universe)} stocks scan हो रहे हैं...", expanded=True):
                setups, errors = scan_stocks(api, universe, max_workers=max_workers)
                st.write(f"Technical setups found: {len(setups)}")
                st.write(f"Data errors/skips: {len(errors)}")

            if setups.empty:
                st.warning("आज valid setup नहीं मिला। Forced trade न लें।")
                st.session_state.last_recommendations = []
            else:
                recommendations = []
                with st.status("Option chain और strike selection हो रही है..."):
                    for _, setup in setups.head(30).iterrows():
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

                st.session_state.last_recommendations = recommendations

                if not recommendations:
                    st.warning("Technical setups मिले, लेकिन option liquidity/risk filter पास नहीं हुआ।")
                else:
                    # Auto-save EVERY generated signal (Entry, SL, TP1, TP2) to GitHub CSV
                    saved_ok, save_msg = store.save_signals_batch(recommendations)
                    st.success(f"Top {len(recommendations)} valid paper setups तैयार हैं।")
                    if saved_ok:
                        st.info(f"✅ Sabhi {len(recommendations)} signals CSV mein store ho gaye: {save_msg}")
                    else:
                        st.warning(save_msg)

        except Exception as exc:
            st.error(f"Scan failed: {exc}")
            st.info(
                "Token expiry, API rate limit, market closed या instrument format "
                "की वजह हो सकती है।"
            )

    if st.session_state.last_recommendations:
        for i, trade in enumerate(st.session_state.last_recommendations, start=1):
            show_trade(trade, i)
    elif not scan_button:
        st.info("Sidebar se '🔍 Scan 200+ F&O Stocks' click karein. Har signal automatically CSV mein save hoga.")


with tab_signals:
    st.subheader("📈 Live Signals Log (Entry, SL, TP) & P&L Analysis")

    signals_df, sig_status = store.load_signals()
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
        if st.button("🔄 Update Live LTP & P&L (Signals)", use_container_width=True):
            try:
                api = INDStocksAPI(st.session_state.ind_token)
                updated_df, count = refresh_live_pnl(api, signals_df)
                if count > 0:
                    ok, msg = store.save_signals_df(updated_df, "Refresh live LTP & P&L for signals")
                    st.success(f"{count} open signals update ho gaye. ({msg})")
                    st.rerun()
                else:
                    st.info("Koi open signal update nahi hua (market closed ya open signal nahi hai).")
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
        st.info("Abhi koi signal CSV mein save nahi hai. Scan chalayein, signals automatically store ho jayenge.")
    else:
        st.dataframe(signals_df, hide_index=True, use_container_width=True)

        open_signals = signals_df[signals_df["status"].astype(str).str.upper() == "OPEN"]
        if not open_signals.empty:
            with st.expander("✏️ Manual Close Signal (Exit Price set karke P&L lock karein)"):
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
                if st.button("Save Signal Exit & Update CSV", type="primary"):
                    updated_df, changed = close_record_manually(
                        signals_df, "signal_id", selected_sig, exit_px, exit_rsn
                    )
                    if changed:
                        ok, msg = store.save_signals_df(updated_df, f"Close signal {selected_sig} ({exit_rsn})")
                        st.success(f"Signal closed! ({msg})")
                        st.rerun()


with tab_journal:
    st.subheader("📒 Paper Trade Journal (GitHub CSV)")

    trades_df, trd_status = store.load_trades()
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
        st.info("अभी कोई paper trade save नहीं किया गया है।")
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
                        st.success(f"Trade closed! ({msg})")
                        st.rerun()
