import os
import threading
import time
from dotenv import load_dotenv
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates

from ai_research import analyze_news_hindi, answer_research_query, get_integration_status, run_live_ai_diagnostics
from broker_indmoney import INDmoneyBroker
from quant_brain import QuantBrain, fetch_stock_news
from ranking_engine import query_ranked_table
from token_vault import (
    decrypt_token_meta,
    encrypt_token,
    load_enc_from_github,
    next_7am_ist,
    save_enc_to_github,
)

load_dotenv()

app = FastAPI(title="QuantPulse AI Terminal v21 (Audit-Hardened)")
templates = Jinja2Templates(directory="templates")

GITHUB_REPO = os.getenv("GITHUB_REPO", "")
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main")
TOKEN_FILE_PATH = os.getenv("TOKEN_FILE_PATH", "vault/token.enc")
GITHUB_DATA_FOLDER = os.getenv("GITHUB_DATA_FOLDER", "quant_data")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "")
TOKEN_ENC_KEY = os.getenv("TOKEN_ENC_KEY", "")
PAPER_MAX_POSITIONS = int(os.getenv("PAPER_MAX_POSITIONS", "10"))
PAPER_MIN_SCORE = float(os.getenv("PAPER_MIN_SCORE", "35"))
LIVE_MIN_SCORE = float(os.getenv("LIVE_MIN_SCORE", "75"))

STATE = {
    "unlocked": False,
    "token_expires_at": 0,
    "token_expires_label": "Not logged in",
    "vault_message": "कृपया आज का INDmoney API टोकन डालें (अगली सुबह 7:00 AM IST तक वैध)।",
    "capital": float(os.getenv("DEFAULT_CAPITAL", "25000")),
    "paper_mode": os.getenv("PAPER_MODE", "true").lower() == "true",
    "paper_min_score": PAPER_MIN_SCORE,
    "paper_profile": os.getenv("PAPER_PROFILE", "MIRROR").upper(),
    "trade_segment": os.getenv("TRADE_SEGMENT", "EQ").upper(),
    "auto_trade": False,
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

# Restore user's saved settings (capital, paper_mode, auto_trade, paper_min_score) across restarts!
_saved_cfg = brain.store.load_json("bot_state.json", {})
if isinstance(_saved_cfg, dict):
    if "capital" in _saved_cfg:
        STATE["capital"] = float(_saved_cfg["capital"])
    # AUDIT FIX #17: Safe Restart Policy — NEVER auto-enable Live Mode or Auto-Trade after server restart!
    STATE["paper_mode"] = True
    STATE["auto_trade"] = False
    if "paper_profile" in _saved_cfg:
        STATE["paper_profile"] = str(_saved_cfg["paper_profile"]).upper()
        brain.paper_profile = STATE["paper_profile"]
    if "paper_min_score" in _saved_cfg:
        STATE["paper_min_score"] = float(_saved_cfg["paper_min_score"])
        brain.paper_min_score = STATE["paper_min_score"]
    if "trade_segment" in _saved_cfg:
        STATE["trade_segment"] = str(_saved_cfg["trade_segment"]).upper()
        brain.trade_segment = STATE["trade_segment"]


def persist_bot_settings() -> None:
    brain.store.save_json(
        "bot_state.json",
        {
            "capital": STATE["capital"],
            "paper_mode": STATE["paper_mode"],
            "paper_min_score": STATE["paper_min_score"],
            "paper_profile": STATE["paper_profile"],
            "auto_trade": False,  # Never persist auto_trade=True across restarts
            "trade_segment": STATE["trade_segment"],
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
    while True:
        ok, _ = enforce_token_valid()
        # Run 1 initial scan on boot, then scan every 3 min ONLY during NSE market hours (saves CPU & Tavily on weekends!)
        if ok and STATE["running"] and (not first_boot_done or is_nse_market_hours()):
            if not brain.candle_ai.training_state.get("running"):
                brain.refresh_universe(
                    capital=STATE["capital"],
                    auto_trade=STATE["auto_trade"],
                    paper_mode=STATE["paper_mode"],
                )
                first_boot_done = True
        time.sleep(180)


try_unlock_from_github()
def live_price_loop():
    while True:
        ok, _ = enforce_token_valid()
        if ok and brain.active_positions and is_nse_market_hours():
            brain.refresh_active_positions_live(total_capital=STATE["capital"])
        time.sleep(15 if is_nse_market_hours() else 60)


threading.Thread(target=background_loop, daemon=True).start()
threading.Thread(target=live_price_loop, daemon=True).start()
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
    return templates.TemplateResponse(
        "index.html",
        {"request": request, "state": STATE, "integrations": get_integration_status()},
    )


@app.get("/stock/{symbol}", response_class=HTMLResponse)
def stock_detail(request: Request, symbol: str):
    sym = symbol.strip().upper()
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


@app.post("/api/login")
async def login(token: str = Form(...), capital: float = Form(25000.0)):
    clean = token.strip()
    broker.set_token(clean)
    ok, err_msg = broker.verify_token()
    if not ok:
        return JSONResponse({"ok": False, "error": err_msg}, status_code=401)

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
        args=(STATE["capital"], STATE["auto_trade"], STATE["paper_mode"]),
        daemon=True,
    ).start()
    return JSONResponse({"ok": True, "expires_label": expires_label})


@app.post("/api/logout")
async def logout():
    lock_session("आपने सत्र लॉक किया है। कृपया नया INDmoney API टोकन डालें।")
    return JSONResponse({"ok": True})


@app.post("/api/config")
async def update_config(
    capital: float = Form(...),
    paper_mode: bool = Form(True),
    auto_trade: bool = Form(False),
    paper_min_score: float = Form(35.0),
    trade_segment: str = Form("EQ"),
    paper_profile: str = Form("MIRROR"),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    seg = trade_segment.strip().upper()
    if seg not in ("EQ", "FO"):
        seg = "EQ"
    prof = paper_profile.strip().upper()
    if prof not in ("MIRROR", "RESEARCH"):
        prof = "MIRROR"

    # AUDIT FIX #17: HARD BACKEND LOCK — Live Mode NEVER allows automated unattended entry!
    safe_auto = bool(auto_trade) if paper_mode else False
    STATE["capital"] = capital
    STATE["paper_mode"] = bool(paper_mode)
    STATE["auto_trade"] = safe_auto
    STATE["paper_min_score"] = paper_min_score
    STATE["trade_segment"] = seg
    STATE["paper_profile"] = prof
    brain.paper_min_score = paper_min_score
    brain.trade_segment = seg
    brain.paper_profile = prof
    STATE["running"] = True
    persist_bot_settings()
    threading.Thread(target=brain.refresh_universe, args=(capital, safe_auto, bool(paper_mode)), daemon=True).start()
    return JSONResponse({"ok": True, "scanning": True, "auto_trade": safe_auto})


@app.post("/api/trade/buy/{symbol}")
def manual_buy(
    symbol: str,
    confirm_live: bool = Form(False),
    force_paper_override: bool = Form(False),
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

    pos, err_reason = brain.open_trade(sig, STATE["capital"], STATE["paper_mode"], sig.pipeline_note)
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
    return JSONResponse({"ok": True, "active_count": len(brain.active_positions)})


@app.post("/api/trade/close-all")
def close_all():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    cnt, errs = brain.close_all_trades(closed_by="USER_CLOSE_ALL", total_capital=STATE["capital"])
    return JSONResponse({"ok": len(errs) == 0, "closed_count": cnt, "errors": errs})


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


@app.get("/api/broker/funds")
def get_broker_funds():
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    funds = broker.get_funds()
    return JSONResponse({"ok": bool(funds), "funds": funds or {}, "verified": broker.verified, "user_name": broker.user_name})


@app.get("/api/option-chain/{symbol}")
def get_symbol_option_chain(symbol: str):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"ok": False, "error": msg}, status_code=401)
    sym = symbol.strip().upper()
    ce = broker.pick_best_option_contract(sym, "CE", min_delta=0.30)
    pe = broker.pick_best_option_contract(sym, "PE", min_delta=0.30)
    return JSONResponse({"ok": bool(ce or pe), "symbol": sym, "best_ce": ce, "best_pe": pe})


@app.get("/api/candle-ai/predict/{symbol}")
def candle_ai_predict(symbol: str, tf: str = Query("1d")):
    sym = symbol.strip().upper()
    pred = brain.candle_ai.predict_next_candle(sym, tf=tf)
    return JSONResponse(pred)


@app.get("/api/candle-ai/outlook/{symbol}")
def candle_ai_outlook(symbol: str):
    sym = symbol.strip().upper()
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
    persist_bot_settings()
    return JSONResponse({"ok": True, "status": "STOPPED"})


@app.get("/api/table")
async def get_table(
    search: str = Query(""),
    page: int = Query(1, ge=1),
    size: int = Query(10, ge=5, le=100),
):
    ok, msg = enforce_token_valid()
    if not ok:
        return JSONResponse({"unlocked": False, "vault_message": msg}, status_code=401)
    brain._populate_estimated_costs(brain.universe_rows, STATE["capital"], STATE["paper_mode"])
    data = query_ranked_table(brain.universe_rows, search=search, page=page, page_size=size, weights=brain.weights)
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
        "active_positions": positions_list,
        "total_pnl": wallet["total_pnl"],
        "pipeline_logs": brain.pipeline_logs[:25],
        "trade_history": brain.trade_history[:25],
        "weights": brain.weights,
        "candle_training": brain.candle_ai.training_state,
        "broker_status": {"verified": broker.verified, "user_name": broker.user_name, "equity_count": len(broker.equity_map), "fno_count": len(broker.fno_meta)},
        "ml_status": {"ready": brain.candle_ai.ml_engine.is_ready(), **brain.candle_ai.ml_engine.meta},
        **data,
    })
