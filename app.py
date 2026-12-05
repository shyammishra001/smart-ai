# app.py - Smart Eye Main App - GitHub + Streamlit Cloud ready
import streamlit as st
import pandas as pd
import plotly.express as px
import requests

from data_engine import get_index_quote, get_stock_quote, get_nse_option_chain, NIFTY50_STOCKS
from greeks import all_greeks, explain_greeks
from smart_eye import early_warning, suggest_entry_exit, pick_strike_for_capital
from news_engine import get_news, news_summary
from utils import position_size, risk_reward, lots_for_capital

st.set_page_config(page_title="Smart Eye - Nifty Options Tracker", layout="wide", page_icon="👁️")

# ---- Sidebar - Capital & Settings ----
st.sidebar.title("👁️ Smart Eye")
st.sidebar.caption("Nifty / Sensex / Stock Options Tracker")
page = st.sidebar.radio("Page Chuniye", ["🏠 Halka Dashboard", "📈 Nifty / Sensex Tracker", "⛓️ Option Chain + Capital Filter", "🔍 Stock Options Scanner", "👁️ Smart Eye - Buy / Sell Decision", "📰 News Research", "🧮 Capital Planner"])

st.sidebar.divider()
capital = st.sidebar.number_input("Aapka Capital (Rs)", value=50000, step=5000)
risk_pct = st.sidebar.slider("Ek Trade me Risk %", 1, 5, 2)
lot_size = st.sidebar.number_input("Nifty Lot Size", value=50, step=5)
telegram_on = st.sidebar.toggle("Telegram Alert ON (Secrets me token daalo)", value=False)
auto_refresh = st.sidebar.checkbox("Auto Refresh (30 sec)", value=False)
if auto_refresh:
    st.sidebar.caption("Streamlit Cloud me auto-refresh ke liye page ko refresh karo ya st_autorefresh use karo.")

st.sidebar.divider()
st.sidebar.warning("⚠️ Disclaimer: Ye app future predict NAHI karti. Signal sirf probability hai. Pehle paper trading karo. Option me poora capital doob sakta hai.")

def send_telegram(msg):
    try:
        token = st.secrets["TELEGRAM_TOKEN"]
        chat_id = st.secrets["TELEGRAM_CHAT_ID"]
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        requests.post(url, data={"chat_id": chat_id, "text": msg}, timeout=5)
        return True
    except Exception:
        return False

# ================= HOME - HALKA DASHBOARD =================
if page == "🏠 Halka Dashboard":
    st.title("🏠 Halka Dashboard - Sab Kuch Ek Jagah")
    st.caption("Light page - Nifty, Sensex, Bank Nifty + Smart Eye ka quick signal")
    c1, c2, c3 = st.columns(3)
    nifty = get_index_quote("^NSEI")
    sensex = get_index_quote("^BSESN")
    bank = get_index_quote("^NSEBANK")
    for col, data, name in [(c1, nifty, "NIFTY 50"), (c2, sensex, "SENSEX"), (c3, bank, "BANK NIFTY")]:
        if data:
            col.metric(name, f"{data['price']}", f"{data['change']} ({data['change_pct']}%)")
            col.caption(f"VWAP: {data['vwap']} | {'VWAP ke UPAR ✅' if data['above_vwap'] else 'VWAP ke NEECHE ❌'}")
            col.caption(f"Volume: {data['volume']:,}")
    st.divider()
    if nifty and not nifty["df"].empty:
        st.subheader("Nifty 50 - Aaj ka Chart (5-min)")
        fig = px.line(nifty["df"], x=nifty["df"].index, y="Close", title="Nifty 50 - 5 min Candles Close")
        st.plotly_chart(fig, use_container_width=True)
        ew = early_warning(nifty["df"], "5 min")
        st.info(f"👁️ Smart Eye 5-min: **{ew['signal']}** | Score: {ew['score']}/95 | Volume Spike: {ew['vol_spike']}x")
        for r in ew["reasons"]:
            st.write(f"- {r}")
        if telegram_on and ew["score"] >= 70:
            send_telegram(f"Smart Eye ALERT: Nifty {ew['signal']} Score {ew['score']} Price {nifty['price']}")
            st.success("Telegram alert bhej diya!")

    st.subheader("Aaj Kya Karna Hai? - 3 Rules")
    st.write("1. **VWAP ke upar + Volume spike** = Buy side dekho, neeche = Sell side")
    st.write("2. **Capital ka 20% se zyada** ek trade me mat lagao")
    st.write("3. **SL ke bina** kabhi option mat kharido - SL hit ho to turant exit")

# ================= NIFTY / SENSEX TRACKER =================
elif page == "📈 Nifty / Sensex Tracker":
    st.title("📈 Nifty / Sensex - 5 / 10 / 30 Min Early Warning")
    st.caption("Ye 30 min pehle 'pakka move' nahi batata. Ye batata hai ki move banne ke early signs aa rahe hain ya nahi.")
    sym = st.selectbox("Index Chuniye", ["^NSEI - Nifty 50", "^BSESN - Sensex", "^NSEBANK - Bank Nifty"])
    code = sym.split(" - ")[0]
    data = get_index_quote(code)
    if data and not data["df"].empty:
        st.metric(sym, data["price"], f"{data['change']} ({data['change_pct']}%)")
        for tf in ["5 min", "10 min", "30 min"]:
            ew = early_warning(data["df"], tf)
            with st.expander(f"{tf} - {ew['signal']} | Score {ew['score']}"):
                for r in ew["reasons"]:
                    st.write(f"- {r}")
        st.plotly_chart(px.line(data["df"], x=data["df"].index, y="Close", title=f"{sym} - 5 min"), use_container_width=True)
        st.warning("30-min Early Warning ka matlab: Agar 30 min se Volume badh raha hai + Price VWAP ke paas atak gaya hai, to bada move aane wala ho sakta hai. Lekin direction tabhi confirm hota hai jab VWAP break hota hai.")
    else:
        st.error("Data nahi mila. Market band ho sakti hai ya internet issue hai.")

# ================= OPTION CHAIN =================
elif page == "⛓️ Option Chain + Capital Filter":
    st.title("⛓️ Option Chain - Capital ke Hisab se Strike Chuniye")
    idx = st.selectbox("Index", ["NIFTY", "BANKNIFTY", "FINNIFTY"])
    chain, spot = get_nse_option_chain(idx)
    st.metric(f"{idx} Spot", spot)
    st.dataframe(chain, use_container_width=True)
    st.subheader(f"💰 Aapke Capital Rs {capital:,} ke liye Best Strikes")
    otype = st.radio("Type", ["CE - Call (Upar jayega)", "PE - Put (Neeche jayega)"], horizontal=True)
    otype_code = "CE" if "CE" in otype else "PE"
    picks = pick_strike_for_capital(chain, spot, capital, otype_code, lot_size)
    if picks:
        for p in picks:
            s = suggest_entry_exit(p["premium"], otype_code)
            st.success(f"Strike {p['strike']} {otype_code} | Premium Rs {p['premium']} | 1 Lot Cost Rs {p['cost_per_lot']} | OI {p['oi']} | IV {p['iv']}% | Entry {s['entry']} | Target {s['target1']} / {s['target2']} | SL {s['stoploss']}")
            g = all_greeks(spot, p["strike"], 3, option_type=otype_code)
            st.caption(f"Greeks: Delta {g['Delta']} | Theta {g['Theta']} (roz ghatega) | Gamma {g['Gamma']} | Vega {g['Vega']}")
    else:
        st.error("Koi strike aapke capital ke 20% me fit nahi hui. Capital badhao ya premium kam wala OTM strike dekho.")

# ================= STOCK SCANNER =================
elif page == "🔍 Stock Options Scanner":
    st.title("🔍 Stock Options Scanner - Agle 5-10 Min Me Kisme Move?")
    st.caption("Nifty 50 ke stocks ko scan karta hai - jisme Volume + Momentum sabse zyada hai, usko upar dikhata hai.")
    if st.button("Scan Karo (20 Stocks)"):
        results=[]
        with st.spinner("Scanning... 20-30 sec lag sakta hai"):
            for sym in NIFTY50_STOCKS:
                q = get_stock_quote(sym)
                if q and not q["df"].empty:
                    ew = early_warning(q["df"], "5 min")
                    results.append({"Stock": sym, "Price": q["price"], "Change %": q["change_pct"], "Smart Eye Score": ew["score"], "Signal": ew["signal"]})
        df = pd.DataFrame(results).sort_values("Smart Eye Score", ascending=False)
        st.dataframe(df, use_container_width=True)
        if not df.empty:
            top = df.iloc[0]
            st.success(f"Top Pick Abhi: **{top['Stock']}** | Price {top['Price']} | Score {top['Smart Eye Score']} | {top['Signal']}")
            st.info("Iska matlab ye nahi ki turant kharid lo. Is stock ki News + Option Chain bhi check karo (Smart Eye page par).")

# ================= SMART EYE =================
elif page == "👁️ Smart Eye - Buy / Sell Decision":
    st.title("👁️ Smart Eye - Kaunsa Option Khareede, Kaunsa Beche?")
    st.caption("Delta, Theta, Gamma, Vega + Momentum + News - sab milake decision")
    col1, col2 = st.columns(2)
    with col1:
        spot = st.number_input("Spot Price (Nifty / Stock)", value=24500.0)
        strike = st.number_input("Strike Price", value=24500.0)
        premium = st.number_input("Option Premium (Rs)", value=100.0)
        days = st.number_input("Expiry tak Din", value=3)
        iv = st.slider("IV %", 5, 60, 18)
    with col2:
        otype = st.selectbox("Option Type", ["CE", "PE"])
        g = all_greeks(spot, strike, days, sigma=iv/100, option_type=otype)
        st.write("### Greeks")
        st.json(g)
        st.write("**Matlab:**")
        for k, v in explain_greeks().items():
            st.caption(f"**{k}:** {v}")
    s = suggest_entry_exit(premium, otype)
    st.divider()
    st.subheader("🎯 Smart Eye Decision")
    # Simple decision logic
    delta = abs(g["Delta"])
    theta_loss = abs(g["Theta"])
    if delta >= 0.5 and theta_loss < premium*0.15:
        st.success(f"✅ BUY karne layak lag raha hai - Delta strong ({g['Delta']}), Theta loss kam hai")
    elif delta < 0.3:
        st.warning("⚠️ Delta bahut kam hai - Ye option hilenga hi nahi. ATM ke paas wala strike lo.")
    elif theta_loss > premium*0.25:
        st.error("❌ Theta bahut zyada kha raha hai - Expiry paas hai, mat kharido. Agle expiry lo ya sell side socho.")
    else:
        st.info("🟡 WAIT - Abhi clear signal nahi hai. 5 min ruko, VWAP break ka wait karo.")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("ENTRY", s["entry"])
    c2.metric("TARGET 1", s["target1"])
    c3.metric("TARGET 2", s["target2"])
    c4.metric("STOP LOSS", s["stoploss"])
    st.caption("Example: Agar Entry 10 hai, to Target 20 aur SL 8 wala setup isi logic se banta hai - Risk 2, Reward 10 = 1:5 RR. Real me Target 1.5x rakhna zyada practical hai.")
    if st.button("📩 Is Trade ka Telegram Alert Bhejo"):
        if send_telegram(f"Smart Eye Trade: Strike {strike} {otype} Entry {s['entry']} Target {s['target1']}/{s['target2']} SL {s['stoploss']} Delta {g['Delta']} Theta {g['Theta']}"):
            st.success("Telegram bhej diya!")
        else:
            st.error("Secrets me TELEGRAM_TOKEN / TELEGRAM_CHAT_ID daalo. README dekho.")

# ================= NEWS =================
elif page == "📰 News Research":
    st.title("📰 News Research - Market ka Mood Kya Hai?")
    q = st.text_input("Kis Stock / Index ki News Chahiye?", value="Nifty 50")
    if st.button("News Research Karo"):
        news = get_news(q)
        st.info(news_summary(news))
        for n in news:
            st.write(f"**{n['sentiment']}** ({n['score']}) - [{n['title']}]({n['link']})")
            st.caption(n["published"])
    st.caption("News se Smart Eye ko extra confirm milta hai. Sirf news par trade mat karo - Price hi final hai.")

# ================= CAPITAL PLANNER =================
elif page == "🧮 Capital Planner":
    st.title("🧮 Capital Planner - Entry 10, Target 20, SL 8 Example")
    entry = st.number_input("Entry Price", value=10.0)
    target = st.number_input("Target Price", value=20.0)
    sl = st.number_input("Stop Loss", value=8.0)
    qty = st.number_input("Quantity / Lot Qty", value=50)
    rr = risk_reward(entry, target, sl, qty)
    st.metric("Risk : Reward", f"1 : {rr['rr_ratio']}")
    st.write(f"Risk: Rs {rr['risk']} | Reward: Rs {rr['reward']} | Verdict: **{rr['verdict']}**")
    ps = position_size(capital, risk_pct, entry, sl)
    st.write(f"Aapke Capital Rs {capital:,} aur Risk {risk_pct}% ke hisab se - Max Risk Amount: Rs {ps['risk_amount']} | Safe Qty: {ps['qty']} | Agar SL hit hua to Loss: Rs {ps['max_loss_if_sl_hit']}")
    lf = lots_for_capital(capital, entry, lot_size)
    st.write(f"1 Lot Cost: Rs {lf['cost_per_lot']} | 20% Budget: Rs {lf['max_budget']} | Affordable Lots: {lf['affordable_lots']}")
    st.warning("Kabhi bhi poora capital ek trade me mat lagao. 1-2% risk rule hi lambe time tak bachata hai.")
