import base64
import io
import os
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")
GITHUB_API = "https://api.github.com"

SIGNAL_COLUMNS = [
    "signal_id",
    "created_at",
    "symbol",
    "direction",
    "score",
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


def _now_ist() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")


def _empty_df(columns) -> pd.DataFrame:
    return pd.DataFrame(columns=columns)


def _normalize_df(df: pd.DataFrame, columns) -> pd.DataFrame:
    if df is None or df.empty:
        return _empty_df(columns)
    for col in columns:
        if col not in df.columns:
            df[col] = ""
    return df[columns].copy()


class GitHubCSVStore:
    """Stores CSV files directly in a GitHub repository with local CSV backup."""

    def __init__(
        self,
        github_token: str = "",
        github_repo: str = "",
        branch: str = "main",
        signals_path: str = "data/signals_log.csv",
        trades_path: str = "data/paper_trades.csv",
        timeout: int = 20,
    ):
        self.github_token = (github_token or os.getenv("GITHUB_TOKEN", "")).strip()
        self.github_repo = (github_repo or os.getenv("GITHUB_REPO", "")).strip()
        self.branch = (branch or os.getenv("GITHUB_BRANCH", "main")).strip() or "main"
        self.signals_path = (signals_path or os.getenv("SIGNALS_CSV_PATH", "data/signals_log.csv")).strip()
        self.trades_path = (trades_path or os.getenv("TRADES_CSV_PATH", "data/paper_trades.csv")).strip()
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
        clean_path = file_path.lstrip("/")
        return f"{GITHUB_API}/repos/{self.github_repo}/contents/{clean_path}"

    def _read_local_csv(self, file_path: str, columns) -> pd.DataFrame:
        p = Path(file_path)
        if not p.exists():
            return _empty_df(columns)
        try:
            df = pd.read_csv(p)
            return _normalize_df(df, columns)
        except Exception:
            return _empty_df(columns)

    def _write_local_csv(self, file_path: str, df: pd.DataFrame):
        p = Path(file_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(p, index=False)

    def _get_github_file(self, file_path: str):
        """Returns (csv_text_or_None, sha_or_None, error_or_None)."""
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
                return None, None, f"GitHub read error {resp.status_code}: {resp.text[:200]}"
            payload = resp.json()
            encoded = payload.get("content", "")
            sha = payload.get("sha")
            csv_text = base64.b64decode(encoded).decode("utf-8") if encoded else ""
            return csv_text, sha, None
        except Exception as exc:
            return None, None, f"GitHub read failed: {exc}"

    def read_csv(self, file_path: str, columns):
        """Reads CSV from GitHub if configured, else falls back to local CSV."""
        if self.github_enabled:
            csv_text, _, err = self._get_github_file(file_path)
            if err is None:
                if csv_text and csv_text.strip():
                    df = pd.read_csv(io.StringIO(csv_text))
                    df = _normalize_df(df, columns)
                    self._write_local_csv(file_path, df)
                    return df, "GitHub CSV loaded"
                local_df = self._read_local_csv(file_path, columns)
                return local_df, "GitHub CSV abhi empty hai"
            return self._read_local_csv(file_path, columns), err

        return self._read_local_csv(file_path, columns), "Local CSV mode"

    def write_csv(self, file_path: str, df: pd.DataFrame, columns, commit_message: str):
        """Writes CSV locally and pushes to GitHub repository if configured."""
        df = _normalize_df(df, columns)
        self._write_local_csv(file_path, df)

        if not self.github_enabled:
            return True, f"Local CSV saved ({file_path}). GitHub token/repo set karein sync ke liye."

        _, sha, err = self._get_github_file(file_path)
        if err:
            return False, f"Local saved, par GitHub sync fail hua: {err}"

        csv_bytes = df.to_csv(index=False).encode("utf-8")
        payload = {
            "message": commit_message,
            "content": base64.b64encode(csv_bytes).decode("ascii"),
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
                return True, f"GitHub CSV synced ({self.github_repo}:{file_path})"
            return False, f"Local saved, par GitHub push error {resp.status_code}: {resp.text[:200]}"
        except Exception as exc:
            return False, f"Local saved, par GitHub push fail hua: {exc}"

    def load_signals(self):
        return self.read_csv(self.signals_path, SIGNAL_COLUMNS)

    def save_signals_batch(self, signals):
        """Automatically saves every scanned signal (Entry, SL, TP1, TP2) into CSV."""
        if not signals:
            return True, "No signals to store."

        df, _ = self.load_signals()
        now = _now_ist()
        new_rows = []

        for s in signals:
            reasons = s.get("reasons", [])
            reasons_text = " | ".join(reasons) if isinstance(reasons, list) else str(reasons)
            entry = round(float(s.get("entry") or 0), 2)
            new_rows.append({
                "signal_id": f"SIG-{datetime.now(IST).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}",
                "created_at": now,
                "symbol": s.get("symbol", ""),
                "direction": s.get("direction", ""),
                "score": s.get("score", 0),
                "spot": round(float(s.get("spot") or 0), 2),
                "option_symbol": s.get("trading_symbol", ""),
                "option_type": s.get("option_type", ""),
                "strike": s.get("strike", ""),
                "expiry": s.get("expiry", ""),
                "security_id": str(s.get("security_id") or ""),
                "entry": entry,
                "stoploss": round(float(s.get("stoploss") or 0), 2),
                "target1": round(float(s.get("target1") or 0), 2),
                "target2": round(float(s.get("target2") or 0), 2),
                "quantity": int(s.get("quantity") or 0),
                "max_loss": round(float(s.get("max_loss") or 0), 2),
                "target1_profit": round(float(s.get("target1_profit") or 0), 2),
                "risk_reward": round(float(s.get("risk_reward") or 0), 2),
                "delta": s.get("delta", ""),
                "iv": s.get("iv", ""),
                "reasons": reasons_text,
                "status": "OPEN",
                "live_ltp": entry,
                "exit_price": "",
                "exit_reason": "",
                "pnl": 0.0,
                "pnl_pct": 0.0,
                "updated_at": now,
            })

        new_df = pd.DataFrame(new_rows, columns=SIGNAL_COLUMNS)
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
        entry = round(float(trade.get("entry") or 0), 2)
        new_row = pd.DataFrame([{
            "trade_id": f"TRD-{datetime.now(IST).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4].upper()}",
            "created_at": now,
            "symbol": trade.get("symbol", ""),
            "direction": trade.get("direction", ""),
            "option_symbol": trade.get("trading_symbol", ""),
            "option_type": trade.get("option_type", ""),
            "strike": trade.get("strike", ""),
            "expiry": trade.get("expiry", ""),
            "security_id": str(trade.get("security_id") or ""),
            "entry": entry,
            "stoploss": round(float(trade.get("stoploss") or 0), 2),
            "target1": round(float(trade.get("target1") or 0), 2),
            "target2": round(float(trade.get("target2") or 0), 2),
            "quantity": int(trade.get("quantity") or 0),
            "max_loss": round(float(trade.get("max_loss") or 0), 2),
            "risk_reward": round(float(trade.get("risk_reward") or 0), 2),
            "status": "OPEN",
            "live_ltp": entry,
            "exit_price": "",
            "exit_reason": "",
            "pnl": 0.0,
            "pnl_pct": 0.0,
            "updated_at": now,
        }], columns=TRADE_COLUMNS)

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
    """Fetches live option LTPs and updates status (OPEN / SL_HIT / TP1_HIT / TP2_HIT) & P&L."""
    if df is None or df.empty:
        return df, 0

    updated_df = df.copy()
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
        ltp = float(
            quote.get("last_price")
            or quote.get("ltp")
            or quote.get("live_price")
            or 0
        )
        if ltp <= 0:
            continue

        entry = float(updated_df.at[idx, "entry"] or 0)
        sl = float(updated_df.at[idx, "stoploss"] or 0)
        tp1 = float(updated_df.at[idx, "target1"] or 0)
        tp2 = float(updated_df.at[idx, "target2"] or 0)
        qty = float(updated_df.at[idx, "quantity"] or 0)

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
    """Manually closes a signal or paper trade and calculates final P&L."""
    updated_df = df.copy()
    mask = updated_df[id_col].astype(str) == str(record_id)
    if not mask.any():
        return updated_df, False

    idx = updated_df[mask].index[0]
    entry = float(updated_df.at[idx, "entry"] or 0)
    qty = float(updated_df.at[idx, "quantity"] or 0)
    exit_val = round(float(exit_price), 2)

    pnl = round((exit_val - entry) * qty, 2)
    pnl_pct = round(((exit_val - entry) / entry) * 100, 2) if entry > 0 else 0.0

    updated_df.at[idx, "live_ltp"] = exit_val
    updated_df.at[idx, "exit_price"] = exit_val
    updated_df.at[idx, "exit_reason"] = exit_reason
    updated_df.at[idx, "status"] = exit_reason
    updated_df.at[idx, "pnl"] = pnl
    updated_df.at[idx, "pnl_pct"] = pnl_pct
    updated_df.at[idx, "updated_at"] = _now_ist()
    return updated_df, True


def calculate_pnl_summary(df: pd.DataFrame):
    """Computes P&L analytics metrics from signals/trades CSV."""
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
