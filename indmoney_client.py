# indmoney_client.py - IND Money Token se Data Mangne wala Client
# IMPORTANT: Ye IndMoney ko hack / scrape NAHI karta.
# Ye sirf tab kaam karega jab aap apne khud ke IND Money account ka apna Token
# Streamlit Secrets me daaloge. Token aapka apna hai, isliye legal hai.
# Agar Token nahi hai ya fail ho gaya, to app turant NSE + Yahoo par wapas chali jayegi.
# App kabhi rukegi nahi.

import requests
import streamlit as st

def get_ind_token():
    try:
        token = st.secrets.get("IND_TOKEN", "")
        return token
    except Exception:
        return ""

def ind_headers():
    token = get_ind_token()
    return {
        "Authorization": f"Bearer {token}" if token else "",
        "User-Agent": "SmartEye/2.0",
        "Content-Type": "application/json",
    }

def fetch_from_indmoney(endpoint="quote", symbol="NIFTY"):
    """
    Jab live data NSE/Yahoo se nahi milega, tab Smart Eye yahan se mangega.
    endpoint: quote / option-chain / news
    """
    token = get_ind_token()
    if not token:
        return {"status": "NO_TOKEN", "data": None, "message": "IND_TOKEN Secrets me nahi hai. NSE/Yahoo se data le raha hun."}

    # NOTE: IndMoney ka official endpoint aapke account ke hisab se alag ho sakta hai.
    # Yahan placeholder URL hai - aapko apne IndMoney Developer / App se mila URL yahan daalna hai.
    # Jab tak sahi URL nahi milega, ye fail hoga aur fallback chalega.
    urls = {
        "quote": f"https://api.indmoney.com/v1/quote?symbol={symbol}",
        "option-chain": f"https://api.indmoney.com/v1/option-chain?symbol={symbol}",
        "news": f"https://api.indmoney.com/v1/news?symbol={symbol}",
    }
    try:
        r = requests.get(urls.get(endpoint, urls["quote"]), headers=ind_headers(), timeout=8)
        if r.status_code == 200:
            return {"status": "OK", "data": r.json(), "message": "IND Money se live data mil gaya."}
        else:
            return {"status": "FAIL", "data": None, "message": f"IND Money ne {r.status_code} diya. Fallback par ja raha hun."}
    except Exception as e:
        return {"status": "ERROR", "data": None, "message": f"IND Money se connect nahi hua: {e}. Fallback chal raha hai."}

def get_live_with_fallback(symbol="NIFTY"):
    """
    Smart Eye ka rule:
    1. Pehle NSE/Yahoo try karo
    2. Nahi mila to IND_TOKEN se mango
    3. Phir bhi nahi mila to last wala data dikhao + batao ki data purana hai
    """
    from data_engine import get_index_quote
    code_map = {"NIFTY": "^NSEI", "SENSEX": "^BSESN", "BANKNIFTY": "^NSEBANK"}
    yahoo_code = code_map.get(symbol, "^NSEI")
    yahoo_data = get_index_quote(yahoo_code)
    if yahoo_data and yahoo_data.get("price", 0) > 0:
        return {"source": "NSE/Yahoo", "data": yahoo_data, "fresh": True}
    # Yahoo fail -> IND Money se mango
    ind = fetch_from_indmoney("quote", symbol)
    if ind["status"] == "OK" and ind["data"]:
        return {"source": "IND Money (Token)", "data": ind["data"], "fresh": True}
    # Sab fail -> purana data
    return {"source": "CACHED / LAST DATA", "data": yahoo_data, "fresh": False, "ind_message": ind["message"]}
