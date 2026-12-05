# signal_memory.py - REPORT - Memory+History+P&L - Ek hi File me Teenon Kaam
# Pehle 3 alag the: Signal Memory + Signal History + Signal Report
# Ab ek hi File / ek hi Page: REPORT
# Isme:
# 1. Aaj kya Report aaya tha - kya Entry, SL, Target tha
# 2. Entry / Target / SL Edit kar sakte ho - baad me chahe Entry de do, chahe SL de do, chahe Target de do
# 3. Profit / Loss Report apne aap banti rahegi
# Rule: Target diya to SL auto hat jayega, SL diya to Target auto hat jayega

import os, csv, pandas as pd
from datetime import datetime

CSV_FILE = "data/signals_history.csv"
COLUMNS = ["Date", "Time", "Symbol", "Strike", "Type", "Entry", "Target1", "Target2", "Stoploss",
           "Reason", "Expert_Score", "News_Mood", "Entry_Done", "Status", "Target_Hit", "SL_Hit",
           "Exit_Price", "PnL", "Notes", "Target_Removed", "SL_Removed"]

def ensure_csv():
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(CSV_FILE):
        with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(COLUMNS)
    else:
        try:
            df = pd.read_csv(CSV_FILE, encoding="utf-8")
            for c in COLUMNS:
                if c not in df.columns:
                    df[c] = ""
            df[COLUMNS].to_csv(CSV_FILE, index=False, encoding="utf-8")
        except Exception:
            pass

def save_to_report(symbol, strike, otype, entry, target1, target2, stoploss, reason="", expert_score=0, news_mood="MIXED"):
    ensure_csv()
    now = datetime.now()
    row = {"Date": now.strftime("%Y-%m-%d"), "Time": now.strftime("%H:%M:%S"),
           "Symbol": symbol, "Strike": strike, "Type": otype, "Entry": entry, "Target1": target1, "Target2": target2,
           "Stoploss": stoploss, "Reason": reason, "Expert_Score": expert_score, "News_Mood": news_mood,
           "Entry_Done": "YES", "Status": "OPEN", "Target_Hit": "PENDING", "SL_Hit": "PENDING",
           "Exit_Price": "", "PnL": "", "Notes": "", "Target_Removed": "NO", "SL_Removed": "NO"}
    pd.DataFrame([row]).to_csv(CSV_FILE, mode="a", header=False, index=False, encoding="utf-8")
    return row

def load_report():
    ensure_csv()
    try:
        return pd.read_csv(CSV_FILE, encoding="utf-8")
    except Exception:
        return pd.DataFrame(columns=COLUMNS)

def edit_report_row(row_index, new_entry=None, new_target1=None, new_target2=None, new_stoploss=None,
                    target_hit=None, sl_hit=None, exit_price=None, notes=None):
    """
    Edit wala hissa - Baad me kuch bhi de sakte ho:
    - Entry badalna ho to new_entry do
    - Target dena ho to target_hit = YES do -> SL auto hat jayega
    - SL dena ho to sl_hit = YES do -> Target auto hat jayega
    """
    df = load_report()
    if df.empty or row_index < 0 or row_index >= len(df):
        return False, "Row nahi mili"
    # Entry / Target / SL ko Edit karna
    if new_entry is not None and str(new_entry) != "":
        df.loc[row_index, "Entry"] = new_entry
        df.loc[row_index, "Entry_Done"] = "YES - Edited"
    if new_target1 is not None and str(new_target1) != "":
        df.loc[row_index, "Target1"] = new_target1
    if new_target2 is not None and str(new_target2) != "":
        df.loc[row_index, "Target2"] = new_target2
    if new_stoploss is not None and str(new_stoploss) != "":
        df.loc[row_index, "Stoploss"] = new_stoploss
    # Target / SL ka Auto-Hatne wala Rule
    if target_hit == "YES":
        df.loc[row_index, "Target_Hit"] = "YES"
        df.loc[row_index, "SL_Hit"] = "NO"
        df.loc[row_index, "SL_Removed"] = "YES"
        df.loc[row_index, "Stoploss"] = "REMOVED - Target hit hua"
        df.loc[row_index, "Status"] = "CLOSED-TARGET"
        msg = "Target diya, isliye SL automatic hat gaya ✅"
    elif sl_hit == "YES":
        df.loc[row_index, "SL_Hit"] = "YES"
        df.loc[row_index, "Target_Hit"] = "NO"
        df.loc[row_index, "Target_Removed"] = "YES"
        df.loc[row_index, "Target1"] = "REMOVED - SL hit hua"
        df.loc[row_index, "Target2"] = "REMOVED - SL hit hua"
        df.loc[row_index, "Status"] = "CLOSED-SL"
        msg = "SL diya, isliye Target automatic hat gaya ✅"
    else:
        if target_hit is not None:
            df.loc[row_index, "Target_Hit"] = target_hit
        if sl_hit is not None:
            df.loc[row_index, "SL_Hit"] = sl_hit
        msg = "Edit save ho gaya"
    # PnL
    try:
        entry_val = float(df.loc[row_index, "Entry"])
        exit_val = float(exit_price) if exit_price not in [None, ""] else entry_val
        df.loc[row_index, "Exit_Price"] = exit_val
        df.loc[row_index, "PnL"] = round((exit_val - entry_val) * 50, 2)
    except Exception:
        pass
    if notes is not None:
        df.loc[row_index, "Notes"] = notes
    df.to_csv(CSV_FILE, index=False, encoding="utf-8")
    return True, msg

def make_report_summary(df):
    if df is None or df.empty:
        return {"total": 0, "msg": "Abhi koi Report nahi hai"}
    df2 = df.copy()
    df2["PnL_num"] = pd.to_numeric(df2["PnL"], errors="coerce").fillna(0)
    total = len(df2)
    closed = len(df2[df2["Status"] != "OPEN"])
    target_hit = len(df2[df2["Target_Hit"] == "YES"])
    sl_hit = len(df2[df2["SL_Hit"] == "YES"])
    net = df2["PnL_num"].sum()
    profit = df2[df2["PnL_num"] > 0]["PnL_num"].sum()
    loss = df2[df2["PnL_num"] < 0]["PnL_num"].sum()
    win = round(target_hit / closed * 100, 1) if closed > 0 else 0
    daily = df2.groupby("Date").agg(Total=("Symbol", "count"), Target_Hit=("Target_Hit", lambda x: (x == "YES").sum()),
                                    SL_Hit=("SL_Hit", lambda x: (x == "YES").sum()), Net_PnL=("PnL_num", "sum")).reset_index()
    return {"total": total, "closed": closed, "open": total - closed, "target_hit": target_hit, "sl_hit": sl_hit,
            "net": round(net, 2), "profit": round(profit, 2), "loss": round(loss, 2), "win_rate": win, "daily": daily}


# Aliases for old code compatibility
save_signal = save_to_report
load_signals = load_report
update_signal_result = edit_report_row
