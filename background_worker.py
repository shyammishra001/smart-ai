import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from ind_api import INDStocksAPI
from learning import train_from_signals
from paper import GitHubCSVStore, refresh_live_pnl

IST = ZoneInfo("Asia/Kolkata")


class BackgroundLearningWorker:
    """
    Runs quietly in the background:
    1. Checks live LTP for open signals & paper trades.
    2. Auto-detects SL / TP1 / TP2 hits & updates GitHub CSV.
    3. Retrains the AI learning weights from closed outcomes and syncs to GitHub.
    """

    def __init__(self, interval_seconds: int = 180):
        self.interval_seconds = max(60, int(interval_seconds))
        self._lock = threading.Lock()
        self._thread = None
        self._running = False
        self._ind_token = ""
        self._store_cfg = {}

        self.status = {
            "running": False,
            "cycles": 0,
            "last_run": "Not started",
            "last_message": "Waiting for login",
            "samples_learned": 0,
            "overall_win_rate": 50.0,
        }

    def configure_and_start(self, ind_token: str, store: GitHubCSVStore):
        with self._lock:
            self._ind_token = ind_token.strip()
            self._store_cfg = {
                "github_token": store.github_token,
                "github_repo": store.github_repo,
                "branch": store.branch,
                "signals_path": store.signals_path,
                "trades_path": store.trades_path,
            }
            if not self._running:
                self._running = True
                self.status["running"] = True
                self._thread = threading.Thread(
                    target=self._loop,
                    name="fno-bg-learner",
                    daemon=True,
                )
                self._thread.start()

    def run_once_now(self):
        with self._lock:
            token = self._ind_token
            cfg = dict(self._store_cfg)

        if not token or not cfg:
            return

        store = GitHubCSVStore(**cfg)
        api = INDStocksAPI(token)
        now_str = datetime.now(IST).strftime("%H:%M:%S")
        notes = []

        try:
            signals_df, _ = store.load_signals()
            updated_sig_df, sig_cnt = refresh_live_pnl(api, signals_df)
            if sig_cnt > 0:
                store.save_signals_df(updated_sig_df, f"BG live LTP update ({now_str})")
                notes.append(f"{sig_cnt} signals updated")
                signals_df = updated_sig_df

            trades_df, _ = store.load_trades()
            updated_trd_df, trd_cnt = refresh_live_pnl(api, trades_df)
            if trd_cnt > 0:
                store.save_trades_df(updated_trd_df, f"BG trade LTP update ({now_str})")
                notes.append(f"{trd_cnt} trades updated")

            # Always retrain learning weights from latest CSV history
            new_model = train_from_signals(signals_df)
            old_model = store.load_learning_model()
            if (
                new_model.get("samples_learned", 0) != old_model.get("samples_learned", 0)
                or new_model.get("overall_win_rate") != old_model.get("overall_win_rate")
            ):
                store.save_learning_model(new_model)
                notes.append(f"AI retrained ({new_model['samples_learned']} trades)")

            with self._lock:
                self.status["cycles"] += 1
                self.status["last_run"] = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
                self.status["samples_learned"] = new_model.get("samples_learned", 0)
                self.status["overall_win_rate"] = new_model.get("overall_win_rate", 50.0)
                self.status["last_message"] = " | ".join(notes) if notes else "Synced & monitoring"

        except Exception as exc:
            with self._lock:
                self.status["last_run"] = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")
                self.status["last_message"] = f"Cycle skipped: {str(exc)[:100]}"

    def _loop(self):
        # Small initial delay so UI renders instantly first
        time.sleep(5)
        while self._running:
            self.run_once_now()
            time.sleep(self.interval_seconds)

    def get_status(self):
        with self._lock:
            return dict(self.status)
