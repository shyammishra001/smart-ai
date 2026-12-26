import csv
import io
import json
import os
import threading
import time
from pathlib import Path

import requests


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

        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._inst_lock = threading.Lock()
        self.equity_map: dict[str, dict] = {}   # SYMBOL -> {security_id, scrip_code, tick_size, upper_limit, lower_limit, sector}
        self.fno_meta: dict[str, dict] = {}     # SYMBOL -> {lot_size, freeze_qty, tick_size}
        self.instruments_loaded_at: float = 0.0
        self._load_cached_instruments()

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
        Downloads official INDstocks CSV scrip master once per 12 hours:
        - GET /market/instruments?source=equity -> exact NSE SECURITY_ID, TICK_SIZE (paise/100), UPPER/LOWER_LIMIT, SECTOR
        - GET /market/instruments?source=fno -> exact NSE F&O LOT_UNITS, FREEZE_QTY, TICK_SIZE
        """
        if not self.token or self.expired:
            return False
        if not force and self.equity_map and (time.time() - self.instruments_loaded_at) < 43200:
            return True

        with self._inst_lock:
            if not force and self.equity_map and (time.time() - self.instruments_loaded_at) < 43200:
                return True
            eq_map: dict[str, dict] = {}
            fno_map: dict[str, dict] = {}
            ok_any = False

            # 1) Equity master CSV
            try:
                res = requests.get(
                    f"{self.base_url}/market/instruments",
                    params={"source": "equity"},
                    headers={"Authorization": self.token},
                    timeout=20,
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
                        sym = (row.get("SYMBOL_NAME") or row.get("TRADING_SYMBOL") or "").strip().upper()
                        if sym.endswith("-EQ"):
                            sym = sym[:-3]
                        sec_id = (row.get("SECURITY_ID") or "").strip()
                        if not (sym and sec_id):
                            continue
                        # Prefer EQ series over BE/BZ if duplicate
                        if sym in eq_map and series != "EQ":
                            continue
                        try:
                            tick_paise = float(row.get("TICK_SIZE") or 5)
                            tick_rs = round(tick_paise / 100.0, 2) if tick_paise >= 1 else round(tick_paise, 2)
                            if tick_rs <= 0:
                                tick_rs = 0.05
                        except Exception:
                            tick_rs = 0.05
                        eq_map[sym] = {
                            "security_id": sec_id,
                            "scrip_code": f"NSE_{sec_id}",
                            "tick_size": tick_rs,
                            "isin": (row.get("ISIN") or "").strip(),
                            "sector": (row.get("SECTOR") or "").strip(),
                        }
                    if eq_map:
                        ok_any = True
            except Exception:
                pass

            # 2) F&O master CSV (exact LOT_UNITS & FREEZE_QTY per underlying)
            try:
                res = requests.get(
                    f"{self.base_url}/market/instruments",
                    params={"source": "fno"},
                    headers={"Authorization": self.token},
                    timeout=25,
                )
                if res.status_code == 200 and "," in res.text:
                    reader = csv.DictReader(io.StringIO(res.text))
                    for row in reader:
                        exch = (row.get("EXCH") or "").strip().upper()
                        if exch != "NSE":
                            continue
                        sym = (row.get("SYMBOL_NAME") or "").strip().upper()
                        if not sym or sym in fno_map:
                            continue
                        try:
                            lot_u = int(float(row.get("LOT_UNITS") or 0))
                        except Exception:
                            lot_u = 0
                        if lot_u <= 0:
                            continue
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
            except Exception:
                pass

            if ok_any:
                self.equity_map = eq_map
                if fno_map:
                    self.fno_meta = fno_map
                self.instruments_loaded_at = time.time()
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
            return ok_any

    def get_equity_info(self, symbol: str) -> dict | None:
        return self.equity_map.get((symbol or "").strip().upper())

    def get_scrip_code(self, symbol: str) -> str:
        info = self.get_equity_info(symbol)
        return info["scrip_code"] if info else ""

    def get_lot_size(self, symbol: str, default: int = 50) -> int:
        meta = self.fno_meta.get((symbol or "").strip().upper())
        if meta and int(meta.get("lot_size") or 0) > 0:
            return int(meta["lot_size"])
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
                res = requests.get(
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

    def get_quotes_ltp(self, scrip_codes: list[str]) -> dict[str, float]:
        if not (self.token and scrip_codes and not self.expired):
            return {}
        out: dict[str, float] = {}
        for i in range(0, len(scrip_codes), 500):
            batch = [c for c in scrip_codes[i : i + 500] if c]
            if not batch:
                continue
            try:
                res = requests.get(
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
        try:
            res = requests.get(
                f"{self.base_url}/market/instruments/expiries",
                params={"underlying": underlying.upper(), "segment": segment},
                headers=self.headers,
                timeout=8,
            )
            if self._handle_auth_status(res.status_code, res.text):
                return []
            if res.status_code == 200:
                data = (res.json() or {}).get("data")
                if isinstance(data, list):
                    return [str(d) for d in data if d]
        except Exception:
            pass
        return []

    def get_option_chain(self, symbol: str, expiry: str = "", strike_count: int = 8) -> dict | None:
        if not (self.token and not self.expired):
            return None
        eq_info = self.get_equity_info(symbol)
        if not eq_info:
            return None
        if not expiry:
            exps = self.get_expiries(symbol, "DERIVATIVE")
            if not exps:
                return None
            expiry = exps[0]
        try:
            res = requests.get(
                f"{self.base_url}/market/option-chain",
                params={
                    "exchange": "NSE",
                    "segment": "EQUITY",
                    "underlying-scrip": eq_info["security_id"],
                    "expiry": expiry,
                    "strike_count": max(1, min(50, int(strike_count))),
                },
                headers=self.headers,
                timeout=8,
            )
            if self._handle_auth_status(res.status_code, res.text):
                return None
            if res.status_code == 200:
                return (res.json() or {}).get("data")
        except Exception:
            pass
        return None

    def pick_best_option_contract(self, symbol: str, side: str = "CE", min_delta: float = 0.30) -> dict | None:
        """
        Uses INDstocks official Option Chain with Greeks to pick the REAL live option strike
        with |delta| >= 0.30 (preferring sweet-spot 0.40-0.55 delta) and real live LTP & OI!
        """
        chain = self.get_option_chain(symbol, strike_count=8)
        if not chain or not isinstance(chain.get("strikes"), dict):
            return None

        leg_key = "ce" if side.upper() == "CE" else "pe"
        candidates = []
        for strike_str, pair in (chain.get("strikes") or {}).items():
            leg = (pair or {}).get(leg_key)
            if not isinstance(leg, dict):
                continue
            lp = float(leg.get("last_price") or 0)
            if lp <= 0:
                continue
            greeks = leg.get("greeks") or {}
            delta_abs = abs(float(greeks.get("delta") or 0))
            if delta_abs < min_delta:
                continue
            oi = int(leg.get("oi") or 0)
            prev_oi = int(leg.get("previous_oi") or 0)
            vol = int(leg.get("volume") or 0)
            # Rank closest to 0.45 delta with preference for liquid strikes
            delta_dist = abs(delta_abs - 0.45)
            candidates.append((delta_dist, -vol, -oi, strike_str, leg, delta_abs, oi - prev_oi))

        if not candidates:
            return None
        candidates.sort(key=lambda x: (x[0], x[1], x[2]))
        _, _, _, strike_str, leg, delta_abs, oi_chg = candidates[0]
        sec_id = str(leg.get("security_id") or "")
        return {
            "security_id": sec_id,
            "scrip_code": f"NFO_{sec_id}" if sec_id else "",
            "trading_symbol": str(leg.get("trading_symbol") or f"{symbol} {strike_str} {side.upper()}"),
            "strike_price": float(strike_str),
            "expiry": str(chain.get("expiry") or ""),
            "last_price": float(leg.get("last_price") or 0),
            "delta": round(delta_abs, 2),
            "iv": round(float(leg.get("iv") or 0), 2),
            "oi": int(leg.get("oi") or 0),
            "oi_change": int(oi_chg),
            "volume": int(leg.get("volume") or 0),
            "lot_size": self.get_lot_size(symbol, default=50),
            "tick_size": 0.05,
        }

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
            res = requests.get(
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

    def place_order(
        self,
        symbol: str,
        strike: str,
        qty: int,
        side: str = "BUY",
        paper_mode: bool = True,
        security_id: str = "",
        segment: str = "EQUITY",
        product: str = "INTRADAY",
        limit_price: float | None = None,
        sl_price: float | None = None,
        target_price: float | None = None,
        remarks: str = "quantpulse-v18",
    ) -> dict:
        if paper_mode:
            return {"status": "PAPER_EXECUTED", "symbol": symbol, "strike": strike, "qty": qty, "side": side}

        if not security_id:
            eq = self.get_equity_info(symbol)
            security_id = eq["security_id"] if eq else ""
        if not security_id:
            return {"status": "ERROR", "message": f"INDstocks security_id नहीं मिला ({symbol})।"}

        seg_api = "DERIVATIVE" if segment.upper() in ("FO", "DERIVATIVE") else "EQUITY"
        prod_api = "MARGIN" if seg_api == "DERIVATIVE" and product.upper() == "CNC" else product.upper()

        # Use Smart Order (GTT) automatically when both SL and Target are provided!
        use_smart = bool(sl_price and target_price and sl_price > 0 and target_price > 0)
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
                "remarks": (remarks or "quantpulse-v18")[:100],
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
                "remarks": (remarks or "quantpulse-v18")[:100],
            }
            if limit_price and limit_price > 0:
                payload["limit_price"] = round(float(limit_price), 2)
            endpoint = f"{self.base_url}/order"

        try:
            res = requests.post(endpoint, json=payload, headers=self.headers, timeout=10)
            if self._handle_auth_status(res.status_code, res.text):
                return {"status": "TOKEN_EXPIRED", "message": self.last_api_error}
            resp_json = res.json() if res.text else {}
            if res.status_code == 200 and resp_json.get("status") == "success":
                return {"status": "LIVE_ORDER_SENT", "response": resp_json}
            return {"status": "ERROR", "message": resp_json.get("message") or f"HTTP {res.status_code}: {res.text[:120]}"}
        except Exception as exc:
            return {"status": "ERROR", "message": str(exc)}

    def check_position_closed(self, strike: str, paper_mode: bool = True) -> bool:
        if paper_mode:
            return False
        return False
