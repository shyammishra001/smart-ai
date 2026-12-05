# app_v3.py - Smart Eye V3 - FINAL MAIN FILE
# Naye 3 Pages:
# 1. Telegram Sender Page - Daily signal Telegram par bhejne wala
# 2. Signal Memory Page - GitHub CSV me store karne wala
# 3. Signal History Page - Date wise dekhne wala, baad me Target/SL update karne wala
# Plus purana Mukhya Page - News + Market + Brain
# Streamlit Cloud me Main File: app_v3.py select karo

import streamlit as st
import pandas as pd
from datetime import datetime

from data_engine import get_index_quote, get_nse_option_chain
from greeks import all_greeks
from smart_eye import early_warning, suggest_entry_exit, pick_strike_for_capital
from news_tracker import track_daily_news, get_daily_summary_for_main_page
from brain import expert_score, learn_from_result, load_brain
from indmoney_client import get_live_with_fallback, get_ind_token
from signal_memory import save_signal, load_signals, update_signal_result, get_stats, push_csv_to_github
from telegram_sender import send_daily_signal, send_to_telegram

st.set_page_config(page_title="Smart Eye V3 - Signal + Telegram + Memory", layout="wide", page_icon="👁️")

st.sidebar.title("👁️ Smart Eye V3")
capital = st.sidebar.number_input("Aapka Capital (Rs)", value=50000, step=5000)
lot_size = st.sidebar.number_input("Nifty Lot Size", value=50)
auto_telegram = st.sidebar.toggle("📩 Signal aate hi Telegram par auto-bhejo", value=False)
auto_save = st.sidebar.toggle("💾 Signal aate hi Memory (CSV) me auto-save karo", value=True)

ind_token = get_ind_token()
if ind_token:
    st.sidebar.success("✅ IND Token laga hai")
else:
    st.sidebar.warning("⚠️ IND Token nahi hai - Secrets me IND_TOKEN daalo")

page = st.sidebar.radio("Page Chuniye", [
    "🏠 Mukhya Page - Expert Signal",
    "📩 Telegram Sender - Daily Signal Bhejo",
    "💾 Signal Memory - GitHub CSV me Store",
    "📜 Signal History - Date Wise Dekho + Target/SL Update Karo",
    "📰 Daily News Tracker",
    "🧠 Brain / Learning"
])

# Helper: Aaj ka signal banao (Mukhya Page + Telegram Page dono use karenge)
def make_today_signal():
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
    # Reason - Kyu signal aaya?
    reason = " | ".join(market_ew.get("reasons", []) + expert.get("reasons", []))[:500]
    signal = {
        "Date": datetime.now().strftime("%Y-%m-%d"),
        "Time": datetime.now().strftime("%H:%M:%S"),
        "Symbol": "NIFTY",
        "Strike": p["strike"],
        "Type": "CE",
        "Entry": s["entry"],
        "Target1": s["target1"],
        "Target2": s["target2"],
        "Stoploss": s["stoploss"],
        "Reason": reason,
        "Expert_Score": expert["expert_score"],
        "News_Mood": news_sum["mood"],
        "Market_Score": market_ew["score"],
        "Decision": expert["decision"],
    }
    return signal, news_sum, daily_news, nifty

# ============ MUKHYA PAGE ============
if page == "🏠 Mukhya Page - Expert Signal":
    st.title("🏠 Mukhya Page - News + Market + Brain = Signal")
    if st.button("🔍 Aaj ka Signal Banao"):
        signal, news_sum, daily_news, nifty = make_today_signal()
        if not signal:
            st.error("Signal nahi bana. Market band ho sakti hai ya data nahi mila.")
        else:
            st.success(f"{signal['Decision']} | Expert Score {signal['Expert_Score']}/100")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("ENTRY (Hamesha hoga)", signal["Entry"])
            c2.metric("TARGET 1", signal["Target1"])
            c3.metric("TARGET 2", signal["Target2"])
            c4.metric("STOP LOSS", signal["Stoploss"])
            st.write(f"**Strike:** {signal['Symbol']} {signal['Strike']} {signal['Type']} | **News Mood:** {signal['News_Mood']} | **Market Score:** {signal['Market_Score']}")
            st.write(f"**Kyu Aaya Signal?** {signal['Reason']}")
            # Auto Save + Auto Telegram
            if auto_save:
                saved = save_signal(symbol=signal["Symbol"], strike=signal["Strike"], otype=signal["Type"],
                                    entry=signal["Entry"], target1=signal["Target1"], target2=signal["Target2"],
                                    stoploss=signal["Stoploss"], reason=signal["Reason"],
                                    expert_score=signal["Expert_Score"], news_mood=signal["News_Mood"], market_score=signal["Market_Score"])
                st.success(f"💾 Memory me save ho gaya! Date {saved['Date']} Time {saved['Time']} | Entry Done: YES | Target/SL: PENDING")
            if auto_telegram:
                res = send_daily_signal(signal)
                if res["ok"]:
                    st.success("📩 Telegram par bhej diya!")
                else:
                    st.error(res["msg"])
            st.info("Agar auto-save / auto-telegram OFF hai, to Telegram Sender Page ya Memory Page se manually bhej / save kar sakte ho.")
            st.session_state["last_signal"] = signal

# ============ TELEGRAM SENDER PAGE ============
elif page == "📩 Telegram Sender - Daily Signal Bhejo":
    st.title("📩 Telegram Sender Page - Daily Signal Telegram Par Bhejne Wala")
    st.caption("Is page ka kaam sirf ek hai - Daily ka signal Telegram par bhejna. Koi aur kaam nahi.")
    st.write("**Secrets me ye hona chahiye:**")
    st.code('TELEGRAM_TOKEN = "tumhara_token"\nTELEGRAM_CHAT_ID = "tumhari_id"')
    if st.button("🧪 Test Message Bhejo - Check karo Telegram chal raha hai ya nahi"):
        res = send_to_telegram("👁️ Smart Eye Test - Telegram jud gaya hai! Ab daily signal yahin aayega.")
        if res["ok"]:
            st.success(res["msg"])
        else:
            st.error(res["msg"])
    st.divider()
    st.subheader("Aaj ka Signal Telegram par Bhejo")
    if "last_signal" in st.session_state:
        sig = st.session_state["last_signal"]
        st.json(sig)
        if st.button("📩 Is Signal ko Telegram par Bhejo"):
            res = send_daily_signal(sig)
            if res["ok"]:
                st.success(res["msg"])
            else:
                st.error(res["msg"])
    else:
        st.info("Pehle Mukhya Page par 'Aaj ka Signal Banao' dabao, phir yahan aakar Telegram par bhejo.")
        if st.button("🔍 Abhi Signal Banao + Telegram par Bhejo"):
            signal, _, _, _ = make_today_signal()
            if signal:
                st.session_state["last_signal"] = signal
                res = send_daily_signal(signal)
                st.success(res["msg"] if res["ok"] else res["msg"])
                st.json(signal)
            else:
                st.error("Signal nahi bana.")

# ============ SIGNAL MEMORY PAGE ============
elif page == "💾 Signal Memory - GitHub CSV me Store":
    st.title("💾 Signal Memory - GitHub CSV me Store Karne Wala Page")
    st.caption("Jo bhi signal aayega, ye page usko CSV me store karte jayega - Entry, Exit, Kyu Aaya, sab ke saath.")
    df = load_signals()
    stats = get_stats(df)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total Signals", stats["total"])
    c2.metric("Target Hit", stats["target_hit"])
    c3.metric("SL Hit", stats["sl_hit"])
    c4.metric("Win Rate", f"{stats['win_rate']}%")
    st.divider()
    st.subheader("CSV kahan store hota hai?")
    st.write("1. **Streamlit me:** `data/signals_history.csv` me - jab tak app chal rahi hai")
    st.write("2. **GitHub me permanent:** Neeche 'GitHub par Push Karo' dabao - ye CSV ko tumhare GitHub repo me `data/signals_history.csv` par daal dega")
    st.write("3. **Manual:** Download button se CSV download karke GitHub par daal do")
    if st.button("⬆️ GitHub par Push Karo - CSV ko Permanent Save Karo"):
        res = push_csv_to_github()
        if res["ok"]:
            st.success(res["msg"])
        else:
            st.error(res["msg"])
            st.info("Secrets me daalo: GITHUB_TOKEN = 'ghp_xxx' aur GITHUB_REPO = 'username/smart-eye-trader'")
    if not df.empty:
        st.dataframe(df, use_container_width=True)
        csv_data = df.to_csv(index=False).encode("utf-8")
        st.download_button("⬇️ CSV Download Karo", data=csv_data, file_name="signals_history.csv", mime="text/csv")
    else:
        st.info("Abhi koi signal save nahi hua. Pehle Mukhya Page par signal banao.")

# ============ SIGNAL HISTORY PAGE ============
elif page == "📜 Signal History - Date Wise Dekho + Target/SL Update Karo":
    st.title("📜 Signal History - Mera Signal Kab Aaya, Kya Hua?")
    st.caption("Entry to hamesha ho hi jayega. Target aur SL baad me yahan se update karna hai.")
    df = load_signals()
    if df.empty:
        st.info("Abhi koi history nahi hai. Pehle signal banao.")
    else:
        # Filter by Date
        dates = sorted(df["Date"].unique().tolist(), reverse=True)
        sel_date = st.selectbox("Date Chuniye", ["Sabhi Dates"] + dates)
        if sel_date != "Sabhi Dates":
            df_show = df[df["Date"] == sel_date]
        else:
            df_show = df
        st.dataframe(df_show, use_container_width=True)
        st.divider()
        st.subheader("✏️ Baad me Update Karo - Target / SL Hit Hua Ya Nahi?")
        st.caption("Example: Aaj Entry hua, 2 baje Target hit hua to - Target_Hit = YES, Status = CLOSED-TARGET, Exit Price = Target wala price")
        # Row select
        idx_list = df_show.index.tolist()
        sel_idx = st.selectbox("Kaunsi Row Update Karni Hai? (Upar wali table me Index dekho)", idx_list)
        if sel_idx is not None:
            row = df.loc[sel_idx]
            st.write(f"Selected: {row['Date']} {row['Time']} | {row['Symbol']} {row['Strike']} {row['Type']} | Entry {row['Entry']} | Target {row['Target1']} | SL {row['Stoploss']}")
            col1, col2 = st.columns(2)
            with col1:
                target_hit = st.selectbox("Target Hit Hua?", ["PENDING", "YES", "NO"], index=["PENDING","YES","NO"].index(str(row["Target_Hit"])) if str(row["Target_Hit"]) in ["PENDING","YES","NO"] else 0)
                sl_hit = st.selectbox("SL Hit Hua?", ["PENDING", "YES", "NO"], index=["PENDING","YES","NO"].index(str(row["SL_Hit"])) if str(row["SL_Hit"]) in ["PENDING","YES","NO"] else 0)
            with col2:
                exit_price = st.number_input("Exit Price (Jis price par nikle)", value=float(row["Exit_Price"]) if str(row["Exit_Price"]) not in ["", "nan"] else float(row["Entry"]))
                notes = st.text_input("Notes", value=str(row["Notes"]) if str(row["Notes"]) != "nan" else "")
            # PnL auto
            pnl = round((exit_price - float(row["Entry"])) * 50, 2)  # 1 Lot = 50 maan kar
            st.write(f"Auto PnL (1 Lot, 50 qty): Rs {pnl}")
            status = st.selectbox("Status", ["OPEN", "CLOSED-TARGET", "CLOSED-SL", "CLOSED-MANUAL"], index=0)
            if st.button("💾 Update Save Karo"):
                ok = update_signal_result(sel_idx, target_hit=target_hit, sl_hit=sl_hit, exit_price=exit_price, pnl=pnl, notes=notes, status=status)
                if ok:
                    st.success("History update ho gaya! Ab ye row me Target/SL dikhega.")
                    st.rerun()
                else:
                    st.error("Update fail hua.")

# ============ NEWS + BRAIN (Purane Pages) ============
elif page == "📰 Daily News Tracker":
    st.title("📰 Daily Market News Tracker")
    if st.button("News Track Karo"):
        news = track_daily_news()
        summ = get_daily_summary_for_main_page(news)
        st.info(summ["summary"])
        for n in news:
            st.write(f"**{n['topic']}** | {n['sentiment']} | {n['title']}")
elif page == "🧠 Brain / Learning":
    st.title("🧠 Brain - Seekh Raha Hai")
    brain = load_brain()
    st.json(brain)
    st.write("Har signal ke baad History Page par Target/SL update karoge, to Brain bhi seekhega.")
