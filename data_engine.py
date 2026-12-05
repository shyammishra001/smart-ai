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
