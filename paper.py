import base64
import gzip
import io
import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")
GITHUB_API = "https://api.github.com"

_SYNC_LOCK = threading.Lock()

SIGNAL_COLUMNS = [
    "signal_id",
    "created_at",
    "symbol",
    "direction",
    "score",
    "est_accuracy",
    "learned_adj",
    "spot",
    "option_symbol",
    "option_type",
    "strike",
    "expiry",
    "security_id",
    "entry",
    "stoploss",
    "target1",
    "target2",
    "quantity",
    "max_loss",
    "target1_profit",
    "risk_reward",
    "delta",
    "iv",
    "factors",
    "reasons",
    "status",
    "live_ltp",
    "exit_price",
    "exit_reason",
    "pnl",
    "pnl_pct",
    "updated_at",
]

TRADE_COLUMNS = [
    "trade_id",
    "created_at",
    "symbol",
    "direction",
    "option_symbol",
    "option_type",
    "strike",
    "expiry",
    "security_id",
    "entry",
    "stoploss",
    "target1",
    "target2",
    "quantity",
    "max_loss",
    "risk_reward",
    "status",
    "live_ltp",
    "exit_price",
    "exit_reason",
    "pnl",
    "pnl_pct",
    "updated_at",
]

NUMERIC_COLUMNS = {
    "score",
    "est_accuracy",
    "learned_adj",
    "spot",
    "strike",
    "entry",
    "stoploss",
    "target1",
    "target2",
    "quantity",
    "max_loss",
    "target1_profit",
    "risk_reward",
    "delta",
    "iv",
    "live_ltp",
    "exit_price",
    "pnl",
    "pnl_pct",
}

TEXT_COLUMNS = {
    "signal_id",
    "trade_id",
    "created_at",
    "symbol",
    "direction",
    "option_symbol",
    "option_type",
    "expiry",
    "security_id",
    "factors",
    "reasons",
    "status",
    "exit_reason",
    "updated_at",
}


def _now_ist() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def _today_ist() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def _safe_float(val, default=0.0) -> float:
    try:
        if val is None or pd.isna(val) or str(val).strip() == "":
            return float(default)
        return float(val)
    except Exception:
        return float(default)


def _enforce_dtypes(df: pd.DataFrame, columns) -> pd.DataFrame:
    df = df.copy()
    for col in columns:
        if col not in df.columns:
            df[col] = np.nan if col in NUMERIC_COLUMNS else ""
        if col in NUMERIC_COLUMNS:
            df[col] = pd.to_numeric(df[col], errors="coerce").astype("float64")
        elif col in TEXT_COLUMNS:
            df[col] = df[col].astype("object")
            df[col] = df[col].where(pd.notna(df[col]), "").astype(str).astype("object")
    return df[columns]


def _empty_df(columns) -> pd.DataFrame:
    return _enforce_dtypes(pd.DataFrame(columns=columns), columns)


def _normalize_df(df: pd.DataFrame, columns) -> pd.DataFrame:
    if df is None or df.empty:
        return _empty_df(columns)
    return _enforce_dtypes(df, columns)


class GitHubCSVStore:
    """Persistent GitHub + local storage for CSV logs, incremental caches, and learning model."""

    def __init__(
        self,
        github_token: str = "",
        github_repo: str = "",
        branch: str = "main",
        signals_path: str = "data/signals_log.csv",
        trades_path: str = "data/paper_trades.csv",
        universe_path: str = "data/universe_cache.csv",
        candles_path: str = "data/candles_cache.csv.gz",
        last_scan_path: str = "data/last_scan.json",
        model_path: str = "data/learning_model.json",
        timeout: int = 25,
    ):
        self.github_token = (github_token or os.getenv("GITHUB_TOKEN", "")).strip()
        self.github_repo = (github_repo or os.getenv("GITHUB_REPO", "")).strip()
        self.branch = (branch or os.getenv("GITHUB_BRANCH", "main")).strip() or "main"
        self.signals_path = signals_path
        self.trades_path = trades_path
        self.universe_path = universe_path
        self.candles_path = candles_path
        self.last_scan_path = last_scan_path
        self.model_path = model_path
        self.timeout = timeout

    @property
    def github_enabled(self) -> bool:
        return bool(self.github_token and self.github_repo and "/" in self.github_repo)

    def _headers(self):
        return {
            "Authorization": f"Bearer {self.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _contents_url(self, file_path: str) -> str:
        return f"{GITHUB_API}/repos/{self.github_repo}/contents/{file_path.lstrip('/')}"

    def _get_github_raw(self, file_path: str):
        if not self.github_enabled:
            return None, None, None
        try:
            resp = requests.get(
                self._contents_url(file_path),
                headers=self._headers(),
                params={"ref": self.branch},
                timeout=self.timeout,
            )
            if resp.status_code == 404:
                return None, None, None
            if not resp.ok:
                return None, None, f"GitHub read error {resp.status_code}"
            payload = resp.json()
            sha = payload.get("sha")
            encoded = payload.get("content", "")
            if encoded:
                raw_bytes = base64.b64decode(encoded)
            elif payload.get("download_url"):
                dl = requests.get(
                    payload["download_url"],
                    headers=self._headers(),
                    timeout=self.timeout,
                )
                raw_bytes = dl.content if dl.ok else b""
            else:
                raw_bytes = b""
            return raw_bytes, sha, None
        except Exception as exc:
            return None, None, f"GitHub read failed: {exc}"

    def _put_github_raw(self, file_path: str, raw_bytes: bytes, commit_message: str):
        if not self.github_enabled:
            return True, "Local mode"

        with _SYNC_LOCK:
            _, sha, err = self._get_github_raw(file_path)
            if err:
                return False, err

            payload = {
                "message": commit_message,
                "content": base64.b64encode(raw_bytes).decode("ascii"),
                "branch": self.branch,
            }
            if sha:
                payload["sha"] = sha

            try:
                resp = requests.put(
                    self._contents_url(file_path),
                    headers=self._headers(),
                    json=payload,
                    timeout=self.timeout,
                )
                if resp.ok:
                    return True, f"GitHub synced ({file_path})"
                return False, f"GitHub push error {resp.status_code}: {resp.text[:160]}"
            except Exception as exc:
                return False, f"GitHub push failed: {exc}"

    def _read_local_bytes(self, file_path: str):
        p = Path(file_path)
        if not p.exists():
            return None
        try:
            return p.read_bytes()
        except Exception:
            return None

    def _write_local_bytes(self, file_path: str, raw_bytes: bytes):
        p = Path(file_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(raw_bytes)

    # ---- CSV Helpers ----
    def read_csv(self, file_path: str, columns):
        if self.github_enabled:
            raw, _, err = self._get_github_raw(file_path)
            if err is None and raw:
                try:
                    df = _normalize_df(pd.read_csv(io.BytesIO(raw)), columns)
                    self._write_local_bytes(file_path, raw)
                    return df, "GitHub CSV synced"
                except Exception:
                    pass
            elif err:
                local_raw = self._read_local_bytes(file_path)
                if local_raw:
                    return _normalize_df(pd.read_csv(io.BytesIO(local_raw)), columns), err
                return _empty_df(columns), err

        local_raw = self._read_local_bytes(file_path)
        if local_raw:
            try:
                return _normalize_df(pd.read_csv(io.BytesIO(local_raw)), columns), "Local cache loaded"
            except Exception:
                pass
        return _empty_df(columns), "Ready"

    def write_csv(self, file_path: str, df: pd.DataFrame, columns, commit_message: str):
        df = _normalize_df(df, columns)
        csv_bytes = df.to_csv(index=False).encode("utf-8")
        self._write_local_bytes(file_path, csv_bytes)
        if not self.github_enabled:
            return True, f"Local saved ({file_path})"
        return self._put_github_raw(file_path, csv_bytes, commit_message)

    # ---- JSON Helpers (Learning Model & Last Scan) ----
    def load_json(self, file_path: str, default_value):
        if self.github_enabled:
            raw, _, err = self._get_github_raw(file_path)
            if err is None and raw:
                try:
                    data = json.loads(raw.decode("utf-8"))
                    self._write_local_bytes(file_path, raw)
                    return data
                except Exception:
                    pass
        local_raw = self._read_local_bytes(file_path)
        if local_raw:
            try:
                return json.loads(local_raw.decode("utf-8"))
            except Exception:
                pass
        return default_value

    def save_json(self, file_path: str, data, commit_message: str):
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self._write_local_bytes(file_path, raw)
        if not self.github_enabled:
            return True, "Local saved"
        return self._put_github_raw(file_path, raw, commit_message)

    # ---- Universe Daily Cache ----
    def load_universe_cache(self):
        """Returns cached F&O universe if it was saved today (IST), else empty DataFrame."""
        cols = ["symbol", "equity_security_id", "scrip_code", "cached_date"]
        local_raw = self._read_local_bytes(self.universe_path)
        if local_raw:
            try:
                df = pd.read_csv(io.BytesIO(local_raw))
                if not df.empty and "cached_date" in df.columns and str(df["cached_date"].iloc[0]) == _today_ist():
                    return df[["symbol", "equity_security_id", "scrip_code"]].astype(str)
            except Exception:
                pass

        if self.github_enabled:
            raw, _, err = self._get_github_raw(self.universe_path)
            if err is None and raw:
                try:
                    df = pd.read_csv(io.BytesIO(raw))
                    self._write_local_bytes(self.universe_path, raw)
                    if not df.empty and "cached_date" in df.columns and str(df["cached_date"].iloc[0]) == _today_ist():
                        return df[["symbol", "equity_security_id", "scrip_code"]].astype(str)
                except Exception:
                    pass
        return pd.DataFrame()

    def save_universe_cache(self, universe_df: pd.DataFrame):
        if universe_df is None or universe_df.empty:
            return True, "Empty"
        df = universe_df[["symbol", "equity_security_id", "scrip_code"]].copy()
        df["cached_date"] = _today_ist()
        raw = df.to_csv(index=False).encode("utf-8")
        self._write_local_bytes(self.universe_path, raw)
        if not self.github_enabled:
            return True, "Local universe cached"
        return self._put_github_raw(self.universe_path, raw, f"Cache F&O universe ({_today_ist()})")

    # ---- Incremental Candle Cache (Gzipped CSV) ----
    def load_candles_cache(self) -> dict:
        """Loads cached historical candles as {symbol: DataFrame}."""
        raw = self._read_local_bytes(self.candles_path)
        if raw is None and self.github_enabled:
            gh_raw, _, err = self._get_github_raw(self.candles_path)
            if err is None and gh_raw:
                raw = gh_raw
                self._write_local_bytes(self.candles_path, raw)

        if not raw:
            return {}

        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb") as gz:
                df = pd.read_csv(gz)
            if df.empty or "symbol" not in df.columns:
                return {}
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            cache = {}
            for sym, grp in df.groupby("symbol", sort=False):
                cache[str(sym)] = (
                    grp[["timestamp", "open", "high", "low", "close", "volume"]]
                    .sort_values("timestamp")
                    .reset_index(drop=True)
                )
            return cache
        except Exception:
            return {}

    def save_candles_cache(self, candles_map: dict, max_bars_per_stock: int = 120):
        """Compresses and persists recent candles per stock so next scan fetches only new bars."""
        if not candles_map:
            return True, "No candles"

        frames = []
        for sym, df in candles_map.items():
            if df is None or df.empty:
                continue
            sub = (
                df[["timestamp", "open", "high", "low", "close", "volume"]]
                .drop_duplicates(subset=["timestamp"])
                .sort_values("timestamp")
                .tail(max_bars_per_stock)
                .copy()
            )
            sub["symbol"] = str(sym)
            for col in ("open", "high", "low", "close"):
                sub[col] = pd.to_numeric(sub[col], errors="coerce").round(2)
            sub["volume"] = pd.to_numeric(sub["volume"], errors="coerce").fillna(0).astype("int64")
            frames.append(sub[["symbol", "timestamp", "open", "high", "low", "close", "volume"]])

        if not frames:
            return True, "Empty"

        combined = pd.concat(frames, ignore_index=True)
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6) as gz:
            gz.write(combined.to_csv(index=False).encode("utf-8"))
        gz_bytes = buf.getvalue()

        self._write_local_bytes(self.candles_path, gz_bytes)
        if not self.github_enabled:
            return True, "Local candles cached"
        return self._put_github_raw(
            self.candles_path,
            gz_bytes,
            f"Update incremental candle cache ({_now_ist()})",
        )

    # ---- Last Scan Persistence ----
    def load_last_scan(self):
        return self.load_json(self.last_scan_path, {"scanned_at": "", "recommendations": []})

    def save_last_scan(self, recommendations: list):
        payload = {
            "scanned_at": _now_ist(),
            "recommendations": recommendations,
        }
        return self.save_json(
            self.last_scan_path,
            payload,
            f"Save latest scan snapshot ({payload['scanned_at']})",
        )

    # ---- Learning Model Persistence ----
    def load_learning_model(self):
        from learning import default_model
        return self.load_json(self.model_path, default_model())

    def save_learning_model(self, model: dict):
        return self.save_json(
            self.model_path,
            model,
            f"Auto-learn update ({model.get('samples_learned', 0)} samples, WR {model.get('overall_win_rate', 50)}%)",
        )

    # ---- Signals & Paper Trades ----
    def load_signals(self):
        return self.read_csv(self.signals_path, SIGNAL_COLUMNS)

    def save_signals_batch(self, signals):
        if not signals:
            return True, "No signals to store."

        df, _ = self.load_signals()
        now = _now_ist()
        new_rows = []

        for s in signals:
            reasons = s.get("reasons", [])
            reasons_text = " | ".join(reasons) if isinstance(reasons, list) else str(reasons)
            factors = s.get("factors", [])
            factors_text = " | ".join(factors) if isinstance(factors, list) else str(factors)
            entry = round(_safe_float(s.get("entry"), 0.0), 2)
            new_rows.append({
                "signal_id": f"SIG-{datetime.now(IST).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}",
                "created_at": now,
                "symbol": str(s.get("symbol", "")),
                "direction": str(s.get("direction", "")),
                "score": _safe_float(s.get("score"), 0.0),
                "est_accuracy": _safe_float(s.get("est_accuracy"), 50.0),
                "learned_adj": _safe_float(s.get("learned_adj"), 0.0),
                "spot": round(_safe_float(s.get("spot"), 0.0), 2),
                "option_symbol": str(s.get("trading_symbol", "")),
                "option_type": str(s.get("option_type", "")),
                "strike": _safe_float(s.get("strike"), np.nan),
                "expiry": str(s.get("expiry", "")),
                "security_id": str(s.get("security_id") or ""),
                "entry": entry,
                "stoploss": round(_safe_float(s.get("stoploss"), 0.0), 2),
                "target1": round(_safe_float(s.get("target1"), 0.0), 2),
                "target2": round(_safe_float(s.get("target2"), 0.0), 2),
                "quantity": int(_safe_float(s.get("quantity"), 0.0)),
                "max_loss": round(_safe_float(s.get("max_loss"), 0.0), 2),
                "target1_profit": round(_safe_float(s.get("target1_profit"), 0.0), 2),
                "risk_reward": round(_safe_float(s.get("risk_reward"), 0.0), 2),
                "delta": _safe_float(s.get("delta"), np.nan),
                "iv": _safe_float(s.get("iv"), np.nan),
                "factors": factors_text,
                "reasons": reasons_text,
                "status": "OPEN",
                "live_ltp": entry,
                "exit_price": np.nan,
                "exit_reason": "",
                "pnl": 0.0,
                "pnl_pct": 0.0,
                "updated_at": now,
            })

        new_df = _normalize_df(pd.DataFrame(new_rows), SIGNAL_COLUMNS)
        combined = pd.concat([new_df, df], ignore_index=True) if not df.empty else new_df
        return self.write_csv(
            self.signals_path,
            combined,
            SIGNAL_COLUMNS,
            commit_message=f"Add {len(new_rows)} live F&O signals ({now})",
        )

    def save_signals_df(self, df: pd.DataFrame, message: str = "Update signals live LTP & P&L"):
        return self.write_csv(self.signals_path, df, SIGNAL_COLUMNS, commit_message=message)

    def load_trades(self):
        return self.read_csv(self.trades_path, TRADE_COLUMNS)

    def save_trade(self, trade):
        df, _ = self.load_trades()
        now = _now_ist()
        entry = round(_safe_float(trade.get("entry"), 0.0), 2)
        new_row = _normalize_df(pd.DataFrame([{
            "trade_id": f"TRD-{datetime.now(IST).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}",
            "created_at": now,
            "symbol": str(trade.get("symbol", "")),
            "direction": str(trade.get("direction", "")),
            "option_symbol": str(trade.get("trading_symbol", "")),
            "option_type": str(trade.get("option_type", "")),
            "strike": _safe_float(trade.get("strike"), np.nan),
            "expiry": str(trade.get("expiry", "")),
            "security_id": str(trade.get("security_id") or ""),
            "entry": entry,
            "stoploss": round(_safe_float(trade.get("stoploss"), 0.0), 2),
            "target1": round(_safe_float(trade.get("target1"), 0.0), 2),
            "target2": round(_safe_float(trade.get("target2"), 0.0), 2),
            "quantity": int(_safe_float(trade.get("quantity"), 0.0)),
            "max_loss": round(_safe_float(trade.get("max_loss"), 0.0), 2),
            "risk_reward": round(_safe_float(trade.get("risk_reward"), 0.0), 2),
            "status": "OPEN",
            "live_ltp": entry,
            "exit_price": np.nan,
            "exit_reason": "",
            "pnl": 0.0,
            "pnl_pct": 0.0,
            "updated_at": now,
        }]), TRADE_COLUMNS)

        combined = pd.concat([new_row, df], ignore_index=True) if not df.empty else new_row
        return self.write_csv(
            self.trades_path,
            combined,
            TRADE_COLUMNS,
            commit_message=f"Save paper trade {trade.get('symbol', '')} ({now})",
        )

    def save_trades_df(self, df: pd.DataFrame, message: str = "Update paper trades P&L"):
        return self.write_csv(self.trades_path, df, TRADE_COLUMNS, commit_message=message)


def refresh_live_pnl(api, df: pd.DataFrame):
    if df is None or df.empty:
        return df, 0

    cols = SIGNAL_COLUMNS if "signal_id" in df.columns else TRADE_COLUMNS
    updated_df = _normalize_df(df, cols)
    open_mask = updated_df["status"].astype(str).str.upper().isin(["OPEN", "OPEN_PAPER"])
    open_rows = updated_df[open_mask]

    if open_rows.empty:
        return updated_df, 0

    sec_ids = [
        str(x).strip().split(".")[0]
        for x in open_rows["security_id"].dropna().unique()
        if str(x).strip() and str(x).strip().lower() != "nan"
    ]
    if not sec_ids:
        return updated_df, 0

    scrip_codes = []
    for sid in sec_ids:
        scrip_codes.append(f"NFO_{sid}")
        scrip_codes.append(f"NSE_{sid}")

    quotes = api.quotes_full(scrip_codes)
    now = _now_ist()
    updated_count = 0

    for idx in open_rows.index:
        raw_sid = str(updated_df.at[idx, "security_id"]).strip().split(".")[0]
        if not raw_sid or raw_sid.lower() == "nan":
            continue

        quote = quotes.get(f"NFO_{raw_sid}") or quotes.get(f"NSE_{raw_sid}") or {}
        ltp = _safe_float(
            quote.get("last_price")
            or quote.get("ltp")
            or quote.get("live_price"),
            0.0,
        )
        if ltp <= 0:
            continue

        entry = _safe_float(updated_df.at[idx, "entry"], 0.0)
        sl = _safe_float(updated_df.at[idx, "stoploss"], 0.0)
        tp1 = _safe_float(updated_df.at[idx, "target1"], 0.0)
        tp2 = _safe_float(updated_df.at[idx, "target2"], 0.0)
        qty = _safe_float(updated_df.at[idx, "quantity"], 0.0)

        pnl = round((ltp - entry) * qty, 2)
        pnl_pct = round(((ltp - entry) / entry) * 100, 2) if entry > 0 else 0.0

        updated_df.at[idx, "live_ltp"] = round(ltp, 2)
        updated_df.at[idx, "pnl"] = pnl
        updated_df.at[idx, "pnl_pct"] = pnl_pct
        updated_df.at[idx, "updated_at"] = now

        if sl > 0 and ltp <= sl:
            updated_df.at[idx, "status"] = "SL_HIT"
            updated_df.at[idx, "exit_price"] = round(ltp, 2)
            updated_df.at[idx, "exit_reason"] = "SL_HIT"
        elif tp2 > 0 and ltp >= tp2:
            updated_df.at[idx, "status"] = "TP2_HIT"
            updated_df.at[idx, "exit_price"] = round(ltp, 2)
            updated_df.at[idx, "exit_reason"] = "TP2_HIT"
        elif tp1 > 0 and ltp >= tp1:
            updated_df.at[idx, "status"] = "TP1_HIT"
            updated_df.at[idx, "exit_price"] = round(ltp, 2)
            updated_df.at[idx, "exit_reason"] = "TP1_HIT"

        updated_count += 1

    return updated_df, updated_count


def close_record_manually(df: pd.DataFrame, id_col: str, record_id: str, exit_price: float, exit_reason: str):
    cols = SIGNAL_COLUMNS if id_col == "signal_id" else TRADE_COLUMNS
    updated_df = _normalize_df(df, cols)
    mask = updated_df[id_col].astype(str) == str(record_id)
    if not mask.any():
        return updated_df, False

    idx = updated_df[mask].index[0]
    entry = _safe_float(updated_df.at[idx, "entry"], 0.0)
    qty = _safe_float(updated_df.at[idx, "quantity"], 0.0)
    exit_val = round(float(exit_price), 2)

    pnl = round((exit_val - entry) * qty, 2)
    pnl_pct = round(((exit_val - entry) / entry) * 100, 2) if entry > 0 else 0.0

    updated_df.at[idx, "live_ltp"] = exit_val
    updated_df.at[idx, "exit_price"] = exit_val
    updated_df.at[idx, "exit_reason"] = str(exit_reason)
    updated_df.at[idx, "status"] = str(exit_reason)
    updated_df.at[idx, "pnl"] = pnl
    updated_df.at[idx, "pnl_pct"] = pnl_pct
    updated_df.at[idx, "updated_at"] = _now_ist()
    return updated_df, True


def calculate_pnl_summary(df: pd.DataFrame):
    if df is None or df.empty:
        return {
            "total": 0,
            "open_count": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "total_pnl": 0.0,
            "realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
        }

    pnl_series = pd.to_numeric(df["pnl"], errors="coerce").fillna(0.0)
    status_series = df["status"].astype(str).str.upper()

    open_mask = status_series.isin(["OPEN", "OPEN_PAPER"])
    closed_mask = ~open_mask

    closed_pnl = pnl_series[closed_mask]
    wins = int((closed_pnl > 0).sum())
    losses = int((closed_pnl < 0).sum())
    closed_total = int(closed_mask.sum())
    win_rate = round((wins / closed_total) * 100, 1) if closed_total > 0 else 0.0

    return {
        "total": int(len(df)),
        "open_count": int(open_mask.sum()),
        "wins": wins,
        "losses": losses,
        "win_rate": win_rate,
        "total_pnl": round(float(pnl_series.sum()), 2),
        "realized_pnl": round(float(closed_pnl.sum()), 2),
        "unrealized_pnl": round(float(pnl_series[open_mask].sum()), 2),
    }
