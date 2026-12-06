
# app.py - Smart Eye V9 - Brain V9 (Kimi + Apna Formula Hybrid) + NameError FIXED
# Brain V9 me: Kimi API + Formula Score (VWAP 20 + Volume 20 + RSI 15 + ORB 15 + Gap 10 + OI 10 + News 10) + Theta/Delta + Position Sizing
# Safe Imports - koi file missing ho to bhi crash nahi hoga. token_storage_bar() ko call nahi kiya, session_state se Token save hota hai.

import streamlit as st
import pandas as pd
import os

st.set_page_config(page_title="Smart Eye V9 - Kimi + Formula", layout="wide", page_icon="👁️")

# ===== IST =====
try:
    from time_utils import ist_now, ist_now_str
except Exception:
    from datetime import datetime, timedelta
    def ist_now():
        return datetime.utcnow() + timedelta(hours=5, minutes=30)
    def ist_now_str(fmt="%Y-%m-%d %H:%M:%S"):
        return ist_now().strftime(fmt)

# ===== SAFE IMPORTS - Brain V9 =====
try:
    from data_engine import get_real_quote, best_strike_and_chance, is_market_open, get_nse_option_chain
except Exception as e:
    st.warning(f"data_engine load me dikkat: {e}")
    def get_real_quote(sym="^NSEI", name="NIFTY"):
        return {"ok": False, "price": 0, "change": 0, "change_pct": 0, "vwap": 0, "volume": 0, "df": pd.DataFrame(), "market_open": False, "market_msg": "Data nahi mila", "above_vwap": False, "name": name}
    def best_strike_and_chance(q):
        return {"atm_strike": 0, "best_type": "WAIT", "direction": "WAIT", "score": 30, "chance_pct": 30, "move_pts": 0, "reasons": ["Data nahi mila"]}
    def is_market_open():
        return False, "Data nahi mila"
    def get_nse_option_chain(sym="NIFTY"):
        return pd.DataFrame(), 0

try:
    from news_tracker import track_daily_news, get_daily_summary_for_main_page
except Exception:
    def track_daily_news():
        return []
    def get_daily_summary_for_main_page(news):
        return {"mood": "MIXED", "summary": "News nahi mili"}

try:
    from brain import background_run, load_brain_all, learn_from_github_repos_auto, get_brain_data_for_signal, brain_validate_signal, calculate_rsi, calculate_atr, calculate_volume_ratio, calculate_orb, calculate_advanced_score, calculate_position_size, estimate_theta_delta, analyze_news_and_macro
    HAS_BRAIN_V9 = True
except Exception as e:
    st.warning(f"brain V9 load me dikkat: {e} - Dummy Brain chalega")
    HAS_BRAIN_V9 = False
    def background_run(a,b):
        return {"level": "Learning", "total_scans": 0, "news_seen": 0, "repos_learned_count": 0, "last_run": ist_now_str()}
    def load_brain_all():
        return {"level": "Learning", "total_scans": 0, "news_seen": 0, "repos_learned_count": 0, "learnings": [], "patterns": {}, "skills_detail": {}, "last_run": "", "latest_intel": {}}
    def learn_from_github_repos_auto():
        return 0
    def get_brain_data_for_signal(p,v,c, extra_context=None):
        return {"skill": "VWAP_BREAKOUT", "skill_text": "Price VWAP upar = CE", "suggestion": "Wait", "repos_learned": 0, "level": "Learning", "formula_score": 50, "hybrid_score": 50, "ai_used": False, "ai_bias": "WAIT"}
    def brain_validate_signal(*a, **k):
        return False, 0, ["Brain nahi mila"]
    def calculate_rsi(prices, period=14):
        return 50.0
    def calculate_atr(df, period=14):
        return 0.0
    def calculate_volume_ratio(df):
        return 1.0
    def calculate_orb(df):
        return {"orb_high": 0, "orb_low": 0, "break": ""}
    def calculate_advanced_score(*a, **k):
        return 50, {}
    def calculate_position_size(capital, entry, sl, risk_percent=1.0):
        return {"qty": 0, "risk_amount": 0, "max_loss": 0}
    def estimate_theta_delta(price, strike, otype, days_to_expiry=2):
        return {"delta": 0.5, "theta_per_day": 0, "intrinsic": 0, "warning": ""}
    def analyze_news_and_macro(news):
        return {"ai_used": False, "market_bias": "NEUTRAL", "risk_level": "LOW", "summary": "News nahi mili"}

try:
    from signal_memory import save_to_report, load_report, edit_report_row, make_report_summary
except Exception:
    def save_to_report(*a, **k):
        return {"Time": ist_now_str("%H:%M:%S"), "Entry": 0, "Target1": 0, "Stoploss": 0}
    def load_report():
        return pd.DataFrame()
    def edit_report_row(*a, **k):
        return False, "Report file nahi mila"
    def make_report_summary(df):
        return {"total": 0, "win_rate": 0, "net": 0, "open": 0, "daily": pd.DataFrame()}

try:
    from telegram_sender import send_daily_signal
except Exception:
    def send_daily_signal(s):
        return {"ok": False, "msg": "Telegram nahi juda"}

try:
    from stock_tracker import track_all_stocks, get_top5, best_stock_for_option
except Exception:
    def track_all_stocks():
        return []
    def get_top5(r):
        return r[:5] if r else []
    def best_stock_for_option(r,c=50000):
        return None

try:
    from smart_eye import suggest_entry_exit
except Exception:
    def suggest_entry_exit(prem, typ="CE"):
        return {"entry": prem, "target1": round(prem*1.5,2), "target2": round(prem*2,2), "stoploss": round(prem*0.65,2)}

try:
    from risk_reward import calculate_rr
except Exception:
    def calculate_rr(entry, target, sl):
        try:
            rr = round(abs(target-entry)/abs(entry-sl),2) if abs(entry-sl)!=0 else 0
            return rr, rr>=1.5
        except Exception:
            return 0, False

# ===== SIDEBAR - Token + KIMI Key =====
st.sidebar.title("👁️ Smart Eye V9 - Kimi + Formula")
st.sidebar.caption(f"IST: {ist_now_str('%H:%M:%S')} | {ist_now_str('%Y-%m-%d')}")
if "IND_TOKEN" not in st.session_state:
    st.session_state["IND_TOKEN"] = ""
if st.session_state.get("IND_TOKEN"):
    st.sidebar.success("✅ IND Token Saved - 24 Ghante")
    if st.sidebar.button("🗑️ Token Hatao"):
        st.session_state["IND_TOKEN"] = ""
        st.rerun()
else:
    st.sidebar.subheader("🔑 IND Money Token - Sidebar me")
    tok = st.sidebar.text_input("Token daalo (24 Ghante Save)", type="password", placeholder="IND Token")
    if tok:
        st.session_state["IND_TOKEN"] = tok
        st.sidebar.success("✅ Token save ho gaya!")
        st.rerun()

# KIMI API KEY - Sidebar me, Secrets me bhi daal sakte ho
st.sidebar.divider()
st.sidebar.subheader("🤖 Kimi (Moonshot AI) Key")
if "KIMI_API_KEY" not in st.session_state:
    st.session_state["KIMI_API_KEY"] = ""
# Agar Secrets me hai to use karo, warna Sidebar se lo
try:
    secrets_key = str(st.secrets.get("KIMI_API_KEY", "") or "").strip()
except Exception:
    secrets_key = ""
if secrets_key and secrets_key.lower() != "none":
    st.sidebar.success("✅ Kimi Key Secrets me hai - AI ON hai")
    os.environ["KIMI_API_KEY"] = secrets_key
    kimi_status = "ON - Secrets"
elif st.session_state.get("KIMI_API_KEY"):
    st.sidebar.success("✅ Kimi Key Sidebar se - AI ON hai")
    os.environ["KIMI_API_KEY"] = st.session_state["KIMI_API_KEY"]
    kimi_status = "ON - Sidebar"
    if st.sidebar.button("🗑️ Kimi Key Hatao"):
        st.session_state["KIMI_API_KEY"] = ""
        if "KIMI_API_KEY" in os.environ:
            del os.environ["KIMI_API_KEY"]
        st.rerun()
else:
    kimi_status = "OFF - Formula Only (Kimi bina bhi chalega)"
    st.sidebar.info("Kimi Key nahi hai - Formula akela chalega, crash nahi hoga")
    kimi_in = st.sidebar.text_input("Kimi API Key daalo (Moonshot AI)", type="password", placeholder="sk-...")
    if kimi_in:
        st.session_state["KIMI_API_KEY"] = kimi_in.strip()
        os.environ["KIMI_API_KEY"] = kimi_in.strip()
        st.sidebar.success("✅ Kimi Key save ho gayi!")
        st.rerun()
    st.sidebar.caption("Key nahi hai to bhi App chalega - Formula se Signal banega. Key daaloge to Kimi + Formula Hybrid Score banega.")
    st.sidebar.caption("Secrets me daalna ho to: Streamlit Secrets me KIMI_API_KEY = \"sk-...\" likho")

capital = st.sidebar.number_input("Capital (Rs)", value=50000, step=5000)
auto_telegram_100 = st.sidebar.toggle("📩 100% Score aate hi Auto Telegram bhejo", value=True)
st.sidebar.caption(f"🧠 Brain V9: Kimi {kimi_status} | Formula: VWAP 20 + Volume 20 + RSI 15 + ORB 15 + Gap 10 + OI 10 + News 10 = 100")
page = st.sidebar.radio("Page", ["🏠 MAIN PAGE - LIVE", "📊 REPORT - Memory + History + P&L", "🧠 ADVANCE BRAIN"])

if page == "🏠 MAIN PAGE - LIVE":
    st.title(f"🔴 LIVE - IST {ist_now_str('%H:%M:%S')} - {ist_now_str('%Y-%m-%d')}")
    st.caption(f"V9 - Kimi {kimi_status} | Formula + Kimi Hybrid Score | Token Sidebar me")
    open_status, open_msg = is_market_open()
    if not open_status:
        st.error(f"🛑 {open_msg} - Signal nahi banega.")
    else:
        st.success(f"✅ {open_msg}")

    daily_news = track_daily_news()
    news_sum = get_daily_summary_for_main_page(daily_news)
    nifty = get_real_quote("^NSEI", "NIFTY 50")
    sensex = get_real_quote("^BSESN", "SENSEX")

    if nifty.get("ok") and sensex.get("ok"):
        brain = background_run([nifty, sensex], daily_news)
        try:
            learn_from_github_repos_auto()
        except Exception:
            pass
        st.caption(f"🧠 Brain V9 Background me run... Level: {brain['level']} | Scans: {brain['total_scans']} | Repo se seekha: {brain.get('repos_learned_count',0)} | Kimi Intel: {brain.get('latest_intel',{}).get('market_bias','-')} / Risk {brain.get('latest_intel',{}).get('risk_level','-')} | IST: {brain.get('last_run','')}")
        # Kimi News Intel dikhao
        intel = brain.get("latest_intel", {})
        if intel.get("high_impact_events"):
            st.warning(f"⚠️ High-Impact Event: {intel['high_impact_events'][0][:100]} | Risk: {intel.get('risk_level')} | Kimi AI Used: {intel.get('ai_used')}")
        if intel.get("summary"):
            st.info(f"📰 Kimi News Summary: {intel.get('summary')}")

    st.subheader("📊 LIVE - Pehle NIFTY (Left) | Baad me SENSEX (Right)")
    col_nifty, col_sensex = st.columns(2)
    def render_card(col, quote, emoji):
        with col:
            if not quote.get("ok"):
                st.error(f"{emoji} Data nahi mila")
                return None, None
            info = best_strike_and_chance(quote)
            # ADVANCE: RSI, ATR, Volume Ratio, ORB nikalo - Brain V9 ke liye
            df = quote.get("df")
            try:
                rsi_val = calculate_rsi(df["Close"].tolist()) if df is not None and len(df) > 5 else 50.0
                atr_val = calculate_atr(df) if df is not None else 0.0
                vol_ratio = calculate_volume_ratio(df) if df is not None else 1.0
                orb = calculate_orb(df) if df is not None else {"break": ""}
            except Exception:
                rsi_val, atr_val, vol_ratio, orb = 50.0, 0.0, 1.0, {"break": ""}
            extra = {"volume_ratio": vol_ratio, "rsi": rsi_val, "orb_break": orb.get("break",""), "atr": atr_val, "gap_pct": 0.0, "oi_bias": "NEUTRAL", "news_mood": news_sum['mood']}
            brain_data = get_brain_data_for_signal(quote["price"], quote["vwap"], quote["change_pct"], extra_context=extra)
            st.markdown(f"### {emoji} {quote['name']}")
            st.metric("Price (IST)", f"₹{quote['price']:,}", f"{quote['change']} ({quote['change_pct']}%)")
            st.write(f"**VWAP:** ₹{quote['vwap']} | **Volume:** {quote['volume']:,} | **Vol Ratio:** {vol_ratio}x | **RSI:** {rsi_val} | **ATR:** {atr_val} | **ORB:** {orb.get('break','-') or 'No Break'}")
            st.write(f"**Movement Score:** {info['score']}/100 | **Formula Score:** {brain_data.get('formula_score','-')} | **Hybrid (Formula+Kimi):** {brain_data.get('hybrid_score','-')}")
            st.progress(info['score']/100)
            st.write(f"**Kitna Movement:** {info['move_pts']} pts | **Chance:** {info['chance_pct']}%")
            st.write(f"**Direction:** {info['direction']}")
            st.success(f"🎯 **BEST STRIKE: {info['atm_strike']} {info['best_type']}**")
            # Theta/Delta
            theta = estimate_theta_delta(quote["price"], info['atm_strike'], info['best_type'], days_to_expiry=2)
            st.write(f"**Theta/Delta:** Delta {theta['delta']} | Theta/Day ₹{theta['theta_per_day']} | {theta.get('warning','')}")
            st.info(f"🧠 Brain V9: {brain_data['skill']} - {brain_data['suggestion']} | Kimi Used: {brain_data.get('ai_used')} | Kimi Bias: {brain_data.get('ai_bias')}")
            if brain_data.get("score_breakdown"):
                st.caption(f"Score Breakdown: {brain_data['score_breakdown']}")
            st.caption(f"News: {news_sum['mood']} | {' | '.join(info['reasons'])}")
            return quote, info
    nifty_q, nifty_info = render_card(col_nifty, nifty, "🟢")
    sensex_q, sensex_info = render_card(col_sensex, sensex, "🔴")

    st.divider()
    st.subheader("🏆 TOP 5 - 200+ Option Stocks me se Jisme Sabse Zyada Movement Aane Wala Hai")
    st.caption("200+ Option Stocks track ho rahe hain. Top 5 upar hai, uske bagal me Score hai. Jiska 100% aayega, wo apne aap Telegram par chala jayega.")
    with st.spinner("200+ Stocks track ho rahe hain..."):
        stocks = track_all_stocks()
    if stocks:
        top5 = get_top5(stocks)
        cols = st.columns(5)
        for i, s in enumerate(top5):
            with cols[i]:
                st.markdown(f"### #{i+1} {s['name']}")
                st.metric("Price", f"₹{s['price']}", f"{s['change_pct']}%")
                st.write(f"**Score: {s['score']}/100**")
                st.progress(s['score']/100)
                st.write(f"Chance: {s['chance_pct']}%")
                st.write(f"{s['direction']}")
                st.success(f"Strike: {s['atm_strike']} {s['best_type']}")
                st.caption(f"Move: {s['move_pts']} pts")
        if auto_telegram_100 and open_status:
            for s in stocks:
                if s['score'] == 100:
                    key = f"auto_sent_{s['name']}_{ist_now().strftime('%Y-%m-%d_%H')}"
                    if key not in st.session_state:
                        est_prem = round(s['price']*0.015, 2)
                        s_temp = suggest_entry_exit(est_prem, "CE" if s['best_type']=="CE" else "PE")
                        is_valid, rr, reasons = brain_validate_signal(s['price'], s['vwap'], s['change_pct'], 1.6, news_sum['mood'], s['score'], s_temp['entry'], s_temp['target1'], s_temp['stoploss'], s['best_type'], extra_context={"strike": s['atm_strike'], "days_to_expiry": 2}, capital=capital)
                        st.write(f"**🤖 {s['name']} 100% aaya! AI Check (Formula + Kimi + Theta + Position):**")
                        for r in reasons:
                            st.write(f"- {r}")
                        st.write(f"**Risk-Reward: {rr}:1**")
                        if is_valid:
                            signal = {"Date": ist_now().strftime("%Y-%m-%d"), "Time": ist_now().strftime("%H:%M:%S"), "Symbol": s['name'], "Strike": s['atm_strike'], "Type": s['best_type'], "Entry": s_temp['entry'], "Target1": s_temp['target1'], "Target2": s_temp['target2'], "Stoploss": s_temp['stoploss'], "Reason": " | ".join(s['reasons']) + f" | AI Validated RR {rr}:1 | 100% Score", "Expert_Score": s['score'], "News_Mood": news_sum['mood'], "Market_Score": s['score']}
                            saved = save_to_report(symbol=s['name'], strike=s['atm_strike'], otype=s['best_type'], entry=s_temp['entry'], target1=s_temp['target1'], target2=s_temp['target2'], stoploss=s_temp['stoploss'], reason=signal["Reason"], expert_score=s['score'], news_mood=news_sum['mood'])
                            res = send_daily_signal(signal)
                            if res["ok"]:
                                st.success(f"📩 {s['name']} 100% - Auto Telegram bhej diya! Entry {s_temp['entry']} | Target {s_temp['target1']} | SL {s_temp['stoploss']} | RR {rr}:1")
                            else:
                                st.error(res["msg"])
                            st.session_state[key] = True
                        else:
                            st.warning(f"⚠️ {s['name']} 100% tha lekin AI Check Fail - Signal nahi bheja.")
                    else:
                        st.info(f"✅ {s['name']} ka 100% wala Signal is ghante me pehle hi bheja ja chuka hai.")
        st.subheader(f"📋 Saare 200+ Stocks - Score ke hisaab se Sorted (Total: {len(stocks)})")
        df_stocks = pd.DataFrame(stocks)
        st.dataframe(df_stocks[["name","price","change_pct","score","chance_pct","move_pts","direction","atm_strike","best_type"]], use_container_width=True)
        best_opt = best_stock_for_option(stocks, capital)
        if best_opt:
            bs = best_opt["stock"]
            st.subheader(f"🎯 BEST STOCK OPTION SUGGESTION - Capital ₹{capital} ke hisaab se")
            st.write(f"**Stock:** {bs['name']} | **Strike:** {bs['atm_strike']} {bs['best_type']} | **Est Premium:** ₹{best_opt['est_premium']}")
            s2 = suggest_entry_exit(best_opt['est_premium'], "CE" if bs['best_type']=="CE" else "PE")
            rr, rr_ok = calculate_rr(s2['entry'], s2['target1'], s2['stoploss'])
            pos = calculate_position_size(capital, s2['entry'], s2['stoploss'], risk_percent=1.0)
            st.write(f"**Entry:** {s2['entry']} | **Target 1:** {s2['target1']} | **Target 2:** {s2['target2']} | **SL:** {s2['stoploss']} | **Risk-Reward:** {rr}:1 - {'✅ Suitable' if rr_ok else '❌ Risk zyada'}")
            st.write(f"**Position Sizing (1% Risk):** Qty ~{pos['qty']} | Risk ₹{pos['risk_amount']} | Max Loss ₹{pos['max_loss']}")
            if open_status and bs['score'] >= 55 and rr_ok:
                if st.button(f"✅ {bs['name']} ka Signal Save + Telegram"):
                    is_valid, rr2, reasons = brain_validate_signal(bs['price'], bs['vwap'], bs['change_pct'], 1.6, news_sum['mood'], bs['score'], s2['entry'], s2['target1'], s2['stoploss'], bs['best_type'], extra_context={"strike": bs['atm_strike'], "days_to_expiry": 2}, capital=capital)
                    for r in reasons:
                        st.write(f"- {r}")
                    if is_valid:
                        signal = {"Date": ist_now().strftime("%Y-%m-%d"), "Time": ist_now().strftime("%H:%M:%S"), "Symbol": bs['name'], "Strike": bs['atm_strike'], "Type": bs['best_type'], "Entry": s2['entry'], "Target1": s2['target1'], "Target2": s2['target2'], "Stoploss": s2['stoploss'], "Reason": " | ".join(bs['reasons']) + f" | AI Validated RR {rr2}:1", "Expert_Score": bs['score'], "News_Mood": news_sum['mood'], "Market_Score": bs['score']}
                        saved = save_to_report(symbol=bs['name'], strike=bs['atm_strike'], otype=bs['best_type'], entry=s2['entry'], target1=s2['target1'], target2=s2['target2'], stoploss=s2['stoploss'], reason=signal["Reason"], expert_score=bs['score'], news_mood=news_sum['mood'])
                        st.success(f"💾 Save ho gaya! IST {saved['Time']}")
                        res = send_daily_signal(signal)
                        st.success("📩 Telegram bhej diya!") if res["ok"] else st.error(res["msg"])
                    else:
                        st.warning("AI Check Fail - Signal nahi bheja.")
        else:
            st.warning("Abhi koi Stock 55+ par nahi hai - NO TRADE.")
    else:
        st.info("Stocks ka data nahi mila.")

    st.divider()
    st.subheader("🎯 NIFTY ka Signal - Pehle Nifty")
    if not open_status:
        st.warning("Market band hai, Signal nahi banega.")
    elif nifty_q and nifty_info and nifty_info["score"] >= 55:
        prem_est = 120
        s = suggest_entry_exit(prem_est, "CE" if nifty_info["best_type"]=="CE" else "PE")
        rr, rr_ok = calculate_rr(s['entry'], s['target1'], s['stoploss'])
        pos = calculate_position_size(capital, s['entry'], s['stoploss'], risk_percent=1.0)
        st.write(f"**NIFTY Spot:** {nifty_q['price']} | **ATM:** {nifty_info['atm_strike']} | **Premium:** ₹{prem_est}")
        st.write(f"**Entry:** {s['entry']} | **Target 1:** {s['target1']} | **Target 2:** {s['target2']} | **SL:** {s['stoploss']} | **RR:** {rr}:1 | **Qty (1% Risk):** {pos['qty']}")
        if st.button("✅ NIFTY Signal Save + Telegram"):
            is_valid, rr2, reasons = brain_validate_signal(nifty_q["price"], nifty_q["vwap"], nifty_q["change_pct"], 1.5, news_sum["mood"], nifty_info["score"], s['entry'], s['target1'], s['stoploss'], nifty_info["best_type"], extra_context={"strike": nifty_info["atm_strike"], "days_to_expiry": 2}, capital=capital)
            for r in reasons:
                st.write(f"- {r}")
            if is_valid:
                signal = {"Date": ist_now().strftime("%Y-%m-%d"), "Time": ist_now().strftime("%H:%M:%S"), "Symbol": "NIFTY", "Strike": nifty_info["atm_strike"], "Type": nifty_info["best_type"], "Entry": s['entry'], "Target1": s['target1'], "Target2": s['target2'], "Stoploss": s['stoploss'], "Reason": " | ".join(nifty_info["reasons"]), "Expert_Score": nifty_info["score"], "News_Mood": news_sum["mood"], "Market_Score": nifty_info["score"]}
                saved = save_to_report(symbol="NIFTY", strike=nifty_info["atm_strike"], otype=nifty_info["best_type"], entry=s['entry'], target1=s['target1'], target2=s['target2'], stoploss=s['stoploss'], reason=signal["Reason"], expert_score=nifty_info["score"], news_mood=news_sum["mood"])
                st.success(f"💾 Save ho gaya! IST {saved['Time']}")
                res = send_daily_signal(signal)
                st.success("📩 Telegram bhej diya!") if res["ok"] else st.error(res["msg"])
            else:
                st.warning("AI Check Fail - Signal nahi bheja.")
    elif nifty_q and nifty_info:
        st.warning(f"Score {nifty_info['score']} hai, 55 se kam - NO TRADE.")

elif page == "📊 REPORT - Memory + History + P&L":
    st.title(f"📊 REPORT - IST {ist_now_str('%H:%M:%S')} - {ist_now_str('%Y-%m-%d')}")
    st.caption("Memory + History + P&L ek hi Page me.")
    df = load_report()
    if df.empty:
        st.info("Abhi koi Report nahi hai.")
    else:
        today = ist_now().strftime("%Y-%m-%d")
        today_df = df[df["Date"] == today] if "Date" in df.columns else pd.DataFrame()
        st.subheader("📅 Aaj Kya Report Aaya Tha? (IST)")
        if not today_df.empty:
            st.dataframe(today_df, use_container_width=True)
        else:
            st.write("Aaj ka koi Report nahi hai.")
        summ = make_report_summary(df)
        c1,c2,c3,c4 = st.columns(4)
        c1.metric("Total", summ["total"])
        c2.metric("Win Rate", f"{summ['win_rate']}%")
        c3.metric("Net P&L", f"Rs {summ['net']}")
        c4.metric("Open", summ["open"])
        st.dataframe(summ["daily"], use_container_width=True)
        st.subheader("📜 Puri History + Edit")
        st.dataframe(df, use_container_width=True)
        st.subheader("✏️ Edit Karo")
        idx_list = df.index.tolist()
        sel = st.selectbox("Kaunsi Row?", idx_list)
        row = df.loc[sel]
        st.write(f"Selected: {row['Date']} {row['Time']} | {row['Symbol']} {row['Strike']} {row['Type']} | Entry {row['Entry']} | Target {row['Target1']} | SL {row['Stoploss']}")
        col1,col2,col3 = st.columns(3)
        with col1:
            new_entry = st.text_input("Nayi Entry", value="")
            new_target = st.text_input("Naya Target1", value="")
        with col2:
            new_sl = st.text_input("Naya SL", value="")
            exit_price = st.number_input("Exit Price", value=0.0)
        with col3:
            choice = st.radio("Kya Hua?", ["Abhi PENDING","Target Hit Hua - SL auto hatega","SL Hit Hua - Target auto hatega"])
            notes = st.text_input("Notes", value="")
        if st.button("💾 Edit Save Karo"):
            th = "YES" if "Target Hit" in choice else "PENDING" if "PENDING" in choice else None
            sh = "YES" if "SL Hit" in choice else "PENDING" if "PENDING" in choice else None
            if "PENDING" in choice:
                th, sh = "PENDING","PENDING"
            ok, msg = edit_report_row(sel, new_entry=new_entry if new_entry!="" else None, new_target1=new_target if new_target!="" else None, new_stoploss=new_sl if new_sl!="" else None, target_hit=th, sl_hit=sh, exit_price=exit_price if exit_price!=0 else None, notes=notes)
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)
        st.download_button("⬇️ Report CSV", data=df.to_csv(index=False).encode("utf-8"), file_name="signals_history.csv", mime="text/csv")

elif page == "🧠 ADVANCE BRAIN":
    st.title("🧠 ADVANCE BRAIN V9 - Kimi + Formula Hybrid")
    st.caption(f"Kimi {kimi_status} | Formula: VWAP 20 + Volume 20 + RSI 15 + ORB 15 + Gap 10 + OI 10 + News 10 = 100 | Hybrid = Formula 70% + Kimi 30%")
    brain = load_brain_all()
    st.write(f"Level: **{brain.get('level','')}** | Scans: {brain.get('total_scans',0)} | News: {brain.get('news_seen',0)} | Repo se seekha: {brain.get('repos_learned_count',0)} | Last Run IST: {brain.get('last_run','')}")
    intel = brain.get("latest_intel", {})
    st.subheader("📰 Kimi News + Macro Intel (15 min Cache)")
    st.write(f"**Bias:** {intel.get('market_bias','-')} | **Risk:** {intel.get('risk_level','-')} | **Report Impact:** {intel.get('report_impact','-')} | **AI Used:** {intel.get('ai_used')}")
    st.write(f"**Summary:** {intel.get('summary','-')}")
    if intel.get("key_points"):
        for kp in intel["key_points"]:
            st.write(f"- {kp}")
    if intel.get("high_impact_events"):
        st.warning(f"High-Impact: {intel['high_impact_events']}")
    st.write("**Skills jo Brain ne seekhi hain (8 Skills):**")
    for k,v in brain.get("skills_detail", {}).items():
        st.write(f"- **{k}:** {v}")
    st.write("**Brain ka Data - Kahan Entry, Kahan SL, Kab Movement:**")
    for l in brain.get("learnings", [])[-15:]:
        st.write(f"- {l}")
    st.write("**Patterns:**")
    st.json(brain.get("patterns", {}))
    if st.button("🔄 Brain ko Abhi GitHub Repo se Aur Seekhao (Background)"):
        n = learn_from_github_repos_auto()
        st.success(f"Brain ne {n} nayi strategies seekh li. Link nahi dikha raha, sirf Data save hua hai.")
        st.rerun()
    # Kimi Test Button - V9.2 COOLDOWN - 429 se bachne ke liye
    st.subheader("🧪 Kimi Test - 429 Cooldown Ke Saath")
    # Cooldown dikhao - agar Cooldown me hai to Test mat dabao
    try:
        from brain import get_kimi_cooldown_info, test_kimi_connection
        cool = get_kimi_cooldown_info()
        if cool.get("in_cooldown"):
            st.error(f"⏳ Kimi Cooldown me hai - {cool.get('remaining_text')} | Reason: {cool.get('reason')}")
            st.warning("⚠️ Abhi Test mat dabao, App ko Refresh mat karo, warna 429 aur badhega. Cooldown khatam hone tak Formula Only mode me chalega - Signal phir bhi Formula se banega, Kimi ke bina bhi chalega.")
            st.info("💡 429 ka matlab Key SAHI hai! Base SAHI hai! Model SAHI hai! Bas tumne Kimi ko bahut jaldi-jaldi request bhej di, isliye Kimi ne 15 min ke liye rok diya. Ye Kimi ke Free Plan ka Limit hai - 1 min me 1 call se zyada mat karo.")
        else:
            st.success("✅ Kimi Cooldown nahi hai - Test kar sakte ho, lekin 1 min me 1 baar se zyada mat dabao.")
    except Exception:
        cool = {"in_cooldown": False}
    st.caption("Pehle wala Test sirf 'Jawab nahi aaya' bolta tha. Ab ye Test poora Debug dikhayega + Cooldown bhi batayega.")
    # Cooldown me hai to Button disable jaisa dikhao - phir bhi dabayega to test_kimi_connection khud rok dega
    test_disabled = cool.get("in_cooldown", False) if isinstance(cool, dict) else False
    if st.button("🔍 Kimi Connection Test Karo - Debug Ke Saath", disabled=test_disabled):
        try:
            from brain import test_kimi_connection
            with st.spinner("Kimi se connect ho raha hoon... .ai aur .cn dono try kar raha hoon..."):
                result = test_kimi_connection()
            st.write("**Debug Result:**")
            st.json(result)
            if result.get("ok"):
                st.success(f"✅ Kimi Connected! Base: {result.get('working_base')} | Model: {result.get('working_model')} | Key: {result.get('key_preview')} | Jawab: {result.get('response')}")
                st.info("🎉 Ab Kimi kaam kar raha hai! Ab se Kimi + Formula Hybrid Score banega.")
            else:
                st.error(f"❌ Kimi Fail - Status: {result.get('status')} | Key: {result.get('key_preview')}")
                st.write(f"**Wajah:** {result.get('error')}")
                st.write(f"**Fix:** {result.get('fix')}")
                if result.get("status") == 429:
                    st.warning("👉 429 ka matlab Key SAHI hai! Bas Limit khatam ho gaya. 15 min ruko, Test mat dabao, Refresh mat karo. Cooldown khatam hone ke baad khud kaam karega. Tab tak Formula Only mode me Signal banega.")
                    st.info("💡 Free Plan me Limit kam hota hai - Isliye naya code ab 1 min me 1 call se zyada nahi karega, aur 429 aate hi 15 min Cooldown laga dega taaki limit aur na badhe.")
                elif result.get("status") == 401:
                    st.warning("👉 401 ka matlab Key galat hai ya expire ho gayi hai. Moonshot site se nayi Key banao.")
                elif result.get("status") == 404:
                    st.warning("👉 404 ka matlab Model ya Base URL galat hai. Secrets me KIMI_BASE_URL / KIMI_MODEL hai to usko hata do.")
                elif not result.get("key_found"):
                    st.warning("👉 Key hi nahi mili. Secrets me KIMI_API_KEY = \"sk-...\" likho.")
        except Exception as e:
            st.error(f"Test me Error: {e}")
            st.info("App crash nahi hoga - Formula Only mode me chalega.")

    try:
        snap = pd.read_csv("data/market_snapshots.csv", encoding="utf-8")
        st.subheader("Market Snapshots - IST Time me")
        st.dataframe(snap.tail(20), use_container_width=True)
    except Exception:
        st.info("Abhi koi snapshot nahi hai.")
