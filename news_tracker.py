# news_tracker.py - DAILY MARKET NEWS TRACKER - Alag Python Page
# Kaam: Ye page sirf News track karega, aur uska summary MAIN PAGE (app.py) ko dega.
# Jab tak app khuli hai, ye har 30 sec me news check karta rahega.
# Main page isko import karke news lega, khud news fetch nahi karega.

import feedparser
import json
import os
from datetime import datetime

MEMORY_FILE = "data/news_memory.json"

POS_WORDS = ["surge","rally","jump","gain","record high","buy","upgrade","profit","growth","bullish","positive","breakout","high","strong"]
NEG_WORDS = ["fall","drop","crash","slump","loss","downgrade","sell","bearish","negative","probe","fraud","fear","war","down","weak"]

# Daily market ke liye alag-alag topics - ye sab track hoga
TRACK_TOPICS = ["Nifty 50", "Sensex", "Bank Nifty", "RBI", "FII DII", "US Market", "Crude Oil", "Gold", "Inflation"]

def analyse_one_title(title):
    txt = title.lower()
    pos = sum(1 for w in POS_WORDS if w in txt)
    neg = sum(1 for w in NEG_WORDS if w in txt)
    score = pos - neg
    if score > 0:
        sent = "BULLISH"
    elif score < 0:
        sent = "BEARISH"
    else:
        sent = "NEUTRAL"
    # Impact: Kitni badi news hai?
    big_words = ["rbi", "budget", "election", "war", "crash", "record", "fii"]
    impact = "HIGH" if any(w in txt for w in big_words) else "MEDIUM"
    return sent, score, impact

def track_daily_news(topics=None):
    """
    Main function - Main Page isko call karega.
    Return: list of news + daily summary jo main page ko chahiye
    """
    if topics is None:
        topics = TRACK_TOPICS
    all_news = []
    for topic in topics[:5]:  # 5 topic ek baar me, taaki slow na ho
        url = f"https://news.google.com/rss/search?q={topic.replace(' ','%20')}%20stock%20market&hl=en-IN&gl=IN&ceid=IN:en"
        try:
            feed = feedparser.parse(url)
            for e in feed.entries[:3]:
                title = e.get("title", "")
                sent, score, impact = analyse_one_title(title)
                all_news.append({
                    "topic": topic,
                    "title": title,
                    "link": e.get("link", ""),
                    "published": e.get("published", ""),
                    "sentiment": sent,
                    "score": score,
                    "impact": impact,
                    "tracked_at": datetime.now().strftime("%H:%M:%S")
                })
        except Exception:
            continue
    # Memory me save karo - taaki Smart Eye seekh sake
    save_news_memory(all_news)
    return all_news

def save_news_memory(news_list):
    try:
        os.makedirs("data", exist_ok=True)
        old = []
        if os.path.exists(MEMORY_FILE):
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                old = json.load(f)
        old.extend(news_list)
        # Sirf last 200 news rakho, warna file badi ho jayegi
        old = old[-200:]
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(old, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def get_daily_summary_for_main_page(news_list):
    """
    Ye summary MAIN PAGE ko milega.
    Main page isko dekh kar signal banayega.
    """
    if not news_list:
        return {"mood": "NO NEWS", "news_score": 0, "summary": "Abhi koi fresh news nahi mili.", "high_impact": []}
    pos = sum(1 for n in news_list if n["sentiment"] == "BULLISH")
    neg = sum(1 for n in news_list if n["sentiment"] == "BEARISH")
    total_score = sum(n["score"] for n in news_list)
    high = [n for n in news_list if n["impact"] == "HIGH"]
    if pos > neg + 2:
        mood = "BULLISH"
        summary = f"Daily Market News BULLISH hai ({pos} positive vs {neg} negative). Smart Eye ka score +10 badhega."
    elif neg > pos + 2:
        mood = "BEARISH"
        summary = f"Daily Market News BEARISH hai ({neg} negative vs {pos} positive). Aaj careful raho, Smart Eye ka score -10 hoga."
    else:
        mood = "MIXED"
        summary = "Daily News MIXED hai. Sirf price action par bharosa karo."
    return {"mood": mood, "news_score": total_score, "summary": summary, "high_impact": high, "pos": pos, "neg": neg}

# Agar is file ko alag se chalao to ye khud news track karega
if __name__ == "__main__":
    news = track_daily_news()
    print(get_daily_summary_for_main_page(news))
