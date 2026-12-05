# data_engine.py - Live Market Data - NSE + Yahoo Finance
import requests, pandas as pd, yfinance as yf

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

NIFTY50_STOCKS = ["RELIANCE","HDFCBANK","INFY","TCS","ICICIBANK","SBIN","TATAMOTORS","ITC","LT","TITAN",
"BHARTIARTL","AXISBANK","KOTAKBANK","HCLTECH","WIPRO","SUNPHARMA","TATACONSUM","POWERGRID","NTPC","ONGC"]

def get_index_quote(symbol="^NSEI"):
    # ^NSEI = Nifty 50, ^BSESN = Sensex, ^NSEBANK = Bank Nifty
    try:
        t = yf.Ticker(symbol)
        df = t.history(period="1d", interval="5m")
        if df.empty:
            return None
        last = float(df["Close"].iloc[-1])
        prev = float(df["Close"].iloc[0])
        chg = last - prev
        chg_pct = (chg / prev * 100) if prev else 0
        vwap = float(((df["Close"]*df["Volume"]).sum() / df["Volume"].sum())) if df["Volume"].sum() else last
        return {"symbol": symbol, "price": round(last,2), "change": round(chg,2), "change_pct": round(chg_pct,2),
                "vwap": round(vwap,2), "volume": int(df["Volume"].sum()), "df": df,
                "above_vwap": last > vwap}
    except Exception as e:
        return {"symbol": symbol, "price": 0, "change": 0, "change_pct": 0, "vwap":0, "volume":0, "df": pd.DataFrame(), "error": str(e)}

def get_stock_quote(symbol_nse="RELIANCE"):
    try:
        t = yf.Ticker(f"{symbol_nse}.NS")
        df = t.history(period="1d", interval="5m")
        if df.empty:
            return None
        last = float(df["Close"].iloc[-1])
        prev = float(df["Close"].iloc[0])
        return {"symbol": symbol_nse, "price": round(last,2), "change_pct": round((last-prev)/prev*100,2) if prev else 0, "df": df}
    except:
        return None

def get_nse_option_chain(symbol="NIFTY"):
    # NSE Official API. Agar NSE block kare to demo data deta hai taaki app na ruke.
    # IndMoney scrape nahi karte - yehi legal tarika hai.
    try:
        s = requests.Session()
        s.get("https://www.nseindia.com", headers=HEADERS, timeout=10)
        url = f"https://www.nseindia.com/api/option-chain-indices?symbol={symbol}"
        r = s.get(url, headers=HEADERS, timeout=10)
        if r.status_code == 200:
            data = r.json()
            rows=[]
            for rec in data.get("records", {}).get("data", []):
                ce = rec.get("CE") or {}; pe = rec.get("PE") or {}
                rows.append({"Strike": rec.get("strikePrice"),
                             "CE_LTP": ce.get("lastPrice",0), "CE_OI": ce.get("openInterest",0),
                             "CE_OI_Chg": ce.get("changeinOpenInterest",0), "CE_IV": ce.get("impliedVolatility",0),
                             "PE_LTP": pe.get("lastPrice",0), "PE_OI": pe.get("openInterest",0),
                             "PE_OI_Chg": pe.get("changeinOpenInterest",0), "PE_IV": pe.get("impliedVolatility",0)})
            return pd.DataFrame(rows), float(data.get("records",{}).get("underlyingValue",0))
    except Exception:
        pass
    # Fallback demo chain
    spot = 24500 if symbol=="NIFTY" else 82000
    strikes = [spot + i*50 for i in range(-5,6)]
    rows=[]
    for k in strikes:
        rows.append({"Strike":k,"CE_LTP":round(max(5, (spot-k)*0.5+60),2),"CE_OI":50000,"CE_OI_Chg":2000,"CE_IV":14.5,
                     "PE_LTP":round(max(5, (k-spot)*0.5+60),2),"PE_OI":45000,"PE_OI_Chg":-1500,"PE_IV":15.1})
    return pd.DataFrame(rows), spot

# ===== FIXED PART - V5: Real Spot, No Demo Data, Market Open Check =====
import pytz
from datetime import datetime

def is_market_open():
    # NSE timing: Mon-Fri 9:15 - 15:30 IST
    try:
        ist = pytz.timezone("Asia/Kolkata")
        now = datetime.now(ist)
        if now.weekday() >= 5:  # Sat/Sun
            return False, "Weekend hai - Market Band hai"
        t = now.hour * 60 + now.minute
        if 555 <= t <= 930:  # 9:15 to 15:30
            return True, "Market Khula hai"
        else:
            return False, f"Market Band hai - Abhi time {now.strftime('%H:%M')} hai. Ye kal ka Close Price hai, is par signal mat lo."
    except Exception:
        return False, "Time check nahi hua"

def get_real_quote(symbol="^NSEI", name="NIFTY"):
    """
    Real Spot laayega. Kabhi bhi fake 24500 nahi dega.
    Agar Yahoo fail hua to last close hi dega, Demo nahi.
    """
    try:
        t = yf.Ticker(symbol)
        df = t.history(period="2d", interval="5m")
        if df.empty:
            # 1d try karo
            df = t.history(period="1d", interval="1d")
            if df.empty:
                return {"ok": False, "price": 0, "msg": "Yahoo se data nahi mila"}
        last = float(df["Close"].iloc[-1])
        # Pehle din ka open se change nikalne ke liye aaj ka pehla close
        today_df = df[df.index.date == df.index[-1].date()]
        if len(today_df) > 0:
            first = float(today_df["Close"].iloc[0])
        else:
            first = float(df["Close"].iloc[-2]) if len(df) > 1 else last
        chg = last - first
        chg_pct = (chg / first * 100) if first else 0
        vwap = float(((df["Close"]*df["Volume"]).sum() / df["Volume"].sum())) if df["Volume"].sum() else last
        open_status, open_msg = is_market_open()
        return {"ok": True, "name": name, "symbol": symbol, "price": round(last, 2),
                "change": round(chg, 2), "change_pct": round(chg_pct, 2),
                "vwap": round(vwap, 2), "volume": int(df["Volume"].sum()),
                "df": df, "above_vwap": last > vwap,
                "market_open": open_status, "market_msg": open_msg}
    except Exception as e:
        return {"ok": False, "price": 0, "msg": str(e)}

def best_strike_and_chance(quote):
    """
    Main Page ke liye:
    - Best Strike = ATM
    - Movement Score = VWAP + Volume + Trend se
    - Chance % = Score se
    """
    if not quote.get("ok"):
        return None
    price = quote["price"]
    df = quote["df"]
    # ATM Strike
    if "NSEI" in quote["symbol"] or "NIFTY" in quote["name"]:
        step = 50
    elif "BSESN" in quote["symbol"] or "SENSEX" in quote["name"]:
        step = 100
    else:
        step = 50
    atm = round(price / step) * step
    # Movement Score
    if df is None or len(df) < 3:
        score = 30
        reasons = ["Data kam hai"]
    else:
        closes = df["Close"].tail(3).tolist()
        vols = df["Volume"].tail(3).tolist()
        avg_vol = float(df["Volume"].mean()) if len(df) > 0 else 1
        vol_spike = vols[-1] / avg_vol if avg_vol else 1
        score = 35
        reasons = []
        if closes[-1] > closes[-2] > closes[-3]:
            score += 20
            reasons.append("Lagatar 3 candles up")
        elif closes[-1] < closes[-2] < closes[-3]:
            score -= 10
            reasons.append("Lagatar 3 candles down")
        if vol_spike > 1.5:
            score += 20
            reasons.append(f"Volume {vol_spike:.1f}x spike")
        elif vol_spike < 0.7:
            score -= 10
            reasons.append("Volume sukha hai")
        if price > quote["vwap"]:
            score += 10
            reasons.append("Price VWAP ke upar")
        else:
            score -= 5
            reasons.append("Price VWAP ke neeche")
    score = max(0, min(95, score))
    chance = score  # Chance % = Score hi hai, saaf samajh ke liye
    # Movement kitna? - Last 3 candles ka move
    try:
        move_pts = round(float(df["Close"].iloc[-1] - df["Close"].iloc[-3]), 2)
    except:
        move_pts = 0
    # Direction
    if score >= 65 and price > quote["vwap"]:
        direction = "UP ⬆️ - CE dekho"
        best_type = "CE"
    elif score < 40 and price < quote["vwap"]:
        direction = "DOWN ⬇️ - PE dekho"
        best_type = "PE"
    else:
        direction = "SIDEWAYS / WAIT 🟡"
        best_type = "WAIT"
    return {
        "atm_strike": int(atm),
        "best_type": best_type,
        "direction": direction,
        "score": score,
        "chance_pct": chance,
        "move_pts": move_pts,
        "reasons": reasons,
        "ce_strike": int(atm),
        "pe_strike": int(atm),
        "step": step
    }
