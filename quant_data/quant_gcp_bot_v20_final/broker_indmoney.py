import csv
import datetime
import io
import json
import math
import os
import re
import threading
import time
from zoneinfo import ZoneInfo
from pathlib import Path

import requests



IST_BR = ZoneInfo("Asia/Kolkata")


def compute_days_to_expiry(expiry_str: str, now_date: datetime.date | None = None) -> int:
    """Parses YYYY-MM-DD or DD-Mon-YYYY expiry string and returns remaining calendar days (>= 0)."""
    today = now_date or datetime.datetime.now(IST_BR).date()
    raw = str(expiry_str or "").strip()
    if not raw:
        return 14
    for fmt in ("%Y-%m-%d", "%d-%b-%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            exp_d = datetime.datetime.strptime(raw[:11], fmt).date()
            return max(0, (exp_d - today).days)
        except Exception:
            continue
    return 14


def compute_adaptive_delta_bounds(expiry_str: str, custom_min_delta: float | None = None, now_date: datetime.date | None = None) -> dict:
    """
    v25 Expiry-Adaptive Delta Engine:
    - Near Expiry (0-7 DTE): High theta decay -> higher min_delta (0.35), sweet-spot 0.45.
    - Mid Expiry (8-20 DTE): Balanced momentum -> min_delta (0.28), sweet-spot 0.40.
    - Far Expiry (21-45 DTE): Low theta decay -> min_delta (0.20), sweet-spot 0.32.
    - Very Far (>45 DTE / 2 months): Very low theta -> min_delta (0.15), sweet-spot 0.25.
    If user explicitly specifies `custom_min_delta > 0`, honors user's exact floor!
    """
    dte = compute_days_to_expiry(expiry_str, now_date=now_date)
    if custom_min_delta is not None and float(custom_min_delta) > 0:
        md = round(max(0.05, min(0.85, float(custom_min_delta))), 2)
        return {"dte": dte, "min_delta": md, "target_delta": round(min(0.65, md + 0.12), 2), "mode": "CUSTOM", "label": f"Custom Δ≥{md:.2f} ({dte}d)"}

    if dte <= 7:
        return {"dte": dte, "min_delta": 0.35, "target_delta": 0.45, "mode": "AUTO_NEAR", "label": f"Near Exp ({dte}d) • Δ≥0.35"}
    if dte <= 20:
        return {"dte": dte, "min_delta": 0.28, "target_delta": 0.40, "mode": "AUTO_MID", "label": f"Mid Exp ({dte}d) • Δ≥0.28"}
    if dte <= 45:
        return {"dte": dte, "min_delta": 0.20, "target_delta": 0.32, "mode": "AUTO_FAR", "label": f"Far Exp ({dte}d) • Δ≥0.20"}
    return {"dte": dte, "min_delta": 0.15, "target_delta": 0.25, "mode": "AUTO_LONG", "label": f"Long Exp ({dte}d) • Δ≥0.15"}


def approx_bs_delta(spot: float, strike: float, dte: int, side: str = "CE", iv_pct: float = 28.0) -> float:
    """Analytical Black-Scholes |delta| fallback when broker Greeks are 0/blank (e.g. weekends/after-hours)."""
    if spot <= 0 or strike <= 0:
        return 0.45
    t_yr = max(1.0 / 365.0, float(max(1, dte)) / 365.0)
    sigma = max(0.10, min(1.50, float(iv_pct or 28.0) / 100.0))
    try:
        d1 = (math.log(spot / strike) + (0.065 + 0.5 * sigma * sigma) * t_yr) / (sigma * math.sqrt(t_yr))
        nd1 = 0.5 * (1.0 + math.erf(d1 / math.sqrt(2.0)))
        val = nd1 if side.upper() == "CE" else (1.0 - nd1)
        return round(max(0.02, min(0.98, abs(val))), 2)
    except Exception:
        return 0.45


class INDmoneyBroker:
    """
    100% Official INDstocks Trading API Client (spec last updated 2026-12-15):
    - Base URL: https://api.indstocks.com (NO /v1 suffix)
    - Auth Header: Authorization: <raw_access_token> (NO 'Bearer ' prefix)
    - Supports:
      * GET /user/profile (verify token & onboarding)
      * GET /funds (live available balance & P&L)
      * GET /market/instruments?source=equity|fno|index (exact SECURITY_ID, LOT_UNITS, TICK_SIZE, FREEZE_QTY)
      * GET /market/quotes/full & /market/quotes/ltp (up to 1000 scrips in 1 call!)
      * GET /market/instruments/expiries & GET /market/option-chain (live Greeks: delta, gamma, theta, vega, IV, OI!)
      * GET /market/historical/{interval} (up to 5 scrips/call, {ts,o,h,l,c,v} objects)
      * GET /margin (pre-trade margin & charges)
      * POST /order & POST /smart/order (live orders + multi-leg GTT SL/Target)
    """

    def __init__(self, token: str = "", data_dir: str = "quant_data"):
        self.token = token.strip()
        # Official base URL is https://api.indstocks.com (strip accidental /v1 if user had it in old .env)
        raw_base = os.getenv("INDMONEY_BASE_URL", "https://api.indstocks.com").strip().rstrip("/")
        if raw_base.endswith("/v1"):
            raw_base = raw_base[:-3]
        self.base_url = raw_base or "https://api.indstocks.com"
        self.strict_verify = os.getenv("INDMONEY_STRICT_VERIFY", "true").lower() == "true"
        self.expired = False
        self.verified = False
        self.user_name = ""
        self.user_id = ""
        self.is_fno_onboarded = False
        self.last_api_error = ""
        self.last_fno_error = ""
        self.last_oc_error = ""

        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._inst_lock = threading.Lock()
        self.equity_map: dict[str, dict] = {}   # SYMBOL -> {security_id, scrip_code, tick_size, upper_limit, lower_limit, sector}
        self.fno_meta: dict[str, dict] = {}     # SYMBOL -> {lot_size, freeze_qty, tick_size}
        self.custom_lot_sizes: dict[str, int] = {}  # User-edited F&O lot sizes (persisted to Disk + GitHub)
        self.instruments_loaded_at: float = 0.0
        self._rate_lock = threading.Lock()
        self._last_req_ts: float = 0.0
        self.max_req_per_sec: float = min(4.8, max(1.0, float(os.getenv("INDSTOCKS_MAX_RPS", "4.2"))))
        self._expiries_cache: dict[str, tuple[float, list[str]]] = {}
        self._chain_cache: dict[str, tuple[float, dict]] = {}
        self._spot_hints: dict[str, float] = {}
        self._load_cached_instruments()

    def _wait_rate_slot(self) -> None:
        """Strict global INDstocks API throttle: guarantees <= 5 calls/sec across ALL threads!"""
        with self._rate_lock:
            min_gap = 1.0 / self.max_req_per_sec
            now = time.time()
            wait_s = min_gap - (now - self._last_req_ts)
            if wait_s > 0:
                time.sleep(wait_s)
            self._last_req_ts = time.time()

    def _throttled_request(self, method: str, url: str, **kwargs):
        """Executes INDstocks HTTP request strictly within 5 req/sec with automatic 429 retry!"""
        for attempt in range(2):
            self._wait_rate_slot()
            res = requests.request(method, url, **kwargs)
            if res.status_code == 429 and attempt == 0:
                time.sleep(1.5)
                continue
            return res
        return res

    @property
    def headers(self) -> dict:
        # Official INDstocks spec: raw access_token in Authorization header (no 'Bearer ' prefix)
        return {
            "Authorization": self.token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _handle_auth_status(self, status_code: int, body_text: str = "") -> bool:
        """Returns True if token is invalid/expired (401/403 TokenException)."""
        if status_code in (401, 403) and ("TokenException" in body_text or "token" in body_text.lower() or status_code == 401):
            self.expired = True
            self.verified = False
            self.last_api_error = f"INDstocks API टोकन अमान्य या एक्सपायर हो गया (HTTP {status_code})।"
            return True
        return False

    def set_token(self, token: str) -> None:
        clean = (token or "").strip()
        if clean.lower().startswith("bearer "):
            clean = clean[7:].strip()
        self.token = clean
        self.expired = False
        self.verified = False
        self.last_api_error = ""

    def clear_token(self) -> None:
        self.token = ""
        self.expired = True
        self.verified = False

    def verify_token(self) -> tuple[bool, str]:
        """Verifies token via official GET /user/profile."""
        if not self.token or len(self.token.strip()) < 10:
            return False, "टोकन बहुत छोटा या अमान्य है।"

        try:
            res = requests.get(f"{self.base_url}/user/profile", headers=self.headers, timeout=8)
            if res.status_code == 200:
                payload = res.json()
                data = payload.get("data") or {}
                self.expired = False
                self.verified = True
                self.user_id = str(data.get("user_id") or "")
                fn = str(data.get("first_name") or "").strip()
                ln = str(data.get("last_name") or "").strip()
                self.user_name = (f"{fn} {ln}").strip() or self.user_id or "Verified"
                self.is_fno_onboarded = bool(data.get("is_nse_fno_onboarded"))
                self.last_api_error = ""
                return True, f"VERIFIED ({self.user_name})"

            if self._handle_auth_status(res.status_code, res.text):
                if self.strict_verify:
                    return False, self.last_api_error
                return True, "UNVERIFIED"

            # Non-auth transient error
            if not self.strict_verify:
                self.expired = False
                return True, f"SOFT_OK (HTTP {res.status_code})"
            return False, f"INDstocks प्रोफ़ाइल त्रुटि (HTTP {res.status_code}): {res.text[:120]}"
        except Exception as exc:
            if not self.strict_verify:
                self.expired = False
                return True, f"OFFLINE_OK ({str(exc)[:60]})"
            return False, f"INDstocks API से कनेक्शन नहीं हो पाया: {exc}"

    def get_funds(self) -> dict | None:
        """Official GET /funds — returns live account balances & P&L."""
        if not self.token or self.expired:
            return None
        try:
            res = requests.get(f"{self.base_url}/funds", headers=self.headers, timeout=6)
            if self._handle_auth_status(res.status_code, res.text):
                return None
            if res.status_code == 200:
                return (res.json() or {}).get("data") or {}
        except Exception:
            pass
        return None

    # ---------------------------------------------------------
    # Instruments Master CSV (GET /market/instruments?source=equity|fno)
    # ---------------------------------------------------------
    def _inst_cache_file(self) -> Path:
        return self.data_dir / "indstocks_instruments_cache.json"

    def _load_cached_instruments(self) -> None:
        p = self._inst_cache_file()
        if not p.exists():
            return
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            self.equity_map = obj.get("equity_map") or {}
            self.fno_meta = obj.get("fno_meta") or {}
            self.instruments_loaded_at = float(obj.get("loaded_at") or 0.0)
        except Exception:
            pass

    def sync_instruments_master(self, force: bool = False) -> bool:
        """
        v29 Official INDstocks Scrip Master Syncer:
        - Downloads `source=equity` AND `source=fno` CSVs (retries `fno` if `fno_meta` is empty!).
        - Indexes BOTH `TRADING_SYMBOL` (stripped of `-EQ`) and `SYMBOL_NAME` so no NSE stock is missed.
        - Extracts exact nearest-expiry `LOT_UNITS` & `FREEZE_QTY` per underlying (e.g. BOSCHLTD = 500!).
        """
        if not self.token or self.expired:
            return False
        fresh_both = bool(self.equity_map and self.fno_meta and (time.time() - self.instruments_loaded_at) < 43200)
        if not force and fresh_both:
            return True

        with self._inst_lock:
            fresh_both = bool(self.equity_map and self.fno_meta and (time.time() - self.instruments_loaded_at) < 43200)
            if not force and fresh_both:
                return True
            eq_map: dict[str, dict] = dict(self.equity_map) if (not force and self.equity_map) else {}
            fno_map: dict[str, dict] = {}
            ok_eq = bool(eq_map)

            # 1) Equity master CSV (fetch if forced or empty)
            if force or not eq_map:
                eq_map = {}
                try:
                    res = requests.get(
                        f"{self.base_url}/market/instruments",
                        params={"source": "equity"},
                        headers={"Authorization": self.token},
                        timeout=30,
                    )
                    if self._handle_auth_status(res.status_code, res.text):
                        return False
                    if res.status_code == 200 and "," in res.text:
                        reader = csv.DictReader(io.StringIO(res.text))
                        for row in reader:
                            exch = (row.get("EXCH") or "").strip().upper()
                            series = (row.get("SERIES") or "").strip().upper()
                            if exch != "NSE" or (series and series not in ("EQ", "BE", "BZ")):
                                continue
                            sec_id = (row.get("SECURITY_ID") or "").strip()
                            if not sec_id:
                                continue
                            raw_tsym = (row.get("TRADING_SYMBOL") or "").strip().upper()
                            raw_sname = (row.get("SYMBOL_NAME") or "").strip().upper()
                            keys = set()
                            for cand in (raw_tsym, raw_sname):
                                if not cand:
                                    continue
                                if cand.endswith("-EQ"):
                                    cand = cand[:-3]
                                keys.add(cand)
                            if not keys:
                                continue
                            try:
                                tick_paise = float(row.get("TICK_SIZE") or 5)
                                tick_rs = round(tick_paise / 100.0, 2) if tick_paise >= 1 else round(tick_paise, 2)
                                if tick_rs <= 0:
                                    tick_rs = 0.05
                            except Exception:
                                tick_rs = 0.05
                            entry_obj = {
                                "security_id": sec_id,
                                "scrip_code": f"NSE_{sec_id}",
                                "tick_size": tick_rs,
                                "isin": (row.get("ISIN") or "").strip(),
                                "sector": (row.get("SECTOR") or "").strip(),
                            }
                            for k in keys:
                                if k in eq_map and series != "EQ":
                                    continue
                                eq_map[k] = entry_obj
                        if eq_map:
                            ok_eq = True
                except Exception as exc:
                    self.last_api_error = f"Equity CSV sync error: {exc}"

            # 2) F&O master CSV (exact LOT_UNITS & FREEZE_QTY per underlying — ALWAYS retry if empty!)
            try:
                res = requests.get(
                    f"{self.base_url}/market/instruments",
                    params={"source": "fno"},
                    headers={"Authorization": self.token},
                    timeout=45,
                )
                if self._handle_auth_status(res.status_code, res.text):
                    return False
                if res.status_code == 200 and "," in res.text:
                    reader = csv.DictReader(io.StringIO(res.text))
                    # Track best (earliest expiry, prefer OPTSTK/OPTIDX) lot size per underlying
                    best_rank: dict[str, tuple[int, str]] = {}
                    for row in reader:
                        exch = (row.get("EXCH") or "").strip().upper()
                        if exch not in ("NSE", "NFO", ""):
                            continue
                        try:
                            lot_u = int(float(row.get("LOT_UNITS") or 0))
                        except Exception:
                            lot_u = 0
                        if lot_u <= 0:
                            continue
                        raw_sname = (row.get("SYMBOL_NAME") or "").strip().upper()
                        raw_tsym = (row.get("TRADING_SYMBOL") or "").strip().upper()
                        sym = raw_sname
                        if not sym and raw_tsym:
                            m_pref = re.match(r"^([A-Z0-9&-]+?)(?:-|\d{2}[A-Z]{3})", raw_tsym)
                            sym = m_pref.group(1) if m_pref else raw_tsym.split()[0]
                        if not sym:
                            continue
                        inst_t = (row.get("INSTRUMENT_NAME") or row.get("SEM_EXCH_INSTRUMENT_TYPE") or "").strip().upper()
                        is_opt = 0 if ("OPT" in inst_t or (row.get("OPTION_TYPE") or "").strip().upper() in ("CE", "PE")) else 1
                        exp_raw = str(row.get("EXPIRY_DATE") or "9999-99-99").strip()
                        rank_key = (is_opt, exp_raw)
                        if sym in best_rank and rank_key >= best_rank[sym]:
                            continue
                        best_rank[sym] = rank_key
                        try:
                            freeze_q = int(float(row.get("FREEZE_QTY") or 0))
                        except Exception:
                            freeze_q = 0
                        try:
                            tp = float(row.get("TICK_SIZE") or 5)
                            tick_rs = round(tp / 100.0, 2) if tp >= 1 else round(tp, 2)
                            if tick_rs <= 0:
                                tick_rs = 0.05
                        except Exception:
                            tick_rs = 0.05
                        fno_map[sym] = {
                            "lot_size": lot_u,
                            "freeze_qty": freeze_q,
                            "tick_size": tick_rs,
                        }
                    if fno_map:
                        self.last_fno_error = ""
                    else:
                        self.last_fno_error = "F&O CSV parsed 0 NSE rows"
                else:
                    self.last_fno_error = f"F&O CSV HTTP {res.status_code}"
            except Exception as exc:
                self.last_fno_error = f"F&O CSV timeout/error: {str(exc)[:80]}"

            if ok_eq:
                self.equity_map = eq_map
            if fno_map:
                self.fno_meta = fno_map
            if ok_eq or fno_map:
                self.instruments_loaded_at = time.time()
                self._save_instruments_cache()
            return bool(self.equity_map or self.fno_meta)

    def _save_instruments_cache(self) -> None:
        try:
            self._inst_cache_file().write_text(
                json.dumps(
                    {
                        "loaded_at": self.instruments_loaded_at,
                        "equity_map": self.equity_map,
                        "fno_meta": self.fno_meta,
                    },
                    separators=(",", ":"),
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    def search_fno_contracts(
        self,
        underlying: str,
        expiry: str = "",
        instrument_type: str = "OPTSTK",
        strike_from: float = 0.0,
        strike_to: float = 0.0,
        option_type: str = "",
        page_size: int = 100,
    ) -> list[dict]:
        """
        v29 Official INDstocks Contracts Search (`GET /market/instruments/search`):
        Fast lightweight JSON lookup that returns exact real `security_id`, `trading_symbol`,
        `expiry`, `strike_price`, `option_type`, and EXACT REAL `lot_size` (e.g. BOSCHLTD = 500)!
        """
        if not (self.token and underlying and not self.expired):
            return []
        sym = underlying.strip().upper()
        params = {
            "underlying": sym,
            "segment": "DERIVATIVE",
            "page": 1,
            "page_size": max(1, min(100, int(page_size))),
        }
        if instrument_type:
            params["instrument_type"] = instrument_type.strip().upper()
        if expiry:
            params["expiry"] = expiry.strip()
        if strike_from and float(strike_from) > 0:
            params["strike_from"] = round(float(strike_from), 2)
        if strike_to and float(strike_to) > 0:
            params["strike_to"] = round(float(strike_to), 2)
        if option_type:
            params["option_type"] = option_type.strip().upper()

        try:
            res = self._throttled_request(
                "GET",
                f"{self.base_url}/market/instruments/search",
                params=params,
                headers=self.headers,
                timeout=8,
            )
            if self._handle_auth_status(res.status_code, res.text):
                return []
            if res.status_code == 200:
                payload = res.json() or {}
                insts = ((payload.get("data") or {}).get("instruments")) or []
                if isinstance(insts, list) and insts:
                    # Auto-learn real lot_size into fno_meta cache!
                    for it in insts:
                        ls = int(float(it.get("lot_size") or 0))
                        if ls > 0:
                            old_ls = int((self.fno_meta.get(sym) or {}).get("lot_size") or 0)
                            if old_ls != ls:
                                self.fno_meta.setdefault(sym, {"freeze_qty": 0, "tick_size": 0.05})["lot_size"] = ls
                                self._save_instruments_cache()
                            break
                    return insts
        except Exception as exc:
            self.last_oc_error = f"contracts/search error ({sym}): {str(exc)[:80]}"
        return []

    def get_equity_info(self, symbol: str) -> dict | None:
        return self.equity_map.get((symbol or "").strip().upper())

    def get_scrip_code(self, symbol: str) -> str:
        info = self.get_equity_info(symbol)
        return info["scrip_code"] if info else ""

    def get_broker_lot_size(self, symbol: str, default: int = 0, fetch_live: bool = False) -> int:
        """
        Returns the REAL broker F&O lot size from `fno_meta` (CSV) or live `/market/instruments/search`.
        Set `default=0` when strict real lot verification is required (NEVER silently fabricate 50!).
        """
        sym = (symbol or "").strip().upper()
        meta = self.fno_meta.get(sym)
        if meta and int(meta.get("lot_size") or 0) > 0:
            return int(meta["lot_size"])
        if fetch_live and self.token and not self.expired:
            insts = self.search_fno_contracts(sym, instrument_type="OPTSTK", page_size=5)
            if not insts:
                insts = self.search_fno_contracts(sym, instrument_type="OPTIDX", page_size=5)
            if not insts:
                insts = self.search_fno_contracts(sym, instrument_type="", page_size=5)
            for it in insts:
                ls = int(float(it.get("lot_size") or 0))
                if ls > 0:
                    return ls
        return default

    def get_lot_size(self, symbol: str, default: int = 50, fetch_live: bool = False) -> int:
        sym = (symbol or "").strip().upper()
        cust = self.custom_lot_sizes.get(sym)
        if cust is not None and int(cust) > 0:
            return int(cust)
        real_ls = self.get_broker_lot_size(sym, default=0, fetch_live=fetch_live)
        if real_ls > 0:
            return real_ls
        return default

    # ---------------------------------------------------------
    # Market Quotes (GET /market/quotes/full & /market/quotes/ltp) — up to 1000 scrips in 1 call!
    # ---------------------------------------------------------
    def get_quotes_full(self, scrip_codes: list[str]) -> dict:
        if not (self.token and scrip_codes and not self.expired):
            return {}
        out = {}
        # Chunk up to 500 per call (spec max is 1000)
        for i in range(0, len(scrip_codes), 500):
            batch = [c for c in scrip_codes[i : i + 500] if c]
            if not batch:
                continue
            try:
                res = self._throttled_request(
                    "GET",
                    f"{self.base_url}/market/quotes/full",
                    params={"scrip-codes": ",".join(batch)},
                    headers=self.headers,
                    timeout=10,
                )
                if self._handle_auth_status(res.status_code, res.text):
                    return out
                if res.status_code == 200:
                    data = (res.json() or {}).get("data") or {}
                    if isinstance(data, dict):
                        out.update(data)
            except Exception:
                continue
        return out


    def check_bid_ask_spread(self, scrip_code: str, max_spread_pct: float = 1.5) -> dict:
        """
        v33 Liquidity / Bid-Ask Spread Filter:
        Checks live 5-level market depth from INDstocks `/market/quotes/full`.
        Rejects illiquid contracts where `(Best_Ask - Best_Bid) / Best_Ask > max_spread_pct / 100`.
        """
        if not (self.token and scrip_code and not self.expired):
            return {"ok": True, "checked": False, "spread_pct": 0.0, "best_bid": 0.0, "best_ask": 0.0, "reason": "DEPTH_UNAVAILABLE"}
        try:
            qmap = self.get_quotes_full([scrip_code])
            iq = qmap.get(scrip_code) if isinstance(qmap, dict) else None
            if not isinstance(iq, dict):
                return {"ok": True, "checked": False, "spread_pct": 0.0, "best_bid": 0.0, "best_ask": 0.0, "reason": "NO_QUOTE"}
            depth = iq.get("depth") or iq.get("market_depth") or {}
            best_bid = 0.0
            best_ask = 0.0
            if isinstance(depth, dict):
                bids = depth.get("buy") or depth.get("bids") or []
                asks = depth.get("sell") or depth.get("asks") or []
                if bids and isinstance(bids[0], dict):
                    best_bid = float(bids[0].get("price") or 0.0)
                if asks and isinstance(asks[0], dict):
                    best_ask = float(asks[0].get("price") or 0.0)
            if best_bid <= 0:
                best_bid = float(iq.get("top_bid_price") or iq.get("bid_price") or 0.0)
            if best_ask <= 0:
                best_ask = float(iq.get("top_ask_price") or iq.get("ask_price") or 0.0)
            if best_bid > 0 and best_ask > 0 and best_ask >= best_bid:
                spread_pct = round(((best_ask - best_bid) / best_ask) * 100.0, 2)
                if spread_pct > float(max_spread_pct):
                    return {
                        "ok": False,
                        "checked": True,
                        "spread_pct": spread_pct,
                        "best_bid": best_bid,
                        "best_ask": best_ask,
                        "reason": f"WIDE_SPREAD ({spread_pct}% > {max_spread_pct}%)",
                    }
                return {"ok": True, "checked": True, "spread_pct": spread_pct, "best_bid": best_bid, "best_ask": best_ask, "reason": "LIQUID_OK"}
        except Exception:
            pass
        return {"ok": True, "checked": False, "spread_pct": 0.0, "best_bid": 0.0, "best_ask": 0.0, "reason": "DEPTH_NA"}

    def get_quotes_ltp(self, scrip_codes: list[str]) -> dict[str, float]:
        if not (self.token and scrip_codes and not self.expired):
            return {}
        out: dict[str, float] = {}
        for i in range(0, len(scrip_codes), 500):
            batch = [c for c in scrip_codes[i : i + 500] if c]
            if not batch:
                continue
            try:
                res = self._throttled_request(
                    "GET",
                    f"{self.base_url}/market/quotes/ltp",
                    params={"scrip-codes": ",".join(batch)},
                    headers=self.headers,
                    timeout=8,
                )
                if self._handle_auth_status(res.status_code, res.text):
                    return out
                if res.status_code == 200:
                    data = (res.json() or {}).get("data") or {}
                    for code, info in data.items():
                        lp = (info or {}).get("live_price")
                        if lp is not None and float(lp) > 0:
                            out[code] = float(lp)
            except Exception:
                continue
        return out

    def fetch_live_ltp(self, symbol: str) -> float | None:
        code = symbol if "_" in symbol else self.get_scrip_code(symbol)
        if not code:
            return None
        quotes = self.get_quotes_ltp([code])
        return quotes.get(code)

    # ---------------------------------------------------------
    # Contracts & Option Chain with Greeks (GET /market/instruments/expiries & /market/option-chain)
    # ---------------------------------------------------------
    def get_expiries(self, underlying: str, segment: str = "DERIVATIVE") -> list[str]:
        if not (self.token and underlying and not self.expired):
            return []
        sym = underlying.strip().upper()
        c_key = f"{sym}:{segment.upper()}"
        cached = self._expiries_cache.get(c_key)
        if cached and (time.time() - cached[0]) < 3600:
            return list(cached[1])
        try:
            res = self._throttled_request(
                "GET",
                f"{self.base_url}/market/instruments/expiries",
                params={"underlying": sym, "segment": segment},
                headers=self.headers,
                timeout=8,
            )
            if self._handle_auth_status(res.status_code, res.text):
                return []
            if res.status_code == 200:
                data = (res.json() or {}).get("data")
                if isinstance(data, list):
                    exps = [str(d) for d in data if d]
                    if exps:
                        self._expiries_cache[c_key] = (time.time(), exps)
                    return exps
        except Exception:
            pass
        return []

    def _fetch_nse_option_chain_fallback(self, symbol: str) -> dict | None:
        """
        Fallback NSE India public Option Chain parser (used when INDstocks Option Chain returns empty/weekend/rate-limited).
        Converts NSE JSON into the exact same normalized format `{expiry, underlying_ltp, strikes: {strike: {ce, pe}}}`!
        """
        sym = symbol.strip().upper()
        nse_hdrs = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.nseindia.com/option-chain",
        }
        try:
            sess = requests.Session()
            sess.get("https://www.nseindia.com", headers=nse_hdrs, timeout=4)
            res = sess.get(f"https://www.nseindia.com/api/option-chain-equities?symbol={sym}", headers=nse_hdrs, timeout=6)
            if res.status_code != 200:
                return None
            rec_obj = (res.json() or {}).get("records") or {}
            exp_dates = rec_obj.get("expiryDates") or []
            if not exp_dates:
                return None
            nearest_exp = str(exp_dates[0])
            spot = float(rec_obj.get("underlyingValue") or 0.0)
            strikes_out: dict[str, dict] = {}
            for row in (rec_obj.get("data") or []):
                if str(row.get("expiryDate") or "") != nearest_exp:
                    continue
                sp = row.get("strikePrice")
                if sp is None:
                    continue
                sp_key = str(int(sp) if float(sp).is_integer() else float(sp))
                pair: dict = {}
                for leg_k, nse_k in (("ce", "CE"), ("pe", "PE")):
                    leg = row.get(nse_k)
                    if isinstance(leg, dict):
                        lp = float(leg.get("lastPrice") or 0.0)
                        if lp <= 0:
                            lp = float(leg.get("bidprice") or leg.get("askPrice") or 0.0)
                        pair[leg_k] = {
                            "security_id": "",
                            "trading_symbol": f"{sym} {sp_key} {nse_k}",
                            "last_price": lp,
                            "oi": int(leg.get("openInterest") or 0),
                            "previous_oi": max(0, int(leg.get("openInterest") or 0) - int(leg.get("changeinOpenInterest") or 0)),
                            "oi_change": int(leg.get("changeinOpenInterest") or 0),
                            "volume": int(leg.get("totalTradedVolume") or 0),
                            "iv": float(leg.get("impliedVolatility") or 0.0),
                            "greeks": {},
                        }
                if pair:
                    strikes_out[sp_key] = pair
            if strikes_out:
                return {
                    "expiry": nearest_exp,
                    "underlying_ltp": spot,
                    "source": "NSE_OPTION_CHAIN",
                    "strikes": strikes_out,
                }
        except Exception:
            pass
        return None

    def _build_chain_from_contracts_and_quotes(self, symbol: str, expiry: str, spot_ltp: float = 0.0) -> dict | None:
        """
        v29 Official INDstocks Route 2 (100% REAL INDstocks API Data!):
        When `/market/option-chain` returns empty or errors on a stock/expiry, uses:
        1) `GET /market/instruments/search?underlying={sym}&segment=DERIVATIVE&instrument_type=OPTSTK&expiry={expiry}`
           -> gets REAL `security_id`, `strike_price`, `option_type`, `trading_symbol` AND EXACT REAL `lot_size`!
        2) `GET /market/quotes/full?scrip-codes=NFO_...` (single batch call!)
           -> gets REAL LIVE `live_price`, `prev_close`, `open_interest`, `volume`!
        """
        if not (self.token and not self.expired):
            return None
        sym = symbol.strip().upper()
        spot = float(spot_ltp or 0.0)
        if spot <= 0:
            bl = self.fetch_live_ltp(sym)
            if bl and bl > 0:
                spot = float(bl)

        s_from = round(spot * 0.90, 2) if spot > 0 else 0.0
        s_to = round(spot * 1.10, 2) if spot > 0 else 0.0
        insts = self.search_fno_contracts(sym, expiry=expiry, instrument_type="OPTSTK", strike_from=s_from, strike_to=s_to, page_size=100)
        if not insts and (s_from > 0 or s_to > 0):
            insts = self.search_fno_contracts(sym, expiry=expiry, instrument_type="OPTSTK", page_size=100)
        if not insts:
            insts = self.search_fno_contracts(sym, expiry=expiry, instrument_type="OPTIDX", strike_from=s_from, strike_to=s_to, page_size=100)
        if not insts:
            return None

        # Narrow to ~24 strikes closest to spot so 1 quote call is fast & clean
        if spot > 0 and len(insts) > 48:
            insts.sort(key=lambda x: abs(float(x.get("strike_price") or 0) - spot))
            insts = insts[:48]

        codes = []
        by_code: dict[str, dict] = {}
        lot_found = 0
        exp_found = expiry
        for it in insts:
            sid = str(it.get("security_id") or "").strip()
            otype = str(it.get("option_type") or "").strip().upper()
            sp = it.get("strike_price")
            if not (sid and otype in ("CE", "PE") and sp is not None):
                continue
            ls = int(float(it.get("lot_size") or 0))
            if ls > 0 and lot_found <= 0:
                lot_found = ls
            if not exp_found and it.get("expiry"):
                exp_found = str(it["expiry"])
            code = f"NFO_{sid}"
            codes.append(code)
            by_code[code] = it

        if not codes:
            return None

        quotes = self.get_quotes_full(codes)
        if not quotes:
            # Fallback to LTP-only endpoint if full quotes empty
            ltps = self.get_quotes_ltp(codes)
            quotes = {k: {"live_price": v} for k, v in ltps.items()}

        strikes_out: dict[str, dict] = {}
        for code, it in by_code.items():
            q = quotes.get(code) or {}
            lp = float(q.get("live_price") or q.get("ltp") or q.get("prev_close") or 0.0)
            if lp <= 0:
                continue
            sp_f = float(it["strike_price"])
            sp_key = str(int(sp_f) if sp_f.is_integer() else sp_f)
            leg_k = "ce" if str(it["option_type"]).upper() == "CE" else "pe"
            oi_v = int(float(q.get("open_interest") or q.get("oi") or 0))
            oi_chg = int(float(q.get("oi_day_change") or 0))
            strikes_out.setdefault(sp_key, {})[leg_k] = {
                "security_id": str(it["security_id"]),
                "trading_symbol": str(it.get("trading_symbol") or f"{sym} {sp_key} {leg_k.upper()}"),
                "last_price": lp,
                "previous_close_price": float(q.get("prev_close") or 0.0),
                "oi": oi_v,
                "previous_oi": max(0, oi_v - oi_chg),
                "oi_change": oi_chg,
                "volume": int(float(q.get("volume") or 0)),
                "iv": 0.0,
                "greeks": {},
                "lot_size": lot_found or int(float(it.get("lot_size") or 0)),
            }

        if not strikes_out:
            return None
        return {
            "expiry": exp_found,
            "underlying_ltp": spot,
            "lot_size": lot_found,
            "source": "INDSTOCKS_CONTRACTS_QUOTES",
            "strikes": strikes_out,
        }

    def get_option_chain(self, symbol: str, expiry: str = "", strike_count: int = 10, allow_nse_fallback: bool = True, spot_ltp: float = 0.0) -> dict | None:
        sym = symbol.strip().upper()
        c_key = f"{sym}:{expiry or 'NEAR'}"
        cached = self._chain_cache.get(c_key)
        if cached and (time.time() - cached[0]) < 120:
            return cached[1]

        chain_data = None
        if self.token and not self.expired:
            if not self.equity_map or not self.fno_meta:
                self.sync_instruments_master()
            eq_info = self.get_equity_info(sym)
            exps = [expiry] if expiry else self.get_expiries(sym, "DERIVATIVE")
            # Try nearest expiry first; if empty on expiry day, also try next expiry!
            exps_to_try = exps[:2] if exps else [""]

            # Route 1: Official INDstocks /market/option-chain
            if eq_info:
                for exp_use in exps_to_try:
                    if not exp_use:
                        continue
                    try:
                        res = self._throttled_request(
                            "GET",
                            f"{self.base_url}/market/option-chain",
                            params={
                                "exchange": "NSE",
                                "segment": "EQUITY",
                                "underlying-scrip": eq_info["security_id"],
                                "expiry": exp_use,
                                "strike_count": max(1, min(50, int(strike_count))),
                            },
                            headers=self.headers,
                            timeout=10,
                        )
                        if self._handle_auth_status(res.status_code, res.text):
                            return None
                        if res.status_code == 200:
                            raw = (res.json() or {}).get("data")
                            if isinstance(raw, dict) and isinstance(raw.get("strikes"), dict) and raw["strikes"]:
                                raw.setdefault("expiry", exp_use)
                                raw["source"] = "INDSTOCKS_OPTION_CHAIN"
                                chain_data = raw
                                self.last_oc_error = ""
                                break
                            self.last_oc_error = f"option-chain {sym} ({exp_use}): empty strikes"
                        else:
                            self.last_oc_error = f"option-chain {sym} ({exp_use}) HTTP {res.status_code}: {res.text[:90]}"
                    except Exception as exc:
                        self.last_oc_error = f"option-chain {sym} err: {str(exc)[:80]}"
            else:
                self.last_oc_error = f"{sym} not found in INDstocks equity_map ({len(self.equity_map)} scrips)"

            # Route 2: Official INDstocks Contracts Search + Live Quotes (100% REAL INDstocks LTP + REAL Lot Size!)
            if chain_data is None:
                for exp_use in exps_to_try:
                    chain_data = self._build_chain_from_contracts_and_quotes(sym, expiry=exp_use, spot_ltp=(spot_ltp or self._spot_hints.get(sym, 0.0)))
                    if chain_data:
                        self.last_oc_error = ""
                        break

        # Route 3: NSE Public Option Chain fallback (only if INDstocks routes returned nothing)
        if chain_data is None and allow_nse_fallback:
            chain_data = self._fetch_nse_option_chain_fallback(sym)

        if chain_data:
            self._chain_cache[c_key] = (time.time(), chain_data)
        return chain_data

    def analyze_option_chain(
        self,
        symbol: str,
        spot_ltp: float = 0.0,
        expiry: str = "",
        custom_min_delta: float | None = None,
        allow_nse_fallback: bool = True,
    ) -> dict | None:
        """
        v29 Single-Call Option Chain & OI Analyzer (100% REAL INDstocks LTP + REAL Lot Size!):
        - Fetches the Option Chain ONCE (INDstocks Option Chain -> INDstocks Contracts+Quotes -> NSE fallback).
        - Reads official `last_price`, `previous_close_price`, `top_bid_price`, `top_ask_price`.
        - Resolves REAL `lot_size` from custom overrides -> chain -> `fno_meta` -> live `/market/instruments/search`!
        """
        sym = symbol.strip().upper()
        if spot_ltp and float(spot_ltp) > 0:
            self._spot_hints[sym] = float(spot_ltp)
        chain = self.get_option_chain(sym, expiry=expiry, strike_count=10, allow_nse_fallback=allow_nse_fallback)
        if not chain or not isinstance(chain.get("strikes"), dict):
            return None

        exp_str = str(chain.get("expiry") or expiry or "")
        spot = float(chain.get("underlying_ltp") or chain.get("spot_price") or spot_ltp or 0.0)
        delta_cfg = compute_adaptive_delta_bounds(exp_str, custom_min_delta=custom_min_delta)
        min_d = delta_cfg["min_delta"]
        target_d = delta_cfg["target_delta"]
        dte = delta_cfg["dte"]

        # Resolve REAL lot size (NEVER silently fabricate 50 when INDstocks has the real lot size!)
        chain_lot = int(float(chain.get("lot_size") or 0))
        if sym in self.custom_lot_sizes and int(self.custom_lot_sizes[sym]) > 0:
            lot_sz = int(self.custom_lot_sizes[sym])
            lot_verified = True
        elif chain_lot > 0:
            lot_sz = chain_lot
            lot_verified = True
            self.fno_meta.setdefault(sym, {"freeze_qty": 0, "tick_size": 0.05})["lot_size"] = chain_lot
        else:
            real_ls = self.get_broker_lot_size(sym, default=0, fetch_live=True)
            lot_sz = real_ls
            lot_verified = bool(real_ls > 0)

        total_ce_oi = 0
        total_pe_oi = 0
        total_ce_oi_chg = 0
        total_pe_oi_chg = 0
        max_ce_oi = (-1, "")
        max_pe_oi = (-1, "")

        def _pick_leg(side: str) -> dict | None:
            leg_key = "ce" if side == "CE" else "pe"
            strict_cands = []
            fallback_cands = []
            for strike_str, pair in (chain.get("strikes") or {}).items():
                leg = (pair or {}).get(leg_key)
                if not isinstance(leg, dict):
                    continue
                try:
                    sp_f = float(strike_str)
                except Exception:
                    continue
                # Official INDstocks field names: last_price, previous_close_price, top_bid_price, top_ask_price!
                lp = float(
                    leg.get("last_price")
                    or leg.get("ltp")
                    or leg.get("top_ask_price")
                    or leg.get("top_bid_price")
                    or leg.get("previous_close_price")
                    or leg.get("close_price")
                    or leg.get("prev_close")
                    or 0.0
                )
                if lp <= 0:
                    continue
                greeks = leg.get("greeks") or {}
                raw_delta = abs(float(greeks.get("delta") or leg.get("delta") or 0.0))
                iv_val = float(leg.get("iv") or 0.0)
                delta_is_est = False
                if raw_delta <= 0.001:
                    raw_delta = approx_bs_delta(spot if spot > 0 else sp_f, sp_f, dte=dte, side=side, iv_pct=iv_val or 28.0)
                    delta_is_est = True

                oi = int(float(leg.get("oi") or 0))
                prev_oi = int(float(leg.get("previous_oi") or 0))
                oi_chg = int(float(leg.get("oi_change"))) if leg.get("oi_change") is not None else (oi - prev_oi)
                vol = int(float(leg.get("volume") or 0))
                d_dist = abs(raw_delta - target_d)
                item = (d_dist, -vol, -oi, strike_str, sp_f, leg, raw_delta, oi, oi_chg, vol, iv_val, lp, delta_is_est)
                fallback_cands.append(item)
                if raw_delta >= min_d:
                    strict_cands.append(item)

            pool = strict_cands if strict_cands else fallback_cands
            if not pool:
                return None
            pool.sort(key=lambda x: (x[0], x[1], x[2]))
            _, _, _, strike_str, sp_f, leg, delta_abs, oi, oi_chg, vol, iv_val, lp, delta_est = pool[0]
            sec_id = str(leg.get("security_id") or "")
            leg_lot = int(float(leg.get("lot_size") or 0)) or lot_sz
            return {
                "security_id": sec_id,
                "scrip_code": f"NFO_{sec_id}" if sec_id else "",
                "trading_symbol": str(leg.get("trading_symbol") or f"{sym} {strike_str} {side}"),
                "strike_price": sp_f,
                "expiry": exp_str,
                "dte": dte,
                "last_price": round(lp, 2),
                "delta": round(delta_abs, 2),
                "delta_estimated": delta_est,
                "delta_rule": delta_cfg["label"],
                "iv": round(iv_val, 2),
                "oi": oi,
                "oi_change": oi_chg,
                "volume": vol,
                "lot_size": leg_lot,
                "lot_size_verified": bool(leg_lot > 0 and (lot_verified or int(float(leg.get("lot_size") or 0)) > 0)),
                "tick_size": 0.05,
                "source": chain.get("source", "INDSTOCKS_OPTION_CHAIN"),
            }

        # Sum OI across all strikes in the chain
        for strike_str, pair in (chain.get("strikes") or {}).items():
            if not isinstance(pair, dict):
                continue
            ce_l = pair.get("ce")
            if isinstance(ce_l, dict):
                coi = int(float(ce_l.get("oi") or 0))
                cprev = int(float(ce_l.get("previous_oi") or 0))
                cchg = int(float(ce_l.get("oi_change"))) if ce_l.get("oi_change") is not None else (coi - cprev)
                total_ce_oi += coi
                total_ce_oi_chg += cchg
                if coi > max_ce_oi[0]:
                    max_ce_oi = (coi, strike_str)
            pe_l = pair.get("pe")
            if isinstance(pe_l, dict):
                poi = int(float(pe_l.get("oi") or 0))
                pprev = int(float(pe_l.get("previous_oi") or 0))
                pchg = int(float(pe_l.get("oi_change"))) if pe_l.get("oi_change") is not None else (poi - pprev)
                total_pe_oi += poi
                total_pe_oi_chg += pchg
                if poi > max_pe_oi[0]:
                    max_pe_oi = (poi, strike_str)

        pcr = round(total_pe_oi / total_ce_oi, 2) if total_ce_oi > 0 else 0.0
        best_ce = _pick_leg("CE")
        best_pe = _pick_leg("PE")
        return {
            "symbol": sym,
            "expiry": exp_str,
            "dte": dte,
            "lot_size": lot_sz,
            "lot_size_verified": lot_verified,
            "delta_rule": delta_cfg,
            "source": chain.get("source", "INDSTOCKS_OPTION_CHAIN"),
            "updated_at": datetime.datetime.now(IST_BR).strftime("%d %b %H:%M IST"),
            "updated_ts": int(time.time()),
            "total_ce_oi": total_ce_oi,
            "total_pe_oi": total_pe_oi,
            "total_ce_oi_chg": total_ce_oi_chg,
            "total_pe_oi_chg": total_pe_oi_chg,
            "pcr": pcr,
            "resistance_strike": max_ce_oi[1],
            "support_strike": max_pe_oi[1],
            "best_ce": best_ce,
            "best_pe": best_pe,
        }

    def pick_best_option_contract(self, symbol: str, side: str = "CE", min_delta: float | None = None, spot_ltp: float = 0.0) -> dict | None:
        """
        Picks best CE or PE contract using Expiry-Adaptive Delta (or explicit `min_delta` if supplied).
        Reuses cached single-call option chain so CE & PE never double-hit the broker API!
        """
        summary = self.analyze_option_chain(symbol, spot_ltp=spot_ltp, custom_min_delta=min_delta)
        if not summary:
            return None
        return summary.get("best_ce") if side.upper() == "CE" else summary.get("best_pe")

    # ---------------------------------------------------------
    # Historical OHLCV Data (GET /market/historical/{interval}) — up to 5 scrips/call!
    # ---------------------------------------------------------
    def get_historical_batch(
        self,
        scrip_codes: list[str],
        interval: str,
        start_ms: int,
        end_ms: int,
    ) -> dict[str, list[dict]]:
        """
        Official GET /market/historical/{interval}:
        - Max 5 scrip-codes per call
        - start_time & end_time in epoch milliseconds (IST)
        - Returns {"NSE_3045": [{"t": sec, "o": ..., "h": ..., "l": ..., "c": ..., "v": ...}, ...]}
        """
        if not (self.token and scrip_codes and not self.expired):
            return {}
        batch = [c for c in scrip_codes[:5] if c]
        if not batch or start_ms >= end_ms:
            return {}
        try:
            res = self._throttled_request(
                "GET",
                f"{self.base_url}/market/historical/{interval}",
                params={
                    "scrip-codes": ",".join(batch),
                    "start_time": int(start_ms),
                    "end_time": int(end_ms),
                },
                headers=self.headers,
                timeout=12,
            )
            if self._handle_auth_status(res.status_code, res.text):
                return {}
            if res.status_code == 429:
                return {"__RATE_LIMITED__": []}
            if res.status_code != 200:
                return {}
            payload = res.json() or {}
            if not payload.get("success"):
                return {}
            raw_data = payload.get("data") or {}
            result: dict[str, list[dict]] = {}
            for code, entry in raw_data.items():
                candles = (entry or {}).get("candles") or []
                parsed = []
                for c in candles:
                    if isinstance(c, dict) and c.get("ts") is not None:
                        parsed.append({
                            "t": int(c["ts"]),
                            "o": float(c.get("o") or 0),
                            "h": float(c.get("h") or 0),
                            "l": float(c.get("l") or 0),
                            "c": float(c.get("c") or 0),
                            "v": int(c.get("v") or 0),
                        })
                result[code] = parsed
            return result
        except Exception:
            return {}

    # ---------------------------------------------------------
    # Margin & Order Placement (POST /order & POST /smart/order)
    # ---------------------------------------------------------
    def calculate_margin(self, security_id: str, qty: int, price: float, segment: str = "EQUITY", product: str = "INTRADAY", txn_type: str = "BUY") -> dict | None:
        if not (self.token and security_id and not self.expired):
            return None
        try:
            res = requests.get(
                f"{self.base_url}/margin",
                headers=self.headers,
                json={
                    "segment": segment.upper(),
                    "exchange": "NSE",
                    "securityID": str(security_id),
                    "txnType": txn_type.upper(),
                    "quantity": str(int(qty)),
                    "price": str(round(float(price), 2)),
                    "product": product.upper(),
                },
                timeout=8,
            )
            if res.status_code == 200:
                return (res.json() or {}).get("data")
        except Exception:
            pass
        return None

    def get_order_book_checked(self) -> tuple[bool, list[dict], str]:
        """Official GET /order-book — distinguishes network/auth error (ok=False) from genuinely empty list."""
        if not (self.token and not self.expired):
            return False, [], "Token missing or expired"
        try:
            res = requests.get(f"{self.base_url}/order-book", headers=self.headers, timeout=8)
            if self._handle_auth_status(res.status_code, res.text):
                return False, [], self.last_api_error
            if res.status_code == 200:
                data = (res.json() or {}).get("data")
                return True, (data if isinstance(data, list) else []), "OK"
            return False, [], f"HTTP {res.status_code}: {res.text[:100]}"
        except Exception as exc:
            return False, [], f"Order book network error: {exc}"

    def get_order_book(self) -> list[dict]:
        ok, rows, _ = self.get_order_book_checked()
        return rows if ok else []

    def get_order_details(self, order_id: str, segment: str = "EQUITY") -> dict | None:
        """Official GET /order with JSON body {order_id, segment}. Handles HTTP 512 terminal lookup cleanly."""
        if not (self.token and order_id and not self.expired):
            return None
        seg_api = "DERIVATIVE" if segment.upper() in ("FO", "DERIVATIVE") else "EQUITY"
        try:
            res = requests.get(
                f"{self.base_url}/order",
                headers=self.headers,
                json={"order_id": str(order_id), "segment": seg_api},
                timeout=8,
            )
            if self._handle_auth_status(res.status_code, res.text):
                return None
            if res.status_code == 200:
                return (res.json() or {}).get("data")
        except Exception:
            pass
        return None

    def get_positions_checked(self, segment: str = "", product: str = "") -> tuple[bool, list[dict], str]:
        """
        AUDIT FIX #2: Official GET /portfolio/positions distinguishing API/network failure (ok=False)
        from a verified empty positions list (ok=True, []). NEVER treat network error as empty!
        """
        if not (self.token and not self.expired):
            return False, [], "Token missing or expired"
        params = {}
        if segment:
            params["segment"] = "derivative" if segment.upper() in ("FO", "DERIVATIVE") else "equity"
            if product:
                params["product"] = product.lower()
        try:
            res = requests.get(f"{self.base_url}/portfolio/positions", params=params, headers=self.headers, timeout=8)
            if self._handle_auth_status(res.status_code, res.text):
                return False, [], self.last_api_error
            if res.status_code == 200:
                data = (res.json() or {}).get("data")
                return True, (data if isinstance(data, list) else []), "OK"
            return False, [], f"HTTP {res.status_code}: {res.text[:100]}"
        except Exception as exc:
            return False, [], f"Positions API network error: {exc}"

    def get_positions(self, segment: str = "", product: str = "") -> list[dict]:
        ok, rows, _ = self.get_positions_checked(segment=segment, product=product)
        return rows if ok else []

    def cancel_order(self, order_id: str, segment: str = "EQUITY") -> dict:
        """Cancels pending order: routes GTT- to /smart/order/cancel, EQ-/DRV- to /order/cancel."""
        if not (self.token and order_id and not self.expired):
            return {"ok": False, "message": "Invalid token or order_id"}
        seg_api = "DERIVATIVE" if segment.upper() in ("FO", "DERIVATIVE") else "EQUITY"
        is_gtt = str(order_id).upper().startswith("GTT-")
        endpoint = f"{self.base_url}/smart/order/cancel" if is_gtt else f"{self.base_url}/order/cancel"
        try:
            res = requests.post(
                endpoint,
                headers=self.headers,
                json={"order_id": str(order_id), "segment": seg_api},
                timeout=8,
            )
            if self._handle_auth_status(res.status_code, res.text):
                return {"ok": False, "status": "TOKEN_EXPIRED", "message": self.last_api_error}
            body = res.json() if res.text else {}
            if res.status_code == 200 and body.get("status") == "success":
                return {"ok": True, "data": body.get("data") or {}}
            return {"ok": False, "message": body.get("message") or f"HTTP {res.status_code}"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def verify_order_cancelled(self, order_id: str, segment: str = "EQUITY", timeout_sec: float = 5.0) -> tuple[bool, str]:
        """
        AUDIT FIX #3: Sends cancel AND confirms via GET /order that linked protective order
        is actually terminal (CANCELLED / EXPIRED / FAILED / REJECTED) before allowing manual SELL!
        """
        if not order_id:
            return True, "NO_LINKED_ORDER"
        # First inspect if already terminal
        det0 = self.get_order_details(order_id, segment)
        if det0:
            st0 = str(det0.get("status") or "").upper()
            if st0 in ("CANCELLED", "EXPIRED", "FAILED", "ABORTED"):
                return True, st0
            if st0 == "SUCCESS":
                return False, "ALREADY_EXECUTED_ON_BROKER"

        c_res = self.cancel_order(order_id, segment)
        if c_res.get("status") == "TOKEN_EXPIRED":
            return False, "TOKEN_EXPIRED"

        deadline = time.time() + max(1.0, float(timeout_sec))
        last_st = str((c_res.get("data") or {}).get("order_status") or "").upper()
        if last_st in ("CANCELLED", "EXPIRED"):
            return True, last_st
        while time.time() <= deadline:
            det = self.get_order_details(order_id, segment)
            if det:
                last_st = str(det.get("status") or "").upper()
                if last_st in ("CANCELLED", "EXPIRED", "FAILED", "ABORTED"):
                    return True, last_st
                if last_st == "SUCCESS":
                    return False, "ALREADY_EXECUTED_ON_BROKER"
            time.sleep(0.8)
        return False, last_st or c_res.get("message", "CANCEL_UNCONFIRMED")

    def modify_smart_order(
        self,
        order_id: str,
        segment: str,
        sl_trigger: float,
        sl_limit: float,
        tgt_trigger: float,
        tgt_limit: float,
    ) -> dict:
        """
        AUDIT FIX #6: Official POST /smart/order/modify for OCO child GTT leg (sends BOTH SL and Target!).
        """
        if not (self.token and order_id and not self.expired):
            return {"ok": False, "message": "Invalid token or child order_id"}
        seg_api = "DERIVATIVE" if segment.upper() in ("FO", "DERIVATIVE") else "EQUITY"
        payload = {
            "order_id": str(order_id),
            "segment": seg_api,
            "algo_id": "99999",
            "sl_trigger_price": round(float(sl_trigger), 2),
            "sl_limit_price": round(float(sl_limit), 2),
            "tgt_trigger_price": round(float(tgt_trigger), 2),
            "tgt_limit_price": round(float(tgt_limit), 2),
        }
        try:
            res = requests.post(f"{self.base_url}/smart/order/modify", headers=self.headers, json=payload, timeout=8)
            if self._handle_auth_status(res.status_code, res.text):
                return {"ok": False, "message": self.last_api_error}
            body = res.json() if res.text else {}
            if res.status_code == 200 and body.get("status") == "success":
                return {"ok": True, "data": body.get("data") or {}}
            return {"ok": False, "message": body.get("message") or f"HTTP {res.status_code}"}
        except Exception as exc:
            return {"ok": False, "message": str(exc)}

    def wait_for_order_fill(self, order_id: str, segment: str = "EQUITY", timeout_sec: float = 8.0) -> dict:
        """
        AUDIT FIX #4 & #5:
        - Reads ONLY actual `traded_price` & `traded_qty` (NEVER substitutes `requested_price` or `requested_qty`!).
        - If status is SUCCESS but actual traded_price or traded_qty is missing -> flags `fill_data_incomplete=True` & `reconciliation_required=True`!
        - Returns requested_qty, filled_qty, remaining_qty, broker_product, child_order_id cleanly.
        """
        deadline = time.time() + max(1.0, float(timeout_sec))
        last_det = None
        while time.time() <= deadline:
            det = self.get_order_details(order_id, segment)
            if det:
                last_det = det
                st = str(det.get("status") or "").strip().upper()
                traded_qty = int(float(det.get("traded_qty") or 0))
                req_qty = int(float(det.get("requested_qty") or 0))
                remaining_qty = max(0, req_qty - traded_qty) if req_qty > 0 else 0
                raw_tp = det.get("traded_price")
                try:
                    actual_px = float(raw_tp) if (raw_tp is not None and str(raw_tp).strip() != "") else 0.0
                except Exception:
                    actual_px = 0.0
                child_id = str(det.get("child_order_id") or "")
                broker_prod = str(det.get("product") or "").upper()
                reason = str(det.get("extra_info") or "")

                if st == "SUCCESS" or (req_qty > 0 and traded_qty >= req_qty):
                    incomplete = (traded_qty <= 0 or actual_px <= 0)
                    return {
                        "status": "FILLED",
                        "broker_status": st,
                        "order_id": order_id,
                        "child_order_id": child_id,
                        "broker_product": broker_prod,
                        "requested_qty": req_qty,
                        "filled_qty": traded_qty,
                        "remaining_qty": remaining_qty,
                        "avg_price": actual_px,
                        "fill_data_incomplete": incomplete,
                        "reconciliation_required": incomplete or (remaining_qty > 0),
                        "reason": reason or ("FILL_DATA_INCOMPLETE" if incomplete else ""),
                    }
                if st in ("FAILED", "ABORTED", "REJECTED"):
                    return {
                        "status": "REJECTED",
                        "broker_status": st,
                        "order_id": order_id,
                        "child_order_id": child_id,
                        "broker_product": broker_prod,
                        "requested_qty": req_qty,
                        "filled_qty": traded_qty,
                        "remaining_qty": remaining_qty,
                        "avg_price": actual_px,
                        "fill_data_incomplete": False,
                        "reconciliation_required": False,
                        "reason": reason or f"Broker status: {st}",
                    }
                if st in ("CANCELLED", "EXPIRED"):
                    return {
                        "status": "PARTIALLY_FILLED" if traded_qty > 0 else "CANCELLED",
                        "broker_status": st,
                        "order_id": order_id,
                        "child_order_id": child_id,
                        "broker_product": broker_prod,
                        "requested_qty": req_qty,
                        "filled_qty": traded_qty,
                        "remaining_qty": 0,
                        "avg_price": actual_px,
                        "fill_data_incomplete": (traded_qty > 0 and actual_px <= 0),
                        "reconciliation_required": (traded_qty > 0 and actual_px <= 0),
                        "reason": reason or f"Broker status: {st}",
                    }
                if "PARTIALLY FILLED" in st and traded_qty > 0:
                    return {
                        "status": "PARTIALLY_FILLED",
                        "broker_status": st,
                        "order_id": order_id,
                        "child_order_id": child_id,
                        "broker_product": broker_prod,
                        "requested_qty": req_qty,
                        "filled_qty": traded_qty,
                        "remaining_qty": remaining_qty,
                        "avg_price": actual_px,
                        "fill_data_incomplete": (actual_px <= 0),
                        "reconciliation_required": True,
                        "reason": reason or f"Partially filled ({traded_qty}/{req_qty})",
                    }
            time.sleep(1.0)

        if last_det:
            st = str(last_det.get("status") or "PENDING").upper()
            traded_qty = int(float(last_det.get("traded_qty") or 0))
            req_qty = int(float(last_det.get("requested_qty") or 0))
            raw_tp = last_det.get("traded_price")
            try:
                actual_px = float(raw_tp) if (raw_tp is not None and str(raw_tp).strip() != "") else 0.0
            except Exception:
                actual_px = 0.0
            return {
                "status": "PARTIALLY_FILLED" if traded_qty > 0 else "PENDING",
                "broker_status": st,
                "order_id": order_id,
                "child_order_id": str(last_det.get("child_order_id") or ""),
                "broker_product": str(last_det.get("product") or "").upper(),
                "requested_qty": req_qty,
                "filled_qty": traded_qty,
                "remaining_qty": max(0, req_qty - traded_qty),
                "avg_price": actual_px,
                "fill_data_incomplete": (traded_qty > 0 and actual_px <= 0),
                "reconciliation_required": True,
                "reason": str(last_det.get("extra_info") or "Order still pending at exchange"),
            }
        return {
            "status": "UNKNOWN",
            "broker_status": "UNKNOWN",
            "order_id": order_id,
            "child_order_id": "",
            "broker_product": "",
            "requested_qty": 0,
            "filled_qty": 0,
            "remaining_qty": 0,
            "avg_price": 0.0,
            "fill_data_incomplete": True,
            "reconciliation_required": True,
            "reason": "Unable to confirm order fill status from broker — check Order Book before retrying.",
        }

    def default_product_for_segment(self, segment: str) -> str:
        """AUDIT FIX #7: Consistent product mapping for BOTH entry and exit (MARGIN for FO, INTRADAY for EQ)."""
        seg_api = "DERIVATIVE" if str(segment or "").upper() in ("FO", "DERIVATIVE") else "EQUITY"
        if seg_api == "DERIVATIVE":
            p = os.getenv("FO_PRODUCT", "MARGIN").strip().upper()
            return p if p in ("MARGIN", "INTRADAY") else "MARGIN"
        p = os.getenv("EQ_PRODUCT", "INTRADAY").strip().upper()
        return p if p in ("INTRADAY", "CNC") else "INTRADAY"

    def place_order(
        self,
        symbol: str,
        strike: str,
        qty: int,
        side: str = "BUY",
        paper_mode: bool = True,
        security_id: str = "",
        segment: str = "EQUITY",
        product: str = "",
        limit_price: float | None = None,
        sl_price: float | None = None,
        target_price: float | None = None,
        remarks: str = "quantpulse-v22",
        verify_fill: bool = True,
    ) -> dict:
        seg_api = "DERIVATIVE" if segment.upper() in ("FO", "DERIVATIVE") else "EQUITY"
        prod_api = (product or "").strip().upper() or self.default_product_for_segment(seg_api)
        if seg_api == "DERIVATIVE" and prod_api == "CNC":
            prod_api = "MARGIN"

        if paper_mode:
            return {
                "status": "PAPER_EXECUTED",
                "symbol": symbol,
                "strike": strike,
                "qty": int(qty),
                "requested_qty": int(qty),
                "filled_qty": int(qty),
                "remaining_qty": 0,
                "avg_price": float(limit_price or 0.0),
                "broker_product": prod_api,
                "order_id": f"PAPER-{int(time.time())}",
                "child_order_id": "",
                "fill_data_incomplete": False,
                "reconciliation_required": False,
                "side": side,
            }

        # AUDIT FIX #10: NEVER fall back to equity security_id for a DERIVATIVE order!
        if not security_id:
            if seg_api == "EQUITY":
                eq = self.get_equity_info(symbol)
                security_id = eq["security_id"] if eq else ""
            else:
                return {
                    "status": "REJECTED",
                    "message": f"F&O ऑर्डर ब्लॉक किया गया: {symbol} के लिए असली F&O security_id उपलब्ध नहीं है।",
                }
        if not security_id:
            return {"status": "REJECTED", "message": f"INDstocks security_id नहीं मिला ({symbol})।"}

        # Duplicate order guard (for BOTH BUY and SELL!) — fail closed if Order Book unreachable!
        clean_remarks = (remarks or "quantpulse-v22")[:100]
        ob_ok, ob_rows, ob_err = self.get_order_book_checked()
        if not ob_ok:
            return {"status": "UNKNOWN", "message": f"डुप्लिकेट सुरक्षा चेक फेल (Order Book त्रुटि): {ob_err}"}

        for ob in ob_rows:
            ob_st = str(ob.get("status") or "").upper()
            if (
                str(ob.get("security_id") or "") == str(security_id)
                and str(ob.get("txn_type") or "").upper() == side.upper()
                and ob_st in ("QUEUED", "O-PENDING", "INITIATED", "PROCESSING", "PENDING", "PARTIALLY FILLED")
            ):
                return {
                    "status": "REJECTED",
                    "message": f"डुप्लिकेट {side.upper()} ऑर्डर रोका गया: {strike} का ऑर्डर ({ob.get('id')}) पहले से Pending है।",
                }

        use_smart = bool(side.upper() == "BUY" and sl_price and target_price and sl_price > 0 and target_price > 0)
        if use_smart:
            tick = 0.05
            sl_lim = round(max(tick, float(sl_price) - tick * 2), 2)
            tgt_lim = round(float(target_price) + tick * 2, 2)
            payload = {
                "txn_type": side.upper(),
                "exchange": "NSE",
                "segment": seg_api,
                "product": prod_api,
                "order_type": "LIMIT" if (limit_price and limit_price > 0) else "MARKET",
                "validity": "DAY",
                "security_id": str(security_id),
                "qty": int(qty),
                "sl_trigger_price": round(float(sl_price), 2),
                "sl_limit_price": sl_lim,
                "tgt_trigger_price": round(float(target_price), 2),
                "tgt_limit_price": tgt_lim,
                "algo_id": "99999",
                "remarks": clean_remarks,
            }
            if limit_price and limit_price > 0:
                payload["limit_price"] = round(float(limit_price), 2)
            endpoint = f"{self.base_url}/smart/order"
        else:
            payload = {
                "txn_type": side.upper(),
                "exchange": "NSE",
                "segment": seg_api,
                "product": prod_api,
                "order_type": "LIMIT" if (limit_price and limit_price > 0) else "MARKET",
                "validity": "DAY",
                "security_id": str(security_id),
                "qty": int(qty),
                "is_amo": False,
                "algo_id": "99999",
                "remarks": clean_remarks,
            }
            if limit_price and limit_price > 0:
                payload["limit_price"] = round(float(limit_price), 2)
            endpoint = f"{self.base_url}/order"

        try:
            res = requests.post(endpoint, json=payload, headers=self.headers, timeout=10)
            if self._handle_auth_status(res.status_code, res.text):
                return {"status": "TOKEN_EXPIRED", "message": self.last_api_error}
            resp_json = res.json() if res.text else {}
            if res.status_code == 512:
                oid_512 = str((resp_json.get("data") or {}).get("order_id") or "")
                return {
                    "status": "UNKNOWN",
                    "order_id": oid_512,
                    "broker_product": prod_api,
                    "message": resp_json.get("message") or "Order outcome unknown (HTTP 512) — check Order Book before retrying.",
                }
            if res.status_code != 200 or resp_json.get("status") != "success":
                return {
                    "status": "REJECTED",
                    "broker_product": prod_api,
                    "message": resp_json.get("message") or f"HTTP {res.status_code}: {res.text[:140]}",
                }

            data = resp_json.get("data") or {}
            if use_smart and isinstance(data.get("order_data"), list) and data["order_data"]:
                first_leg = data["order_data"][0]
                oid = str(first_leg.get("order_id") or "")
                ost = str(first_leg.get("order_status") or "").upper()
                child_id = str((first_leg.get("child_order_details") or {}).get("order_id") or first_leg.get("child_order_id") or "")
                reason = str(first_leg.get("reason") or "")
            else:
                oid = str(data.get("order_id") or "")
                ost = str(data.get("order_status") or "").upper()
                child_id = ""
                reason = str(data.get("reason") or "")

            if ost in ("FAILED", "REJECTED", "ABORTED"):
                return {"status": "REJECTED", "order_id": oid, "broker_product": prod_api, "message": reason or f"Broker rejected order ({ost})."}

            if verify_fill and oid:
                fill = self.wait_for_order_fill(oid, segment=seg_api, timeout_sec=8.0)
                if not fill.get("child_order_id") and child_id:
                    fill["child_order_id"] = child_id
                if not fill.get("broker_product"):
                    fill["broker_product"] = prod_api
                fill["response"] = resp_json
                return fill

            return {
                "status": "PENDING",
                "order_id": oid,
                "child_order_id": child_id,
                "broker_product": prod_api,
                "requested_qty": int(qty),
                "filled_qty": 0,
                "remaining_qty": int(qty),
                "avg_price": 0.0,
                "fill_data_incomplete": True,
                "reconciliation_required": True,
                "message": "Order acknowledged; awaiting fill confirmation.",
                "response": resp_json,
            }
        except Exception as exc:
            return {"status": "UNKNOWN", "broker_product": prod_api, "message": f"Network/Timeout error (check Order Book before retry): {exc}"}

    def exit_live_position(self, pos: dict) -> dict:
        """
        AUDIT FIX #2, #3, #7: Zero-Double-Sell Broker-Verified Live Exit Workflow:
        1) Verify actual broker positions via `get_positions_checked()` (FAIL CLOSED on network error!).
        2) Check Order Book for any already-pending SELL exit order (prevents duplicate SELL!).
        3) Match exact contract by `security_id` — NEVER fall back to local expected_qty if missing!
        4) Handle net_qty == 0 (already closed), net_qty < 0 (emergency reconciliation), net_qty > expected_qty (manual review).
        5) Verify ALL linked protective GTT/SL/TP orders are CANCELLED before sending SELL!
        6) Send SELL MARKET with the exact confirmed `broker_product` & verify fill + net_qty == 0!
        """
        if not (self.token and not self.expired):
            return {"ok": False, "status": "TOKEN_EXPIRED", "message": "INDstocks टोकन एक्सपायर है — Broker पर मैनुअल चेक करें!"}

        seg = str(pos.get("segment") or "EQ").upper()
        seg_api = "DERIVATIVE" if seg in ("FO", "DERIVATIVE") else "EQUITY"
        sec_id = str(pos.get("security_id") or "").strip()
        sym = str(pos.get("symbol") or "").upper()
        expected_qty = int(pos.get("qty") or 0)
        saved_product = str(pos.get("product") or "").upper() or self.default_product_for_segment(seg_api)

        # 1) Fetch actual broker positions with strict error check (NEVER assume [] means closed!)
        pos_ok, broker_positions, pos_err = self.get_positions_checked(segment=seg_api)
        if not pos_ok:
            return {
                "ok": False,
                "status": "EXIT_BLOCKED_NETWORK_ERROR",
                "message": f"Broker पोजीशन वेरिफ़ाई नहीं हो सकी ({pos_err}) — अनचाहे डबल SELL से बचने के लिए Exit रोका गया!",
            }

        # 2) Fetch Order Book with strict error check to detect pending SELL or linked GTT legs
        ob_ok, ob_rows, ob_err = self.get_order_book_checked()
        if not ob_ok:
            return {
                "ok": False,
                "status": "EXIT_BLOCKED_ORDERBOOK_ERROR",
                "message": f"Broker Order Book चेक नहीं हो सका ({ob_err}) — Exit रोका गया!",
            }

        # Check for already-pending regular SELL exit order
        for ob in ob_rows:
            ob_st = str(ob.get("status") or "").upper()
            ob_id = str(ob.get("id") or "")
            if (
                sec_id
                and str(ob.get("security_id") or "") == sec_id
                and str(ob.get("txn_type") or "").upper() == "SELL"
                and not ob_id.upper().startswith("GTT-")
                and ob_st in ("QUEUED", "O-PENDING", "INITIATED", "PROCESSING", "PENDING", "PARTIALLY FILLED")
            ):
                return {
                    "ok": False,
                    "status": "EXIT_ALREADY_PENDING",
                    "order_id": ob_id,
                    "message": f"एक SELL Exit ऑर्डर ({ob_id}) पहले से Pending है — डुप्लिकेट SELL रोका गया।",
                }

        # 3) Match exact position on broker (NEVER fall back to expected_qty if missing!)
        matched_bp = None
        for bp in broker_positions:
            bp_sec = str(bp.get("security_id") or "").strip()
            bp_sym = str(bp.get("symbol") or "").upper()
            if sec_id and bp_sec == sec_id:
                matched_bp = bp
                break
            if (not sec_id) and seg_api == "EQUITY" and bp_sym == sym:
                matched_bp = bp
                sec_id = bp_sec
                break

        if matched_bp is None:
            return {
                "ok": False,
                "status": "POSITION_NOT_FOUND_ON_BROKER",
                "message": f"Broker पर {pos.get('strike') or sym} (ID: {sec_id or 'N/A'}) नहीं मिला — डुप्लिकेट SELL से बचने के लिए Exit रोका गया, Broker ऐप चेक करें।",
            }

        net_qty = int(float(matched_bp.get("net_qty") or 0))
        broker_product = str(matched_bp.get("product") or "").upper() or saved_product

        # Collect all linked protective orders (child_order_id + any active GTT SELL for this security_id/parent_order_id)
        linked_ids: list[str] = []
        child_oid = str(pos.get("child_order_id") or "").strip()
        parent_oid = str(pos.get("order_id") or "").strip()
        if child_oid:
            linked_ids.append(child_oid)
        for ob in ob_rows:
            ob_id = str(ob.get("id") or "").strip()
            ob_st = str(ob.get("status") or "").upper()
            if ob_st in ("CANCELLED", "EXPIRED", "FAILED", "ABORTED", "SUCCESS"):
                continue
            if ob_id.upper().startswith("GTT-") and (
                (parent_oid and str(ob.get("parent_order_id") or "") == parent_oid)
                or (sec_id and str(ob.get("security_id") or "") == sec_id and str(ob.get("txn_type") or "").upper() == "SELL")
            ):
                if ob_id not in linked_ids:
                    linked_ids.append(ob_id)

        # 4) Handle net_qty == 0, < 0, or mismatch > expected_qty
        if net_qty == 0:
            for lid in linked_ids:
                self.verify_order_cancelled(lid, segment=seg_api)
            sell_avg = float(matched_bp.get("sell_avg") or 0.0)
            return {
                "ok": True,
                "status": "ALREADY_CLOSED_ON_BROKER",
                "exit_price": sell_avg if sell_avg > 0 else float(pos.get("current_price") or pos.get("entry") or 0.0),
                "message": "Broker पर पोजीशन पहले ही बंद (net_qty=0) हो चुकी है — डुप्लिकेट SELL नहीं भेजा गया।",
            }

        if net_qty < 0:
            return {
                "ok": False,
                "status": "EMERGENCY_NEGATIVE_QTY",
                "message": f"⚠️ EMERGENCY: Broker पर {sym} की net_qty नेगेटिव ({net_qty}) है! तुरंत Broker ऐप में Reconciliation करें।",
            }

        if expected_qty > 0 and net_qty > expected_qty:
            return {
                "ok": False,
                "status": "QTY_MISMATCH_MANUAL_REVIEW",
                "message": f"⚠️ Quantity Mismatch: Broker पर {net_qty} है जबकि वेबसाइट पर {expected_qty} — सुरक्षा के लिए Manual Review ज़रूरी है।",
            }

        # 5) STRICT AUDIT FIX #3: Verify every linked protective SL/TP order is CANCELLED before sending SELL!
        cancelled_any = False
        for lid in linked_ids:
            c_ok, c_st = self.verify_order_cancelled(lid, segment=seg_api, timeout_sec=5.0)
            if not c_ok:
                return {
                    "ok": False,
                    "status": "PROTECTIVE_CANCEL_FAILED",
                    "message": f"लिंक Protective SL/Target ({lid}) कैंसल कन्फर्म नहीं हुआ ({c_st}) — डुप्लिकेट Exit से बचने के लिए Manual SELL रोका गया!",
                }
            cancelled_any = True

        # 6) v33 NO RAW MARKET ORDERS: Send Buffered LIMIT SELL (-0.5% EQ / -1.0% FO) with max 2 retries!
        from tick_size import get_tick_size, round_to_tick
        ref_ltp = float(matched_bp.get("ltp") or matched_bp.get("last_price") or pos.get("current_price") or pos.get("entry") or 0.0)
        if ref_ltp <= 0:
            code_pref = "NFO" if seg_api == "DERIVATIVE" else "NSE"
            ltp_map = self.get_quotes_ltp([f"{code_pref}_{sec_id}"])
            ref_ltp = float(ltp_map.get(f"{code_pref}_{sec_id}") or 0.0)
        t_sz = get_tick_size(ref_ltp if ref_ltp > 0 else 100.0, segment=("FO" if seg_api == "DERIVATIVE" else "EQ"), symbol=sym)
        base_buf = float(os.getenv("EXIT_LIMIT_BUFFER_PCT", "1.0" if seg_api == "DERIVATIVE" else "0.5")) / 100.0

        sell_res = {"status": "REJECTED", "message": "Exit not attempted"}
        for retry_idx in range(2):  # Strict max 2 attempts to prevent infinite order loops
            buf_use = base_buf * (1.0 if retry_idx == 0 else 1.8)
            lim_px = round_to_tick(max(t_sz, ref_ltp * (1.0 - buf_use)), t_sz, mode="down") if ref_ltp > 0 else None
            sell_res = self.place_order(
                symbol=sym,
                strike=str(pos.get("strike") or sym),
                qty=net_qty,
                side="SELL",
                paper_mode=False,
                security_id=sec_id,
                segment=seg_api,
                product=broker_product,
                limit_price=lim_px,
                remarks=f"exit-{pos.get('trade_id', sym)}-r{retry_idx+1}"[:100],
                verify_fill=True,
            )
            if sell_res.get("status") in ("FILLED", "TOKEN_EXPIRED", "UNKNOWN"):
                break
            if sell_res.get("status") == "PENDING" and sell_res.get("order_id"):
                self.verify_order_cancelled(str(sell_res["order_id"]), segment=seg_api, timeout_sec=3.0)
        if sell_res.get("status") == "FILLED":
            # Final post-exit net_qty check
            v_ok, v_pos, _ = self.get_positions_checked(segment=seg_api)
            rem_after = 0
            if v_ok:
                for bp in v_pos:
                    if str(bp.get("security_id") or "") == sec_id:
                        rem_after = int(float(bp.get("net_qty") or 0))
                        break
            if rem_after > 0:
                return {
                    "ok": False,
                    "status": "EXIT_PARTIAL_REMAINS",
                    "message": f"Exit के बाद भी Broker पर {rem_after} Qty खुली है — पोजीशन बंद नहीं मानी गई।",
                }
            return {
                "ok": True,
                "status": "BROKER_EXIT_CONFIRMED",
                "order_id": sell_res.get("order_id", ""),
                "exit_price": float(sell_res.get("avg_price") or 0.0),
                "fill_data_incomplete": bool(sell_res.get("fill_data_incomplete")),
                "filled_qty": int(sell_res.get("filled_qty") or net_qty),
                "message": "Broker पर Exit Order भर गया और net_qty=0 कन्फर्म हो गया।",
            }

        # If we cancelled the protective SL/TP leg and then SELL failed -> URGENT alert!
        unprot_note = " ⚠️ Protective SL कैंसल हो चुका था — तुरंत Broker ऐप में SL लगाएँ!" if cancelled_any else ""
        return {
            "ok": False,
            "status": f"EXIT_{sell_res.get('status', 'PENDING')}",
            "unprotected_urgent": cancelled_any,
            "order_id": sell_res.get("order_id", ""),
            "message": f"Broker Exit कन्फर्म नहीं हुआ ({sell_res.get('status')}): {sell_res.get('reason') or sell_res.get('message', '')}{unprot_note}",
        }

    def apply_sl_target_on_position(
        self,
        security_id: str,
        symbol: str,
        segment: str,
        sl_price: float,
        target_price: float,
        product: str = "",
        qty: int = 0,
        ltp: float = 0.0,
    ) -> dict:
        """
        v24 Direct SL & TP Applicator for ANY Open INDmoney Position (Bot Signal OR Manual Buy):
        1) Strictly validates tick size, sl < ltp < target (when ltp > 0), and sl < target.
        2) Verifies actual open `net_qty > 0` & `broker_product` on broker via `get_positions_checked()`.
        3) Checks Order Book for an active linked `GTT-` leg:
           - If active GTT exists -> atomically updates BOTH SL & Target via `modify_smart_order()`.
           - Otherwise -> cancels any stale pending SELL SL/Target legs first, then places a protective
             OCO Smart Exit (`POST /smart/order` SELL), falling back cleanly to `STOP_LOSS_LIMIT` SL +
             `LIMIT` Target SELL orders via `POST /order` if standalone OCO SELL is rejected.
        """
        from tick_size import get_tick_size, round_to_tick

        if not (self.token and not self.expired):
            return {"ok": False, "status": "TOKEN_EXPIRED", "message": "INDstocks टोकन एक्सपायर है — पहले नया टोकन लॉगिन करें।"}

        sec_id = str(security_id or "").strip()
        sym = str(symbol or "").strip().upper()
        seg_api = "DERIVATIVE" if str(segment or "").upper() in ("FO", "DERIVATIVE") else "EQUITY"
        tick_seg = "FO" if seg_api == "DERIVATIVE" else "EQ"

        if not sec_id:
            return {"ok": False, "status": "INVALID_INPUT", "message": "असली security_id उपलब्ध नहीं है।"}

        try:
            raw_sl = float(sl_price)
            raw_tp = float(target_price)
            raw_ltp = float(ltp or 0.0)
        except Exception:
            return {"ok": False, "status": "INVALID_INPUT", "message": "अमान्य SL या Target मूल्य।"}

        if raw_sl <= 0 or raw_tp <= 0 or raw_sl >= raw_tp:
            return {"ok": False, "status": "INVALID_LEVELS", "message": "SL हमेशा Target से कम और 0 से बड़ा होना चाहिए।"}

        t_sz = get_tick_size(raw_ltp if raw_ltp > 0 else raw_sl, segment=tick_seg, symbol=sym)
        clean_sl = round_to_tick(raw_sl, t_sz, mode="down")
        clean_tp = round_to_tick(raw_tp, t_sz, mode="up")
        if raw_ltp > 0:
            if clean_sl >= raw_ltp:
                return {"ok": False, "status": "INVALID_SL_ABOVE_LTP", "message": f"Long पोजीशन का SL (₹{clean_sl}) लाइव LTP (₹{raw_ltp}) से नीचे होना चाहिए।"}
            if clean_tp <= raw_ltp:
                return {"ok": False, "status": "INVALID_TP_BELOW_LTP", "message": f"Long पोजीशन का Target (₹{clean_tp}) लाइव LTP (₹{raw_ltp}) से ऊपर होना चाहिए।"}

        # 1) Verify actual open position on broker (fail closed on network error!)
        pos_ok, broker_positions, pos_err = self.get_positions_checked(segment=seg_api)
        if not pos_ok:
            return {"ok": False, "status": "NETWORK_ERROR", "message": f"Broker पोजीशन वेरिफ़ाई नहीं हो पाई ({pos_err}) — SL/TP नहीं लगाया गया।"}

        matched_bp = None
        for bp in broker_positions:
            if str(bp.get("security_id") or "").strip() == sec_id:
                matched_bp = bp
                break
        if matched_bp is None:
            return {"ok": False, "status": "POSITION_NOT_FOUND", "message": f"Broker पर {sym} (ID: {sec_id}) की ओपन पोजीशन नहीं मिली।"}

        net_qty = int(float(matched_bp.get("net_qty") or 0))
        if net_qty <= 0:
            return {"ok": False, "status": "NO_LONG_QTY", "message": f"Broker पर {sym} की Long Quantity शून्य/नेगेटिव ({net_qty}) है — SL/TP लागू नहीं किया जा सकता।"}

        broker_product = str(matched_bp.get("product") or product or "").upper() or self.default_product_for_segment(seg_api)
        if seg_api == "DERIVATIVE" and broker_product == "CNC":
            broker_product = "MARGIN"

        # 2) Inspect Order Book for existing active GTT or pending SELL SL/Target orders
        ob_ok, ob_rows, ob_err = self.get_order_book_checked()
        if not ob_ok:
            return {"ok": False, "status": "ORDERBOOK_ERROR", "message": f"Broker Order Book चेक नहीं हो सका ({ob_err})।"}

        active_gtt_id = ""
        pending_sell_ids: list[str] = []
        for ob in ob_rows:
            ob_id = str(ob.get("id") or "").strip()
            ob_st = str(ob.get("status") or "").upper()
            if ob_st in ("CANCELLED", "EXPIRED", "FAILED", "ABORTED", "SUCCESS"):
                continue
            if str(ob.get("security_id") or "").strip() == sec_id and str(ob.get("txn_type") or "").upper() == "SELL":
                if ob_id.upper().startswith("GTT-"):
                    active_gtt_id = ob_id
                else:
                    pending_sell_ids.append(ob_id)

        sl_limit = round_to_tick(max(t_sz, clean_sl - t_sz * 2), t_sz, mode="down")
        tp_limit = round_to_tick(clean_tp + t_sz * 2, t_sz, mode="up")

        # 3A) If an active GTT OCO leg already exists -> modify atomically!
        if active_gtt_id:
            mod_res = self.modify_smart_order(active_gtt_id, seg_api, clean_sl, sl_limit, clean_tp, tp_limit)
            if mod_res.get("ok"):
                return {
                    "ok": True,
                    "status": "GTT_MODIFIED",
                    "order_id": active_gtt_id,
                    "sl_order_id": active_gtt_id,
                    "target_order_id": active_gtt_id,
                    "sl_price": clean_sl,
                    "target_price": clean_tp,
                    "qty": net_qty,
                    "product": broker_product,
                    "message": f"✅ {sym} का मौजूदा GTT ({active_gtt_id}) अपडेट हो गया: SL ₹{clean_sl} | Target ₹{clean_tp} ({net_qty} Qty)!",
                }
            return {"ok": False, "status": "GTT_MODIFY_FAILED", "message": f"मौजूदा GTT ({active_gtt_id}) अपडेट नहीं हो सका: {mod_res.get('message', '')}"}

        # 3B) Cancel any old pending SELL orders first to prevent duplicate exits
        for old_sid in pending_sell_ids:
            c_ok, c_st = self.verify_order_cancelled(old_sid, segment=seg_api, timeout_sec=4.0)
            if not c_ok:
                return {"ok": False, "status": "OLD_SELL_CANCEL_FAILED", "message": f"पुराना Pending SELL ऑर्डर ({old_sid}) कैंसल नहीं हो सका ({c_st}) — डुप्लिकेट ऑर्डर से बचने के लिए रोका गया।"}

        # 3C) Try placing protective OCO Smart Order on INDstocks first
        smart_payload = {
            "txn_type": "SELL",
            "exchange": "NSE",
            "segment": seg_api,
            "product": broker_product,
            "order_type": "LIMIT",
            "validity": "DAY",
            "security_id": sec_id,
            "qty": net_qty,
            "limit_price": clean_tp,
            "sl_trigger_price": clean_sl,
            "sl_limit_price": sl_limit,
            "tgt_trigger_price": clean_tp,
            "tgt_limit_price": tp_limit,
            "algo_id": "99999",
            "remarks": f"qp24-sltp-{sym}"[:100],
        }
        try:
            s_res = requests.post(f"{self.base_url}/smart/order", json=smart_payload, headers=self.headers, timeout=10)
            if self._handle_auth_status(s_res.status_code, s_res.text):
                return {"ok": False, "status": "TOKEN_EXPIRED", "message": self.last_api_error}
            s_json = s_res.json() if s_res.text else {}
            if s_res.status_code == 200 and s_json.get("status") == "success":
                s_data = s_json.get("data") or {}
                oid = ""
                if isinstance(s_data.get("order_data"), list) and s_data["order_data"]:
                    oid = str(s_data["order_data"][0].get("order_id") or "")
                else:
                    oid = str(s_data.get("order_id") or "")
                return {
                    "ok": True,
                    "status": "GTT_CREATED",
                    "order_id": oid,
                    "sl_order_id": oid,
                    "target_order_id": oid,
                    "sl_price": clean_sl,
                    "target_price": clean_tp,
                    "qty": net_qty,
                    "product": broker_product,
                    "message": f"✅ {sym} पर GTT OCO (SL ₹{clean_sl} + Target ₹{clean_tp}) सफलतापूर्वक लग गया ({oid})!",
                }
        except Exception:
            pass

        # 3D) Fallback: Place explicit STOP_LOSS_LIMIT SELL (first — capital protection priority!) + LIMIT Target SELL
        sl_payload = {
            "txn_type": "SELL",
            "exchange": "NSE",
            "segment": seg_api,
            "product": broker_product,
            "order_type": "STOP_LOSS_LIMIT",
            "validity": "DAY",
            "security_id": sec_id,
            "qty": net_qty,
            "trigger_price": clean_sl,
            "limit_price": sl_limit,
            "is_amo": False,
            "algo_id": "99999",
            "remarks": f"qp24-sl-{sym}"[:100],
        }
        sl_oid = ""
        sl_err = ""
        try:
            r_sl = requests.post(f"{self.base_url}/order", json=sl_payload, headers=self.headers, timeout=10)
            if self._handle_auth_status(r_sl.status_code, r_sl.text):
                return {"ok": False, "status": "TOKEN_EXPIRED", "message": self.last_api_error}
            j_sl = r_sl.json() if r_sl.text else {}
            if r_sl.status_code == 200 and j_sl.get("status") == "success":
                sl_oid = str((j_sl.get("data") or {}).get("order_id") or "")
            else:
                sl_err = j_sl.get("message") or f"HTTP {r_sl.status_code}"
        except Exception as exc:
            sl_err = str(exc)

        if not sl_oid:
            return {"ok": False, "status": "SL_ORDER_FAILED", "message": f"INDstocks पर SL ऑर्डर नहीं लग सका: {sl_err}"}

        tp_payload = {
            "txn_type": "SELL",
            "exchange": "NSE",
            "segment": seg_api,
            "product": broker_product,
            "order_type": "LIMIT",
            "validity": "DAY",
            "security_id": sec_id,
            "qty": net_qty,
            "limit_price": clean_tp,
            "is_amo": False,
            "algo_id": "99999",
            "remarks": f"qp24-tp-{sym}"[:100],
        }
        tp_oid = ""
        tp_err = ""
        try:
            r_tp = requests.post(f"{self.base_url}/order", json=tp_payload, headers=self.headers, timeout=10)
            j_tp = r_tp.json() if r_tp.text else {}
            if r_tp.status_code == 200 and j_tp.get("status") == "success":
                tp_oid = str((j_tp.get("data") or {}).get("order_id") or "")
            else:
                tp_err = j_tp.get("message") or f"HTTP {r_tp.status_code}"
        except Exception as exc:
            tp_err = str(exc)

        if tp_oid:
            return {
                "ok": True,
                "status": "SL_AND_TARGET_PLACED",
                "sl_order_id": sl_oid,
                "target_order_id": tp_oid,
                "sl_price": clean_sl,
                "target_price": clean_tp,
                "qty": net_qty,
                "product": broker_product,
                "message": f"✅ {sym} पर SL (₹{clean_sl} • {sl_oid}) और Target (₹{clean_tp} • {tp_oid}) दोनों INDmoney में लग गए!",
            }
        return {
            "ok": True,
            "status": "SL_ONLY_PLACED",
            "sl_order_id": sl_oid,
            "target_order_id": "",
            "sl_price": clean_sl,
            "target_price": clean_tp,
            "qty": net_qty,
            "product": broker_product,
            "message": f"✅ {sym} पर SL (₹{clean_sl} • {sl_oid}) लग गया! (Target अलग से नहीं लगा: {tp_err} — मार्जिन/ब्रोकर नियम के कारण एक बार में एक SELL लेग अनुमति हो सकती है।)",
        }

    def check_position_closed(self, strike: str, paper_mode: bool = True) -> bool:
        if paper_mode:
            return False
        return False
