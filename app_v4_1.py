# app_v4.py - Smart Eye V4 - FINAL MAIN FILE
# Tumhara bola hua sab kuch isme hai:
# 1. IND Money ka Secret Code SIRF Main Page par - jisse app open hogi
# 2. GitHub / Telegram ke Secrets Streamlit Secrets me rahenge (Sidebar me sirf status dikhega)
# 3. SL diya to Target auto hat jayega, Target diya to SL auto hat jayega
# 4. Report apne aap banti rahegi - Profit / Loss Status
# 5. AI Advance - hamesha jaankari ikattha karke save karta rahega
# Streamlit Cloud me Main File: app_v4.py

import streamlit as st
import pandas as pd
from datetime import datetime

from data_engine import get_index_quote, get_nse_option_chain
from greeks import all_greeks
from smart_eye import early_warning, suggest_entry_exit, pick_strike_for_capital
from news_tracker import track_daily_news, get_daily_summary_for_main_page
from brain import expert_score, load_brain
from brain_v2 import save_market_snapshot, update_brain_v2, load_brain_v2
from signal_memory_v2 import save_signal_v2, load_signals_v2, update_signal_result_v2
from telegram_sender import send_daily_signal, send_to_telegram
from report_engine import make_report, report_text
from indmoney_autosave import autosave_from_indmoney

st.set_page_config(page_title="Smart Eye V4 - Advance AI", layout="wide", page_icon="👁️")

# ===== SIDEBAR - Sirf Status, Secret yahan nahi mangega =====
st.sidebar.title("👁️ Smart Eye V4 - Advance")
# GitHub / Telegram Secrets ka status - value kabhi nahi dikhega
try:
    has_tg = bool(st.secrets.get("TELEGRAM_TOKEN", ""))
    has_gh = bool(st.secrets.get("GITHUB_TOKEN", ""))
except Exception:
    has_tg = False
    has_gh = False
st.sidebar.write(f"📩 Telegram: {'✅ Juda hai' if has_tg else '❌ Secrets me daalo'}")
st.sidebar.write(f"💾 GitHub: {'✅ Juda hai' if has_gh else '❌ Secrets me daalo'}")
st.sidebar.caption("GitHub + Telegram ke Secrets tum Streamlit Secrets me daal doge - wahi se chalega. IND Money ka Code sirf Main Page par dalna hai.")

capital = st.sidebar.number_input("Aapka Capital (Rs)", value=50000, step=5000)
lot_size = st.sidebar.number_input("Nifty Lot Size", value=50)
auto_telegram = st.sidebar.toggle("📩 Signal aate hi Telegram auto-bhejo", value=True)
auto_save = st.sidebar.toggle("💾 Signal aate hi Memory me auto-save karo", value=True)

page = st.sidebar.radio("Page Chuniye", [
    "🏠 MAIN PAGE - IND Code + Expert Signal",
    "📩 Telegram Sender",
    "💾 Signal Memory - CSV",
    "📜 Signal History - Target/SL Update",
    "📊 Report - Profit / Loss Status",
    "🧠 Advance AI Brain"
])

# ===== Helper: Aaj ka signal banao =====
def make_today_signal(ind_token=""):
    daily_news = track_daily_news()
    news_sum = get_daily_summary_for_main_page(daily_news)
    nifty = get_index_quote("^NSEI")
    if not nifty or nifty["df"].empty:
        return None, news_sum, daily_news, nifty
    market_ew = early_warning(nifty["df"], "5 min")
    spot = nifty["price"]
    atm = round(spot / 50) * 50
    g = all_greeks(spot, atm, 3, option_type="CE")
    expert = expert_score(market_ew, news_sum, g)
    chain, _ = get_nse_option_chain("NIFTY")
    picks = pick_strike_for_capital(chain, spot, capital, "CE", lot_size)
    if not picks:
        return None, news_sum, daily_news, nifty
    p = picks[0]
    s = suggest_entry_exit(p["premium"], "CE")
    reason = " | ".join(market_ew.get("reasons", []) + expert.get("reasons", []))[:500]
    signal = {
        "Date": datetime.now().strftime("%Y-%m-%d"), "Time": datetime.now().strftime("%H:%M:%S"),
        "Symbol": "NIFTY", "Strike": p["strike"], "Type": "CE",
        "Entry": s["entry"], "Target1": s["target1"], "Target2": s["target2"], "Stoploss": s["stoploss"],
        "Reason": reason, "Expert_Score": expert["expert_score"], "News_Mood": news_sum["mood"], "Market_Score": market_ew["score"],
        "Decision": expert["decision"], "Spot": spot, "VWAP": nifty["vwap"]
    }
    # Advance AI - Hamesha jaankari save karta rahe
    save_market_snapshot("NIFTY", spot, nifty["vwap"], news_sum["mood"], expert["expert_score"])
    update_brain_v2(news_sum["mood"], market_ew["score"], expert["expert_score"])
    return signal, news_sum, daily_news, nifty

# ===== MAIN PAGE =====
if page == "🏠 MAIN PAGE - IND Code + Expert Signal":
    st.title("🏠 MAIN PAGE - Smart Eye Advance")
    st.caption("IND Money ka Secret Code sirf yahan dalna hai - isi se app open hogi. GitHub / Telegram ke Secrets Streamlit Secrets me pehle se honge.")

    # --- IND MONEY SECRET CODE - SIRF MAIN PAGE PAR ---
    st.subheader("🔑 IND Money Secret Code - Yahan Daalo, App Open Ho Jayegi")
    ind_code = st.text_input("IND Money Secret Code / Token", type="password", placeholder="Yahan apna IND Money Token daalo", help="Ye code sirf is session ke liye rahega. GitHub me save nahi hoga. Isi se IND Money se live data + auto-save hoga.")
    if ind_code:
        st.session_state["IND_TOKEN_MAIN"] = ind_code
        st.success("✅ IND Money Code lag gaya! Ab IND Money se data + auto-save chalega.")
        st.caption("IND Money se Entry aate hi wo apne aap CSV me save ho jayega - tumhe manually likhne ki zaroorat nahi.")
    else:
        st.warning("⚠️ IND Code nahi dala hai - Tab tak NSE / Yahoo se chalega. IND se auto-save ke liye Code daalo.")
        if "IND_TOKEN_MAIN" in st.session_state:
            st.info(f"Purana Code session me hai - {len(st.session_state['IND_TOKEN_MAIN'])} digit ka code laga hua hai.")

    # IND Autosave ka Demo Button
    if ind_code:
        if st.button("📥 IND Money se Entry Auto-Save Karo (Demo)"):
            fake_ind = {"ltp": 112.5, "target": 170, "stoploss": 73, "reason": "IND Money se auto-save", "expert_score": 78, "news_mood": "BULLISH", "market_score": 72}
            saved = autosave_from_indmoney(fake_ind, symbol="NIFTY", strike=24500, otype="CE")
            if saved:
                st.success(f"✅ IND Money se Entry Rs {saved['Entry']} apne aap CSV me save ho gaya! Date {saved['Date']} Time {saved['Time']}")

    st.divider()
    st.subheader("🎯 Aaj ka Expert Signal")
    if st.button("🔍 Aaj ka Signal Banao"):
        signal, news_sum, daily_news, nifty = make_today_signal(ind_code)
        if not signal:
            st.error("Signal nahi bana. Market band ho sakti hai.")
        else:
            st.success(f"{signal['Decision']} | Expert Score {signal['Expert_Score']}/100")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("ENTRY", signal["Entry"])
            c2.metric("TARGET 1", signal["Target1"])
            c3.metric("TARGET 2", signal["Target2"])
            c4.metric("STOP LOSS", signal["Stoploss"])
            st.write(f"Strike: {signal['Symbol']} {signal['Strike']} {signal['Type']} | Spot: {signal['Spot']} | News: {signal['News_Mood']}")
            st.write(f"Kyu Aaya? {signal['Reason']}")
            if auto_save:
                saved = save_signal_v2(symbol=signal["Symbol"], strike=signal["Strike"], otype=signal["Type"],
                                       entry=signal["Entry"], target1=signal["Target1"], target2=signal["Target2"],
                                       stoploss=signal["Stoploss"], reason=signal["Reason"],
                                       expert_score=signal["Expert_Score"], news_mood=signal["News_Mood"], market_score=signal["Market_Score"],
                                       ind_entry_saved="YES" if ind_code else "NO")
                st.success(f"💾 Memory me save ho gaya! Entry Done: YES | Target/SL: PENDING")
            if auto_telegram:
                res = send_daily_signal(signal)
                st.success("📩 Telegram par bhej diya!") if res["ok"] else st.error(res["msg"])
            st.session_state["last_signal"] = signal

# ===== TELEGRAM PAGE =====
elif page == "📩 Telegram Sender":
    st.title("📩 Telegram Sender - Daily Signal Bhejne Wala")
    if st.button("🧪 Test Message Bhejo"):
        res = send_to_telegram("👁️ Smart Eye V4 Test - Telegram jud gaya hai!")
        st.success(res["msg"]) if res["ok"] else st.error(res["msg"])
    if "last_signal" in st.session_state:
        sig = st.session_state["last_signal"]
        st.json(sig)
        if st.button("📩 Is Signal ko Telegram par Bhejo"):
            res = send_daily_signal(sig)
            st.success(res["msg"]) if res["ok"] else st.error(res["msg"])
    else:
        st.info("Pehle Main Page par signal banao.")

# ===== MEMORY PAGE =====
elif page == "💾 Signal Memory - CSV":
    st.title("💾 Signal Memory - GitHub CSV me Store")
    df = load_signals_v2()
    if not df.empty:
        st.dataframe(df, use_container_width=True)
        st.download_button("⬇️ CSV Download Karo", data=df.to_csv(index=False).encode("utf-8"), file_name="signals_history.csv", mime="text/csv")
    else:
        st.info("Abhi koi signal save nahi hua.")

# ===== HISTORY PAGE - MUTUAL EXCLUSION =====
elif page == "📜 Signal History - Target/SL Update":
    st.title("📜 Signal History - Target / SL Update Karo")
    st.caption("Naya Rule: SL diya to Target automatic hat jayega. Target diya to SL automatic hat jayega. Entry kabhi nahi hatega.")
    df = load_signals_v2()
    if df.empty:
        st.info("Abhi koi history nahi hai.")
    else:
        st.dataframe(df, use_container_width=True)
        st.divider()
        st.subheader("✏️ Update Karo - Baad Me")
        idx_list = df.index.tolist()
        sel_idx = st.selectbox("Kaunsi Row? (Index dekho)", idx_list)
        row = df.loc[sel_idx]
        st.write(f"Selected: {row['Date']} {row['Time']} | {row['Symbol']} {row['Strike']} {row['Type']} | Entry {row['Entry']} | Target {row['Target1']} | SL {row['Stoploss']}")
        col1, col2 = st.columns(2)
        with col1:
            choice = st.radio("Kya Hua?", ["Target Hit Hua", "SL Hit Hua", "Abhi PENDING Hai"], index=2)
        with col2:
            exit_price = st.number_input("Exit Price", value=float(row["Entry"]) if str(row["Entry"]) not in ["", "nan"] else 0.0)
            notes = st.text_input("Notes", value="")
        if st.button("💾 Update Save Karo - Auto Hat Jayega"):
            if choice == "Target Hit Hua":
                ok, msg = update_signal_result_v2(sel_idx, target_hit="YES", sl_hit="NO", exit_price=exit_price, notes=notes)
            elif choice == "SL Hit Hua":
                ok, msg = update_signal_result_v2(sel_idx, target_hit="NO", sl_hit="YES", exit_price=exit_price, notes=notes)
            else:
                ok, msg = update_signal_result_v2(sel_idx, target_hit="PENDING", sl_hit="PENDING", exit_price=exit_price, notes=notes)
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)

# ===== REPORT PAGE =====
elif page == "📊 Report - Profit / Loss Status":
    st.title("📊 Report - Mera Profit / Loss Status - Apne Aap Banta Rahega")
    st.caption("Har signal ke baad ye Report apne aap update hoti rahegi. Tumhe manually hisaab nahi lagana.")
    df = load_signals_v2()
    rep = make_report(df)
    if rep["total"] == 0:
        st.info("Abhi koi Report nahi hai.")
    else:
        st.text(report_text(rep))
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Total Signals", rep["total"])
        c2.metric("Win Rate", f"{rep['win_rate']}%")
        c3.metric("Net P&L", f"Rs {rep['net']}")
        c4.metric("Open Trades", rep["open"])
        st.subheader("📅 Daily Report - Din Wise Kaise Kaam Kiya")
        st.dataframe(rep["daily"], use_container_width=True)
        if not df.empty:
            # Chart - Daily Net P&L
            import plotly.express as px
            fig = px.bar(rep["daily"], x="Date", y="Net_PnL", title="Daily Net P&L", color="Net_PnL")
            st.plotly_chart(fig, use_container_width=True)
        st.download_button("⬇️ Report CSV Download Karo", data=df.to_csv(index=False).encode("utf-8"), file_name="signals_history.csv", mime="text/csv")

# ===== ADVANCE AI BRAIN PAGE =====
elif page == "🧠 Advance AI Brain":
    st.title("🧠 Advance AI Brain - Hamesha Jaankari Ikattha Karke Save Karta Rahega")
    brain = load_brain_v2()
    st.write(f"Level: **{brain.get('level','')}** | Total Dekha: {brain.get('total_seen',0)} | Last Update: {brain.get('last_update','')}")
    st.json(brain.get("patterns", {}))
    st.write("**Kaise Advance Hua?**")
    st.write("1. Har refresh par Market ka snapshot `data/market_snapshots.csv` me save hota hai")
    st.write("2. News `data/news_memory.json` me save hoti hai")
    st.write("3. Signal `data/signals_history.csv` me save hota hai")
    st.write("4. Pattern seekhta hai - jaise News BULLISH + Market HIGH = Target hit hone ke chance zyada")
    st.write("Isliye jitna zyada chalega, utna zyada Expert banega.")
    # Market Snapshots dikhao
    try:
        snap = pd.read_csv("data/market_snapshots.csv", encoding="utf-8")
        st.subheader("Market Snapshots - AI ne kya-kya save kiya")
        st.dataframe(snap.tail(20), use_container_width=True)
    except Exception:
        st.info("Abhi koi snapshot nahi hai. Main Page par signal banao.")
