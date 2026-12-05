# telegram_sender.py - Daily Signal ko Telegram par bhejne wala Page
# Kaam: Daily ka jo bhi signal aayega, usko Telegram par send karega.
# Ek signal = Ek message. Message me Entry, Target, SL, Reason sab hoga.

import requests
import streamlit as st
from datetime import datetime

def format_signal_message(signal):
    """
    signal = dict jisme Strike, Type, Entry, Target1, Target2, SL, Reason, Expert_Score, News_Mood ho
    """
    msg = f"""👁️ SMART EYE - DAILY SIGNAL
📅 {signal.get('Date', datetime.now().strftime('%Y-%m-%d'))} | ⏰ {signal.get('Time', datetime.now().strftime('%H:%M'))}

📊 {signal.get('Symbol','NIFTY')} {signal.get('Strike','')} {signal.get('Type','CE')}
🎯 ENTRY: Rs {signal.get('Entry','')}
🎯 TARGET 1: Rs {signal.get('Target1','')}
🎯 TARGET 2: Rs {signal.get('Target2','')}
🛑 STOP LOSS: Rs {signal.get('Stoploss','')}

🧠 Expert Score: {signal.get('Expert_Score','')}/100
📰 News Mood: {signal.get('News_Mood','')}
📈 Market Score: {signal.get('Market_Score','')}

❓ KYU AAYA SIGNAL?
{signal.get('Reason','')}

⚠️ Entry hamesha ho jayega, Target/SL baad me History Page par update karo.
Paper trading pehle karo. Ye guarantee nahi hai.
"""
    return msg

def send_to_telegram(message):
    try:
        token = st.secrets.get("TELEGRAM_TOKEN", "")
        chat_id = st.secrets.get("TELEGRAM_CHAT_ID", "")
        if not token or not chat_id:
            return {"ok": False, "msg": "TELEGRAM_TOKEN / TELEGRAM_CHAT_ID Secrets me nahi hai. README me tarika dekho."}
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        r = requests.post(url, data={"chat_id": chat_id, "text": message}, timeout=10)
        if r.status_code == 200:
            return {"ok": True, "msg": "Telegram par signal bhej diya! ✅"}
        else:
            return {"ok": False, "msg": f"Telegram fail: {r.status_code} {r.text[:200]}"}
    except Exception as e:
        return {"ok": False, "msg": f"Error: {e}"}

def send_daily_signal(signal_dict):
    msg = format_signal_message(signal_dict)
    return send_to_telegram(msg)
