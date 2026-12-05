# signal_memory.py - Signal ko MEMORY me Store karne wala Page
# Kaam: Jo bhi signal aayega, usko GitHub me CSV file bana kar store karte jayega.
# Entry hamesha ho jayega, Target / SL baad me lagana hai.
# CSV Columns: Date, Time, Symbol, Strike, Type, Entry, Target1, Target2, SL, Reason, Expert Score, News Mood, Status, Target Hit?, SL Hit?, Exit Price, P&L

import os
import csv
import pandas as pd
from datetime import datetime

CSV_FILE = "data/signals_history.csv"
COLUMNS = ["Date", "Time", "Symbol", "Strike", "Type", "Entry", "Target1", "Target2", "Stoploss",
           "Reason", "Expert_Score", "News_Mood", "Market_Score",
           "Entry_Done", "Status", "Target_Hit", "SL_Hit", "Exit_Price", "PnL", "Notes"]

def ensure_csv():
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(CSV_FILE):
        with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(COLUMNS)
        return True
    return False

def save_signal(symbol="NIFTY", strike=24500, otype="CE", entry=100, target1=150, target2=200, stoploss=65,
                reason="", expert_score=0, news_mood="MIXED", market_score=0):
    """
    Jab bhi naya signal aaye, isko call karo.
    Entry_Done = YES hamesha, kyunki Entry to hamesha ho hi jayega (tumne bola).
    Target_Hit / SL_Hit = PENDING, baad me History Page se update karoge.
    """
    ensure_csv()
    now = datetime.now()
    row = {
        "Date": now.strftime("%Y-%m-%d"),
        "Time": now.strftime("%H:%M:%S"),
        "Symbol": symbol,
        "Strike": strike,
        "Type": otype,
        "Entry": entry,
        "Target1": target1,
        "Target2": target2,
        "Stoploss": stoploss,
        "Reason": reason,
        "Expert_Score": expert_score,
        "News_Mood": news_mood,
        "Market_Score": market_score,
        "Entry_Done": "YES",
        "Status": "OPEN",
        "Target_Hit": "PENDING",
        "SL_Hit": "PENDING",
        "Exit_Price": "",
        "PnL": "",
        "Notes": ""
    }
    df = pd.DataFrame([row])
    df.to_csv(CSV_FILE, mode="a", header=False, index=False, encoding="utf-8")
    return row

def load_signals():
    ensure_csv()
    try:
        df = pd.read_csv(CSV_FILE, encoding="utf-8")
        return df
    except Exception:
        return pd.DataFrame(columns=COLUMNS)

def update_signal_result(row_index, target_hit="PENDING", sl_hit="PENDING", exit_price="", pnl="", notes="", status="OPEN"):
    """
    History Page se kaam aayega.
    Baad me jab Target ya SL hit ho, to yahan se update karoge.
    Example: Target hit hua to Target_Hit=YES, SL_Hit=NO, Status=CLOSED-TARGET
    """
    df = load_signals()
    if df.empty or row_index < 0 or row_index >= len(df):
        return False
    df.loc[row_index, "Target_Hit"] = target_hit
    df.loc[row_index, "SL_Hit"] = sl_hit
    df.loc[row_index, "Exit_Price"] = exit_price
    df.loc[row_index, "PnL"] = pnl
    df.loc[row_index, "Notes"] = notes
    df.loc[row_index, "Status"] = status
    df.to_csv(CSV_FILE, index=False, encoding="utf-8")
    return True

def get_stats(df):
    if df.empty:
        return {"total": 0, "target_hit": 0, "sl_hit": 0, "pending": 0, "win_rate": 0}
    total = len(df)
    target_hit = len(df[df["Target_Hit"] == "YES"])
    sl_hit = len(df[df["SL_Hit"] == "YES"])
    pending = len(df[df["Status"] == "OPEN"])
    closed = total - pending
    win_rate = round(target_hit / closed * 100, 1) if closed > 0 else 0
    return {"total": total, "target_hit": target_hit, "sl_hit": sl_hit, "pending": pending, "win_rate": win_rate}

def push_csv_to_github():
    """
    GitHub me CSV ko permanent store karne ke liye.
    Streamlit Cloud me file restart par mit sakti hai, isliye GitHub Push zaroori hai.
    Secrets me daalo:
    GITHUB_TOKEN = "ghp_xxx"
    GITHUB_REPO = "username/smart-eye-trader"
    Agar token nahi hai, to ye function batayega ki Download button se CSV download karke GitHub par manually daalo.
    """
    import streamlit as st
    import requests, base64
    try:
        token = st.secrets.get("GITHUB_TOKEN", "")
        repo = st.secrets.get("GITHUB_REPO", "")
        if not token or not repo:
            return {"ok": False, "msg": "GITHUB_TOKEN / GITHUB_REPO Secrets me nahi hai. Tab tak CSV Download karke GitHub par manually daalo."}
        if not os.path.exists(CSV_FILE):
            return {"ok": False, "msg": "Abhi koi CSV nahi hai."}
        with open(CSV_FILE, "rb") as f:
            content = base64.b64encode(f.read()).decode()
        # Pehle file ka sha lo (agar pehle se hai)
        url = f"https://api.github.com/repos/{repo}/contents/data/signals_history.csv"
        headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}
        r = requests.get(url, headers=headers, timeout=10)
        sha = r.json().get("sha", None) if r.status_code == 200 else None
        payload = {"message": f"Update signals {datetime.now().strftime('%Y-%m-%d %H:%M')}", "content": content, "branch": "main"}
        if sha:
            payload["sha"] = sha
        res = requests.put(url, json=payload, headers=headers, timeout=10)
        if res.status_code in [200, 201]:
            return {"ok": True, "msg": "GitHub me CSV save ho gaya!"}
        else:
            return {"ok": False, "msg": f"GitHub push fail: {res.status_code} {res.text[:200]}"}
    except Exception as e:
        return {"ok": False, "msg": f"Error: {e}"}
