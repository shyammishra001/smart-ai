import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from urllib.parse import urlparse

import requests

from persistent_store import PersistentStore

BULLISH_WORDS = [
    "surge", "jump", "rally", "gain", "profit", "beat", "upgrade", "buy", "order",
    "win", "deal", "expansion", "record", "high", "growth", "dividend", "buyback",
    "approval", "launch", "partnership", "bullish", "strong", "outperform", "rise", "up",
    "तेजी", "उछाल", "मुनाफा", "बढ़त", "ऑर्डर", "डील", "लाभांश", "मजबूत", "खरीद"
]
BEARISH_WORDS = [
    "fall", "drop", "plunge", "loss", "miss", "downgrade", "sell", "penalty",
    "fine", "probe", "lawsuit", "crash", "weak", "decline", "cut", "layoff",
    "debt", "default", "fraud", "bearish", "warning", "slump", "delay", "down",
    "गिरावट", "नुकसान", "घाटा", "जुर्माना", "जांच", "कमजोर", "बिकवाली", "चेतावनी"
]

KEYWORD_HI = {
    "surge": "तेज़ उछाल", "jump": "अचानक बढ़त", "rally": "मज़बूत रैली",
    "gain": "बढ़त", "profit": "मुनाफा", "beat": "अच्छे नतीजे",
    "upgrade": "रेटिंग अपग्रेड", "buy": "खरीद की सलाह", "order": "बड़ा ऑर्डर",
    "win": "कॉन्ट्रैक्ट जीत", "deal": "बड़ी डील", "expansion": "बिज़नेस विस्तार",
    "record": "रिकॉर्ड प्रदर्शन", "high": "ऊपरी स्तर", "growth": "ग्रोथ",
    "dividend": "डिविडेंड", "buyback": "शेयर बायबैक", "approval": "मंजूरी",
    "launch": "नया लॉन्च", "partnership": "साझेदारी", "bullish": "तेज़ी का संकेत",
    "strong": "मज़बूत प्रदर्शन", "outperform": "बेहतर प्रदर्शन", "rise": "बढ़त",
    "fall": "गिरावट", "drop": "कमी", "plunge": "तेज़ गिरावट", "loss": "घाटा",
    "miss": "कमज़ोर नतीजे", "downgrade": "रेटिंग डाउनग्रेड", "sell": "बिकवाली",
    "penalty": "जुर्माना", "fine": "पेनल्टी", "probe": "जांच", "lawsuit": "केस",
    "crash": "भारी गिरावट", "weak": "कमज़ोरी", "decline": "गिरावट", "cut": "कटौती",
    "layoff": "छंटनी", "debt": "कर्ज़ दबाव", "default": "डिफ़ॉल्ट", "fraud": "गड़बड़ी",
    "bearish": "मंदी का संकेत", "warning": "चेतावनी", "slump": "सुस्ती", "delay": "देरी",
}

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_TRANSLATE_CACHE: dict[str, str] = {}
_CACHE_LOCK = threading.Lock()
_STORE: PersistentStore | None = None
_PERSISTENT_CACHE: dict = {
    "news_analysis": {},
    "stock_research": {},
}

_DISCOVERED_MODELS: list[str] = []
_WORKING_MODEL: str = ""

AI_HEALTH = {
    "gemini_status": "NOT_TESTED",
    "gemini_active_model": "",
    "gemini_last_error": "",
    "gemini_latency_ms": 0,
    "tavily_status": "NOT_TESTED",
    "tavily_last_error": "",
    "total_in_tokens": 0,
    "total_out_tokens": 0,
    "total_ai_calls": 0,
    "cache_hits": 0,
}


def init_research_cache(store: PersistentStore) -> None:
    global _STORE, _PERSISTENT_CACHE
    _STORE = store
    loaded = store.load_json("research_cache.json", {"news_analysis": {}, "stock_research": {}})
    if isinstance(loaded, dict):
        # Clean out any corrupted/truncated legacy entries (< 45 chars or raw '{')
        clean_news = {}
        for k, v in (loaded.get("news_analysis") or {}).items():
            txt = str((v or {}).get("full_analysis") or "").strip()
            if len(txt) >= 45 and not txt.startswith("{"):
                clean_news[k] = v
        clean_stocks = {}
        for k, v in (loaded.get("stock_research") or {}).items():
            txt = str((v or {}).get("ai_body_hi") or "").strip()
            if len(txt) >= 45 and not txt.startswith("{"):
                clean_stocks[k] = v
        _PERSISTENT_CACHE["news_analysis"] = clean_news
        _PERSISTENT_CACHE["stock_research"] = clean_stocks


def _save_research_cache_async() -> None:
    if not _STORE:
        return
    with _CACHE_LOCK:
        na = _PERSISTENT_CACHE["news_analysis"]
        if len(na) > 120:
            for k in list(na.keys())[:-120]:
                na.pop(k, None)
        sr = _PERSISTENT_CACHE["stock_research"]
        if len(sr) > 100:
            for k in list(sr.keys())[:-100]:
                sr.pop(k, None)
        snapshot = json.loads(json.dumps(_PERSISTENT_CACHE, ensure_ascii=False))
    threading.Thread(
        target=_STORE.save_json,
        args=("research_cache.json", snapshot, True, "chore(cache): update persistent AI research cache [skip ci]"),
        daemon=True,
    ).start()


def normalize_digits(text: str) -> str:
    if not text:
        return ""
    return text.translate(_DEVANAGARI_DIGITS)


def est_tokens(text: str) -> int:
    if not text:
        return 0
    return max(1, int(len(text) / 4))


def _fingerprint(text: str) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip().lower())
    return hashlib.sha1(clean.encode("utf-8")).hexdigest()[:16]


def get_integration_status() -> dict:
    has_tavily = bool(os.getenv("TAVILY_API_KEY", "").strip())
    has_gemini = bool(os.getenv("GEMINI_API_KEY", "").strip())
    model_cfg = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview").strip() or "gemini-3-flash-preview"
    return {
        "tavily": has_tavily,
        "tavily_status": "OFF" if not has_tavily else (AI_HEALTH["tavily_status"] if AI_HEALTH["tavily_status"] != "NOT_TESTED" else "ON"),
        "tavily_error": AI_HEALTH["tavily_last_error"],
        "gemini": has_gemini,
        "gemini_model": model_cfg,
        "gemini_active_model": AI_HEALTH["gemini_active_model"] or model_cfg,
        "gemini_status": "OFF" if not has_gemini else AI_HEALTH["gemini_status"],
        "gemini_error": AI_HEALTH["gemini_last_error"],
        "gemini_latency_ms": AI_HEALTH["gemini_latency_ms"],
        "total_in_tokens": AI_HEALTH["total_in_tokens"],
        "total_out_tokens": AI_HEALTH["total_out_tokens"],
        "total_ai_calls": AI_HEALTH["total_ai_calls"],
        "cache_hits": AI_HEALTH["cache_hits"],
        "cached_stocks": len(_PERSISTENT_CACHE.get("stock_research", {})),
        "cached_news": len(_PERSISTENT_CACHE.get("news_analysis", {})),
        "kimi": bool(os.getenv("KIMI_API_KEY", "").strip()),
    }


def translate_to_hindi(text: str) -> str:
    """Fast free Python translator so Gemini never wastes tokens on translation."""
    clean = normalize_digits((text or "").strip())
    if not clean:
        return ""
    if any("\u0900" <= ch <= "\u097f" for ch in clean):
        return clean
    if clean in _TRANSLATE_CACHE:
        return _TRANSLATE_CACHE[clean]
    try:
        res = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "en", "tl": "hi", "dt": "t", "q": clean},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=5,
        )
        if res.status_code == 200:
            data = res.json()
            translated = "".join(seg[0] for seg in (data[0] or []) if seg and seg[0]).strip()
            translated = normalize_digits(translated)
            for awkward, clean_term in [
                ("स्टॉप लॉस", "SL"),
                ("स्टॉप-लॉस", "SL"),
                ("लक्ष्य", "Target"),
                ("आरएसआई", "RSI"),
                ("थीटा क्षय", "Theta Decay"),
                ("ब्रेक ईवन", "Breakeven"),
                ("ओपन इंटरेस्ट", "OI"),
            ]:
                translated = translated.replace(awkward, clean_term)
            if translated:
                if len(_TRANSLATE_CACHE) > 800:
                    _TRANSLATE_CACHE.clear()
                _TRANSLATE_CACHE[clean] = translated
                return translated
    except Exception:
        pass
    return clean


def batch_translate_to_hindi(lines: list[str]) -> list[str]:
    non_empty = [normalize_digits((x or "").strip()) for x in lines]
    if not any(non_empty):
        return non_empty
    sep = "\n===SPLIT===\n"
    joined = sep.join(non_empty)
    translated_joined = translate_to_hindi(joined)
    parts = [normalize_digits(p.strip()) for p in re.split(r"===\s*SPLIT\s*===", translated_joined)]
    if len(parts) == len(non_empty):
        return parts
    # Parallel line-by-line fallback (fast!)
    out = list(non_empty)
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(translate_to_hindi, x): i for i, x in enumerate(non_empty) if x}
        for fut in futs:
            idx = futs[fut]
            try:
                out[idx] = fut.result() or non_empty[idx]
            except Exception:
                pass
    return out


def tavily_search(
    query: str,
    max_results: int = 8,
    topic: str = "news",
    depth: str = "basic",
    timeout: int = 8,
    days: int = 7,
) -> dict:
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key:
        AI_HEALTH["tavily_status"] = "OFF"
        return {"ok": False, "answer": "", "results": [], "error": "TAVILY_API_KEY not set"}
    payload = {
        "api_key": api_key,
        "query": query,
        "topic": topic,
        "search_depth": depth,
        "max_results": max_results,
        "include_answer": True,
    }
    if topic == "news" and days > 0:
        payload["days"] = days
    try:
        res = requests.post("https://api.tavily.com/search", json=payload, timeout=timeout)
        if res.status_code == 200:
            data = res.json()
            AI_HEALTH["tavily_status"] = "LIVE"
            AI_HEALTH["tavily_last_error"] = ""
            return {
                "ok": True,
                "answer": normalize_digits((data.get("answer") or "").strip()),
                "results": data.get("results") or [],
                "error": "",
            }
        err = f"HTTP {res.status_code}: {res.text[:100]}"
        AI_HEALTH["tavily_status"] = "ERROR"
        AI_HEALTH["tavily_last_error"] = err
        return {"ok": False, "answer": "", "results": [], "error": err}
    except Exception as exc:
        err = str(exc)[:100]
        AI_HEALTH["tavily_status"] = "ERROR"
        AI_HEALTH["tavily_last_error"] = err
        return {"ok": False, "answer": "", "results": [], "error": err}


def fetch_tavily_news_items(symbol: str = "", limit: int = 10) -> list[dict]:
    query = (
        f"{symbol} NSE India stock latest news today"
        if symbol
        else "NSE India stock market nifty banknifty latest news today"
    )
    # Try last 7 days first for fresh current news; widen to 21 days only if empty
    res = tavily_search(query=query, max_results=limit, topic="news", depth="basic", timeout=7, days=7)
    if res.get("ok") and not res.get("results"):
        res = tavily_search(query=query, max_results=limit, topic="news", depth="basic", timeout=7, days=21)
    if not res.get("ok"):
        return []
    items: list[dict] = []
    for r in res.get("results") or []:
        raw_title = normalize_digits((r.get("title") or "").strip())
        if not raw_title:
            continue
        url = (r.get("url") or "").strip()
        domain = urlparse(url).netloc.replace("www.", "") if url else "Tavily"
        snippet = normalize_digits((r.get("content") or "").strip()[:320])
        pub = normalize_digits((r.get("published_date") or "ताज़ा").strip())
        items.append({
            "title": raw_title,
            "raw_title": raw_title,
            "snippet": snippet,
            "link": url,
            "pub_date": pub,
            "source": domain,
            "via": "Tavily",
            "symbol": symbol or "MARKET",
        })
    return items


def discover_available_models(api_key: str, force: bool = False) -> list[str]:
    global _DISCOVERED_MODELS
    if _DISCOVERED_MODELS and not force:
        return list(_DISCOVERED_MODELS)
    if not api_key:
        return []

    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
    found: list[str] = []
    try:
        res = requests.get(url, timeout=6)
        if res.status_code == 200:
            models = res.json().get("models") or []
            skip_words = (
                "embedding", "imagen", "veo", "tts", "audio", "live",
                "vision", "aqa", "learnlm", "robotics", "computer-use",
                "deep-research", "nano-banana", "lyria",
                "gemini-1.0", "gemini-1.5", "gemini-2.0", "gemini-2.5",
            )
            for m in models:
                methods = m.get("supportedGenerationMethods") or []
                if "generateContent" not in methods:
                    continue
                name = (m.get("name") or "").replace("models/", "").strip()
                low = name.lower()
                if not name or not low.startswith("gemini"):
                    continue
                if any(sw in low for sw in skip_words):
                    continue
                found.append(name)
    except Exception:
        pass

    def _rank(m_name: str) -> tuple[int, str]:
        low = m_name.lower()
        if "3-flash" in low or "3.0-flash" in low:
            return (0, low)
        if "flash-lite" in low or "helium" in low:
            return (1, low)
        if "flash" in low:
            return (2, low)
        if "hydrogen" in low:
            return (3, low)
        if "pro" in low or "neon" in low:
            return (4, low)
        return (5, low)

    found = sorted(set(found), key=_rank)
    if found:
        _DISCOVERED_MODELS = found
    return list(found)


def _rest_generate(model_id: str, prompt: str, api_key: str, max_tokens: int = 900, timeout: int = 12) -> tuple[str | None, str]:
    """
    Calls Gemini generateContent with thinkingBudget=0 (for ultra-fast 1-2s speed & ZERO token truncation!).
    If a specific model rejects thinkingConfig, retries immediately without it using generous maxOutputTokens.
    """
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={api_key}"

    def _post(gen_cfg: dict):
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        return requests.post(url, json=payload, timeout=timeout)

    # First try: disable/minimize thinking budget so all output tokens go to the visible answer (super fast!)
    cfg_fast = {
        "temperature": 0.25,
        "maxOutputTokens": max(max_tokens, 800),
        "thinkingConfig": {"thinkingBudget": 0},
    }
    try:
        res = _post(cfg_fast)
        if res.status_code == 400 and "thinking" in res.text.lower():
            # Model doesn't allow thinkingBudget=0 -> retry cleanly with high maxOutputTokens (2048) so thinking + answer both fit
            res = _post({"temperature": 0.25, "maxOutputTokens": max(max_tokens, 2048)})

        if res.status_code == 200:
            data = res.json()
            cands = data.get("candidates") or []
            if cands:
                parts = (cands[0].get("content") or {}).get("parts") or []
                texts = [str(p.get("text", "")).strip() for p in parts if p.get("text") and not p.get("thought")]
                txt = "\n".join(t for t in texts if t).strip()
                if not txt:
                    txt = "\n".join(str(p.get("text", "")).strip() for p in parts if p.get("text")).strip()
                if txt:
                    return txt, ""
            return None, f"REST {model_id}: empty response"
        return None, f"REST {model_id} HTTP {res.status_code}: {res.text[:110]}"
    except Exception as exc:
        return None, f"REST {model_id}: {str(exc)[:95]}"


def _call_gemini(prompt: str, max_tokens: int = 900) -> tuple[str | None, str, str, int, int, int]:
    global _WORKING_MODEL
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        AI_HEALTH["gemini_status"] = "OFF"
        AI_HEALTH["gemini_last_error"] = "GEMINI_API_KEY .env में नहीं है"
        return None, "", AI_HEALTH["gemini_last_error"], 0, 0, 0

    configured = os.getenv("GEMINI_MODEL", "gemini-3-flash-preview").strip() or "gemini-3-flash-preview"
    in_tok = est_tokens(prompt)
    t0 = time.time()
    errors: list[str] = []

    def _record_success(txt: str, model_used: str) -> tuple[str, str, str, int, int, int]:
        global _WORKING_MODEL
        _WORKING_MODEL = model_used
        ms = int((time.time() - t0) * 1000)
        out_tok = est_tokens(txt)
        AI_HEALTH["gemini_status"] = "LIVE"
        AI_HEALTH["gemini_active_model"] = model_used
        AI_HEALTH["gemini_last_error"] = ""
        AI_HEALTH["gemini_latency_ms"] = ms
        AI_HEALTH["total_in_tokens"] += in_tok
        AI_HEALTH["total_out_tokens"] += out_tok
        AI_HEALTH["total_ai_calls"] += 1
        return normalize_digits(txt), f"Gemini ({model_used})", "", ms, in_tok, out_tok

    discovered = discover_available_models(key)
    candidates: list[str] = []
    seed_list = []
    if _WORKING_MODEL:
        seed_list.append(_WORKING_MODEL)
    seed_list.extend(discovered[:4])
    seed_list.extend(["gemini-3-flash-preview", "gemini-3.0-flash", "gemini-3-flash", "gemini-4-helium", configured])
    for m in seed_list:
        m_clean = (m or "").strip()
        if m_clean and m_clean not in candidates:
            candidates.append(m_clean)

    for model_id in candidates[:4]:
        t_out = 16 if "hydrogen" in model_id.lower() else 12
        txt, err = _rest_generate(model_id, prompt, key, max_tokens=max_tokens, timeout=t_out)
        if txt:
            return _record_success(txt, model_id)
        if err:
            errors.append(err)

    ms = int((time.time() - t0) * 1000)
    final_err = " | ".join(errors[:2]) or "Gemini API failed"
    AI_HEALTH["gemini_status"] = "ERROR"
    AI_HEALTH["gemini_last_error"] = final_err
    AI_HEALTH["gemini_latency_ms"] = ms
    return None, "", final_err, ms, in_tok, 0


def _call_kimi(prompt: str, max_tokens: int = 500) -> tuple[str | None, str]:
    key = os.getenv("KIMI_API_KEY", "").strip()
    if not key:
        return None, ""
    url = "https://api.moonshot.cn/v1/chat/completions"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    payload = {
        "model": "moonshot-v1-8k",
        "messages": [
            {"role": "system", "content": "You are a sharp Indian NSE/F&O equity analyst. Reply clearly in concise plain English using exact section labels."},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.25,
    }
    try:
        res = requests.post(url, headers=headers, json=payload, timeout=12)
        if res.status_code == 200:
            choices = res.json().get("choices") or []
            if choices:
                txt = (choices[0].get("message") or {}).get("content", "").strip()
                if txt:
                    return normalize_digits(txt), "Kimi AI"
    except Exception:
        pass
    return None, ""


def _extract_labeled_sections(raw: str, labels: list[str]) -> dict[str, str]:
    """Robust parser for `LABEL: content` lines — never breaks like JSON!"""
    out = {lbl: "" for lbl in labels}
    if not raw:
        return out
    cleaned = re.sub(r"\*\*", "", raw).strip()
    pattern = r"(?im)^(?:" + "|".join(re.escape(l) for l in labels) + r")\s*:"
    matches = list(re.finditer(pattern, cleaned))
    for i, m in enumerate(matches):
        key_raw = m.group(0).split(":")[0].strip().upper()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(cleaned)
        val = cleaned[start:end].strip()
        for lbl in labels:
            if lbl.upper() == key_raw:
                out[lbl] = val
                break
    return out


def run_live_ai_diagnostics() -> dict:
    key = os.getenv("GEMINI_API_KEY", "").strip()
    disc = discover_available_models(key, force=True) if key else []
    gem_txt, gem_eng, gem_err, gem_ms, in_t, out_t = _call_gemini("Reply with two words: Gemini Ready", max_tokens=200)
    tv_res = tavily_search("NSE Nifty today", max_results=1, topic="news", depth="basic", timeout=6, days=7)
    return {
        "gemini": {
            "ok": bool(gem_txt),
            "status": AI_HEALTH["gemini_status"],
            "engine": gem_eng or os.getenv("GEMINI_MODEL", "gemini-3-flash-preview"),
            "discovered_models": disc[:8],
            "latency_ms": gem_ms,
            "tokens": f"{in_t} in / {out_t} out",
            "sample": gem_txt or "",
            "error": gem_err,
        },
        "tavily": {
            "ok": bool(tv_res.get("ok")),
            "status": AI_HEALTH["tavily_status"],
            "error": tv_res.get("error", ""),
        },
        "integrations": get_integration_status(),
    }


def _count_keyword_hits(text: str, words: list[str]) -> int:
    hits = 0
    for w in words:
        if any("ऀ" <= ch <= "ॿ" for ch in w):
            if w in text:
                hits += 1
        else:
            # Strict whole-word match so 'up' never matches 'group'/'update' & 'win' never matches 'showing'!
            if re.search(rf"\b{re.escape(w)}\b", text):
                hits += 1
    return hits


def quick_news_sentiment(news_items: list[dict]) -> tuple[str, str]:
    if not news_items:
        return "NEUTRAL", "कोई नेगेटिव खबर नहीं"
    b_score = 0
    s_score = 0
    # Drop ultra-generic words ('up', 'down', 'high', 'order') from hard trade-blocking gate
    strong_bull = [w for w in BULLISH_WORDS if w not in ("up", "high", "order", "buy")]
    strong_bear = [w for w in BEARISH_WORDS if w not in ("down", "sell", "cut")]
    for item in news_items[:5]:
        low = ((item.get("raw_title") or item.get("title") or "") + " " + (item.get("snippet") or "")).lower()
        b_score += _count_keyword_hits(low, strong_bull)
        s_score += _count_keyword_hits(low, strong_bear)
    if b_score >= s_score + 2:
        return "BULLISH", f"पॉजिटिव खबर (+{b_score}/-{s_score})"
    if s_score >= b_score + 2:
        return "BEARISH", f"नेगेटिव खबर (+{b_score}/-{s_score})"
    return "NEUTRAL", f"सामान्य खबर (+{b_score}/-{s_score})"


def analyze_news_hindi(title: str, source: str = "", symbol: str = "", snippet: str = "", force_refresh: bool = False) -> dict:
    """
    Fast, Complete, Readable News Analysis (v14):
    - Gemini gives clear, readable English analysis (NO fragile JSON, NO truncation, NO translation wasted on Gemini!).
    - Python translates cleanly to simple Devanagari Hindi with 0-9 digits and caches to Disk + GitHub.
    """
    cache_key = _fingerprint(f"{symbol}|{title.strip()}")
    if not force_refresh:
        with _CACHE_LOCK:
            hit = _PERSISTENT_CACHE["news_analysis"].get(cache_key)
        if hit and len(str(hit.get("full_analysis") or "")) >= 45:
            AI_HEALTH["cache_hits"] += 1
            out = dict(hit)
            out["cached"] = True
            out["latency_s"] = 0.01
            out["in_tokens"] = 0
            out["out_tokens"] = 0
            return out

    t0 = time.time()
    short_title = normalize_digits(title.strip())[:220]
    short_snip = normalize_digits(snippet.strip())[:320]

    # Clear plain-text labeled prompt in English (fast, accurate, readable, never breaks like JSON!)
    prompt = (
        f"NSE Stock: {symbol or 'Indian Market'}\n"
        f"News Headline: {short_title}\n"
        + (f"Context: {short_snip}\n" if short_snip else "")
        + "\nGive a clear, accurate, easy-to-read trading analysis in plain English using EXACTLY these 5 labels (no JSON, no markdown):\n"
        "IMPACT: BULLISH or BEARISH or NEUTRAL\n"
        "MEANING: 2 clear sentences explaining what happened in simple terms.\n"
        "REASON: 1-2 sentences on why this impacts the stock price.\n"
        "POINTS: 3 short actionable bullet points separated by ' ; ' (cover price trigger, volume/trend check, and risk).\n"
        "SUMMARY: 2-3 clear sentences with a practical trader takeaway."
    )

    ai_raw, engine_name, gem_err, _, in_tok, out_tok = _call_gemini(prompt, max_tokens=900)
    if not ai_raw:
        kimi_raw, kimi_eng = _call_kimi(prompt, max_tokens=500)
        if kimi_raw:
            ai_raw = kimi_raw
            engine_name = kimi_eng
            in_tok = est_tokens(prompt)
            out_tok = est_tokens(kimi_raw)

    if ai_raw and len(ai_raw.strip()) >= 35:
        sec = _extract_labeled_sections(ai_raw, ["IMPACT", "MEANING", "REASON", "POINTS", "SUMMARY"])
        imp_raw = sec["IMPACT"].upper()
        if "BULL" in imp_raw:
            imp_code, imp_hi = "BULLISH", "तेज़ी (Positive)"
        elif "BEAR" in imp_raw:
            imp_code, imp_hi = "BEARISH", "मंदी (Negative)"
        else:
            imp_code, imp_hi = "NEUTRAL", "सामान्य (Neutral)"

        if sec["MEANING"] or sec["SUMMARY"]:
            pts_raw = [p.strip(" •-*") for p in re.split(r";|\n", sec["POINTS"]) if p.strip(" •-*")][:3]
            to_tr = [
                sec["MEANING"] or short_title,
                sec["REASON"] or "Live price aur Volume confirmation zaroori hai.",
                sec["SUMMARY"] or sec["MEANING"],
            ] + pts_raw
            tr = batch_translate_to_hindi(to_tr)
            hi_meaning, hi_reason, hi_summary = tr[0], tr[1], tr[2]
            hi_pts = [p for p in tr[3:] if p]
            bullets = "\n".join(f"• {p}" for p in hi_pts) if hi_pts else "• एंट्री से पहले 5-मिनट कैंडल क्लोज़ और SL ज़रूर देखें।"

            formatted = (
                f"1. कम शब्दों में मतलब:\n{hi_meaning}\n\n"
                f"2. शेयर पर असर: {imp_hi}\n{hi_reason}\n\n"
                f"3. मुख्य बातें:\n{bullets}\n\n"
                f"4. सारांश (ट्रेडर व्यू):\n{hi_summary}"
            )
        else:
            # Clean plain-text translation if Gemini used custom headings
            formatted = translate_to_hindi(ai_raw)

        result = {
            "impact_code": imp_code,
            "impact": imp_hi,
            "ai_live": True,
            "engine": engine_name + (" + Tavily" if short_snip else ""),
            "in_tokens": in_tok,
            "out_tokens": out_tok,
            "latency_s": round(time.time() - t0, 2),
            "fallback_reason": "",
            "full_analysis": normalize_digits(formatted),
            "cached": False,
        }
        with _CACHE_LOCK:
            _PERSISTENT_CACHE["news_analysis"][cache_key] = result
        _save_research_cache_async()
        return result

    # Built-in Python Engine Fallback
    low = (short_title + " " + short_snip).lower()
    b_hits = [w for w in BULLISH_WORDS if w in low]
    s_hits = [w for w in BEARISH_WORDS if w in low]
    if len(b_hits) > len(s_hits):
        imp_code, imp_hi = "BULLISH", "तेज़ी (Positive)"
        reason = f"खबर में पॉजिटिव संकेत मिले हैं: {', '.join(KEYWORD_HI.get(w, w) for w in b_hits[:3])}।"
    elif len(s_hits) > len(b_hits):
        imp_code, imp_hi = "BEARISH", "मंदी (Negative)"
        reason = f"खबर में दबाव के संकेत मिले हैं: {', '.join(KEYWORD_HI.get(w, w) for w in s_hits[:3])}।"
    else:
        imp_code, imp_hi = "NEUTRAL", "सामान्य (Neutral)"
        reason = "सीधा बड़ा ट्रिगर नहीं है; लाइव प्राइस और Volume देखकर फैसला लें।"

    tr_pair = batch_translate_to_hindi([short_title, short_snip])
    hi_h, hi_s = tr_pair[0], tr_pair[1]
    stock_lbl = symbol if symbol and symbol != "MARKET" else "बाज़ार"
    formatted = (
        f"1. कम शब्दों में मतलब:\n{hi_h}" + (f"\n{hi_s}" if hi_s else "") + "\n\n"
        f"2. शेयर पर असर: {imp_hi}\n{reason}\n\n"
        f"3. मुख्य बातें:\n"
        f"• स्टॉक: {stock_lbl} (Source: {source or 'News'})\n"
        f"• नियम: 5-मिनट कैंडल क्लोज़ और SL के साथ ही एंट्री लें।\n\n"
        f"4. सारांश:\n{stock_lbl} के लिए यह खबर {imp_hi} दिखाती है। लाइव Score और Volume से कन्फर्म करें।"
    )
    return {
        "impact_code": imp_code,
        "impact": imp_hi,
        "ai_live": False,
        "engine": "Built-in Python Engine" + (" + Tavily" if short_snip else ""),
        "in_tokens": 0,
        "out_tokens": 0,
        "latency_s": round(time.time() - t0, 2),
        "fallback_reason": gem_err or "Gemini OFF",
        "full_analysis": normalize_digits(formatted),
        "cached": False,
    }


def answer_research_query(question: str, stock_map: dict, fetch_news_fn, force_refresh: bool = False) -> dict:
    """
    Combined Live NSE Quant + Tavily Web Research + Gemini 3 Flash + Python Hindi Engine:
    - Fast (1.5-3s), complete, easy to read (NO broken JSON truncation).
    - Smart Persistent Cache: reuses stored analysis when no new official news arrived, always updating live LTP/ranges.
    """
    t0 = time.time()
    q_clean = normalize_digits(question.strip())
    q_up = q_clean.upper()

    matched_sym = None
    for sym in stock_map.keys():
        if re.search(rf"\b{re.escape(sym)}\b", q_up):
            matched_sym = sym
            break
    if not matched_sym:
        alias_checks = [
            ("TECH MAHINDRA", "TECHM"), ("टेक महिंद्रा", "TECHM"),
            ("AIRTEL", "BHARTIARTL"), ("एयरटेल", "BHARTIARTL"),
            ("ZOMATO", "ZOMATO"), ("ETERNAL", "ZOMATO"), ("ज़ोमैटो", "ZOMATO"),
            ("SWIGGY", "SWIGGY"), ("स्विगी", "SWIGGY"),
            ("RELIANCE", "RELIANCE"), ("रिलायंस", "RELIANCE"),
            ("TATA MOTORS", "TATAMOTORS"), ("टाटा मोटर्स", "TATAMOTORS"),
            ("HDFC", "HDFCBANK"), ("ICICI", "ICICIBANK"), ("SBI", "SBIN"),
        ]
        for kw, sym in alias_checks:
            if kw in q_up or kw in q_clean:
                matched_sym = sym
                break

    stock = stock_map.get(matched_sym) if matched_sym else None
    strike_match = re.search(r"(\d+(?:\.\d+)?)\s*(CE|PE)", q_up)
    strike_val = float(strike_match.group(1)) if strike_match else None
    opt_type = strike_match.group(2) if strike_match else None
    buy_match = re.search(r"(?:AT|@|BUY|PRICE|पर)\s*(\d+(?:\.\d+)?)", q_up)
    buy_price = float(buy_match.group(1)) if buy_match else None

    local_header = []
    compact_facts = []
    if stock:
        ltp = stock.ltp
        day_rng = max(ltp * 0.015, stock.day_high - stock.day_low)
        t_up = round(ltp + day_rng * 0.8, 2)
        t_dn = round(max(1.0, ltp - day_rng * 0.8), 2)
        e_up = round(ltp * 1.06, 2)
        e_dn = round(ltp * 0.94, 2)
        local_header.append(f"📊 {stock.symbol} | LTP: ₹{ltp} ({stock.change_pct:+.2f}%) | Score: {stock.score}/100 | RSI: {stock.rsi_14} | Vol: {stock.volume_ratio}x | {stock.oi_label}")
        local_header.append(f"🎯 आज की रेंज: ₹{t_dn} - ₹{t_up} | Expiry रेंज (±6%): ₹{e_dn} - ₹{e_up}")
        compact_facts.append(
            f"Ticker={stock.symbol}, Live LTP=Rs {ltp} ({stock.change_pct:+.2f}%), DayHigh={stock.day_high}, DayLow={stock.day_low}, "
            f"VolRatio={stock.volume_ratio}x, RSI14={stock.rsi_14}, Score={stock.score}/100, OI={stock.oi_label}, "
            f"SuggestedSetup={stock.strike} E={stock.entry} SL={stock.sl} TP={stock.target}"
        )
        if strike_val and opt_type:
            dist = round(((strike_val - ltp) / ltp) * 100.0, 1)
            be = round(strike_val + (buy_price or 0.0), 2) if opt_type == "CE" else round(strike_val - (buy_price or 0.0), 2)
            local_header.append(f"🧾 आपका Option: {int(strike_val)} {opt_type}" + (f" @ ₹{buy_price}" if buy_price else "") + f" | Spot से दूरी: {dist:+.1f}% | Breakeven: ₹{be}")
            compact_facts.append(f"UserOption={int(strike_val)} {opt_type} bought@{buy_price}, DistanceFromSpot={dist}%, Breakeven=Rs {be}")

    # Fresh Tavily news (last 7 days)
    tv_res = tavily_search(f"{matched_sym or q_clean} NSE stock latest news price target", max_results=3, topic="news", depth="basic", timeout=6, days=7)
    latest_news_title = ""
    tv_snip = ""
    if tv_res.get("ok"):
        tv_results = tv_res.get("results") or []
        if tv_results:
            latest_news_title = (tv_results[0].get("title") or "").strip()
        tv_snip = (tv_res.get("answer") or "")[:320]
        if tv_snip:
            compact_facts.append("LatestNews=" + tv_snip)
    elif matched_sym:
        rss_items = fetch_news_fn(matched_sym, limit=2, translate_titles=False)
        if rss_items:
            latest_news_title = (rss_items[0].get("raw_title") or rss_items[0].get("title") or "").strip()
            compact_facts.append("LatestNews=" + latest_news_title[:180])

    news_fp = _fingerprint(latest_news_title or "NO_NEW_NEWS")
    opt_key = f"{int(strike_val)}{opt_type}" if (strike_val and opt_type) else "SPOT"
    cache_key = f"{matched_sym or _fingerprint(q_clean)}|{opt_key}"

    if not force_refresh:
        with _CACHE_LOCK:
            stored = _PERSISTENT_CACHE["stock_research"].get(cache_key)
        if stored and len(str(stored.get("ai_body_hi") or "")) >= 45:
            same_news = (stored.get("news_fp") == news_fp)
            old_ltp = float(stored.get("ltp_at_save") or 0)
            curr_ltp = stock.ltp if stock else 0.0
            price_stable = (old_ltp <= 0 or curr_ltp <= 0 or abs(curr_ltp - old_ltp) / old_ltp < 0.025)
            if same_news and price_stable:
                AI_HEALTH["cache_hits"] += 1
                body_lines = list(local_header)
                if body_lines:
                    body_lines.append("")
                body_lines.append(stored.get("ai_body_hi", ""))
                if stored.get("latest_news_hi"):
                    body_lines.append("")
                    body_lines.append(f"📰 आखिरी न्यूज़ ({stored.get('saved_at', '')}): {stored.get('latest_news_hi')}")
                return {
                    "symbol": matched_sym,
                    "ai_live": True,
                    "cached": True,
                    "cache_note": "कोई नई ऑफिशियल न्यूज़ नहीं आई — स्टोर किया हुआ विश्लेषण दिखाया गया (0 AI Tokens)",
                    "engine": stored.get("engine", "Saved Cache"),
                    "in_tokens": 0,
                    "out_tokens": 0,
                    "latency_s": round(time.time() - t0, 2),
                    "fallback_reason": "",
                    "answer": normalize_digits("\n".join(body_lines)),
                }

    # Clear, readable plain-text prompt in English -> Python translates to Hindi!
    prompt = (
        f"Trader Question: {q_clean[:200]}\n"
        f"Live Market Context: {' | '.join(compact_facts) or 'General NSE query'}\n\n"
        "Answer as an expert Indian NSE F&O analyst in clear, practical plain English using EXACTLY these 4 labels (no JSON, no markdown):\n"
        "VERDICT: BUY / HOLD / EXIT / WAIT + 1 clear line reason.\n"
        "TODAY: 2 clear sentences on today's upside/downside levels and direction probability.\n"
        "EXPIRY: 2 clear sentences on outlook till expiry and Theta Decay / option risk.\n"
        "PLAN: 2 clear sentences with exact Stop-Loss, Target, and risk management steps."
    )

    ai_raw, engine_name, gem_err, _, in_tok, out_tok = _call_gemini(prompt, max_tokens=1000)
    if not ai_raw:
        kimi_raw, kimi_eng = _call_kimi(prompt, max_tokens=550)
        if kimi_raw:
            ai_raw = kimi_raw
            engine_name = kimi_eng
            in_tok = est_tokens(prompt)
            out_tok = est_tokens(kimi_raw)

    saved_ts = time.strftime("%d %b %H:%M")

    if ai_raw and len(ai_raw.strip()) >= 35:
        sec = _extract_labeled_sections(ai_raw, ["VERDICT", "TODAY", "EXPIRY", "PLAN"])
        if sec["VERDICT"] or sec["TODAY"]:
            tr = batch_translate_to_hindi([
                sec["VERDICT"] or "WAIT",
                sec["TODAY"] or "",
                sec["EXPIRY"] or "",
                sec["PLAN"] or "",
                latest_news_title,
            ])
            ai_body_hi = "\n\n".join([
                f"1. सीधा फैसला:\n{tr[0]}",
                f"2. आज का अनुमान और रेंज:\n{tr[1]}",
                f"3. Expiry तक संभावना और रिस्क:\n{tr[2]}",
                f"4. एक्शन प्लान (SL / Target):\n{tr[3]}",
            ])
            latest_news_hi = tr[4] if latest_news_title else ""
        else:
            ai_body_hi = translate_to_hindi(ai_raw)
            latest_news_hi = translate_to_hindi(latest_news_title) if latest_news_title else ""

        with _CACHE_LOCK:
            _PERSISTENT_CACHE["stock_research"][cache_key] = {
                "symbol": matched_sym,
                "news_fp": news_fp,
                "latest_news_hi": latest_news_hi,
                "ltp_at_save": stock.ltp if stock else 0.0,
                "ai_body_hi": normalize_digits(ai_body_hi),
                "engine": engine_name + (" + Tavily" if tv_res.get("ok") else ""),
                "saved_at": saved_ts,
            }
        _save_research_cache_async()

        body_lines = list(local_header)
        if body_lines:
            body_lines.append("")
        body_lines.append(ai_body_hi)
        if latest_news_hi:
            body_lines.append("")
            body_lines.append(f"📰 ताज़ा न्यूज़: {latest_news_hi}")

        return {
            "symbol": matched_sym,
            "ai_live": True,
            "cached": False,
            "cache_note": "ताज़ा Gemini + Tavily विश्लेषण सेव कर लिया गया",
            "engine": engine_name + (" + Tavily" if tv_res.get("ok") else ""),
            "in_tokens": in_tok,
            "out_tokens": out_tok,
            "latency_s": round(time.time() - t0, 2),
            "fallback_reason": "",
            "answer": normalize_digits("\n".join(body_lines)),
        }

    # Built-in Python Quant Engine Fallback
    if not local_header and not tv_snip:
        return {
            "symbol": None,
            "ai_live": False,
            "cached": False,
            "cache_note": "",
            "engine": "Built-in Python Engine",
            "in_tokens": 0,
            "out_tokens": 0,
            "latency_s": round(time.time() - t0, 2),
            "fallback_reason": gem_err,
            "answer": "कृपया सवाल में NSE स्टॉक का नाम लिखें, जैसे: 'Swiggy 220 CE at 2.7 buy kiya hai, kya karein?' या 'Tech Mahindra news'",
        }

    fb_lines = list(local_header)
    if stock and strike_val and opt_type == "CE":
        if strike_val > stock.ltp * 1.05:
            fb_lines.append("\n• रिस्क: यह Deep OTM Call है। तेज़ मूव नहीं आया तो Theta Decay से प्रीमियम जल्दी 0 की तरफ जाएगा। उछाल पर बुक करें या 30-40% SL रखें।")
        else:
            fb_lines.append(f"\n• प्लान: जब तक Spot ₹{stock.day_low} के ऊपर है, Trail SL के साथ Hold कर सकते हैं।")
    elif stock:
        trend = "तेज़ी (Bullish)" if stock.change_pct >= 0 else "कमज़ोरी (Bearish)"
        fb_lines.append(f"\n• सीधा निष्कर्ष: अभी स्टॉक में {trend} है। Day High ₹{stock.day_high} के ऊपर तेज़ी और Day Low ₹{stock.day_low} के नीचे गिरावट बढ़ सकती है।")
    if tv_snip:
        fb_lines.append("\n• ताज़ा खबर: " + translate_to_hindi(tv_snip))

    return {
        "symbol": matched_sym,
        "ai_live": False,
        "cached": False,
        "cache_note": "",
        "engine": "Built-in Python Engine" + (" + Tavily" if tv_snip else ""),
        "in_tokens": 0,
        "out_tokens": 0,
        "latency_s": round(time.time() - t0, 2),
        "fallback_reason": gem_err or "Gemini OFF",
        "answer": normalize_digits("\n".join(fb_lines)),
    }
