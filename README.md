# Smart Eye - Nifty / Sensex / Stock Options Tracker
Streamlit + GitHub ready project. `app.py` hi main file hai.

## GitHub + Streamlit Cloud par kaise chalaye
1. Is folder ke saare files ko apne GitHub repo me upload karo.
2. https://share.streamlit.io par jao -> New app -> Repo select karo -> Main file: `app.py` -> Deploy
3. App live ho jayegi. Koi server khareedne ki zaroorat nahi.

## Features
- Dashboard (Halka Page): Nifty 50, Sensex, Bank Nifty live price, change, VWAP, Volume spike
- Nifty / Sensex Tracker: 5 min / 10 min / 30 min Early Warning - VWAP breakout + Volume + OI logic se
- Option Chain: NSE se live chain, Strike, Premium, OI, IV - Capital ke hisab se filter
- Stock Options Scanner: Nifty 50 stocks me se agle 5-10 min me momentum wale options dhoondhta hai
- Smart Eye: Delta, Theta, Gamma, Vega, Rho + Momentum + News score milake BUY / SELL / WAIT decision
- News Research: Google News RSS se Nifty / Stock ki news, sentiment score
- Capital Planner: Entry 10, Target 20, SL 8 jaise example se Risk:Reward aur Lot Size calculator

## IMPORTANT - Risk Disclaimer
Ye app future predict NAHI karti. Market me 100% guarantee wala koi signal nahi hota.
Smart Eye sirf indicators (Price + Volume + OI + Greeks + News) se probability batata hai.
Real paisa lagane se pehle paper trading karo. Option trading me poora capital doob sakta hai.
IndMoney / NSE ka data scrape nahi karte - NSE Official API + Yahoo Finance ka public data use hota hai.

## Telegram Alert kaise lagaye
1. Telegram me @BotFather se bot banao, token copy karo
2. Apne bot ko message bhejo, https://api.telegram.org/bot<TOKEN>/getUpdates se chat_id nikalo
3. Streamlit Cloud -> App -> Settings -> Secrets me daalo:
TELEGRAM_TOKEN = "xxx"
TELEGRAM_CHAT_ID = "xxx"
4. Sidebar me "Telegram Alert ON" karo. Jab Smart Eye ko strong signal milega, Telegram par Entry / Target / SL aa jayega.

## Files
- app.py - Main UI, saare pages
- data_engine.py - Nifty / Sensex / Stocks + NSE Option Chain fetch
- greeks.py - Black-Scholes se Delta, Theta, Gamma, Vega, Rho
- smart_eye.py - Signal engine - 5/10/15/30 min early warning logic
- news_engine.py - News research + sentiment
- utils.py - Capital / Lot / Risk calculator
