# brain.py - FIXED - ImportError Solve + Gemini AI & 5 Trading Skills Integrated
# Isme saare Functions hain jo app.py mangta hai:
# background_run, load_brain_all, learn_from_github_repos_auto, get_brain_data_for_signal, brain_validate_signal
# Agar risk_reward ya gemini key missing ho to bhi crash nahi hoga - try/except hai

import json
import os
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

try:
    from google import genai
    from google.genai import types
except Exception:
    genai = None
    types = None

BRAIN_ALL_FILE = "data/brain_all.json"
SNAPSHOT_FILE = "data/market_snapshots.csv"
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")

TRADING_SKILLS = {
    "VWAP_BREAKOUT": "Price VWAP ke upar + Volume 1.5x = Entry, SL VWAP ke neeche",
    "RSI_PULLBACK": "RSI 30 se upar aaye + Price Support par = Entry",
    "OPENING_RANGE": "9:15-9:30 ka High tootne par CE, Low tootne par PE",
    "GAP_UP": "Gap Up + Pehle 15 min High hold = CE Entry",
    "OPTION_CHAIN_OI": "Jis Strike par sabse zyada Call OI hai, wo Resistance hai",
}

HIGH_IMPACT_KEYWORDS = [
    "rbi", "repo", "mpc", "fed", "fomc", "powell", "inflation", "cpi", "wpi",
    "gdp", "rate hike", "rate cut", "tariff", "war", "geopolitical", "crude",
]


def _get_gemini_api_key() -> str:
    key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if key:
        return key
    try:
        import streamlit as st
        return str(st.secrets.get("GEMINI_API_KEY", "")).strip()
    except Exception:
        return ""


def _safe_float(val, default=0.0) -> float:
    try:
        if val is None:
            return default
        return float(val)
    except Exception:
        return default


def _extract_headlines(news_list, limit=15) -> list[str]:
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


def _parse_json_response(text: str) -> dict:
    cleaned = (text or "").strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) >= 3:
            cleaned = "\n".join(lines[1:-1]).strip()
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    return json.loads(cleaned)


def ask_gemini_json(prompt: str) -> dict | None:
    """Gemini API se structured JSON response leta hai; fail hone par None return karta hai."""
    api_key = _get_gemini_api_key()
    if not api_key or genai is None:
        return None
    try:
        client = genai.Client(api_key=api_key)
        config = (
            types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.2,
            )
            if types is not None
            else None
        )
        resp = client.models.generate_content(
            model=GEMINI_MODEL,
            contents=prompt,
            config=config,
        )
        return _parse_json_response(resp.text or "")
    except Exception:
        return None


def analyze_news_and_macro(news_list) -> dict:
    """News, RBI/Fed/Macro reports aur high-impact events ka विश्लेषण करता है।"""
    headlines = _extract_headlines(news_list, limit=15)
    flagged = [
        h for h in headlines
        if any(kw in h.lower() for kw in HIGH_IMPACT_KEYWORDS)
    ]
    default_risk = "HIGH" if flagged else "LOW"

    if not headlines:
        return {
            "ai_used": False,
            "headlines_count": 0,
            "high_impact_events": [],
            "market_bias": "NEUTRAL",
            "risk_level": "LOW",
            "summary": "कोई ताज़ा खबर उपलब्ध नहीं है।",
        }

    prompt = f"""
    आप एक अनुभवी भारतीय शेयर बाज़ार (NIFTY / BANKNIFTY / Options) रिसर्च एनालिस्ट हैं।
    नीचे दी गई ताज़ा खबरों और मैक्रो/रिपोर्ट्स (RBI, US Fed, महंगाई, GDP, भू-राजनीतिक या बाज़ार हलचल)
    का विश्लेषण करें और केवल वैध JSON में उत्तर दें:
    {{
      "market_bias": "BULLISH" | "BEARISH" | "NEUTRAL" | "VOLATILE",
      "risk_level": "LOW" | "MEDIUM" | "HIGH",
      "report_impact": "POSITIVE" | "NEGATIVE" | "MIXED" | "NONE",
      "key_points": ["मुख्य बिंदु 1", "मुख्य बिंदु 2"],
      "summary": "संक्षिप्त निष्कर्ष"
    }}

    खबरें:
    {json.dumps(headlines, ensure_ascii=False)}
    """
    ai_data = ask_gemini_json(prompt)
    if isinstance(ai_data, dict):
        return {
            "ai_used": True,
            "headlines_count": len(headlines),
            "high_impact_events": flagged[:5],
            "market_bias": ai_data.get("market_bias", "NEUTRAL"),
            "risk_level": ai_data.get("risk_level", default_risk),
            "report_impact": ai_data.get("report_impact", "NONE"),
            "key_points": ai_data.get("key_points", []),
            "summary": ai_data.get("summary", ""),
        }

    return {
        "ai_used": False,
        "headlines_count": len(headlines),
        "high_impact_events": flagged[:5],
        "market_bias": "NEUTRAL",
        "risk_level": default_risk,
        "report_impact": "NONE",
        "key_points": flagged[:3],
        "summary": "कीवर्ड फ़ॉलबैक मोड: हाई-इंपैक्ट कीवर्ड मिले।" if flagged else "कीवर्ड फ़ॉलबैक मोड: सामान्य खबरें।",
    }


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
    }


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
            url = f"[https://api.github.com/search/repositories?q=topic](https://api.github.com/search/repositories?q=topic):{topic}&sort=stars&order=desc&per_page=3"
            r = requests.get(
                url,
                timeout=8,
                headers={"Accept": "application/vnd.github.v3+json"},
            )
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
            intel = analyze_news_and_macro(headlines)
            brain["latest_intel"] = intel
            if intel.get("high_impact_events"):
                brain["learnings"].append(
                    f"{now.strftime('%H:%M')} - Event Alert ({intel.get('risk_level')}): {intel['high_impact_events'][0][:80]}"
                )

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


def _evaluate_skills_locally(price, vwap, change_pct, extra_context: dict | None = None) -> dict:
    ctx = extra_context or {}
    p = _safe_float(price, 0.0)
    v = _safe_float(vwap, 0.0)
    chg = _safe_float(change_pct, 0.0)
    vol_ratio = _safe_float(ctx.get("volume_ratio"), 1.0)
    rsi = ctx.get("rsi")
    near_support = bool(ctx.get("near_support", False))
    orb_break = str(ctx.get("orb_break", "")).upper()  # "HIGH" | "LOW" | ""
    gap_up_hold = bool(ctx.get("gap_up_hold", False))
    max_call_oi_strike = ctx.get("max_call_oi_strike")

    if gap_up_hold and (v == 0 or p >= v):
        skill = "GAP_UP"
        suggestion = "Gap Up + 15-min High hold confirmed - CE side setup dekhein"
    elif orb_break == "HIGH":
        skill = "OPENING_RANGE"
        suggestion = "9:15-9:30 Opening Range High break - CE direction bias"
    elif orb_break == "LOW":
        skill = "OPENING_RANGE"
        suggestion = "9:15-9:30 Opening Range Low break - PE direction bias"
    elif rsi is not None and _safe_float(rsi, 50.0) > 30.0 and _safe_float(rsi, 50.0) <= 45.0 and near_support:
        skill = "RSI_PULLBACK"
        suggestion = "RSI 30 se upar + Support ke paas pullback - bounce setup"
    elif v > 0 and p > v and chg > 0:
        skill = "VWAP_BREAKOUT"
        vol_msg = "Volume 1.5x+ confirm" if vol_ratio >= 1.5 else f"Volume {vol_ratio:.1f}x (1.5x ideal)"
        suggestion = f"CE lene layak setup - Price VWAP ke upar ({vol_msg}), SL VWAP ke neeche"
    elif v > 0 and p < v and chg < 0:
        skill = "VWAP_BREAKOUT"
        suggestion = "PE momentum context - Price VWAP aur पिछली चाल से कमज़ोर है"
    else:
        skill = "OPENING_RANGE"
        suggestion = "Clear breakout ya range confirmation ka intezar karein"

    if max_call_oi_strike is not None:
        suggestion += f" | Max Call OI Strike (Resistance): {max_call_oi_strike}"

    return {
        "skill": skill,
        "skill_text": TRADING_SKILLS[skill],
        "suggestion": suggestion,
    }


def get_brain_data_for_signal(price, vwap, change_pct, extra_context: dict | None = None):
    """5 स्किल्स + Gemini AI के साथ सिग्नल के लिए ब्रेन डेटा और सुझाव देता है।"""
    brain = load_brain_all()
    local_res = _evaluate_skills_locally(price, vwap, change_pct, extra_context)
    latest_intel = brain.get("latest_intel") or {}

    ai_payload = {
        "price": price,
        "vwap": vwap,
        "change_pct": change_pct,
        "extra_context": extra_context or {},
        "local_skill": local_res["skill"],
        "latest_intel": latest_intel,
    }
    prompt = f"""
    नीचे दिए गए इंट्राडे मार्केट डेटा और स्किल कॉन्टेक्स्ट के आधार पर केवल JSON में सुझाव दें:
    {{
      "recommended_skill": "VWAP_BREAKOUT" | "RSI_PULLBACK" | "OPENING_RANGE" | "GAP_UP" | "OPTION_CHAIN_OI",
      "bias": "CE_BIAS" | "PE_BIAS" | "NO_TRADE" | "WAIT",
      "suggestion": "संक्षिप्त और स्पष्ट व्यावहारिक टिप्पणी"
    }}
    डेटा: {json.dumps(ai_payload, ensure_ascii=False)}
    """
    ai_res = ask_gemini_json(prompt)

    final_skill = local_res["skill"]
    final_suggestion = local_res["suggestion"]
    ai_bias = "WAIT"
    ai_used = False

    if isinstance(ai_res, dict):
        ai_used = True
        cand_skill = str(ai_res.get("recommended_skill", "")).strip()
        if cand_skill in TRADING_SKILLS:
            final_skill = cand_skill
        if ai_res.get("suggestion"):
            final_suggestion = f"{ai_res['suggestion']} ({local_res['suggestion']})"
        ai_bias = str(ai_res.get("bias", "WAIT"))

    return {
        "skill": final_skill,
        "skill_text": TRADING_SKILLS[final_skill],
        "suggestion": final_suggestion,
        "ai_used": ai_used,
        "ai_bias": ai_bias,
        "news_risk_level": latest_intel.get("risk_level", "UNKNOWN"),
        "repos_learned": brain.get("repos_learned_count", 0),
        "level": brain.get("level", ""),
    }


def brain_validate_signal(price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type):
    # risk_reward se import try karo, fail ho to andar hi calculate karo - crash nahi hoga
    try:
        from risk_reward import validate_signal_before_send
        is_valid, rr, reasons = validate_signal_before_send(
            price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type
        )
    except Exception:
        try:
            e = _safe_float(entry, 0.0)
            t = _safe_float(target, 0.0)
            s = _safe_float(sl, 0.0)
            sc = _safe_float(score, 0.0)
            risk = abs(e - s)
            reward = abs(t - e)
            rr = round(reward / risk, 2) if risk > 0 else 0.0
            if sc < 55 or rr < 1.5:
                is_valid, reasons = False, [f"Score {sc} ya RR {rr} kam hai - NO TRADE"]
            else:
                is_valid, reasons = True, ["AI Check Pass (Fallback)"]
        except Exception:
            return False, 0, ["Validation fail"]

    # Gemini AI से अतिरिक्त न्यूज़/रिपोर्ट व मैक्रो जोख़िम जाँच
    brain = load_brain_all()
    latest_intel = brain.get("latest_intel") or {}
    check_payload = {
        "is_valid_base": is_valid,
        "rr": rr,
        "price": price,
        "vwap": vwap,
        "change_pct": change_pct,
        "volume_spike": volume_spike,
        "news_mood": news_mood,
        "score": score,
        "best_type": best_type,
        "latest_intel": latest_intel,
    }
    prompt = f"""
    आप एक रिस्क मैनेजमेंट और ट्रेड वैलिडेशन सहायक हैं। नीचे दिए गए सिग्नल और न्यूज़/मैक्रो स्थिति को देखकर
    केवल JSON में बताएं कि क्या सिग्नल के साथ आगे बढ़ना उचित है या अतिरिक्त चेतावनी ज़रूरी है:
    {{
      "approve": true | false,
      "reason": "संक्षिप्त कारण"
    }}
    डेटा: {json.dumps(check_payload, ensure_ascii=False)}
    """
    ai_val = ask_gemini_json(prompt)
    if isinstance(ai_val, dict):
        reason_txt = str(ai_val.get("reason") or "Gemini check completed")
        if ai_val.get("approve") is False:
            updated_reasons = list(reasons or []) + [f"Gemini Risk Flag: {reason_txt}"]
            return False, rr, updated_reasons
        updated_reasons = list(reasons or []) + [f"Gemini OK: {reason_txt}"]
        return bool(is_valid), rr, updated_reasons

    return bool(is_valid), rr, reasons
