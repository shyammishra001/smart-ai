# brain_v2.py - AI Advance - Hamesha Jaankari Ikattha Karke Save Karte Rahe
# Kaam: Jab tak app khuli hai, ye har refresh par:
# 1. Market ka snapshot save karega
# 2. News save karega
# 3. Signal save karega
# 4. Apne weights ko update karega - Expert ki tarah

import os, json, pandas as pd
from datetime import datetime

MARKET_SNAPSHOT_FILE = "data/market_snapshots.csv"
BRAIN_FILE = "data/brain_v2.json"

def save_market_snapshot(symbol, price, vwap, news_mood, expert_score):
    os.makedirs("data", exist_ok=True)
    row = {"Date": datetime.now().strftime("%Y-%m-%d"), "Time": datetime.now().strftime("%H:%M:%S"),
           "Symbol": symbol, "Price": price, "VWAP": vwap, "News_Mood": news_mood, "Expert_Score": expert_score}
    df = pd.DataFrame([row])
    if os.path.exists(MARKET_SNAPSHOT_FILE):
        df.to_csv(MARKET_SNAPSHOT_FILE, mode="a", header=False, index=False, encoding="utf-8")
    else:
        df.to_csv(MARKET_SNAPSHOT_FILE, index=False, encoding="utf-8")
    return row

def load_brain_v2():
    try:
        if os.path.exists(BRAIN_FILE):
            with open(BRAIN_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"level": "Learning Analyst", "total_seen": 0, "patterns": {}, "last_update": ""}

def update_brain_v2(news_mood, market_score, expert_score, target_hit_later=None):
    brain = load_brain_v2()
    brain["total_seen"] = brain.get("total_seen", 0) + 1
    brain["last_update"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # Pattern seekhna: News BULLISH + Market Score high = Target hit hone ke chance zyada
    key = f"{news_mood}_{'HIGH' if market_score>=60 else 'LOW'}"
    pat = brain.get("patterns", {})
    pat[key] = pat.get(key, 0) + 1
    brain["patterns"] = pat
    # Level badhao
    total = brain["total_seen"]
    if total >= 100:
        brain["level"] = "Expert Research Analyst - Advance"
    elif total >= 50:
        brain["level"] = "Senior Analyst"
    elif total >= 20:
        brain["level"] = "Intermediate Analyst"
    else:
        brain["level"] = "Learning Analyst - Roz seekh raha hai"
    try:
        os.makedirs("data", exist_ok=True)
        with open(BRAIN_FILE, "w", encoding="utf-8") as f:
            json.dump(brain, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    return brain
