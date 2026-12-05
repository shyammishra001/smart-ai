
# app.py - Smart Eye FINAL V7 - 200+ Stocks, Top 5, Auto Telegram 100%, Risk-Reward Check
# 1. 200+ Option Stocks track honge, Top 5 upar dikhenge Score ke saath
# 2. Jiska 100% aaya, wo Background me apne aap Telegram par chala jayega
# 3. Har Signal se pehle AI Check karega: Market Data sahi hai? Suitable hai? Risk-Reward sahi hai? Tabhi Signal dega

import streamlit as st
import pandas as pd
from time_utils import ist_now, ist_now_str
from data_engine import get_real_quote, best_strike_and_chance, is_market_open, get_nse_option_chain
from news_tracker import track_daily_news, get_daily_summary_for_main_page
from brain import background_run, load_brain_all, learn_from_github_repos_auto, get_brain_data_for_signal, brain_validate_signal
from signal_memory import save_to_report, load_report, edit_report_row, make_report_summary
from telegram_sender import send_daily_signal
from stock_tracker import track_all_stocks, get_top5, best_stock_for_option
from smart_eye import suggest_entry_exit
from risk_reward import calculate_rr

st.set_page_config(page_title="Smart Eye FINAL - 200+ Stocks Top 5", layout="wide", page_icon="👁️")

# ===== SIDEBAR - Token yahin, Samne nahi =====
st.sidebar.title("👁️ Smart Eye FINAL V7")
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
        st.sidebar.success("✅ Token save ho gaya! Ab samne se hat jayega.")
        st.rerun()
    st.sidebar.caption("Ek baar daalo, 24 ghante save rahega.")

capital = st.sidebar.number_input("Capital (Rs)", value=50000, step=5000)
auto_telegram_100 = st.sidebar.toggle("📩 100% Score aate hi Auto Telegram bhejo", value=True)
st.sidebar.caption("Background AI hamesha run karega, saari Trade-Related jaankari ikattha karega.")
page = st.sidebar.radio("Page", ["🏠 MAIN PAGE - LIVE", "📊 REPORT - Memory + History + P&L", "🧠 ADVANCE BRAIN"])

if page == "🏠 MAIN PAGE - LIVE":
    st.title(f"🔴 LIVE - IST {ist_now_str('%H:%M:%S')} - {ist_now_str('%Y-%m-%d')}")
    st.caption("Samne sirf Live Data hai. Token Sidebar me hai.")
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
        st.caption(f"🧠 Brain Background me run... Level: {brain['level']} | Scans: {brain['total_scans']} | Repo se seekha: {brain.get('repos_learned_count',0)} strategies | IST: {brain.get('last_run','')}")

    # ===== NIFTY PEHLE, SENSEX BAAD ME =====
    st.subheader("📊 LIVE - Pehle NIFTY (Left) | Baad me SENSEX (Right)")
    col_nifty, col_sensex = st.columns(2)
    def render_card(col, quote, emoji):
        with col:
            if not quote.get("ok"):
                st.error(f"{emoji} Data nahi mila")
                return None, None
            info = best_strike_and_chance(quote)
            brain_data = get_brain_data_for_signal(quote["price"], quote["vwap"], quote["change_pct"])
            st.markdown(f"### {emoji} {quote['name']}")
            st.metric("Price (IST)", f"₹{quote['price']:,}", f"{quote['change']} ({quote['change_pct']}%)")
            st.write(f"**VWAP:** ₹{quote['vwap']} | **Volume:** {quote['volume']:,}")
            st.write(f"**Movement Score:** {info['score']}/100")
            st.progress(info['score']/100)
            st.write(f"**Kitna Movement:** {info['move_pts']} pts | **Chance:** {info['chance_pct']}%")
            st.write(f"**Direction:** {info['direction']}")
            st.success(f"🎯 **BEST STRIKE: {info['atm_strike']} {info['best_type']}**")
            st.info(f"🧠 Brain: {brain_data['skill']} - {brain_data['suggestion']}")
            st.caption(f"News: {news_sum['mood']} | {' | '.join(info['reasons'])}")
            return quote, info
    nifty_q, nifty_info = render_card(col_nifty, nifty, "🟢")
    sensex_q, sensex_info = render_card(col_sensex, sensex, "🔴")

    st.divider()

    # ===== 200+ STOCKS - TOP 5 UPAR =====
    st.subheader("🏆 TOP 5 - 200+ Option Stocks me se Jisme Sabse Zyada Movement Aane Wala Hai")
    st.caption("200+ Option Stocks track ho rahe hain. Top 5 upar hai, uske bagal me Score hai. Jiska 100% aayega, wo apne aap Telegram par chala jayega.")
    with st.spinner("200+ Stocks track ho rahe hain, thoda wait karo... (Batch me fast ho raha hai)"):
        stocks = track_all_stocks()
    if stocks:
        top5 = get_top5(stocks)
        # Top 5 ko bade cards me dikhao - Score bagal me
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
        # Auto Telegram - Jiska 100% aaya
        if auto_telegram_100 and open_status:
            for s in stocks:
                if s['score'] == 100:
                    key = f"auto_sent_{s['name']}_{ist_now().strftime('%Y-%m-%d_%H')}"
                    if key not in st.session_state:
                        # Risk-Reward Check se pehle AI Validate karega
                        est_prem = round(s['price']*0.015, 2)
                        s_temp = suggest_entry_exit(est_prem, "CE" if s['best_type']=="CE" else "PE")
                        # Volume spike approx 1.6 (Top 5 me volume high hai)
                        is_valid, rr, reasons = brain_validate_signal(s['price'], s['vwap'], s['change_pct'], 1.6, news_sum['mood'], s['score'], s_temp['entry'], s_temp['target1'], s_temp['stoploss'], s['best_type'])
                        st.write(f"**🤖 {s['name']} 100% aaya! AI Check:**")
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
                            st.warning(f"⚠️ {s['name']} 100% tha lekin AI Check Fail - Signal nahi bheja. Reason upar dekho.")
                    else:
                        st.info(f"✅ {s['name']} ka 100% wala Signal is ghante me pehle hi bheja ja chuka hai.")
        # Full list - 200+ ka Table
        st.subheader(f"📋 Saare 200+ Stocks - Score ke hisaab se Sorted (Total: {len(stocks)})")
        df_stocks = pd.DataFrame(stocks)
        st.dataframe(df_stocks[["name","price","change_pct","score","chance_pct","move_pts","direction","atm_strike","best_type"]], use_container_width=True)
        # Best Stock Suggestion - Capital ke hisaab se
        best_opt = best_stock_for_option(stocks, capital)
        if best_opt:
            bs = best_opt["stock"]
            st.subheader(f"🎯 BEST STOCK OPTION SUGGESTION - Capital ₹{capital} ke hisaab se")
            st.write(f"**Stock:** {bs['name']} | **Strike:** {bs['atm_strike']} {bs['best_type']} | **Est Premium:** ₹{best_opt['est_premium']}")
            s2 = suggest_entry_exit(best_opt['est_premium'], "CE" if bs['best_type']=="CE" else "PE")
            rr, rr_ok = calculate_rr(s2['entry'], s2['target1'], s2['stoploss'])
            st.write(f"**Entry:** {s2['entry']} | **Target 1:** {s2['target1']} | **Target 2:** {s2['target2']} | **SL:** {s2['stoploss']} | **Risk-Reward:** {rr}:1 - {'✅ Suitable' if rr_ok else '❌ Risk zyada'}")
            st.write("**Brain ka Data:** Entry yahan, SL yahan, Target yahan - Sirf Data, Faisla tumhara.")
            if open_status and bs['score'] >= 55 and rr_ok:
                if st.button(f"✅ {bs['name']} ka Signal Save + Telegram"):
                    # AI Validate phir se
                    is_valid, rr2, reasons = brain_validate_signal(bs['price'], bs['vwap'], bs['change_pct'], 1.6, news_sum['mood'], bs['score'], s2['entry'], s2['target1'], s2['stoploss'], bs['best_type'])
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
        chain, spot_real = get_nse_option_chain("NIFTY")
        prem_est = 120
        if abs(spot_real - nifty_q["price"]) < 500 and not chain.empty:
            atm_row = chain[chain["Strike"] == nifty_info["atm_strike"]]
            if not atm_row.empty:
                prem_est = float(atm_row.iloc[0]["CE_LTP"]) if nifty_info["best_type"]=="CE" else float(atm_row.iloc[0]["PE_LTP"])
        s = suggest_entry_exit(prem_est, "CE" if nifty_info["best_type"]=="CE" else "PE")
        rr, rr_ok = calculate_rr(s['entry'], s['target1'], s['stoploss'])
        brain_d = get_brain_data_for_signal(nifty_q["price"], nifty_q["vwap"], nifty_q["change_pct"])
        st.write(f"**NIFTY Spot:** {nifty_q['price']} | **ATM:** {nifty_info['atm_strike']} | **Premium:** ₹{prem_est}")
        st.write(f"**Entry:** {s['entry']} | **Target 1:** {s['target1']} | **Target 2:** {s['target2']} | **SL:** {s['stoploss']} | **RR:** {rr}:1")
        st.write(f"**Brain:** {brain_d['suggestion']} - {brain_d['skill']}")
        if st.button("✅ NIFTY Signal Save + Telegram"):
            is_valid, rr2, reasons = brain_validate_signal(nifty_q["price"], nifty_q["vwap"], nifty_q["change_pct"], 1.5, news_sum["mood"], nifty_info["score"], s['entry'], s['target1'], s['stoploss'], nifty_info["best_type"])
            for r in reasons:
                st.write(f"- {r}")
            if is_valid:
                signal = {"Date": ist_now().strftime("%Y-%m-%d"), "Time": ist_now().strftime("%H:%M:%S"), "Symbol": "NIFTY", "Strike": nifty_info["atm_strike"], "Type": nifty_info["best_type"], "Entry": s['entry'], "Target1": s['target1'], "Target2": s['target2'], "Stoploss": s['stoploss'], "Reason": " | ".join(nifty_info["reasons"]), "Expert_Score": nifty_info["score"], "News_Mood": news_sum["mood"], "Market_Score": nifty_info["score"]}
                # Fix strike key typo above - handled below
                signal["Strike"] = nifty_info["atm_strike"]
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
        today_df = df[df["Date"] == today]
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
    st.title("🧠 ADVANCE BRAIN - Background Me Seekh Raha Hai")
    st.caption("Link/Star nahi dikhayega. Repo se SEEKH kar Data dega. Har Signal se pehle AI Check karega - Market Data sahi hai? RR sahi hai? Suitable hai?")
    brain = load_brain_all()
    st.write(f"Level: **{brain.get('level','')}** | Scans: {brain.get('total_scans',0)} | News: {brain.get('news_seen',0)} | Repo se seekha: {brain.get('repos_learned_count',0)} strategies | Last Run IST: {brain.get('last_run','')}")
    st.write("**Skills jo Brain ne seekhi hain:**")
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
    try:
        snap = pd.read_csv("data/market_snapshots.csv", encoding="utf-8")
        st.subheader("Market Snapshots - IST Time me")
        st.dataframe(snap.tail(20), use_container_width=True)
    except Exception:
        st.info("Abhi koi snapshot nahi hai.")
