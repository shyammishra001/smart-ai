import os
import threading
import time
from dotenv import load_dotenv
import re
from urllib.parse import urlparse
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from ai_research import analyze_news_hindi, answer_research_query, get_integration_status, run_live_ai_diagnostics
from broker_indmoney import INDmoneyBroker
from quant_brain import QuantBrain, fetch_stock_news
from ranking_engine import query_ranked_table
from token_vault import (
    create_session_cookie,
    decrypt_token_meta,
    encrypt_token,
    load_app_password_from_vault,
    load_enc_from_github,
    next_7am_ist,
    save_app_password_to_vault,
    save_enc_to_github,
    verify_app_password,
    verify_session_cookie,
)

load_dotenv()

app = FastAPI(title="QuantPulse AI Terminal v34 (100% Real INDstocks F&O Prices & Lot Sizes — Zero Fake OPT EST)")
templates = Jinja2Templates(directory="templates")

GITHUB_REPO = os.getenv("GITHUB_REPO", "")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")
TOKEN_FILE_PATH = os.getenv("TOKEN_FILE_PATH", "vault/token.enc")
GITHUB_DATA_FOLDER = os.getenv("GITHUB_DATA_FOLDER", "quant_data")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
TOKEN_ENC_KEY = os.getenv("TOKEN_ENC_KEY", "")
PAPER_MAX_POSITIONS = int(os.getenv("PAPER_MAX_POSITIONS", "10"))
PAPER_MIN_SCORE = float(os.getenv("PAPER_MIN_SCORE", "35"))
LIVE_MIN_SCORE = float(os.getenv("LIVE_MIN_SCORE", "55"))

STATE = {
    "unlocked": False,
    "token_expires_at": 0,
    "token_expires_label": "Not logged in",
    "vault_message": "कृपया आज का INDmoney API टोकन डालें (अगली सुबह 7:00 AM IST तक वैध)।",
    "capital": float(os.getenv("DEFAULT_CAPITAL", "10000")),
    "paper_mode": True,
    "paper_min_score": PAPER_MIN_SCORE,
    "paper_max_positions": PAPER_MAX_POSITIONS,
    "paper_risk_pct": float(os.getenv("PAPER_RISK_PCT", "5.0")),
    "paper_daily_loss_pct": float(os.getenv("PAPER_DAILY_LOSS_PCT", "15.0")),
    "paper_profile": os.getenv("PAPER_PROFILE", "FLEXIBLE").upper(),
    "paper_default_lots": int(os.getenv("PAPER_DEFAULT_LOTS", "0")),
    "live_default_lots": int(os.getenv("LIVE_DEFAULT_LOTS", "0")),
    "live_min_score": LIVE_MIN_SCORE,
    "live_max_positions": int(os.getenv("LIVE_MAX_POSITIONS", "2")),
    "live_risk_pct": float(os.getenv("MAX_RISK_PER_TRADE_PCT", "3.0")),
    "live_daily_loss_pct": float(os.getenv("MAX_DAILY_LOSS_PCT", "8.0")),
    "trade_segment": os.getenv("TRADE_SEGMENT", "EQ").upper(),
    "custom_min_delta": float(os.getenv("CUSTOM_MIN_DELTA", "0.0")),
    "paper_auto_trade": True,
    "live_auto_trade": False,
    "auto_trade": True,
    "running": False,
}

broker = INDmoneyBroker("", data_dir=GITHUB_DATA_FOLDER)
brain = QuantBrain(
    broker,
    data_folder=GITHUB_DATA_FOLDER,
    paper_max_positions=PAPER_MAX_POSITIONS,
    paper_min_score=PAPER_MIN_SCORE,
    live_min_score=LIVE_MIN_SCORE,
    trade_segment=STATE["trade_segment"],
    github_repo=GITHUB_REPO,
    github_token=GITHUB_TOKEN,
    github_branch=GITHUB_BRANCH,
)


# ----------------------------------------------------------------------
# v34 Security Layer: Password Vault (in vault/) + Signed HTTP Session Cookie + CSRF + Rate Limiter
# ----------------------------------------------------------------------
SESSION_COOKIE_NAME = "qp_session"
SESSION_SECRET = TOKEN_ENC_KEY or os.getenv("SESSION_SECRET", "") or "quantpulse-v34-local-secret"
APP_PASSWORD_RECORD = load_app_password_from_vault(
    GITHUB_REPO, TOKEN_FILE_PATH, GITHUB_TOKEN, GITHUB_BRANCH, local_dir=GITHUB_DATA_FOLDER
)
_IP_RATE_BUCKETS: dict[str, list[float]] = {}
_SYM_RE = re.compile(r"^[A-Z0-9&-]{1,20}$")


def is_valid_symbol(sym: str) -> bool:
    return bool(_SYM_RE.fullmatch((sym or "").strip().upper()))


def check_rate_limit(ip: str, bucket: str, max_calls: int, window_sec: float) -> bool:
    now = time.time()
    key = f"{bucket}:{ip}"
    hits = [t for t in _IP_RATE_BUCKETS.get(key, []) if (now - t) < window_sec]
    if len(hits) >= max_calls:
        _IP_RATE_BUCKETS[key] = hits
        return False
    hits.append(now)
    _IP_RATE_BUCKETS[key] = hits
    if len(_IP_RATE_BUCKETS) > 1000:
        _IP_RATE_BUCKETS.clear()
    return True


def is_browser_authenticated(request: Request) -> bool:
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_cookie(cookie_val, SESSION_SECRET)


def check_csrf_origin(request: Request) -> bool:
    """Blocks cross-site POST requests while allowing normal same-origin HTTP browser calls."""
    if request.method.upper() not in ("POST", "PUT", "DELETE", "PATCH"):
        return True
    host = (request.headers.get("host") or "").strip().lower()
    if not host:
        return True
    origin = (request.headers.get("origin") or "").strip()
    referer = (request.headers.get("referer") or "").strip()
    if origin:
        o_host = urlparse(origin).netloc.lower()
        return o_host == host
    if referer:
        r_host = urlparse(referer).netloc.lower()
        return r_host == host
    return True


@app.middleware("http")
async def security_guard_middleware(request: Request, call_next):
    path = request.url.path
    client_ip = (request.client.host if request.client else "unknown")

    # 1) CSRF Origin/Referer check on all state-changing requests
    if not check_csrf_origin(request):
        return JSONResponse({"ok": False, "error": "CSRF check failed (Origin mismatch)."}, status_code=403)

    # 2) Public paths (health, home login page, login/unlock endpoints)
    public_paths = {"/", "/health", "/api/login", "/api/auth/unlock", "/api/logout"}
    if path in public_paths:
        if path in ("/api/login", "/api/auth/unlock"):
            if not check_rate_limit(client_ip, "auth", max_calls=12, window_sec=60.0):
                return JSONResponse({"ok": False, "error": "बहुत ज़्यादा प्रयास — 1 मिनट बाद कोशिश करें।"}, status_code=429)
        return await call_next(request)

    # 3) Per-browser Session Cookie required for ALL other pages & APIs (stops unauthorized IP access!)
    if not is_browser_authenticated(request):
        if path.startswith("/stock/"):
            return RedirectResponse(url="/", status_code=302)
        return JSONResponse(
            {"ok": False, "unlocked": False, "password_required": True, "error": "🔒 कृपया पहले अपना App Password डालकर लॉगिन करें।"},
            status_code=401,
        )

    # 4) Per-IP rate limit on heavy live/AI endpoints
    if path.startswith("/api/stock/order-flow/") or path.startswith("/api/candle-ai/predict/"):
        if not check_rate_limit(client_ip, "live_data", max_calls=45, window_sec=60.0):
            return JSONResponse({"ok": False, "error": "Rate limit exceeded. Slow down."}, status_code=429)
    elif path.startswith("/api/ai/ask") or path.startswith("/api/news/explain"):
        if not check_rate_limit(client_ip, "ai_calls", max_calls=15, window_sec=60.0):
            return JSONResponse({"ok": False, "error": "AI rate limit exceeded (15/min)."}, status_code=429)

    return await call_next(request)

# Restore user's saved settings (capital, paper_mode, auto_trade, paper_min_score) across restarts!
_saved_cfg = brain.store.load_json("bot_state.json", {})
if isinstance(_saved_cfg, dict):
    if "capital" in _saved_cfg:
        STATE["capital"] = float(_saved_cfg["capital"])
    # Safe Restart Policy: ALWAYS start in Paper Mode with Live Auto-Trade OFF!
    STATE["paper_mode"] = True
    STATE["live_auto_trade"] = False
    STATE["paper_auto_trade"] = bool(_saved_cfg.get("paper_auto_trade", True))
    STATE["auto_trade"] = STATE["paper_auto_trade"]
    if "paper_profile" in _saved_cfg:
        p_raw = str(_saved_cfg["paper_profile"]).upper()
        STATE["paper_profile"] = "STRICT" if p_raw in ("MIRROR", "STRICT") else "FLEXIBLE"
        brain.paper_profile = STATE["paper_profile"]
    for k, attr in [
        ("paper_min_score", "paper_min_score"),
        ("paper_max_positions", "paper_max_positions"),
        ("paper_risk_pct", "paper_risk_pct"),
        ("paper_daily_loss_pct", "paper_daily_loss_pct"),
        ("live_min_score", "live_min_score"),
        ("live_max_positions", "live_max_positions"),
        ("live_risk_pct", "max_risk_per_trade_pct"),
        ("live_daily_loss_pct", "max_daily_loss_pct"),
        ("paper_default_lots", "paper_default_lots"),
        ("live_default_lots", "live_default_lots"),
    ]:
        if k in _saved_cfg:
            val = int(_saved_cfg[k]) if ("positions" in k or "lots" in k) else float(_saved_cfg[k])
            STATE[k] = val
            setattr(brain, attr, val)
    if "trade_segment" in _saved_cfg:
        STATE["trade_segment"] = str(_saved_cfg["trade_segment"]).upper()
        brain.trade_segment = STATE["trade_segment"]
    if "custom_min_delta" in _saved_cfg:
        STATE["custom_min_delta"] = float(_saved_cfg["custom_min_delta"])
        brain.custom_min_delta = STATE["custom_min_delta"]
    brain.paper_default_lots = STATE["paper_default_lots"]
    brain.live_default_lots = STATE["live_default_lots"]


def persist_bot_settings() -> None:
    brain.store.save_json(
        "bot_state.json",
        {
            "capital": STATE["capital"],
            "paper_mode": True,
            "paper_min_score": STATE["paper_min_score"],
            "paper_max_positions": STATE["paper_max_positions"],
            "paper_risk_pct": STATE["paper_risk_pct"],
            "paper_daily_loss_pct": STATE["paper_daily_loss_pct"],
            "paper_profile": STATE["paper_profile"],
            "paper_auto_trade": STATE["paper_auto_trade"],
            "live_min_score": STATE["live_min_score"],
            "live_max_positions": STATE["live_max_positions"],
            "live_risk_pct": STATE["live_risk_pct"],
            "live_daily_loss_pct": STATE["live_daily_loss_pct"],
            "live_auto_trade": False,  # Never persist live_auto_trade across restarts
            "trade_segment": STATE["trade_segment"],
            "custom_min_delta": STATE["custom_min_delta"],
            "paper_default_lots": STATE["paper_default_lots"],
            "live_default_lots": STATE["live_default_lots"],
        },
        sync_github=True,
        commit_msg="chore(config): save user bot settings [skip ci]",
    )


def lock_session(reason: str) -> None:
    STATE["unlocked"] = False
    STATE["running"] = False
    STATE["auto_trade"] = False
    STATE["token_expires_at"] = 0
    STATE["token_expires_label"] = "Expired / Locked"
    STATE["vault_message"] = reason
    broker.clear_token()


def enforce_token_valid() -> tuple[bool, str]:
    """Strict 7:00 AM IST + Broker 401 Expiry Guard called on every request & scan loop."""
    if not STATE["unlocked"]:
        return False, STATE["vault_message"]
    now_ts = int(time.time())
    if STATE["token_expires_at"] <= 0 or now_ts >= int(STATE["token_expires_at"]):
        msg = "⚠️ INDmoney API टोकन सुबह 7:00 AM IST पर एक्सपायर हो गया है! कृपया नया API टोकन डालें।"
        lock_session(msg)
        return False, msg
    if broker.expired:
        msg = broker.last_api_error or "⚠️ INDmoney API टोकन अमान्य/एक्सपायर हो गया है। कृपया नया टोकन डालें।"
        lock_session(msg)
        return False, msg
    return True, "OK"


def try_unlock_from_github() -> bool:
    if not (GITHUB_REPO and GITHUB_TOKEN and TOKEN_ENC_KEY):
        STATE["vault_message"] = "पहली बार लॉगिन: नया INDmoney टोकन डालें (GitHub Vault env सेट नहीं है)।"
        return False
    try:
        cipher = load_enc_from_github(GITHUB_REPO, TOKEN_FILE_PATH, GITHUB_TOKEN, GITHUB_BRANCH)
        if not cipher:
            STATE["vault_message"] = "पहली बार लॉगिन: GitHub पर token.enc नहीं मिला। कृपया टोकन डालें।"
            return False
        meta = decrypt_token_meta(cipher, TOKEN_ENC_KEY)
        broker.set_token(meta["token"])
        ok, err_msg = broker.verify_token()
        if not ok:
            lock_session(f"⚠️ {err_msg} कृपया नया INDmoney टोकन डालें।")
            return False
        STATE["unlocked"] = True
        STATE["running"] = True
        STATE["token_expires_at"] = meta["expires_at"]
        STATE["token_expires_label"] = meta["expires_label"]
        STATE["vault_message"] = f"Vault से टोकन अनलॉक हो गया (वैध: {meta['expires_label']})।"
        return True
    except Exception as exc:
        lock_session(f"⚠️ {exc}")
        return False


def is_nse_market_hours() -> bool:
    import datetime
    from zoneinfo import ZoneInfo
    now = datetime.datetime.now(ZoneInfo("Asia/Kolkata"))
    if now.weekday() >= 5:  # Saturday / Sunday
        return False
    mins = now.hour * 60 + now.minute
    return (9 * 60 + 10) <= mins <= (15 * 60 + 35)


def background_loop():
    first_boot_done = False
    threading.Thread(target=brain.sync_fno_ban_list, daemon=True).start()
    while True:
        try:
            ok, _ = enforce_token_valid()
            # Run 1 initial scan on boot, then scan every 3 min ONLY during NSE market hours (saves CPU & Tavily on weekends!)
            if ok and STATE["running"] and (not first_boot_done or is_nse_market_hours()):
                if not brain.candle_ai.training_state.get("running"):
                    rows = brain.refresh_universe(
                        capital=STATE["capital"],
                        auto_trade=(STATE["auto_trade"] and is_nse_market_hours()),
                        paper_mode=STATE["paper_mode"],
                    )
                    if rows:
                        first_boot_done = True
        except Exception as exc:
            brain.last_error = f"⚠️ बैकग्राउंड स्कैन एरर: {exc}"
        time.sleep(180)


try_unlock_from_github()
def live_price_loop():
    while True:
        try:
            ok, _ = enforce_token_valid()
            if ok and brain.active_positions and is_nse_market_hours():
                brain.reconcile_live_positions()
                brain.refresh_active_positions_live(total_capital=STATE["capital"])
                brain.check_and_trigger_kill_switch(STATE["capital"], paper_mode=STATE["paper_mode"])
                if brain.should_square_off_now():
                    sq = brain.auto_square_off_intraday(total_capital=STATE["capital"])
                    if sq.get("closed_count"):
                        brain.last_error = f"🔔 3:10 PM Auto Square-Off: {sq['closed_count']} इंट्राडे पोजीशन सुरक्षित बंद की गईं ({', '.join(sq.get('closed_symbols') or [])})।"
        except Exception:
            pass
        time.sleep(15 if is_nse_market_hours() else 60)


def oi_sync_loop():
    """Gentle priority-ordered OI & Option-Chain syncer (strictly <= 5 req/sec) with GitHub persistence."""
    cycle = 0
    time.sleep(8)
    while True:
        try:
            ok, _ = enforce_token_valid()
            if ok and STATE["running"] and not brain.candle_ai.training_state.get("running"):
                cycle += 1
                # Push OI cache to GitHub every 5th cycle to keep commits clean and persistent!
                push_gh = (cycle % 5 == 0)
                brain.sync_oi_priority_batch(max_stocks=4, sync_github=push_gh)
        except Exception:
            pass
        time.sleep(20 if is_nse_market_hours() else 45)


threading.Thread(target=background_loop, daemon=True).start()
threading.Thread(target=live_price_loop, daemon=True).start()
threading.Thread(target=oi_sync_loop, daemon=True).start()
threading.Thread(target=run_live_ai_diagnostics, daemon=True).start()


@app.get("/health")
async def health():
    ok, _ = enforce_token_valid()
    return JSONResponse({
        "status": "ok",
        "unlocked": ok,
        "token_expires_label": STATE["token_expires_label"],
        "last_scan": brain.last_scan,
        "integrations": get_integration_status(),
    })


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    enforce_token_valid()
    browser_authed = is_browser_authenticated(request)
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "state": STATE,
            "browser_authed": browser_authed,
            "password_set": bool(APP_PASSWORD_RECORD),
            "integrations": get_integration_status(),
        },
    )


@app.get("/stock/{symbol}", response_class=HTMLResponse)
def stock_detail(request: Request, symbol: str):
    sym = symbol.strip().upper()
    if not is_valid_symbol(sym):
        return JSONResponse({"ok": False, "error": "Invalid stock symbol."}, status_code=400)
    row = brain.stock_map.get(sym)
    news = fetch_stock_news(sym, limit=8, translate_titles=True)
    pos = brain.active_positions.get(sym)
    pipeline = brain.evaluate_4stage_pipeline(row, STATE["capital"], STATE["paper_mode"]) if row else None
    return templates.TemplateResponse(
        "stock_detail.html",
        {
            "request": request,
            "symbol": sym,
            "stock": row,
            "news": news,
            "position": pos,
            "pipeline": pipeline,
            "all_positions_count": len(brain.active_positions),
            "wallet": brain.get_wallet_summary(STATE["capital"]),
            "last_scan": brain.last_scan,
        },
    )


@app.post("/api/auth/unlock")
async def unlock_with_password(app_password: str = Form(...)):
    """Unlocks this browser session using the App Password saved in GitHub vault/app_password.json."""
    global APP_PASSWORD_RECORD
    pw = (app_password or "").strip()
    if len(pw) < 4:
        return JSONResponse({"ok": False, "error": "पासवर्ड कम से कम 4 अक्षरों का होना चाहिए।"}, status_code=400)
    if APP_PASSWORD_RECORD is None:
        APP_PASSWORD_RECORD = save_app_password_to_vault(
            pw, GITHUB_REPO, TOKEN_FILE_PATH, GITHUB_TOKEN, GITHUB_BRANCH, local_dir=GITHUB_DATA_FOLDER
        )
    elif not verify_app_password(pw, APP_PASSWORD_RECORD):
        return JSONResponse({"ok": False, "error": "❌ गलत App Password!"}, status_code=401)

    resp = JSONResponse({"ok": True, "token_active": bool(STATE["unlocked"]), "expires_label": STATE["token_expires_label"]})
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=create_session_cookie(SESSION_SECRET, ttl_seconds=86400),
        httponly=True,
        samesite="lax",
        secure=False,  # HTTP mode preserved as requested
        max_age=86400,
    )
    return resp


@app.post("/api/login")
async def login(token: str = Form(...), capital: float = Form(25000.0), app_password: str = Form(...)):
    global APP_PASSWORD_RECORD
    pw = (app_password or "").strip()
    if len(pw) < 4:
        return JSONResponse({"ok": False, "error": "कृपया कम से कम 4 अक्षरों का App Password डालें।"}, status_code=400)
    if APP_PASSWORD_RECORD is not None and not verify_app_password(pw, APP_PASSWORD_RECORD):
        return JSONResponse({"ok": False, "error": "❌ गलत App Password!"}, status_code=401)

    clean = token.strip()
    broker.set_token(clean)
    ok, err_msg = broker.verify_token()
    if not ok:
        return JSONResponse({"ok": False, "error": err_msg}, status_code=401)

    if APP_PASSWORD_RECORD is None:
        try:
            APP_PASSWORD_RECORD = save_app_password_to_vault(
                pw, GITHUB_REPO, TOKEN_FILE_PATH, GITHUB_TOKEN, GITHUB_BRANCH, local_dir=GITHUB_DATA_FOLDER
            )
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"App Password GitHub Vault save failed: {exc}"}, status_code=500)

    cutoff_dt = next_7am_ist()
    expires_ts = int(cutoff_dt.timestamp())
    expires_label = cutoff_dt.strftime("%d %b, 07:00 AM IST")

    if GITHUB_REPO and GITHUB_TOKEN and TOKEN_ENC_KEY:
        try:
            enc_blob, expires_ts, expires_label = encrypt_token(clean, TOKEN_ENC_KEY)
            save_enc_to_github(GITHUB_REPO, TOKEN_FILE_PATH, GITHUB_TOKEN, enc_blob, GITHUB_BRANCH)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"GitHub Vault save failed: {exc}"}, status_code=500)

    STATE["capital"] = capital
    persist_bot_settings()
    STATE["unlocked"] = True
    STATE["running"] = True
    STATE["token_expires_at"] = expires_ts
    STATE["token_expires_label"] = expires_label
    STATE["vault_message"] = f"टोकन सेव हो गया (वैध: {expires_label})।"
    threading.Thread(target=broker.sync_instruments_master, daemon=True).start()
    threading.Thread(
        target=brain.refresh_universe,
        args=(STATE["capital"], (STATE["auto_trade"] and is_nse_market_hours()), STATE["paper_mode"]),
        daemon=True,
    ).start()
    resp = JSONResponse({"ok": True, "expires_label": expires_label})
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=create_session_cookie(SESSION_SECRET, ttl_seconds=86400),
        httponly=True,
        samesite="lax",
        secure=False,
        max_age=86400,
    )
    return resp


@app.post("/api/logout")
async def logout():
    lock_session("आपने सत्र लॉक किया है। कृपया नया INDmoney API टोकन और App Password डालें।")
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE_NAME)
    return resp


@app.post("/api/config")
async def update_config(
    capital: float = Form(...),
    paper_mode: bool = Form(True),
    auto_trade: bool = Form(True),
    confirm_live_auto: bool = Form(False),
    paper_min_score: float = Form(35.0),
    paper_max_positions: int = Form(10),
    paper_risk_pct: float = Form(5.0),
    paper_daily_loss_pct: float = Form(15.0),
    live_min_score: float = Form(55.0),
    live_max_positions: int = Form(2),
    live_risk_pct: float = Form(3.0),
    live_daily_loss_pct: float = Form(8.0),
    trade_segment: str = Form("EQ"),
    paper_profile: str = Form("FLEXIBLE"),
    custom_min_delta: float = Form(0.0),
    paper_default_lots: int = Form(0),
    live_default_lots: int = Form(0),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    seg = trade_segment.strip().upper()
    if seg not in ("EQ", "FO"):
        seg = "EQ"
    p_raw = paper_profile.strip().upper()
    prof = "STRICT" if p_raw in ("STRICT", "MIRROR") else "FLEXIBLE"

    if paper_mode:
        STATE["paper_auto_trade"] = bool(auto_trade)
        active_auto = STATE["paper_auto_trade"]
    else:
        # Live Auto-Trade requires explicit user arm confirmation (`confirm_live_auto=true`)!
        if auto_trade and not (confirm_live_auto or STATE.get("live_auto_trade")):
            return JSONResponse({"ok": False, "error": "Live Auto-Trade चालू करने के लिए कन्फ़र्मेशन ज़रूरी है।"}, status_code=400)
        STATE["live_auto_trade"] = bool(auto_trade)
        active_auto = STATE["live_auto_trade"]

    STATE["capital"] = max(1000.0, float(capital))
    STATE["paper_mode"] = bool(paper_mode)
    STATE["auto_trade"] = active_auto
    STATE["paper_min_score"] = max(10.0, min(90.0, float(paper_min_score)))
    STATE["paper_max_positions"] = max(1, min(20, int(paper_max_positions)))
    STATE["paper_risk_pct"] = max(0.5, min(25.0, float(paper_risk_pct)))
    STATE["paper_daily_loss_pct"] = max(1.0, min(50.0, float(paper_daily_loss_pct)))
    STATE["live_min_score"] = max(25.0, min(95.0, float(live_min_score)))
    STATE["live_max_positions"] = max(1, min(5, int(live_max_positions)))
    STATE["live_risk_pct"] = max(0.5, min(10.0, float(live_risk_pct)))
    STATE["live_daily_loss_pct"] = max(1.0, min(25.0, float(live_daily_loss_pct)))
    STATE["trade_segment"] = seg
    STATE["paper_profile"] = prof
    STATE["custom_min_delta"] = max(0.0, min(0.85, float(custom_min_delta)))
    STATE["paper_default_lots"] = max(0, min(100, int(paper_default_lots)))
    STATE["live_default_lots"] = max(0, min(50, int(live_default_lots)))

    brain.paper_min_score = STATE["paper_min_score"]
    brain.paper_max_positions = STATE["paper_max_positions"]
    brain.paper_risk_pct = STATE["paper_risk_pct"]
    brain.paper_daily_loss_pct = STATE["paper_daily_loss_pct"]
    brain.live_min_score = STATE["live_min_score"]
    brain.live_max_positions = STATE["live_max_positions"]
    brain.max_risk_per_trade_pct = STATE["live_risk_pct"]
    brain.max_daily_loss_pct = STATE["live_daily_loss_pct"]
    brain.trade_segment = seg
    brain.paper_profile = prof
    brain.custom_min_delta = STATE["custom_min_delta"]
    brain.paper_default_lots = STATE["paper_default_lots"]
    brain.live_default_lots = STATE["live_default_lots"]
    STATE["running"] = True
    persist_bot_settings()
    threading.Thread(target=brain.refresh_universe, args=(STATE["capital"], (active_auto and is_nse_market_hours()), bool(paper_mode)), daemon=True).start()
    return JSONResponse({"ok": True, "scanning": True, "auto_trade": active_auto, "paper_mode": STATE["paper_mode"]})


@app.post("/api/trade/buy/{symbol}")
def manual_buy(
    symbol: str,
    confirm_live: bool = Form(False),
    force_paper_override: bool = Form(False),
    custom_lots: int = Form(0),
    custom_qty: int = Form(0),
    custom_lot_size: int = Form(0),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    sym = symbol.strip().upper()
    sig = brain.stock_map.get(sym)
    if not sig:
        return JSONResponse({"ok": False, "error": "स्टॉक लेटेस्ट स्कैन में नहीं मिला।"}, status_code=404)

    # AUDIT FIX #17: Mandatory explicit confirmation for any Live Mode real-money order!
    if (not STATE["paper_mode"]) and (not confirm_live):
        return JSONResponse(
            {"ok": False, "error": "Live ऑर्डर के लिए स्पष्ट User Confirmation (confirm_live=true) अनिवार्य है।", "require_confirm": True},
            status_code=400,
        )

    rep = brain.evaluate_4stage_pipeline(sig, STATE["capital"], STATE["paper_mode"])

    # AUDIT FIX #5: Strictly enforce 4-Stage Pipeline! (Live mode NEVER allows override!)
    allow_override = bool(force_paper_override and STATE["paper_mode"])
    if rep.get("decision") != "EXECUTE" and not allow_override:
        return JSONResponse(
            {
                "ok": False,
                "error": f"4-Stage सुरक्षा जाँच फेल ({rep['stage1_find']} | {rep['stage2_news']} | {rep['stage3_tech']} | {rep['stage4_risk']}) — ऑर्डर रोका गया।",
                "pipeline": rep,
            },
            status_code=400,
        )

    pos, err_reason = brain.open_trade(sig, STATE["capital"], STATE["paper_mode"], sig.pipeline_note, custom_lots=custom_lots, custom_qty=custom_qty, custom_lot_size=custom_lot_size)
    if not pos:
        if broker.expired:
            lock_session(broker.last_api_error)
            return JSONResponse({"ok": False, "error": broker.last_api_error}, status_code=401)
        return JSONResponse({"ok": False, "error": err_reason or "ऑर्डर नहीं लग सका।", "pipeline": rep}, status_code=400)
    wallet = brain.get_wallet_summary(STATE["capital"])
    return JSONResponse({"ok": True, "position": pos, "wallet": wallet, "pipeline": rep})


@app.post("/api/trade/close/{symbol}")
def close_one(symbol: str):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    closed, err = brain.close_trade(symbol.strip().upper(), "CLOSED", closed_by="USER_MANUAL", total_capital=STATE["capital"])
    if not closed:
        return JSONResponse({"ok": False, "error": err}, status_code=400)
    return JSONResponse({"ok": True, "closed": closed})


@app.post("/api/trade/reconcile")
def reconcile_trades():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    brain._reconcile_open_trades_from_csv()
    reconciled = brain.reconcile_live_positions()
    return JSONResponse({"ok": True, "active_count": len(brain.active_positions), "live_reconciled": reconciled})


@app.post("/api/trade/close-all")
def close_all():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    cnt, errs = brain.close_all_trades(closed_by="USER_CLOSE_ALL", total_capital=STATE["capital"])
    return JSONResponse({"ok": len(errs) == 0, "closed_count": cnt, "errors": errs})


@app.post("/api/trade/history/delete")
def delete_trade_history_row(
    trade_id: str = Form(""),
    date_ist: str = Form(""),
    time_ist: str = Form(""),
    symbol: str = Form(""),
    status: str = Form(""),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.delete_trade_history_entry(trade_id=trade_id, date_ist=date_ist, time_ist=time_ist, symbol=symbol, status=status)
    return JSONResponse(res, status_code=(200 if res.get("ok") else 400))


@app.post("/api/trade/history/purge-closed-market")
def purge_closed_market():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.purge_closed_market_trades()
    return JSONResponse(res)


@app.post("/api/trade/history/clear-paper")
def clear_paper_history():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.clear_paper_trade_history()
    return JSONResponse(res)


@app.post("/api/trade/edit/{symbol}")
def edit_open_position(
    symbol: str,
    lot_size: int = Form(0),
    lots: int = Form(0),
    qty: int = Form(0),
    sl: float = Form(0.0),
    target: float = Form(0.0),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    pos, out_msg = brain.edit_active_position(symbol=symbol, lot_size=lot_size, lots=lots, qty=qty, sl=sl, target=target, total_capital=STATE["capital"])
    if not pos:
        return JSONResponse({"ok": False, "error": out_msg}, status_code=400)
    return JSONResponse({"ok": True, "message": out_msg, "position": pos, "wallet": brain.get_wallet_summary(STATE["capital"])})


@app.post("/api/trade/history/edit")
def edit_trade_history_row(
    trade_id: str = Form(""),
    date_ist: str = Form(""),
    time_ist: str = Form(""),
    symbol: str = Form(""),
    status: str = Form(""),
    lots: int = Form(0),
    lot_size: int = Form(0),
    qty: int = Form(0),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.edit_trade_history_entry(
        trade_id=trade_id, date_ist=date_ist, time_ist=time_ist, symbol=symbol, status=status,
        lots=lots, lot_size=lot_size, qty=qty,
    )
    return JSONResponse(res, status_code=(200 if res.get("ok") else 400))


@app.post("/api/trade/history/undo")
def undo_trade_history():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.undo_last_trade_history_change()
    return JSONResponse(res, status_code=(200 if res.get("ok") else 400))


@app.get("/api/lot-sizes")
def list_lot_sizes(q: str = Query("")):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    return JSONResponse({"ok": True, "items": brain.get_all_lot_sizes(search=q)})


@app.post("/api/lot-sizes/update")
def update_one_lot_size(symbol: str = Form(...), lot_size: int = Form(...)):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.set_custom_lot_size(symbol=symbol, lot_size=lot_size, sync_github=True)
    return JSONResponse(res, status_code=(200 if res.get("ok") else 400))


@app.post("/api/lot-sizes/bulk")
async def update_bulk_lot_sizes(request: Request):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    body = await request.json()
    updates = body.get("updates") if isinstance(body, dict) else {}
    res = brain.bulk_set_lot_sizes(updates=updates, sync_github=True)
    return JSONResponse(res, status_code=(200 if res.get("ok") else 400))


@app.post("/api/lot-sizes/reset")
def reset_lot_sizes(symbol: str = Form("")):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.reset_custom_lot_size(symbol=symbol, sync_github=True)
    return JSONResponse(res)


@app.get("/api/news")
def get_news(q: str = Query("")):
    sym = q.strip().upper()
    if sym == "AIRTEL":
        sym = "BHARTIARTL"
    items = fetch_stock_news(sym, limit=12, translate_titles=True)
    return JSONResponse({"items": items, "tavily_active": get_integration_status()["tavily"]})


@app.post("/api/news/explain")
def explain_news(
    title: str = Form(...),
    source: str = Form(""),
    symbol: str = Form(""),
    snippet: str = Form(""),
    force_refresh: bool = Form(False),
):
    res = analyze_news_hindi(title=title, source=source, symbol=symbol, snippet=snippet, force_refresh=force_refresh)
    return JSONResponse({"ok": True, **res})


@app.get("/api/indmoney/overview")
def indmoney_overview():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    snap = brain.get_indmoney_orders_snapshot()
    return JSONResponse(snap)


@app.post("/api/indmoney/calc-sl-tp")
def indmoney_calc_sl_tp(
    symbol: str = Form(...),
    buy_price: float = Form(...),
    segment: str = Form("EQ"),
    current_ltp: float = Form(0.0),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    if buy_price <= 0:
        return JSONResponse({"ok": False, "error": "सही Buy Price डालें।"}, status_code=400)
    res = brain.calculate_manual_sl_tp(symbol=symbol, buy_price=buy_price, segment=segment, current_ltp=float(current_ltp or 0.0))
    return JSONResponse({"ok": True, **res})


@app.post("/api/indmoney/apply-sl-tp")
def indmoney_apply_sl_tp(
    security_id: str = Form(...),
    symbol: str = Form(...),
    segment: str = Form("EQ"),
    product: str = Form(""),
    qty: int = Form(0),
    sl_price: float = Form(...),
    target_price: float = Form(...),
    ltp: float = Form(0.0),
    confirm_live: bool = Form(False),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    if not confirm_live:
        return JSONResponse({"ok": False, "error": "INDmoney पर असली SL/Target लगाने के लिए Confirmation ज़रूरी है।"}, status_code=400)
    res = broker.apply_sl_target_on_position(
        security_id=security_id,
        symbol=symbol,
        segment=segment,
        sl_price=sl_price,
        target_price=target_price,
        product=product,
        qty=qty,
        ltp=ltp,
    )
    if res.get("ok"):
        # Sync local active_position if this stock is also tracked by the bot
        base_sym = symbol.strip().upper().split()[0].split("-")[0]
        local_p = brain.active_positions.get(base_sym)
        if local_p and (str(local_p.get("security_id") or "") == str(security_id) or local_p.get("mode") == "LIVE"):
            local_p["sl"] = res["sl_price"]
            local_p["broker_sl"] = res["sl_price"]
            local_p["target"] = res["target_price"]
            local_p["broker_target"] = res["target_price"]
            if res.get("sl_order_id"):
                local_p["child_order_id"] = res["sl_order_id"]
            local_p["protection_status"] = "VERIFIED"
            brain.save_active_positions()
        return JSONResponse(res)
    return JSONResponse(res, status_code=400)


@app.post("/api/indmoney/exit-position")
def indmoney_exit_position(
    security_id: str = Form(...),
    symbol: str = Form(...),
    segment: str = Form("EQ"),
    product: str = Form(""),
    qty: int = Form(0),
    confirm_live: bool = Form(False),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    if not confirm_live:
        return JSONResponse({"ok": False, "error": "INDmoney पोजीशन Exit करने के लिए Confirmation ज़रूरी है।"}, status_code=400)

    base_sym = symbol.strip().upper().split()[0].split("-")[0]
    local_p = brain.active_positions.get(base_sym)
    if local_p and str(local_p.get("mode") or "").upper() == "LIVE" and str(local_p.get("security_id") or "") == str(security_id):
        closed, err = brain.close_trade(base_sym, "CLOSED", closed_by="USER_INDMONEY_TAB", total_capital=STATE["capital"])
        if not closed:
            return JSONResponse({"ok": False, "error": err}, status_code=400)
        return JSONResponse({"ok": True, "message": f"✅ {symbol} वेरिफ़ाइड Exit हो गया (net_qty=0)!", "closed": closed})

    pos_payload = {
        "trade_id": f"IND-EXIT-{base_sym}",
        "symbol": base_sym,
        "strike": symbol.strip().upper(),
        "security_id": security_id.strip(),
        "segment": segment.strip().upper(),
        "product": product.strip().upper(),
        "qty": int(qty),
    }
    ex_res = broker.exit_live_position(pos_payload)
    if ex_res.get("ok"):
        return JSONResponse(ex_res)
    return JSONResponse({"ok": False, "error": ex_res.get("message") or "Exit failed", **ex_res}, status_code=400)


@app.post("/api/indmoney/cancel-order")
def indmoney_cancel_order(
    order_id: str = Form(...),
    segment: str = Form("EQ"),
    confirm_live: bool = Form(False),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    if not confirm_live:
        return JSONResponse({"ok": False, "error": "ऑर्डर कैंसल करने के लिए Confirmation ज़रूरी है।"}, status_code=400)
    res = broker.cancel_order(order_id=order_id, segment=segment)
    if res.get("ok"):
        return JSONResponse({"ok": True, "message": f"✅ ऑर्डर {order_id} कैंसल कर दिया गया।"})
    return JSONResponse({"ok": False, "error": res.get("message") or "Cancel failed"}, status_code=400)


@app.post("/api/broker/sync-instruments")
def force_sync_instruments():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    synced = broker.sync_instruments_master(force=True)
    return JSONResponse({
        "ok": bool(synced),
        "equity_count": len(broker.equity_map),
        "fno_count": len(broker.fno_meta),
        "last_fno_error": broker.last_fno_error,
        "message": f"✅ INDstocks Master Synced: {len(broker.equity_map)} EQ / {len(broker.fno_meta)} F&O Lot Sizes!" if broker.fno_meta else f"⚠️ EQ {len(broker.equity_map)} लोड हुए, F&O CSV त्रुटि: {broker.last_fno_error} (Contracts Search ऑटो-फ़ॉलबैक चालू है)",
    })


@app.get("/api/broker/funds")
def get_broker_funds():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    funds = broker.get_funds()
    return JSONResponse({"ok": bool(funds), "funds": funds or {}, "verified": broker.verified, "user_name": broker.user_name})



@app.get("/api/stock/order-flow/{symbol}")
def get_stock_order_flow(symbol: str, force: bool = Query(False)):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    sym = symbol.strip().upper()
    if not is_valid_symbol(sym):
        return JSONResponse({"ok": False, "error": "Invalid symbol."}, status_code=400)
    brain.request_priority_oi(sym)
    return JSONResponse(brain.get_stock_order_flow(sym, force_refresh=force))


@app.get("/api/option-chain/{symbol}")
def get_symbol_option_chain(
    symbol: str,
    min_delta: float = Query(0.0),
    force: bool = Query(False),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    sym = symbol.strip().upper()
    brain.request_priority_oi(sym)
    md = float(min_delta) if float(min_delta) > 0 else None
    res = brain.get_option_chain_for_symbol(sym, force_refresh=force, custom_min_delta=md)
    return JSONResponse(res)


@app.post("/api/oi/sync-now")
def sync_oi_now():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    cnt = brain.sync_oi_priority_batch(max_stocks=8, sync_github=True)
    return JSONResponse({"ok": True, "updated": cnt, "total_cached": len(brain.oi_cache), "last_sync": brain.oi_last_sync})


@app.get("/api/candle-ai/predict/{symbol}")
def candle_ai_predict(symbol: str, tf: str = Query("1d"), force_live: int = Query(0)):
    sym = symbol.strip().upper()
    if not is_valid_symbol(sym):
        return JSONResponse({"ok": False, "error": "Invalid symbol."}, status_code=400)
    pred = brain.candle_ai.predict_next_candle(sym, tf=tf, force_live=bool(force_live))
    return JSONResponse(pred)


@app.get("/api/candle-ai/outlook/{symbol}")
def candle_ai_outlook(symbol: str):
    sym = symbol.strip().upper()
    if not is_valid_symbol(sym):
        return JSONResponse({"ok": False, "error": "Invalid symbol."}, status_code=400)
    outlook = brain.candle_ai.get_multi_tf_outlook(sym)
    return JSONResponse({"ok": True, "symbol": sym, "outlook": outlook})


@app.get("/api/candle-ai/status")
def candle_ai_status():
    return JSONResponse({
        "ok": True,
        "training": brain.candle_ai.training_state,
        "model_meta": brain.candle_ai.model.get("meta", {}),
    })


@app.get("/api/candle-ai/coverage")
def candle_ai_coverage():
    syms = brain.load_universe()
    return JSONResponse({"ok": True, **brain.candle_ai.get_coverage_summary(syms, stage="1y")})


@app.post("/api/candle-ai/start")
def candle_ai_start(
    stage: str = Form("smart_1y"),
    calls_per_sec: float = Form(1.5),
    learn_reasons: bool = Form(False),
    backup_candles_github: bool = Form(True),
    smart_delta: bool = Form(True),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    syms = brain.load_universe()
    res = brain.candle_ai.start_background_training(
        symbols=syms,
        stage=stage,
        calls_per_sec=calls_per_sec,
        learn_reasons=learn_reasons,
        backup_candles_github=backup_candles_github,
        smart_delta=smart_delta,
    )
    return JSONResponse(res)


@app.post("/api/candle-ai/retrain-ml")
def candle_ai_retrain_ml():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.candle_ai.retrain_ml_from_disk()
    return JSONResponse(res)


@app.post("/api/candle-ai/stop")
def candle_ai_stop():
    return JSONResponse(brain.candle_ai.stop_training())


@app.post("/api/candle-ai/train-one")
def candle_ai_train_one(
    symbol: str = Form(...),
    stage: str = Form("1y"),
    learn_reasons: bool = Form(True),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.candle_ai.train_single_stock(symbol, stage=stage, learn_reasons=learn_reasons)
    return JSONResponse(res)


@app.get("/api/ai/test")
def test_ai():
    res = run_live_ai_diagnostics()
    return JSONResponse({"ok": True, **res})


@app.post("/api/ai/ask")
def ai_ask(question: str = Form(...), force_refresh: bool = Form(False)):
    res = answer_research_query(question, brain.stock_map, fetch_stock_news, force_refresh=force_refresh)
    return JSONResponse({"ok": True, **res})


@app.post("/api/train")
async def trigger_training():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    res = brain.run_training()
    return JSONResponse({"ok": True, "result": res})


@app.post("/api/stop")
async def emergency_stop():
    STATE["running"] = False
    STATE["auto_trade"] = False
    STATE["paper_auto_trade"] = False
    STATE["live_auto_trade"] = False
    persist_bot_settings()
    return JSONResponse({"ok": True, "status": "STOPPED"})


@app.get("/api/table")
async def get_table(
    search: str = Query(""),
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=5, le=100),
    sort_by: str = Query("score"),
    dir_filter: str = Query("ALL"),
    status_filter: str = Query("ALL"),
    ml_filter: str = Query("ALL"),
    chg_filter: str = Query("ALL"),
    vol_filter: str = Query("ALL"),
    min_score: float = Query(0.0),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"unlocked": False, "vault_message": msg}, status_code=401)
    brain._populate_estimated_costs(brain.universe_rows, STATE["capital"], STATE["paper_mode"])
    data = query_ranked_table(
        brain.universe_rows,
        search=search,
        page=page,
        page_size=size,
        weights=brain.weights,
        sort_by=sort_by,
        dir_filter=dir_filter,
        status_filter=status_filter,
        ml_filter=ml_filter,
        chg_filter=chg_filter,
        vol_filter=vol_filter,
        min_score=min_score,
    )
    positions_list = list(brain.active_positions.values())
    wallet = brain.get_wallet_summary(STATE["capital"])
    return JSONResponse({
        "unlocked": True,
        "state": STATE,
        "wallet": wallet,
        "integrations": get_integration_status(),
        "is_scanning": brain.is_scanning,
        "last_scan": brain.last_scan,
        "last_live_tick": brain.last_live_tick,
        "last_github_sync": brain.last_github_sync,
        "last_error": brain.last_error,
        "data_healthy": brain.data_healthy,
        "remaining_daily_risk": brain.get_remaining_daily_risk(STATE["capital"], paper_mode=STATE["paper_mode"]),
        "active_positions": positions_list,
        "total_pnl": wallet["total_pnl"],
        "pipeline_logs": brain.pipeline_logs[:25],
        "trade_history": brain.trade_history[:25],
        "weights": brain.weights,
        "candle_training": brain.candle_ai.training_state,
        "broker_status": {"verified": broker.verified, "user_name": broker.user_name, "equity_count": len(broker.equity_map), "fno_count": len(broker.fno_meta), "last_fno_error": broker.last_fno_error, "last_oc_error": broker.last_oc_error},
        "ml_status": {"ready": brain.candle_ai.ml_engine.is_ready(), **brain.candle_ai.ml_engine.meta},
        "oi_status": {"cached_count": len(brain.oi_cache), "last_sync": brain.oi_last_sync},
        **data,
    })
