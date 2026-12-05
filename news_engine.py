# news_engine.py - News Research Page
import feedparser

POS = ["surge","rally","jump","gain","record high","buy","upgrade","profit","growth","bullish","positive","breakout"]
NEG = ["fall","drop","crash","slump","loss","downgrade","sell","bearish","negative","probe","fraud","fear","war"]

def get_news(query="Nifty 50"):
    url = f"https://news.google.com/rss/search?q={query.replace(' ','%20')}%20stock%20market&hl=en-IN&gl=IN&ceid=IN:en"
    try:
        feed = feedparser.parse(url)
        out=[]
        for e in feed.entries[:12]:
            title = e.get("title","")
            txt = title.lower()
            pos = sum(1 for w in POS if w in txt)
            neg = sum(1 for w in NEG if w in txt)
            score = pos-neg
            sent = "POSITIVE" if score>0 else "NEGATIVE" if score<0 else "NEUTRAL"
            out.append({"title":title,"link":e.get("link",""),"published":e.get("published",""),"sentiment":sent,"score":score})
        return out
    except Exception as ex:
        return [{"title":f"News load nahi hui: {ex}","link":"","published":"","sentiment":"NEUTRAL","score":0}]

def news_summary(news_list):
    if not news_list:
        return "Koi news nahi mili"
    pos = sum(1 for n in news_list if n["sentiment"]=="POSITIVE")
    neg = sum(1 for n in news_list if n["sentiment"]=="NEGATIVE")
    if pos > neg+2:
        return f"News mood BULLISH hai ({pos} positive vs {neg} negative). Smart Eye ka score thoda upar jayega."
    if neg > pos+2:
        return f"News mood BEARISH hai ({neg} negative vs {pos} positive). Aaj careful raho, fake breakout se bacho."
    return "News mood MIXED hai. Sirf price action par bharosa karo."
