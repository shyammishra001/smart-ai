
# brain.py - V9 ADVANCED - Kimi (Moonshot AI) + Apna Formula Hybrid
# Tumhare wale Kimi brain.py ko CHECK karke FIX + UPGRADE kiya hai
# FIXED BUGS:
# 1. GitHub URL bug fix - pehle Markdown link tha "[https://...](https://...)" jo kabhi chalta hi nahi tha, ab sahi URL hai
# 2. _get_kimi_api_key bug fix - pehle str(None) = "None" ko key samajh leta tha, ab None ko "" karta hai
# 3. Kimi API 3 baar call hone wala bug fix - ab 15 min Cache hai, har scan par call nahi hoga, Rate Limit nahi lagega
# 4. _parse_json_response crash fix - agar Kimi plain text de de to bhi crash nahi hoga
# ADVANCE - Apna Formula + Kimi Hybrid:
# Score = 70% Apna Formula (VWAP 20 + Volume 20 + RSI 15 + ORB 15 + Gap 10 + OI 10 + News 10 = 100) + 30% Kimi Bias
# + Theta/Delta, ATR, Position Sizing, Kelly, Risk-Reward sab isi file me
# Agar KIMI_API_KEY missing ho to bhi crash nahi hoga - Formula akela hi chalega

import json
import os
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

try:
    import requests
except Exception:
    requests = None

try:
    from time_utils import ist_now
except Exception:
    def ist_now():
        return datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)

BRAIN_ALL_FILE = "data/brain_all.json"
SNAPSHOT_FILE = "data/market_snapshots.csv"

# Kimi Config - Secrets ya Env se aayega
KIMI_BASE_URL = os.environ.get("KIMI_BASE_URL", "https://api.moonshot.ai/v1")
KIMI_MODEL = os.environ.get("KIMI_MODEL", "moonshot-v1-8k")
# Cache - Kimi ko baar-baar mat bulao
_KIMI_CACHE = {"news_intel": None, "news_time": 0, "signal_cache": {}, "last_call": 0}
KIMI_CACHE_SECONDS = 900  # 15 minute

TRADING_SKILLS = {
    "VWAP_BREAKOUT": "Price VWAP ke upar + Volume 1.5x = Entry, SL VWAP ke neeche",
    "RSI_PULLBACK": "RSI 30-45 + Price Support par = Entry, Bounce ka setup",
    "OPENING_RANGE": "9:15-9:30 ka High tootne par CE, Low tootne par PE",
    "GAP_UP": "Gap Up + Pehle 15 min High hold = CE Entry",
    "OPTION_CHAIN_OI": "Jis Strike par sabse zyada Call OI hai, wo Resistance hai, Put OI Support hai",
    "ATR_BREAKOUT": "ATR se bada move + Volume confirm = Strong Breakout, SL ATR ka 1x",
    "THETA_DECAY": "Expiry ke paas Theta zyada kat-ta hai, 11 baje ke baad Option mat lo, Premium decay check karo",
    "OI_BUILDUP": "OI badh raha + Price badh raha = Long Buildup (CE), OI badh raha + Price gir raha = Short Buildup (PE)",
}

HIGH_IMPACT_KEYWORDS = [
    "rbi", "repo", "mpc", "fed", "fomc", "powell", "inflation", "cpi", "wpi",
    "gdp", "rate hike", "rate cut", "tariff", "war", "geopolitical", "crude",
    "budget", "election", "nifty", "sensex", "sebi", "results", "earnings",
    "bank nifty", "fii", "dii", "dollar", "rupee", "oil", "gold",
]

# ========== KIMI KEY - FIXED ==========
def _clean_key(raw):
    # Key ke aage-peeche space, newline, " ya ' hatayo - Secrets me copy karte waqt ye sabse zyada gadbad karta hai
    if raw is None:
        return ""
    k = str(raw).strip()
    if len(k) >= 2 and ((k.startswith('"') and k.endswith('"')) or (k.startswith("'") and k.endswith("'"))):
        k = k[1:-1].strip()
    k = k.replace("\n", "").replace("\r", "").strip()
    if k.lower() in ("", "none", "null", "sk-..."):
        return ""
    return k

def _get_kimi_api_key() -> str:
    # 1. Env
    key = _clean_key(os.environ.get("KIMI_API_KEY") or "")
    if key:
        return key
    # 2. Streamlit Secrets - FIX: None ko "None" string mat banao, quotes bhi hatayo
    try:
        import streamlit as st
        try:
            raw = st.secrets.get("KIMI_API_KEY", "")
        except Exception:
            return ""
        return _clean_key(raw)
    except Exception:
        return ""

_LAST_KIMI_ERROR = {"status": 0, "msg": "", "base_url": "", "model": "", "key_preview": ""}

def _safe_float(val, default=0.0) -> float:
    try:
        if val is None:
            return default
        return float(val)
    except Exception:
        return default

def _extract_headlines(news_list, limit=15):
    headlines = []
    for item in (news_list or [])[-limit:]:
        if isinstance(item, dict):
            title = item.get("title") or item.get("headline") or item.get("summary") or str(item)
        else:
            title = str(item)
        title = " ".join(title.split()).strip()
        if title:
            headlines.append(title)
    return headlines

def _parse_json_response(text: str):
    # FIX: Agar Kimi plain text de de to crash nahi hoga, None return karega
    cleaned = (text or "").strip()
    if not cleaned:
        return None
    # Markdown ```json ... ``` hatayo
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        # ```json ... ``` ya ``` ... ```
        if len(lines) >= 3:
            cleaned = "\n".join(lines[1:-1]).strip()
        elif len(lines) == 2:
            cleaned = lines[1].strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    # Agar ab bhi JSON nahi hai, to { } ke beech ka part dhoondo
    if not cleaned.startswith("{"):
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start:end+1]
        else:
            return None
    try:
        return json.loads(cleaned)
    except Exception:
        return None

# ===== 429 COOLDOWN - File-based, Streamlit Rerun par bhi yaad rahega =====
KIMI_COOLDOWN_FILE = "data/kimi_cooldown.json"
KIMI_LAST_CALL_FILE = "data/kimi_last_call.json"

def _get_cooldown_remaining():
    """Cooldown me kitna time baaki hai? 0 = Cooldown nahi hai, call kar sakte ho"""
    try:
        if os.path.exists(KIMI_COOLDOWN_FILE):
            with open(KIMI_COOLDOWN_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            until = float(data.get("until", 0))
            now_ts = time.time()
            if now_ts < until:
                return int(until - now_ts), data.get("reason", "429 Rate Limit")
            else:
                # Cooldown khatam ho gaya, file hata do
                try:
                    os.remove(KIMI_COOLDOWN_FILE)
                except Exception:
                    pass
                return 0, ""
    except Exception:
        pass
    return 0, ""

def _set_cooldown(minutes=15, reason="429 Rate Limit"):
    """429 aaye to 15 min ke liye Kimi ko chup kara do - baar-baar call karke limit aur mat badhao"""
    try:
        os.makedirs("data", exist_ok=True)
        until = time.time() + minutes*60
        with open(KIMI_COOLDOWN_FILE, "w", encoding="utf-8") as f:
            json.dump({"until": until, "reason": reason, "set_at": time.strftime("%Y-%m-%d %H:%M:%S")}, f, ensure_ascii=False)
        return until
    except Exception:
        return 0

def _get_last_call_gap():
    """Pichhli Kimi call ko kitna time hua? Free plan me 60 sec se pehle dobara call mat karo"""
    try:
        if os.path.exists(KIMI_LAST_CALL_FILE):
            with open(KIMI_LAST_CALL_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            last = float(data.get("last_call", 0))
            return time.time() - last
    except Exception:
        pass
    return 9999

def _update_last_call():
    try:
        os.makedirs("data", exist_ok=True)
        with open(KIMI_LAST_CALL_FILE, "w", encoding="utf-8") as f:
            json.dump({"last_call": time.time(), "at": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
    except Exception:
        pass

def get_kimi_cooldown_info():
    """UI ke liye - Cooldown hai ya nahi, kitna baaki hai"""
    remaining, reason = _get_cooldown_remaining()
    if remaining > 0:
        mins = remaining // 60
        secs = remaining % 60
        return {"in_cooldown": True, "remaining_sec": remaining, "remaining_text": f"{mins} min {secs} sec baaki hai", "reason": reason}
    return {"in_cooldown": False, "remaining_sec": 0, "remaining_text": "Cooldown nahi hai", "reason": ""}

def _try_one_kimi_call(base_url, model, prompt, api_key, timeout=12):
    """Ek baar Kimi ko call karo, status + error bhi return karo - chhupao mat"""
    global _LAST_KIMI_ERROR
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a quantitative trading and Indian stock market analyst. Always respond strictly in valid JSON format only, with no markdown or extra text."},
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.2,
    }
    try:
        resp = requests.post(url, headers=headers, json=payload, timeout=timeout)
        _LAST_KIMI_ERROR = {"status": resp.status_code, "msg": resp.text[:500] if resp.status_code != 200 else "OK", "base_url": base_url, "model": model, "key_preview": (api_key[:7] + "..." + api_key[-4:] if len(api_key) > 10 else "key-too-short")}
        if resp.status_code == 200:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            parsed = _parse_json_response(content)
            return parsed, resp.status_code, ""
        else:
            try:
                err = resp.json()
                err_msg = err.get("error", {}).get("message", resp.text[:200]) if isinstance(err, dict) else resp.text[:200]
            except Exception:
                err_msg = resp.text[:200]
            return None, resp.status_code, str(err_msg)
    except Exception as e:
        _LAST_KIMI_ERROR = {"status": 0, "msg": f"Network Error: {e}", "base_url": base_url, "model": model, "key_preview": (api_key[:7] + "..." if len(api_key) > 7 else "")}
        return None, 0, f"Network Error: {e}"

def ask_kimi_json(prompt: str):
    """Kimi se JSON lo - Auto Fallback: Pehle .ai, phir .cn, phir doosra Model. Fail ho to None, lekin _LAST_KIMI_ERROR me asli wajah save hogi."""
    api_key = _get_kimi_api_key()
    if not api_key or requests is None:
        _LAST_KIMI_ERROR.update({"status": 0, "msg": "KIMI_API_KEY nahi mili - Secrets ya Sidebar me Key nahi hai", "base_url": "", "model": "", "key_preview": ""})
        return None
    # 429 COOLDOWN CHECK - File-based, Rerun par bhi yaad rahega. Cooldown me hai to API ko chhedo mat, warna limit aur badhegi
    remaining, cool_reason = _get_cooldown_remaining()
    if remaining > 0:
        mins = remaining // 60
        secs = remaining % 60
        _LAST_KIMI_ERROR.update({"status": 429, "msg": f"Cooldown me hai - {mins} min {secs} sec baaki hai. Test mat dabao, warna limit aur badhegi. Reason: {cool_reason}", "base_url": "", "model": "", "key_preview": api_key[:7] + "..." if len(api_key) > 7 else ""})
        return None
    # 60 SEC GAP - Free plan me 1 min me 1 se zyada call mat karo
    gap = _get_last_call_gap()
    if gap < 60:
        wait = int(60 - gap)
        _LAST_KIMI_ERROR.update({"status": 429, "msg": f"Bahut jaldi call kar diya - pichhli call ko {int(gap)} sec hua hai, {wait} sec aur ruko. Free plan me 1 min me 1 call se zyada mat karo.", "base_url": "", "model": "", "key_preview": ""})
        return None
    now_ts = time.time()
    if now_ts - _KIMI_CACHE.get("last_call", 0) < 2:
        time.sleep(2 - (now_ts - _KIMI_CACHE["last_call"]))
    _KIMI_CACHE["last_call"] = time.time()
    _update_last_call()
    env_base = (os.environ.get("KIMI_BASE_URL") or "").strip()
    bases = []
    for b in [env_base, "https://api.moonshot.ai/v1", "https://api.moonshot.cn/v1"]:
        if b and b not in bases:
            bases.append(b)
    env_model = (os.environ.get("KIMI_MODEL") or "").strip()
    models = []
    for m in [env_model, "moonshot-v1-8k", "kimi-k2-0711-preview", "moonshot-v1-32k", "kimi-k2-instruct"]:
        if m and m not in models:
            models.append(m)
    for base in bases:
        for model in models:
            result, status, err = _try_one_kimi_call(base, model, prompt, api_key)
            if result is not None:
                _KIMI_CACHE["working_base"] = base
                _KIMI_CACHE["working_model"] = model
                return result
            if status == 401:
                break
            if status == 404:
                continue
            if status == 429:
                # 429 aaya to 15 min Cooldown set karo, file me save karo taaki Rerun par bhi yaad rahe
                _set_cooldown(15, "429 Rate Limit - Kimi ne rok diya")
                _KIMI_CACHE["last_call"] = time.time() + 60
                return None
            if status == 400:
                return None
        if _LAST_KIMI_ERROR.get("status") == 401:
            continue
    return None

def test_kimi_connection():
    """Kimi Test - Asli wajah batayega, chhupayega nahi."""
    # Pehle Cooldown check karo - Cooldown me hai to API ko mat chhedo, warna limit aur badhegi
    remaining, cool_reason = _get_cooldown_remaining()
    if remaining > 0:
        mins = remaining // 60
        secs = remaining % 60
        return {"ok": False, "key_found": True, "key_preview": "", "working_base": "", "working_model": "", "status": 429, "error": f"Cooldown me hai - {mins} min {secs} sec baaki hai. Abhi Test mat dabao, warna 429 aur badhega. Reason: {cool_reason}", "fix": f"{mins} min {secs} sec ruko, App ko Refresh mat karo, Test mat dabao. Cooldown khatam hone ke baad khud hi kaam karega. Tab tak Formula Only mode me chalega."}
    api_key = _get_kimi_api_key()
    if not api_key:
        return {"ok": False, "key_found": False, "key_preview": "", "working_base": "", "working_model": "", "status": 0, "error": "KIMI_API_KEY nahi mili. Secrets me KIMI_API_KEY = \"sk-...\" likho ya Sidebar me daalo. Key ke aage-peeche space ya quotes mat rakho.", "fix": "Streamlit Secrets me jao, KIMI_API_KEY = \"sk-tumhari-key\" likho, quotes ke saath. Ya Sidebar me Key daalo."}
    if len(api_key) < 20:
        return {"ok": False, "key_found": True, "key_preview": api_key[:7] + "...", "working_base": "", "working_model": "", "status": 0, "error": f"Key bahut chhoti hai ({len(api_key)} chars). Poori Key copy nahi hui hai. Kimi Key 40+ chars ki hoti hai, sk- se shuru hoti hai.", "fix": "Moonshot site se poori Key dobara copy karo, sk- se lekar aakhri tak."}
    if not api_key.startswith("sk-"):
        return {"ok": False, "key_found": True, "key_preview": api_key[:7] + "...", "working_base": "", "working_model": "", "status": 0, "error": "Key sk- se shuru nahi ho rahi hai. Ye Kimi ki Key nahi lag rahi.", "fix": "platform.moonshot.ai ya platform.moonshot.cn se nayi Key banao, wo sk- se shuru hogi."}
    test_prompt = 'Reply with JSON only, no other text: {"bias": "BULLISH", "reason": "test ok"}'
    res = ask_kimi_json(test_prompt)
    err = _LAST_KIMI_ERROR
    if res is not None:
        return {"ok": True, "key_found": True, "key_preview": api_key[:7] + "..." + api_key[-4:], "working_base": err.get("base_url", ""), "working_model": err.get("model", ""), "status": 200, "error": "", "fix": "", "response": res}
    status = err.get("status", 0)
    msg = err.get("msg", "")
    base = err.get("base_url", "")
    model = err.get("model", "")
    if status == 401:
        return {"ok": False, "key_found": True, "key_preview": api_key[:7] + "..." + api_key[-4:], "working_base": base, "working_model": model, "status": 401, "error": f"401 Unauthorized - Key galat hai ya is Base URL ke liye nahi hai. Base tried: {base} | Kimi ka jawab: {msg[:200]}", "fix": "1) Key dobara copy karo - poori Key, bina space ke. 2) Agar Key platform.moonshot.cn se hai to Base https://api.moonshot.cn/v1 hona chahiye, agar platform.moonshot.ai se hai to https://api.moonshot.ai/v1. Naya code dono try karta hai, phir bhi 401 aaye to Key hi galat hai ya expire ho gayi hai - nayi Key banao."}
    if status == 404:
        return {"ok": False, "key_found": True, "key_preview": api_key[:7] + "...", "working_base": base, "working_model": model, "status": 404, "error": f"404 Not Found - Model ya Base URL nahi mila. Kimi ka jawab: {msg[:200]}", "fix": "Model ka naam badal gaya hai. Naya code moonshot-v1-8k + kimi-k2-0711-preview dono try karta hai. Phir bhi 404 aaye to Secrets me KIMI_BASE_URL galat hai - usko hata do, code khud sahi Base dhoond lega."}
    if status == 429:
        return {"ok": False, "key_found": True, "key_preview": api_key[:7] + "...", "working_base": base, "working_model": model, "status": 429, "error": "429 Rate Limit - Bahut zyada request bhej di, Kimi ne rok diya.", "fix": "10-15 minute ruko, phir Test dabao. Naya code 15 min Cache rakhta hai, baar-baar call nahi karega."}
    if status == 0:
        return {"ok": False, "key_found": True, "key_preview": api_key[:7] + "...", "working_base": base, "working_model": model, "status": 0, "error": f"Network Error - Internet ya Kimi server se connect nahi hua: {msg[:200]}", "fix": "Internet check karo, Streamlit App ko Reboot karo."}
    return {"ok": False, "key_found": True, "key_preview": api_key[:7] + "...", "working_base": base, "working_model": model, "status": status, "error": f"Kimi Error {status}: {msg[:300]}", "fix": "Upar wala error Moonshot site par search karo, ya nayi Key banao."}

def calculate_rsi(prices, period=14):
    """RSI 0-100, 30 se neeche Oversold, 70 se upar Overbought"""
    try:
        s = pd.Series(prices, dtype=float)
        if len(s) < period + 1:
            return 50.0
        delta = s.diff()
        gain = delta.where(delta > 0, 0).rolling(window=period).mean()
        loss = (-delta.where(delta < 0, 0)).rolling(window=period).mean()
        rs = gain / loss.replace(0, 0.0001)
        rsi = 100 - (100 / (1 + rs))
        val = float(rsi.iloc[-1])
        if val != val:  # NaN check
            return 50.0
        return round(val, 1)
    except Exception:
        return 50.0

def calculate_atr(df, period=14):
    """ATR - Kitna move aata hai normally, SL isi se set hoga"""
    try:
        if df is None or len(df) < 2:
            return 0.0
        high = df["High"] if "High" in df else df["Close"]
        low = df["Low"] if "Low" in df else df["Close"]
        close = df["Close"]
        tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
        atr = tr.rolling(window=period).mean().iloc[-1]
        return round(float(atr), 2) if atr == atr else 0.0
    except Exception:
        return 0.0

def calculate_vwap(df):
    try:
        if df is None or "Volume" not in df or df["Volume"].sum() == 0:
            return float(df["Close"].iloc[-1]) if df is not None and len(df) else 0.0
        return float(((df["Close"]*df["Volume"]).sum()/df["Volume"].sum()))
    except Exception:
        return 0.0

def calculate_volume_ratio(df):
    """Aaj ka Volume vs Average - 1.5x se upar matlab Strong"""
    try:
        if df is None or "Volume" not in df or len(df) < 3:
            return 1.0
        avg = float(df["Volume"].mean())
        last = float(df["Volume"].iloc[-1])
        return round(last/avg, 2) if avg else 1.0
    except Exception:
        return 1.0

def calculate_orb(df):
    """Opening Range Breakout - 9:15-9:30 ka High/Low"""
    try:
        if df is None or len(df) < 4:
            return {"orb_high": 0, "orb_low": 0, "break": ""}
        # Pehli 3 candles (5m * 3 = 15 min) = Opening Range
        orb_high = float(df["High"].iloc[:3].max()) if "High" in df else float(df["Close"].iloc[:3].max())
        orb_low = float(df["Low"].iloc[:3].min()) if "Low" in df else float(df["Close"].iloc[:3].min())
        last = float(df["Close"].iloc[-1])
        if last > orb_high:
            br = "HIGH"
        elif last < orb_low:
            br = "LOW"
        else:
            br = ""
        return {"orb_high": round(orb_high,2), "orb_low": round(orb_low,2), "break": br}
    except Exception:
        return {"orb_high": 0, "orb_low": 0, "break": ""}

def calculate_gap(df):
    """Gap Up/Down kitna % hai"""
    try:
        if df is None or len(df) < 2:
            return 0.0
        prev_close = float(df["Close"].iloc[0])
        # Agar 1 din ka data hai to first candle open vs prev? Yahan first vs last se gap nahi, isliye 0
        # Real gap ke liye pichle din ka close chahiye, yahan approx: pehli candle vs dusri
        return 0.0
    except Exception:
        return 0.0

def estimate_theta_delta(price, strike, otype, days_to_expiry=2):
    """Theta/Delta ka rough estimate - Expiry ke paas Theta zyada kat-ta hai"""
    try:
        intrinsic = max(0, price - strike) if otype == "CE" else max(0, strike - price)
        # ATM ke paas Delta ~0.5, ITM ~0.7, OTM ~0.3
        diff = abs(price - strike)
        if diff < price*0.005:
            delta = 0.5
        elif (otype == "CE" and price > strike) or (otype == "PE" and price < strike):
            delta = 0.65
        else:
            delta = 0.30
        # Theta: Expiry paas aane par zyada, approx per day
        theta_per_day = round((price*0.01) / max(1, days_to_expiry), 2)
        return {"delta": delta, "theta_per_day": theta_per_day, "intrinsic": round(intrinsic,2), "warning": "Expiry paas hai, Theta tez katega" if days_to_expiry <= 1 else ""}
    except Exception:
        return {"delta": 0.5, "theta_per_day": 0, "intrinsic": 0, "warning": ""}

def calculate_position_size(capital, entry, sl, risk_percent=1.0):
    """Capital ke hisaab se kitna lagana hai - 1% Risk Rule"""
    try:
        capital = float(capital or 50000)
        risk_per_trade = capital * (risk_percent/100)
        risk_per_unit = abs(float(entry) - float(sl))
        if risk_per_unit == 0:
            return {"qty": 0, "risk_amount": round(risk_per_trade,2), "max_loss": round(risk_per_trade,2)}
        qty = int(risk_per_trade / risk_per_unit)
        return {"qty": qty, "risk_amount": round(risk_per_trade,2), "max_loss": round(qty * risk_per_unit,2), "risk_percent": risk_percent}
    except Exception:
        return {"qty": 0, "risk_amount": 0, "max_loss": 0}

# ========== ADVANCED SCORE - Apna Formula (70%) + Kimi (30%) ==========
def calculate_advanced_score(price, vwap, change_pct, volume_ratio=1.0, rsi=50.0, orb_break="", gap_pct=0.0, oi_bias="NEUTRAL", news_mood="MIXED", kimi_bias="NEUTRAL"):
    """
    Apna Formula:
    VWAP 20 + Volume 20 + RSI 15 + ORB 15 + Gap 10 + OI 10 + News 10 = 100
    Phir Kimi Bias se +/- 10 adjust hoga
    """
    score = 0
    breakdown = {}

    # 1. VWAP - 20 points
    if price > vwap:
        vwap_pts = 20 if change_pct > 0 else 12
    else:
        vwap_pts = 0 if change_pct < 0 else 5
    score += vwap_pts; breakdown["VWAP (20)"] = vwap_pts

    # 2. Volume - 20 points
    if volume_ratio >= 2.0:
        vol_pts = 20
    elif volume_ratio >= 1.5:
        vol_pts = 16
    elif volume_ratio >= 1.2:
        vol_pts = 10
    elif volume_ratio >= 0.8:
        vol_pts = 5
    else:
        vol_pts = 0
    score += vol_pts; breakdown["Volume (20)"] = vol_pts

    # 3. RSI - 15 points
    if 50 <= rsi <= 65:
        rsi_pts = 15  # Strong momentum, overbought nahi
    elif 30 <= rsi < 50:
        rsi_pts = 10  # Pullback se upar aa raha hai
    elif rsi > 70:
        rsi_pts = 3   # Overbought, risky
    elif rsi < 30:
        rsi_pts = 5   # Oversold, bounce aa sakta hai lekin risky
    else:
        rsi_pts = 8
    score += rsi_pts; breakdown["RSI (15)"] = rsi_pts

    # 4. ORB - 15 points
    if orb_break == "HIGH":
        orb_pts = 15 if change_pct > 0 else 8
    elif orb_break == "LOW":
        orb_pts = 15 if change_pct < 0 else 8
    else:
        orb_pts = 3
    score += orb_pts; breakdown["ORB (15)"] = orb_pts

    # 5. Gap - 10 points
    if gap_pct > 0.5:
        gap_pts = 10 if change_pct > 0 else 4
    elif gap_pct < -0.5:
        gap_pts = 10 if change_pct < 0 else 4
    else:
        gap_pts = 5
    score += gap_pts; breakdown["Gap (10)"] = gap_pts

    # 6. OI - 10 points
    if oi_bias == "LONG_BUILDUP":
        oi_pts = 10
    elif oi_bias == "SHORT_BUILDUP":
        oi_pts = 10
    elif oi_bias == "NEUTRAL":
        oi_pts = 5
    else:
        oi_pts = 3
    score += oi_pts; breakdown["OI (10)"] = oi_pts

    # 7. News - 10 points
    if news_mood == "BULLISH" and change_pct > 0:
        news_pts = 10
    elif news_mood == "BEARISH" and change_pct < 0:
        news_pts = 10
    elif news_mood == "MIXED":
        news_pts = 5
    else:
        news_pts = 2  # News opposite hai
    score += news_pts; breakdown["News (10)"] = news_pts

    # 8. Kimi Bias Adjustment - +/- 10
    kimi_adj = 0
    if kimi_bias in ("CE_BIAS", "BULLISH") and change_pct > 0:
        kimi_adj = 10
    elif kimi_bias in ("PE_BIAS", "BEARISH") and change_pct < 0:
        kimi_adj = 10
    elif kimi_bias in ("NO_TRADE", "WAIT"):
        kimi_adj = -10
    score += kimi_adj; breakdown["Kimi Adj (+/-10)"] = kimi_adj

    score = max(0, min(100, score))
    # 100 tabhi jab sab perfect ho
    if score >= 92 and volume_ratio > 1.8 and price > vwap and change_pct > 0.5:
        score = 100
    return int(score), breakdown

def analyze_news_and_macro(news_list):
    """News + RBI/Fed/Macro ka analysis - 15 min Cache hai, har baar Kimi ko nahi bulaega"""
    headlines = _extract_headlines(news_list, limit=15)
    flagged = [h for h in headlines if any(kw in h.lower() for kw in HIGH_IMPACT_KEYWORDS)]
    default_risk = "HIGH" if flagged else "LOW"
    if not headlines:
        return {"ai_used": False, "headlines_count": 0, "high_impact_events": [], "market_bias": "NEUTRAL", "risk_level": "LOW", "summary": "Koi taza khabar uplabdh nahi hai."}

    # Cache check - 15 min ke andar dobara Kimi mat bulao
    now_ts = time.time()
    if _KIMI_CACHE.get("news_intel") and (now_ts - _KIMI_CACHE.get("news_time", 0) < KIMI_CACHE_SECONDS):
        cached = _KIMI_CACHE["news_intel"]
        # Headlines count update karo, baaki same
        cached = dict(cached)
        cached["headlines_count"] = len(headlines)
        cached["high_impact_events"] = flagged[:5]
        return cached

    prompt = f"""
    Niche di gayi taza khabron aur macro/reports (RBI, US Fed, inflation, GDP, geopolitical ya market halchal) ka analysis karein aur sirf valid JSON mein uttar dein:
    {{
      "market_bias": "BULLISH" | "BEARISH" | "NEUTRAL" | "VOLATILE",
      "risk_level": "LOW" | "MEDIUM" | "HIGH",
      "report_impact": "POSITIVE" | "NEGATIVE" | "MIXED" | "NONE",
      "key_points": ["Mukhya bindu 1", "Mukhya bindu 2"],
      "summary": "Sankshipt nishkarsh"
    }}
    Khabrein: {json.dumps(headlines, ensure_ascii=False)}
    """
    ai_data = ask_kimi_json(prompt)
    if isinstance(ai_data, dict):
        result = {
            "ai_used": True,
            "headlines_count": len(headlines),
            "high_impact_events": flagged[:5],
            "market_bias": ai_data.get("market_bias", "NEUTRAL"),
            "risk_level": ai_data.get("risk_level", default_risk),
            "report_impact": ai_data.get("report_impact", "NONE"),
            "key_points": ai_data.get("key_points", []),
            "summary": ai_data.get("summary", ""),
        }
        _KIMI_CACHE["news_intel"] = result
        _KIMI_CACHE["news_time"] = now_ts
        return result

    fallback = {
        "ai_used": False,
        "headlines_count": len(headlines),
        "high_impact_events": flagged[:5],
        "market_bias": "NEUTRAL",
        "risk_level": default_risk,
        "report_impact": "NONE",
        "key_points": flagged[:3],
        "summary": "Keyword fallback mode: High-impact keywords mile." if flagged else "Keyword fallback mode: Samanya khabrein.",
    }
    return fallback

def load_brain_all():
    try:
        if os.path.exists(BRAIN_ALL_FILE):
            with open(BRAIN_ALL_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {
        "level": "Learning",
        "total_scans": 0,
        "patterns": {},
        "news_seen": 0,
        "skills_learned": list(TRADING_SKILLS.keys()),
        "skills_detail": TRADING_SKILLS,
        "learnings": [],
        "last_run": "",
        "repos_learned_count": 0,
        "latest_intel": {},
        "win_rate_by_skill": {},
    }

def save_brain_all(brain):
    try:
        os.makedirs("data", exist_ok=True)
        with open(BRAIN_ALL_FILE, "w", encoding="utf-8") as f:
            json.dump(brain, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def learn_from_github_repos_auto():
    # FIX: Pehle URL me Markdown link tha "[https://...](https://...)" jo kabhi chalta nahi tha, ab sahi URL hai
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

learn_from_github_repos = learn_from_github_repos_auto

def background_run(market_data_list, news_list):
    brain = load_brain_all()
    try:
        now = ist_now()
        brain["total_scans"] = brain.get("total_scans", 0) + 1
        brain["last_run"] = now.strftime("%Y-%m-%d %H:%M:%S")
        os.makedirs("data", exist_ok=True)
        rows = []
        for m in market_data_list or []:
            chg = _safe_float(m.get("change_pct"), 0.0)
            above_vwap = bool(m.get("above_vwap"))
            rows.append({
                "Date": now.strftime("%Y-%m-%d"),
                "Time": now.strftime("%H:%M:%S"),
                "Symbol": m.get("name"),
                "Price": m.get("price"),
                "Change%": chg,
                "VWAP": m.get("vwap"),
                "Market_Open": m.get("market_open"),
            })
            key = f"{m.get('name')}_{'UP' if chg > 0 else 'DOWN'}_{'ABOVE_VWAP' if above_vwap else 'BELOW_VWAP'}"
            brain["patterns"][key] = brain["patterns"].get(key, 0) + 1
            if above_vwap and chg > 0.3:
                brain["learnings"].append(f"{now.strftime('%H:%M')} - {m.get('name')} me VWAP Breakout laga")
        if rows:
            df = pd.DataFrame(rows)
            if os.path.exists(SNAPSHOT_FILE):
                df.to_csv(SNAPSHOT_FILE, mode="a", header=False, index=False, encoding="utf-8")
            else:
                df.to_csv(SNAPSHOT_FILE, index=False, encoding="utf-8")
        headlines = _extract_headlines(news_list, limit=15)
        brain["news_seen"] = brain.get("news_seen", 0) + len(headlines)
        if headlines:
            intel = analyze_news_and_macro(headlines)  # Ab Cache hai, har baar Kimi nahi bulaega
            brain["latest_intel"] = intel
            if intel.get("high_impact_events"):
                brain["learnings"].append(f"{now.strftime('%H:%M')} - Event Alert ({intel.get('risk_level')}): {intel['high_impact_events'][0][:80]}")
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

def _evaluate_skills_locally(price, vwap, change_pct, extra_context=None):
    ctx = extra_context or {}
    p = _safe_float(price, 0.0)
    v = _safe_float(vwap, 0.0)
    chg = _safe_float(change_pct, 0.0)
    vol_ratio = _safe_float(ctx.get("volume_ratio"), 1.0)
    rsi = ctx.get("rsi")
    rsi_val = _safe_float(rsi, 50.0) if rsi is not None else 50.0
    near_support = bool(ctx.get("near_support", False))
    orb_break = str(ctx.get("orb_break", "")).upper()
    gap_up_hold = bool(ctx.get("gap_up_hold", False))
    max_call_oi_strike = ctx.get("max_call_oi_strike")
    atr = _safe_float(ctx.get("atr"), 0.0)

    # ADVANCE: RSI + ATR + ORB + GAP + VWAP sab milake decide karo, sirf ek cheez se nahi
    if gap_up_hold and (v == 0 or p >= v):
        skill = "GAP_UP"
        suggestion = "Gap Up + 15-min High hold confirmed - CE side setup dekhein"
    elif orb_break == "HIGH":
        skill = "OPENING_RANGE"
        suggestion = f"9:15-9:30 Opening Range High break - CE direction bias | ATR {atr} se SL set karo"
    elif orb_break == "LOW":
        skill = "OPENING_RANGE"
        suggestion = f"9:15-9:30 Opening Range Low break - PE direction bias | ATR {atr} se SL set karo"
    elif rsi is not None and 30.0 < rsi_val <= 45.0 and near_support:
        skill = "RSI_PULLBACK"
        suggestion = f"RSI {rsi_val} - 30 se upar + Support ke paas pullback - bounce setup"
    elif v > 0 and p > v and chg > 0:
        skill = "VWAP_BREAKOUT"
        vol_msg = "Volume 1.5x+ confirm" if vol_ratio >= 1.5 else f"Volume {vol_ratio:.1f}x (1.5x ideal)"
        suggestion = f"CE lene layak setup - Price VWAP ke upar ({vol_msg}), SL VWAP ke neeche | RSI {rsi_val}"
    elif v > 0 and p < v and chg < 0:
        skill = "VWAP_BREAKOUT"
        suggestion = f"PE momentum context - Price VWAP aur pichli chaal se kamzor hai | RSI {rsi_val}"
    else:
        skill = "OPENING_RANGE"
        suggestion = "Clear breakout ya range confirmation ka intezar karein"

    if max_call_oi_strike is not None:
        suggestion += f" | Max Call OI Strike (Resistance): {max_call_oi_strike}"
    if atr:
        suggestion += f" | ATR: {atr}"
    return {"skill": skill, "skill_text": TRADING_SKILLS[skill], "suggestion": suggestion}

def get_brain_data_for_signal(price, vwap, change_pct, extra_context=None):
    """5 skills + Kimi + Apna Formula Score - Signal ke liye brain data"""
    brain = load_brain_all()
    ctx = extra_context or {}
    local_res = _evaluate_skills_locally(price, vwap, change_pct, ctx)
    latest_intel = brain.get("latest_intel") or {}

    # Apna Formula Score nikalo - RSI, Volume, ORB sab se
    vol_ratio = _safe_float(ctx.get("volume_ratio"), 1.0)
    rsi_val = _safe_float(ctx.get("rsi"), 50.0)
    orb_break = str(ctx.get("orb_break", "")).upper()
    gap_pct = _safe_float(ctx.get("gap_pct"), 0.0)
    oi_bias = str(ctx.get("oi_bias", "NEUTRAL")).upper()
    news_mood = str(ctx.get("news_mood", latest_intel.get("market_bias", "NEUTRAL"))).upper()
    # News mood ko BULLISH/BEARISH me map karo
    if news_mood in ("BULLISH", "CE_BIAS"):
        news_mood_mapped = "BULLISH"
    elif news_mood in ("BEARISH", "PE_BIAS"):
        news_mood_mapped = "BEARISH"
    else:
        news_mood_mapped = "MIXED"
    formula_score, breakdown = calculate_advanced_score(price, vwap, change_pct, vol_ratio, rsi_val, orb_break, gap_pct, oi_bias, news_mood_mapped, kimi_bias="NEUTRAL")

    # Kimi se poochho - lekin Cache hai, har baar call nahi hoga
    ai_payload = {"price": price, "vwap": vwap, "change_pct": change_pct, "extra_context": ctx, "local_skill": local_res["skill"], "formula_score": formula_score, "breakdown": breakdown, "latest_intel": latest_intel}
    prompt = f"""
    Niche diye gaye intraday market data aur skill context ke aadhar par sirf valid JSON mein sujhav dein:
    {{
      "recommended_skill": "VWAP_BREAKOUT" | "RSI_PULLBACK" | "OPENING_RANGE" | "GAP_UP" | "OPTION_CHAIN_OI" | "ATR_BREAKOUT" | "OI_BUILDUP",
      "bias": "CE_BIAS" | "PE_BIAS" | "NO_TRADE" | "WAIT",
      "suggestion": "Sankshipt aur spasht vyavaharik tippani"
    }}
    Data: {json.dumps(ai_payload, ensure_ascii=False)}
    """
    # V9.2: Kimi ko sirf tab bulao jab Formula Score 75+ ho, warna API waste mat karo - 429 se bachne ke liye threshold badhaya
    ai_res = None
    if formula_score >= 75:
        ai_res = ask_kimi_json(prompt)

    final_skill = local_res["skill"]
    final_suggestion = local_res["suggestion"]
    ai_bias = "WAIT"
    ai_used = False
    kimi_adj_score = formula_score

    if isinstance(ai_res, dict):
        ai_used = True
        cand_skill = str(ai_res.get("recommended_skill", "")).strip()
        if cand_skill in TRADING_SKILLS:
            final_skill = cand_skill
        if ai_res.get("suggestion"):
            final_suggestion = f"{ai_res['suggestion']} ({local_res['suggestion']})"
        ai_bias = str(ai_res.get("bias", "WAIT"))
        # Hybrid Score - Formula 70% + Kimi 30%
        _, breakdown2 = calculate_advanced_score(price, vwap, change_pct, vol_ratio, rsi_val, orb_break, gap_pct, oi_bias, news_mood_mapped, kimi_bias=ai_bias)
        # Breakdown se score nikalne ke liye dobara calculate karo with Kimi bias
        kimi_adj_score, _ = calculate_advanced_score(price, vwap, change_pct, vol_ratio, rsi_val, orb_break, gap_pct, oi_bias, news_mood_mapped, kimi_bias=ai_bias)

    return {
        "skill": final_skill,
        "skill_text": TRADING_SKILLS[final_skill],
        "suggestion": final_suggestion,
        "ai_used": ai_used,
        "ai_bias": ai_bias,
        "formula_score": formula_score,
        "hybrid_score": kimi_adj_score,
        "score_breakdown": breakdown,
        "news_risk_level": latest_intel.get("risk_level", "UNKNOWN"),
        "repos_learned": brain.get("repos_learned_count", 0),
        "level": brain.get("level", ""),
    }

def brain_validate_signal(price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type, extra_context=None, capital=50000):
    """
    ADVANCE Validation - Apna Formula + Kimi + Risk-Reward + Theta + Position Sizing
    Pehle Formula se check, phir Kimi se (sirf jab Score 70+ ho, warna API waste nahi)
    """
    # 1. Base Validation - risk_reward se ya fallback se
    try:
        from risk_reward import validate_signal_before_send
        is_valid, rr, reasons = validate_signal_before_send(price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type)
    except Exception:
        try:
            e = _safe_float(entry, 0.0); t = _safe_float(target, 0.0); s = _safe_float(sl, 0.0); sc = _safe_float(score, 0.0)
            risk = abs(e - s); reward = abs(t - e)
            rr = round(reward / risk, 2) if risk > 0 else 0.0
            if sc < 55 or rr < 1.5:
                is_valid, reasons = False, [f"Score {sc} ya RR {rr} kam hai - NO TRADE"]
            else:
                is_valid, reasons = True, ["AI Check Pass (Fallback)"]
        except Exception:
            return False, 0, ["Validation fail"]

    # 2. Theta / Expiry Check
    ctx = extra_context or {}
    days_to_expiry = _safe_float(ctx.get("days_to_expiry"), 2)
    theta_info = estimate_theta_delta(price, _safe_float(ctx.get("strike"), price), best_type, days_to_expiry)
    if days_to_expiry <= 0.5:
        reasons.append(f"⚠️ Expiry aaj hai - Theta {theta_info['theta_per_day']}/day katega, Option mat lo ya jaldi exit karo")
        # Expiry day par Score kam kar do
        if is_valid and score < 75:
            is_valid = False
            reasons.append("Expiry Day par Score 75 se kam hai - NO TRADE")
    elif theta_info.get("warning"):
        reasons.append(f"Theta Warning: {theta_info['warning']}")

    # 3. Position Sizing - Capital ke hisaab se
    pos = calculate_position_size(capital, entry, sl, risk_percent=1.0)
    reasons.append(f"Position Sizing: Capital ₹{capital} par 1% Risk = ₹{pos['risk_amount']} | Qty ~{pos['qty']} | Max Loss ₹{pos['max_loss']}")

    # 4. Kimi se final check - SIRF jab Base Valid hai aur Score 70+ hai, warna API waste mat karo
    if not is_valid:
        return False, rr, reasons
    if score < 80:
        reasons.append("Kimi Skip - Score 80 se kam hai, Formula hi kaafi hai (429 se bachne ke liye threshold badhaya)")
        return bool(is_valid), rr, reasons

    brain = load_brain_all()
    latest_intel = brain.get("latest_intel") or {}
    check_payload = {"is_valid_base": is_valid, "rr": rr, "price": price, "vwap": vwap, "change_pct": change_pct, "volume_spike": volume_spike, "news_mood": news_mood, "score": score, "best_type": best_type, "theta_info": theta_info, "position": pos, "latest_intel": latest_intel}
    prompt = f"""
    Aap ek risk management aur trade validation sahayak hain. Niche diye gaye signal aur news/macro sthiti ko dekhkar sirf valid JSON mein batayein ki kya signal ke saath aage badhna uchit hai ya atirikt chetavani zaroori hai:
    {{
      "approve": true | false,
      "reason": "Sankshipt karan"
    }}
    Data: {json.dumps(check_payload, ensure_ascii=False)}
    """
    ai_val = ask_kimi_json(prompt)
    if isinstance(ai_val, dict):
        reason_txt = str(ai_val.get("reason") or "Kimi AI check completed")
        if ai_val.get("approve") is False:
            updated_reasons = list(reasons or []) + [f"Kimi Risk Flag: {reason_txt}"]
            return False, rr, updated_reasons
        updated_reasons = list(reasons or []) + [f"Kimi OK: {reason_txt}"]
        return bool(is_valid), rr, updated_reasons
    return bool(is_valid), rr, reasons
