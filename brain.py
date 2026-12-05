
# brain.py - FIXED - ImportError Solve
# Isme saare Functions hain jo app.py mangta hai: background_run, load_brain_all, learn_from_github_repos_auto, get_brain_data_for_signal, brain_validate_signal
# Agar risk_reward missing ho to bhi crash nahi hoga - try/except hai

import os, json, pandas as pd
try:
    import requests
except Exception:
    requests = None
try:
    from time_utils import ist_now
except Exception:
    from datetime import datetime, timedelta
    def ist_now():
        return datetime.utcnow() + timedelta(hours=5, minutes=30)

BRAIN_ALL_FILE = "data/brain_all.json"
SNAPSHOT_FILE = "data/market_snapshots.csv"

TRADING_SKILLS = {
    "VWAP_BREAKOUT": "Price VWAP ke upar + Volume 1.5x = Entry, SL VWAP ke neeche",
    "RSI_PULLBACK": "RSI 30 se upar aaye + Price Support par = Entry",
    "OPENING_RANGE": "9:15-9:30 ka High tootne par CE, Low tootne par PE",
    "GAP_UP": "Gap Up + Pehle 15 min High hold = CE Entry",
    "OPTION_CHAIN_OI": "Jis Strike par sabse zyada Call OI hai, wo Resistance hai",
}

def load_brain_all():
    try:
        if os.path.exists(BRAIN_ALL_FILE):
            with open(BRAIN_ALL_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"level": "Learning", "total_scans": 0, "patterns": {}, "news_seen": 0, "skills_learned": list(TRADING_SKILLS.keys()), "skills_detail": TRADING_SKILLS, "learnings": [], "last_run": "", "repos_learned_count": 0}

def save_brain_all(brain):
    try:
        os.makedirs("data", exist_ok=True)
        with open(BRAIN_ALL_FILE, "w", encoding="utf-8") as f:
            json.dump(brain, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def learn_from_github_repos_auto():
    # GitHub se seekhega, Link nahi dega. Agar requests/network fail ho to 0 return karega, crash nahi hoga
    brain = load_brain_all()
    learned = []
    try:
        if requests is None:
            return 0
        for topic in ["option-trading", "trading-bot"]:
            url = f"https://api.github.com/search/repositories?q=topic:{topic}&sort=stars&order=desc&per_page=3"
            r = requests.get(url, timeout=8, headers={"Accept": "application/vnd.github.v3+json"})
            if r.status_code == 200:
                for item in r.json().get("items", []):
                    desc = (item.get("description") or "").lower()
                    if "vwap" in desc or "breakout" in desc:
                        learned.append("VWAP Breakout Skill - Repo se seekha")
                    elif "rsi" in desc:
                        learned.append("RSI Skill - Repo se seekha")
                    elif "option" in desc:
                        learned.append("Option Chain Skill - Repo se seekha")
                    else:
                        learned.append("Trading Strategy Skill - Repo se seekha")
        brain["repos_learned_count"] = brain.get("repos_learned_count", 0) + len(learned)
        brain["learnings"].extend(learned)
        brain["learnings"] = brain["learnings"][-50:]
        save_brain_all(brain)
    except Exception:
        pass
    return len(learned)

# Alias - purane naam se bhi chale, taaki app_v4.py ka import fail na ho
learn_from_github_repos = learn_from_github_repos_auto

def background_run(market_data_list, news_list):
    brain = load_brain_all()
    try:
        brain["total_scans"] = brain.get("total_scans", 0) + 1
        brain["last_run"] = ist_now().strftime("%Y-%m-%d %H:%M:%S")
        os.makedirs("data", exist_ok=True)
        rows = []
        for m in market_data_list or []:
            rows.append({"Date": ist_now().strftime("%Y-%m-%d"), "Time": ist_now().strftime("%H:%M:%S"), "Symbol": m.get("name"), "Price": m.get("price"), "Change%": m.get("change_pct"), "VWAP": m.get("vwap"), "Market_Open": m.get("market_open")})
            key = f"{m.get('name')}_{'UP' if m.get('change_pct',0)>0 else 'DOWN'}_{'ABOVE_VWAP' if m.get('above_vwap') else 'BELOW_VWAP'}"
            brain["patterns"][key] = brain["patterns"].get(key, 0) + 1
            if m.get("above_vwap") and m.get("change_pct",0) > 0.3:
                brain["learnings"].append(f"{ist_now().strftime('%H:%M')} - {m.get('name')} me VWAP Breakout laga")
        if rows:
            df = pd.DataFrame(rows)
            if os.path.exists(SNAPSHOT_FILE):
                df.to_csv(SNAPSHOT_FILE, mode="a", header=False, index=False, encoding="utf-8")
            else:
                df.to_csv(SNAPSHOT_FILE, index=False, encoding="utf-8")
        brain["news_seen"] = brain.get("news_seen", 0) + len(news_list or [])
        brain["learnings"] = brain["learnings"][-50:]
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
    except Exception:
        pass
    return brain

def get_brain_data_for_signal(price, vwap, change_pct):
    brain = load_brain_all()
    if price > vwap and change_pct > 0:
        skill = "VWAP_BREAKOUT"
        suggestion = "CE lene layak hai - Price VWAP ke upar hai"
    elif price < vwap and change_pct < 0:
        skill = "VWAP_BREAKOUT"
        suggestion = "PE lene layak hai - Price VWAP ke neeche hai"
    else:
        skill = "OPENING_RANGE"
        suggestion = "Wait karo - Opening Range tootne do"
    return {"skill": skill, "skill_text": TRADING_SKILLS[skill], "suggestion": suggestion, "repos_learned": brain.get("repos_learned_count", 0), "level": brain.get("level", "")}

def brain_validate_signal(price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type):
    # risk_reward se import try karo, fail ho to andar hi calculate karo - crash nahi hoga
    try:
        from risk_reward import validate_signal_before_send
        return validate_signal_before_send(price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type)
    except Exception:
        # Fallback - khud hi RR nikal lo
        try:
            risk = abs(entry - sl)
            reward = abs(target - entry)
            rr = round(reward/risk, 2) if risk else 0
            if score < 55 or rr < 1.5:
                return False, rr, [f"Score {score} ya RR {rr} kam hai - NO TRADE"]
            return True, rr, ["AI Check Pass (Fallback)"]
        except Exception:
            return False, 0, ["Validation fail"]
