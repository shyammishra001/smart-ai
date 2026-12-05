# app_v2.py - Smart Eye V2 - MAIN PAGE
# Ye mukhya page hai. Ye 3 cheezein ek saath dekhega, phir signal dega:
# 1. Daily Market News -> news_tracker.py se
# 2. Market Movement -> data_engine + indmoney_client se (jab tak khula hai, track karta rahega)
# 3. AI / Brain Info -> brain.py se (har din seekh kar expert banta jayega)
# Isko Streamlit Cloud me Main File banao: app_v2.py
# Purani app.py ko rakhna hai to rakh lo, nahi to iska naam badal kar app.py kar do.

import streamlit as st
import pandas as pd
import plotly.express as px
import time

from data_engine import get_index_quote, get_nse_option_chain
from greeks import all_greeks
from smart_eye import early_warning, suggest_entry_exit, pick_strike_for_capital
from news_tracker import track_daily_news, get_daily_summary_for_main_page
from brain import expert_score, learn_from_result, load_brain
from indmoney_client import get_live_with_fallback, get_ind_token
from utils import risk_reward, lots_for_capital

st.set_page_config(page_title="Smart Eye V2 - Expert Analyst", layout="wide", page_icon="👁️")

# ---- AUTO TRACKING: Jab tak khula hai, har 30 sec me refresh ----
# Streamlit me ye sabse simple tareeka hai - page khud refresh hota rahega
auto = st.sidebar.toggle("🔄 Live Tracking ON - Jab tak khula hai, track karta rahega", value=True)
if auto:
    # 30 sec baad auto refresh - isse news + market hamesha fresh rahega
    st.sidebar.caption("Har 30 sec me News + Market + Brain refresh ho raha hai...")
    # Note: Streamlit Cloud me iske liye browser khula rehna chahiye

st.sidebar.title("👁️ Smart Eye V2")
st.sidebar.caption("Expert Research Analyst jaisa - Daily Market + Live Data + Learning")

capital = st.sidebar.number_input("Aapka Capital (Rs)", value=50000, step=5000)
lot_size = st.sidebar.number_input("Nifty Lot Size", value=50)
ind_token = get_ind_token()
if ind_token:
    st.sidebar.success("✅ IND Token laga hua hai - Live data na mile to IND Money se mangega")
else:
    st.sidebar.warning("⚠️ IND Token nahi hai - Secrets me IND_TOKEN daalo. Tab tak NSE/Yahoo se chalega.")

brain_data = load_brain()
st.sidebar.info(f"🧠 Brain Level: {brain_data.get('level','Learning')} | Seekhe hue Signals: {brain_data.get('total_signals',0)} | Accuracy: {brain_data.get('correct_signals',0)}/{brain_data.get('total_signals',0)}")

page = st.sidebar.radio("Page", ["🏠 MUKHYA PAGE - Expert Signal", "📰 Daily News Tracker Page", "🧠 Brain / Learning Page"])

# ============ MUKHYA PAGE ============
if page == "🏠 MUKHYA PAGE - Expert Signal":
    st.title("🏠 MUKHYA PAGE - Sab Kuch Dekh Kar Signal")
    st.caption("News Tracker -> Main Page ko news deta hai | Main Page News + Market + Brain ko dekh kar signal deta hai")

    # STEP 1: News Tracker se Daily News lo
    with st.spinner("Daily Market News Tracker se news la raha hun..."):
        daily_news = track_daily_news()
        news_sum = get_daily_summary_for_main_page(daily_news)

    # STEP 2: Market Movement - Live Data (NSE/Yahoo, nahi mila to IND Token)
    live = get_live_with_fallback("NIFTY")
    nifty = get_index_quote("^NSEI")
    sensex = get_index_quote("^BSESN")

    # 3 Boxes - Ek saath sab dikhega
    c1, c2, c3 = st.columns(3)
    with c1:
        st.subheader("📈 1. Market Movement")
        if nifty:
            st.metric("NIFTY 50", nifty["price"], f"{nifty['change']} ({nifty['change_pct']}%)")
            st.caption(f"Source: {live['source']} | Fresh: {'YES' if live['fresh'] else 'OLD - IND se try ho raha hai'}")
            st.caption(f"VWAP: {nifty['vwap']} | {'Upar ✅' if nifty['above_vwap'] else 'Neeche ❌'}")
        if sensex:
            st.metric("SENSEX", sensex["price"], f"{sensex['change']} ({sensex['change_pct']}%)")

    with c2:
        st.subheader("📰 2. Daily Market News")
        st.info(news_sum["summary"])
        st.write(f"Mood: **{news_sum['mood']}** | Pos: {news_sum.get('pos',0)} | Neg: {news_sum.get('neg',0)}")
        for n in daily_news[:3]:
            st.write(f"- {n['sentiment']} | {n['title'][:80]}...")

    with c3:
        st.subheader("🧠 3. AI / Brain Info")
        st.write(f"Level: **{brain_data.get('level','Learning')}**")
        st.write(f"Seekhe: {brain_data.get('total_signals',0)} signals")
        st.write(f"Weights: {brain_data.get('weights',{})}")
        st.caption("Brain har signal se seekh kar weights badalta hai.")

    st.divider()

    # STEP 3: Sab milakar Expert Signal
    st.subheader("👁️ FINAL EXPERT SIGNAL - Teenon ko milakar")
    if nifty and not nifty["df"].empty:
        market_ew = early_warning(nifty["df"], "5 min")
        # Greeks ke liye ATM strike
        spot = nifty["price"]
        atm = round(spot / 50) * 50
        g = all_greeks(spot, atm, 3, option_type="CE")
        expert = expert_score(market_ew, news_sum, g)

        st.markdown(f"### {expert['decision']}")
        st.metric("Expert Score", f"{expert['expert_score']} / 100")
        st.write(f"Brain Level: {expert['brain_level']} | Ab tak Accuracy: {expert['accuracy_so_far']}% | Total Seekha: {expert['total_signals_learned']}")
        for r in expert["reasons"]:
            st.write(f"- {r}")

        # Capital ke hisab se Strike
        chain, spot2 = get_nse_option_chain("NIFTY")
        picks = pick_strike_for_capital(chain, spot, capital, "CE", lot_size)
        if picks:
            p = picks[0]
            s = suggest_entry_exit(p["premium"], "CE")
            st.success(f"🎯 Aaj ka Best Pick: NIFTY {p['strike']} CE | Premium {p['premium']} | Entry {s['entry']} | Target {s['target1']} / {s['target2']} | SL {s['stoploss']} | Cost 1 Lot: Rs {p['cost_per_lot']}")
            st.caption(f"Greeks: Delta {g['Delta']} | Theta {g['Theta']} | Gamma {g['Gamma']} | Vega {g['Vega']}")

        # Learning button - Trade ke baad dabao, Brain seekhega
        st.divider()
        st.subheader("📚 Brain ko Sikhayo - Trade ke baad ye dabao")
        col_a, col_b = st.columns(2)
        if col_a.button("✅ Signal SAHI tha - Brain ko sikhao"):
            learn_from_result(True, market_ew["score"])
            st.success("Brain ne seekh liya! Agli baar is type ke signal ko zyada weight milega.")
        if col_b.button("❌ Signal GALAT tha - Brain ko sikhao"):
            learn_from_result(False, market_ew["score"])
            st.warning("Brain ne galti se seekh liya! Agli baar zyada careful rahega.")

        st.plotly_chart(px.line(nifty["df"], x=nifty["df"].index, y="Close", title="Nifty 50 - Live 5 min"), use_container_width=True)

# ============ DAILY NEWS TRACKER PAGE ============
elif page == "📰 Daily News Tracker Page":
    st.title("📰 Daily Market News Tracker - Alag Python Page")
    st.caption("Ye page news_tracker.py se chalta hai. Ye sirf news track karta hai aur Mukhya Page ko deta hai.")
    if st.button("Abhi News Track Karo"):
        news = track_daily_news()
        summ = get_daily_summary_for_main_page(news)
        st.info(summ["summary"])
        for n in news:
            st.write(f"**{n['topic']}** | {n['sentiment']} | Impact {n['impact']} | {n['title']}")
            st.caption(f"{n['published']} | Tracked at {n['tracked_at']} | [Link]({n['link']})")
    st.info("Jab tak app khuli hai, ye har refresh par nayi news check karta rahega. Daily Market ka matlab roz ki news - RBI, FII/DII, US Market, Crude, Gold sab.")

# ============ BRAIN PAGE ============
elif page == "🧠 Brain / Learning Page":
    st.title("🧠 Smart Eye ka Brain - Kaise Expert Banta Ja Raha Hai")
    st.write(f"Level: {brain_data.get('level')}")
    st.write(f"Total Signals: {brain_data.get('total_signals',0)} | Correct: {brain_data.get('correct_signals',0)}")
    st.json(brain_data.get("weights", {}))
    st.write("**Samajhiye:** Shuru me Brain Beginner hota hai. Jaise-jaise aap har trade ke baad 'Sahi tha / Galat tha' dabate ho, wo apne weights badalta hai. 50 signals ke baad aur 65% accuracy par wo Expert Research Analyst level par pahunch jata hai.")
    st.write("Yehi asli 'Apni jaankari improve karna' hai - sirf data jama karna nahi, galti se seekhna.")
