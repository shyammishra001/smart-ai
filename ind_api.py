import io
import time
import requests
import pandas as pd
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

BASE_URL = "https://api.indstocks.com"
IST = ZoneInfo("Asia/Kolkata")


class INDStocksAPI:
    def __init__(self, token: str, timeout: int = 25):
        self.token = token.strip()
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": self.token,
            "Accept": "application/json",
            "User-Agent": "fno-paper-scanner/2.0",
        })

    def _get(self, path, params=None, timeout=None):
        url = BASE_URL + path
        req_timeout = timeout or self.timeout

        for attempt in range(3):
            response = self.session.get(
                url,
                params=params,
                timeout=req_timeout,
            )

            if response.status_code == 429:
                time.sleep(2 + attempt * 2)
                continue

            if not response.ok:
                raise RuntimeError(
                    f"API error {response.status_code}: {response.text[:500]}"
                )

            return response

        raise RuntimeError("API rate limit exceeded after retries.")

    def verify_token(self):
        """Lightweight check to validate INDmoney/INDstocks access token."""
        try:
            response = self.session.get(
                BASE_URL + "/market/instruments/expiries",
                params={"underlying": "NIFTY", "segment": "DERIVATIVE"},
                timeout=10,
            )
            if response.status_code in (401, 403):
                return False, "Invalid ya expired INDmoney token."
            if response.ok:
                return True, "Token verified."
            return False, f"API status {response.status_code}: {response.text[:200]}"
        except Exception as exc:
            return False, f"Connection error: {exc}"

    def instruments(self, source: str) -> pd.DataFrame:
        response = self._get(
            "/market/instruments",
            params={"source": source},
        )
        return pd.read_csv(io.StringIO(response.text))

    def quotes_full(self, scrip_codes):
        if not scrip_codes:
            return {}

        result = {}

        for i in range(0, len(scrip_codes), 500):
            batch = scrip_codes[i:i + 500]
            response = self._get(
                "/market/quotes/full",
                params={"scrip-codes": ",".join(batch)},
            )
            payload = response.json()
            result.update(payload.get("data", {}))

        return result

    def historical(
        self,
        scrip_code: str,
        interval: str = "5minute",
        lookback_minutes: int = 900,
    ) -> pd.DataFrame:
        now = datetime.now(IST)
        start = now - timedelta(minutes=lookback_minutes)

        params = {
            "scrip-codes": scrip_code,
            "start_time": int(start.timestamp() * 1000),
            "end_time": int(now.timestamp() * 1000),
        }

        payload = self._get(
            f"/market/historical/{interval}",
            params=params,
        ).json()

        item = payload.get("data", {}).get(scrip_code, {})
        candles = item.get("candles") or []

        if not candles:
            return pd.DataFrame()

        rows = []
        for c in candles:
            rows.append({
                "timestamp": pd.to_datetime(c["ts"], unit="s"),
                "open": float(c.get("o", 0)),
                "high": float(c.get("h", 0)),
                "low": float(c.get("l", 0)),
                "close": float(c.get("c", 0)),
                "volume": float(c.get("v", 0)),
            })

        df = pd.DataFrame(rows)
        return df.sort_values("timestamp").reset_index(drop=True)

    def expiries(self, underlying: str):
        payload = self._get(
            "/market/instruments/expiries",
            params={
                "underlying": underlying,
                "segment": "DERIVATIVE",
            },
        ).json()

        return payload.get("data", [])

    def option_chain(
        self,
        underlying_security_id: str,
        expiry: str,
        strike_count: int = 8,
    ):
        payload = self._get(
            "/market/option-chain",
            params={
                "exchange": "NSE",
                "segment": "EQUITY",
                "underlying-scrip": str(underlying_security_id),
                "expiry": expiry,
                "strike_count": strike_count,
            },
        ).json()

        return payload.get("data", {})
