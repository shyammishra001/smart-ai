# brain.py - Advance Brain V3 - Hamesha Background me Run Karta Rahega
# Tumne bola: Browser khula rakha hai, Advance AI Background me run karta rahe, 
# Sirf Trade se nahi, News se bhi seekhe, Market ka News bhi padhe, sab ek File me save kare,
# Best Script, Trading Lab, GitHub ke Repo se bhi seekhe
# Ye file wahi karti hai.

import os, json, pandas as pd, requests, feedparser
from datetime import datetime

BRAIN_ALL_FILE = "data/brain_all.json"  # Ek hi File me sab kuch - Market Pattern + News + Seekha hua
SNAPSHOT_FILE = "data/market_snapshots.csv"

def load_brain_all():
    try:
        if os.path.exists(BRAIN_ALL_FILE):
            with open(BRAIN_ALL_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"level": "Learning", "total_scans": 0, "patterns": {}, "news_seen": 0, "github_repos_seen": [], "last_run": "", "learnings": []}

def save_brain_all(brain):
    try:
        os.makedirs("data", exist_ok=True)
        with open(BRAIN_ALL_FILE, "w", encoding="utf-8") as f:
            json.dump(brain, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def background_run(market_data_list, news_list):
    """
    Jab tak Browser khula hai, har refresh par isko call karo.
    Ye Market + News dono ko ek hi File me save karega aur Pattern seekhega.
    """
    brain = load_brain_all()
    brain["total_scans"] = brain.get("total_scans", 0) + 1
    brain["last_run"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # Market Snapshot save
    os.makedirs("data", exist_ok=True)
    rows = []
    for m in market_data_list:
        rows.append({"Date": datetime.now().strftime("%Y-%m-%d"), "Time": datetime.now().strftime("%H:%M:%S"),
                     "Symbol": m.get("name"), "Price": m.get("price"), "Change%": m.get("change_pct"),
                     "VWAP": m.get("vwap"), "Market_Open": m.get("market_open")})
        # Pattern: VWAP upar + Change positive = Bullish Pattern
        key = f"{m.get('name')}_{'UP' if m.get('change_pct',0)>0 else 'DOWN'}_{'ABOVE_VWAP' if m.get('above_vwap') else 'BELOW_VWAP'}"
        brain["patterns"][key] = brain["patterns"].get(key, 0) + 1
    if rows:
        df = pd.DataFrame(rows)
        if os.path.exists(SNAPSHOT_FILE):
            df.to_csv(SNAPSHOT_FILE, mode="a", header=False, index=False, encoding="utf-8")
        else:
            df.to_csv(SNAPSHOT_FILE, index=False, encoding="utf-8")
    # News save + seekhna
    brain["news_seen"] = brain.get("news_seen", 0) + len(news_list)
    for n in news_list:
        if "RBI" in n.get("title","") or "Budget" in n.get("title",""):
            brain["learnings"].append(f"{datetime.now().strftime('%H:%M')} - HIGH IMPACT News: {n.get('title','')[:80]}")
    brain["learnings"] = brain["learnings"][-50:]
    # Level badhao
    total = brain["total_scans"]
    if total >= 200:
        brain["level"] = "Expert Research Analyst - Advance"
    elif total >= 100:
        brain["level"] = "Senior Analyst"
    elif total >= 30:
        brain["level"] = "Intermediate Analyst"
    else:
        brain["level"] = "Learning Analyst - Background me seekh raha hai"
    save_brain_all(brain)
    return brain

def fetch_github_trading_repos():
    """
    GitHub se Best Trading Repo / Trading Lab ki jaankari laayega.
    Ye GitHub Public API use karta hai - koi Token nahi chahiye.
    Topics: option-trading, trading-bot, stock-market, technical-analysis
    """
    repos = []
    try:
        for topic in ["option-trading", "trading-bot", "stock-market"]:
            url = f"https://api.github.com/search/repositories?q=topic:{topic}&sort=stars&order=desc&per_page=3"
            r = requests.get(url, timeout=8, headers={"Accept": "application/vnd.github.v3+json"})
            if r.status_code == 200:
                for item in r.json().get("items", []):
                    repos.append({"name": item.get("full_name"), "stars": item.get("stargazers_count"),
                                  "desc": item.get("description","")[:120], "url": item.get("html_url")})
    except Exception as e:
        repos = [{"name": "GitHub fetch fail", "stars": 0, "desc": str(e), "url": ""}]
    # Brain me save karo ki ye repos dekhe
    brain = load_brain_all()
    brain["github_repos_seen"] = repos[:5]
    save_brain_all(brain)
    return repos
