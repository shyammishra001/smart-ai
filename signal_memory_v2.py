# signal_memory_v2.py - V4 - Auto Mutual Exclusion + Auto Report Ready
# Naya Rule jo tumne bola:
# - Jaise hi SL diya -> Target price automatic hat jayega
# - Jaise hi Target diya -> SL automatic hat jayega
# Kyunki ek trade me dono ek saath hit nahi ho sakte. Ek hit hua to dusra khatam.

import os, csv, pandas as pd
from datetime import datetime

CSV_FILE = "data/signals_history.csv"
COLUMNS = ["Date", "Time", "Symbol", "Strike", "Type", "Entry", "Target1", "Target2", "Stoploss",
           "Reason", "Expert_Score", "News_Mood", "Market_Score",
           "Entry_Done", "Status", "Target_Hit", "SL_Hit", "Exit_Price", "PnL", "Notes",
           "Target_Removed", "SL_Removed", "IND_Entry_Saved"]

def ensure_csv():
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(CSV_FILE):
        with open(CSV_FILE, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(COLUMNS)
    else:
        # Purani CSV me naye columns nahi hain to add karo
        try:
            df = pd.read_csv(CSV_FILE, encoding="utf-8")
            for c in COLUMNS:
                if c not in df.columns:
                    df[c] = ""
            df = df[COLUMNS]
            df.to_csv(CSV_FILE, index=False, encoding="utf-8")
        except Exception:
            pass

def save_signal_v2(symbol="NIFTY", strike=24500, otype="CE", entry=100, target1=150, target2=200, stoploss=65,
                   reason="", expert_score=0, news_mood="MIXED", market_score=0, ind_entry_saved="NO"):
    ensure_csv()
    now = datetime.now()
    row = {
        "Date": now.strftime("%Y-%m-%d"), "Time": now.strftime("%H:%M:%S"),
        "Symbol": symbol, "Strike": strike, "Type": otype,
        "Entry": entry, "Target1": target1, "Target2": target2, "Stoploss": stoploss,
        "Reason": reason, "Expert_Score": expert_score, "News_Mood": news_mood, "Market_Score": market_score,
        "Entry_Done": "YES", "Status": "OPEN",
        "Target_Hit": "PENDING", "SL_Hit": "PENDING",
        "Exit_Price": "", "PnL": "", "Notes": "",
        "Target_Removed": "NO", "SL_Removed": "NO", "IND_Entry_Saved": ind_entry_saved
    }
    pd.DataFrame([row]).to_csv(CSV_FILE, mode="a", header=False, index=False, encoding="utf-8")
    return row

def load_signals_v2():
    ensure_csv()
    try:
        return pd.read_csv(CSV_FILE, encoding="utf-8")
    except Exception:
        return pd.DataFrame(columns=COLUMNS)

def update_signal_result_v2(row_index, target_hit="PENDING", sl_hit="PENDING", exit_price="", notes=""):
    """
    *** MAIN LOGIC - Tumhara wala Rule ***
    - Agar Target_Hit = YES diya -> SL_Hit automatic NO ho jayega, SL_Removed = YES, SL price hat jayega, Status = CLOSED-TARGET
    - Agar SL_Hit = YES diya -> Target_Hit automatic NO ho jayega, Target_Removed = YES, Target price hat jayega, Status = CLOSED-SL
    - Entry hamesha rahega, wo kabhi nahi hatega.
    """
    df = load_signals_v2()
    if df.empty or row_index < 0 or row_index >= len(df):
        return False, "Row nahi mili"
    row = df.loc[row_index]
    entry = float(row["Entry"]) if str(row["Entry"]) not in ["", "nan"] else 0
    exit_p = float(exit_price) if exit_price != "" else entry
    pnl = round((exit_p - entry) * 50, 2)  # 1 Lot = 50

    if target_hit == "YES":
        # Target hit -> SL automatic hat gaya
        df.loc[row_index, "Target_Hit"] = "YES"
        df.loc[row_index, "SL_Hit"] = "NO"
        df.loc[row_index, "SL_Removed"] = "YES"
        df.loc[row_index, "Target_Removed"] = "NO"
        df.loc[row_index, "Status"] = "CLOSED-TARGET"
        df.loc[row_index, "Stoploss"] = "REMOVED - Target hit hua"
        msg = "Target hit hua, isliye SL automatic hat gaya ✅"
    elif sl_hit == "YES":
        # SL hit -> Target automatic hat gaya
        df.loc[row_index, "SL_Hit"] = "YES"
        df.loc[row_index, "Target_Hit"] = "NO"
        df.loc[row_index, "Target_Removed"] = "YES"
        df.loc[row_index, "SL_Removed"] = "NO"
        df.loc[row_index, "Status"] = "CLOSED-SL"
        df.loc[row_index, "Target1"] = "REMOVED - SL hit hua"
        df.loc[row_index, "Target2"] = "REMOVED - SL hit hua"
        msg = "SL hit hua, isliye Target automatic hat gaya ✅"
    else:
        df.loc[row_index, "Target_Hit"] = target_hit
        df.loc[row_index, "SL_Hit"] = sl_hit
        df.loc[row_index, "Status"] = "OPEN"
        msg = "OPEN rakha gaya, dono PENDING hain"

    df.loc[row_index, "Exit_Price"] = exit_p
    df.loc[row_index, "PnL"] = pnl
    df.loc[row_index, "Notes"] = notes
    df.to_csv(CSV_FILE, index=False, encoding="utf-8")
    return True, msg
