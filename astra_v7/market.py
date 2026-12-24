import time
import math
from datetime import datetime, timedelta

import pandas as pd

from config import IST, LOOKBACK_MINUTES
from ind_api import INDStocksAPI


class Market(INDStocksAPI):
    def __init__(self, token):
        super().__init__(token)
        self.last_request = 0.0

    def _get(self, path, params=None, timeout=None):
        gap = time.monotonic() - self.last_request

        if gap < 0.23:
            time.sleep(0.23 - gap)

        self.last_request = time.monotonic()

        return super()._get(
            path,
            params=params,
            timeout=timeout,
        )

    def batch_candles(self, codes):
        if not codes or len(codes) > 5:
            raise ValueError("Use 1 to 5 instruments.")

        now = datetime.now(IST)
        start = now - timedelta(minutes=LOOKBACK_MINUTES)

        payload = self._get(
            "/market/historical/5minute",
            params={
                "scrip-codes": ",".join(codes),
                "start_time": int(start.timestamp() * 1000),
                "end_time": int(now.timestamp() * 1000),
            },
        ).json()

        result = {}

        for code in codes:
            item = payload.get("data", {}).get(code, {})
            rows = item.get("candles") or []

            if not rows:
                continue

            df = pd.DataFrame(rows).rename(columns={
                "o": "open",
                "h": "high",
                "l": "low",
                "c": "close",
                "v": "volume",
            })

            df["timestamp"] = pd.to_datetime(
                df["ts"],
                unit="s",
                utc=True,
                errors="coerce",
            ).dt.tz_convert(IST)

            result[code] = df[
                ["timestamp", "open", "high",
                 "low", "close", "volume"]
            ]

        return result


def universe_and_contracts(api):
    fno = api.instruments("fno")
    equity = api.instruments("equity")

    for d in [fno, equity]:
        d.columns = d.columns.str.strip().str.upper()

    fno = fno[
        fno["EXCH"].astype(str).str.upper().eq("NSE")
        & fno["OPTION_TYPE"].astype(str).str.upper().isin(
            ["CE", "PE"]
        )
    ].copy()

    equity = equity[
        equity["EXCH"].astype(str).str.upper().eq("NSE")
        & equity["SERIES"].astype(str).str.upper().eq("EQ")
    ].copy()

    fno["SYMBOL_NAME"] = (
        fno["SYMBOL_NAME"].astype(str).str.strip().str.upper()
    )

    equity["symbol"] = (
        equity["TRADING_SYMBOL"].astype(str)
        .str.upper().str.strip()
        .str.replace(r"-EQ$", "", regex=True)
    )

    equity = equity[
        equity["symbol"].isin(set(fno["SYMBOL_NAME"]))
    ].copy()

    equity = equity.drop_duplicates("symbol")

    equity["equity_security_id"] = (
        equity["SECURITY_ID"].astype(str)
        .str.replace(r"\.0$", "", regex=True)
    )

    equity["scrip_code"] = (
        "NSE_" + equity["equity_security_id"]
    )

    fno["sid"] = (
        fno["SECURITY_ID"].astype(str)
        .str.replace(r"\.0$", "", regex=True)
    )

    contracts = {}

    for row in fno.to_dict("records"):
        try:
            sid = row["sid"]
            lot = float(row["LOT_UNITS"])
            tick = float(row["TICK_SIZE"]) / 100

            if (
                not math.isfinite(lot)
                or not math.isfinite(tick)
                or lot <= 0
                or not lot.is_integer()
                or tick <= 0
            ):
                continue

            contracts[sid] = {
                "lot_size": int(lot),
                "tick_size": tick,
                "symbol": row["SYMBOL_NAME"],
                "option_type": str(row["OPTION_TYPE"]).upper(),
                "trading_symbol": str(row["TRADING_SYMBOL"]),
            }
        except (ValueError, TypeError, KeyError):
            continue

    if equity.empty or not contracts:
        raise RuntimeError(
            "Instrument mapping failed. Check instrument CSV."
        )

    return (
        equity[
            ["symbol", "equity_security_id", "scrip_code"]
        ].to_dict("records"),
        contracts,
    )
