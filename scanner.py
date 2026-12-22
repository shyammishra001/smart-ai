import math
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

from indicators import add_indicators, score_setup
from learning import apply_learning_to_setup

IST = ZoneInfo("Asia/Kolkata")

EXCLUDE_INDICES = {
    "NIFTY",
    "BANKNIFTY",
    "FINNIFTY",
    "MIDCPNIFTY",
    "NIFTYNXT50",
    "SENSEX",
    "BANKEX",
    "INDIAVIX",
}

MONTH_REGEX = (
    r"(?:"
    r"\d{2}(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)"
    r"|\d{1,2}(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2,4}"
    r"|(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2,4}"
    r"|\d{2}[1-9OND]\d{2}"
    r"|\d{4}-\d{2}-\d{2}"
    r")"
)


def normalize_col_name(col):
    return re.sub(r"[\s\-]+", "_", str(col).upper().strip())


def clean_col(df, names):
    for name in names:
        if name in df.columns:
            return name
    return None


def clean_equity_symbol(val):
    s = str(val).upper().strip()
    if not s or s == "NAN":
        return ""
    s = re.sub(r"^(?:NSE|BSE|NFO)[:_\-\s]+", "", s)
    s = re.sub(r"-(?:EQ|BE|BL|BZ|SM|ST|IL)$", "", s)
    s = re.sub(r"\.(?:NS|BO)$", "", s)
    return s.strip()


def extract_underlying_candidates(raw_value):
    s = str(raw_value).upper().strip()
    if not s or s == "NAN":
        return []

    s = re.sub(r"^(?:NFO|NSE|BSE|BFO)[:_\-\s]+", "", s)
    candidates = []

    direct = clean_equity_symbol(s)
    if direct:
        candidates.append(direct)

    if " " in s:
        first = s.split()[0].strip("-_")
        if first and first not in candidates:
            candidates.append(first)

    m = re.match(rf"^([A-Z0-9&\-]+?)[-_\s]*{MONTH_REGEX}", s)
    if m:
        base = m.group(1).strip("-_")
        if base and base not in candidates:
            candidates.append(base)

    if "-" in s:
        parts = s.split("-")
        if len(parts) >= 2 and parts[0] and parts[0] not in candidates:
            candidates.append(parts[0])
        if len(parts) >= 3:
            two = f"{parts[0]}-{parts[1]}"
            if two not in candidates:
                candidates.append(two)

    return candidates


def clean_security_id(val):
    s = str(val).strip()
    if not s or s.lower() == "nan":
        return ""
    if s.endswith(".0"):
        s = s[:-2]
    s = re.sub(r"^(?:NSE|BSE|NFO)_", "", s, flags=re.IGNORECASE)
    return s.strip()


def get_stock_universe(fno_df, equity_df):
    fno = fno_df.copy()
    equity = equity_df.copy()

    fno.columns = [normalize_col_name(c) for c in fno.columns]
    equity.columns = [normalize_col_name(c) for c in equity.columns]

    eq_exch_col = clean_col(equity, [
        "EXCH", "EXCHANGE", "EXCH_ID", "EXCHANGE_SEGMENT", "SEM_EXM_EXCH_ID",
    ])
    if eq_exch_col:
        nse_eq = equity[
            equity[eq_exch_col].astype(str).str.upper().str.contains("NSE", na=False)
        ]
        if not nse_eq.empty:
            equity = nse_eq

    series_col = clean_col(equity, ["SERIES", "INSTRUMENT_TYPE", "SEM_SERIES"])
    if series_col:
        equity["_IS_EQ"] = (
            equity[series_col].astype(str).str.upper().str.strip() == "EQ"
        ).astype(int)
        equity = equity.sort_values("_IS_EQ", ascending=False)

    id_col = clean_col(equity, [
        "SECURITY_ID",
        "SECURITYID",
        "TOKEN",
        "SCRIP_CODE",
        "INSTRUMENT_TOKEN",
        "SEM_SMST_SECURITY_ID",
    ])

    eq_sym_cols = [
        c for c in [
            "TRADING_SYMBOL",
            "SYMBOL",
            "CUSTOM_SYMBOL",
            "SEM_TRADING_SYMBOL",
            "UNDERLYING_SYMBOL",
            "SYMBOL_NAME",
        ]
        if c in equity.columns
    ]

    if not id_col or not eq_sym_cols:
        raise RuntimeError(f"Equity CSV columns mismatch: {list(equity.columns)}")

    eq_map = {}
    for col in eq_sym_cols:
        for sym_val, sec_val in zip(equity[col], equity[id_col]):
            sym = clean_equity_symbol(sym_val)
            sid = clean_security_id(sec_val)
            if sym and sid and sym not in eq_map:
                eq_map[sym] = sid

    fno_exch_col = clean_col(fno, [
        "EXCH", "EXCHANGE", "EXCH_ID", "EXCHANGE_SEGMENT", "SEM_EXM_EXCH_ID",
    ])
    if fno_exch_col:
        nse_fno = fno[
            fno[fno_exch_col].astype(str).str.upper().str.contains("NSE|NFO", na=False)
        ]
        if not nse_fno.empty:
            fno = nse_fno

    fno_sym_cols = [
        c for c in [
            "UNDERLYING_SYMBOL",
            "UNDERLYING",
            "UNDERLYING_NAME",
            "TRADING_SYMBOL",
            "SYMBOL",
            "CUSTOM_SYMBOL",
            "SEM_TRADING_SYMBOL",
            "SM_SYMBOL_NAME",
            "SYMBOL_NAME",
            "NAME",
        ]
        if c in fno.columns
    ]

    if not fno_sym_cols:
        raise RuntimeError(f"F&O CSV columns mismatch: {list(fno.columns)}")

    matched_names = set()
    for col in fno_sym_cols:
        for raw in fno[col].dropna().unique():
            for cand in extract_underlying_candidates(raw):
                if cand in eq_map and cand not in EXCLUDE_INDICES and len(cand) > 1:
                    matched_names.add(cand)
                    break
        if len(matched_names) >= 50:
            break

    if not matched_names:
        raise RuntimeError("0 F&O stocks matched from instrument master.")

    result = [
        {
            "symbol": name,
            "equity_security_id": eq_map[name],
            "scrip_code": f"NSE_{eq_map[name]}",
        }
        for name in sorted(matched_names)
    ]

    return pd.DataFrame(result)


def _is_cache_fresh(cached_df: pd.DataFrame) -> bool:
    """Skips API call if latest candle is already fresh (within 4 mins or after today's 15:25 close)."""
    if cached_df is None or cached_df.empty or len(cached_df) < 40:
        return False
    now_naive = datetime.now(IST).replace(tzinfo=None)
    last_ts = pd.to_datetime(cached_df["timestamp"].max()).to_pydatetime()

    # If last candle is within 4 minutes of now, no new 5m bar yet
    if (now_naive - last_ts) < timedelta(minutes=4):
        return True

    # If today is same day and market closed (>= 15:30) and we already have >= 15:20 candle
    if last_ts.date() == now_naive.date() and now_naive.hour >= 15 and now_naive.minute >= 30:
        if last_ts.hour == 15 and last_ts.minute >= 20:
            return True

    return False


def scan_one_incremental(api, stock, cached_df=None, learning_model=None):
    """
    Uses previous cached candles and downloads ONLY today's / newly arrived candles.
    Returns (setup_or_none, updated_candles_df, api_called_bool, error_or_none).
    """
    sym = stock["symbol"]
    weights = (learning_model or {}).get("factor_weights")
    try:
        api_called = False
        candles = cached_df.copy() if (cached_df is not None and not cached_df.empty) else pd.DataFrame()

        if _is_cache_fresh(candles):
            merged = candles
        else:
            api_called = True
            if not candles.empty and len(candles) >= 35:
                last_ts = pd.to_datetime(candles["timestamp"].max()).to_pydatetime()
                # Fetch only incremental delta from last cached candle
                new_df = api.historical(
                    stock["scrip_code"],
                    interval="5minute",
                    start_dt=last_ts - timedelta(minutes=5),
                )
                if not new_df.empty:
                    merged = (
                        pd.concat([candles, new_df], ignore_index=True)
                        .drop_duplicates(subset=["timestamp"])
                        .sort_values("timestamp")
                        .tail(150)
                        .reset_index(drop=True)
                    )
                else:
                    merged = candles
            else:
                merged = api.historical(
                    stock["scrip_code"],
                    interval="5minute",
                    lookback_minutes=1440,
                )

        if merged is None or merged.empty:
            return None, candles, api_called, None

        ind_df = add_indicators(merged)
        setup = score_setup(ind_df, learned_weights=weights)

        if not setup:
            return None, merged, api_called, None

        result = dict(stock)
        result.update(setup)
        result = apply_learning_to_setup(result, learning_model)
        return result, merged, api_called, None

    except Exception as exc:
        return None, cached_df, True, {"symbol": sym, "error": str(exc)}


def scan_stocks(api, universe, candles_cache=None, learning_model=None, max_workers=8):
    results = []
    errors = []
    updated_cache = dict(candles_cache or {})
    api_calls = 0
    cache_hits = 0

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {
            executor.submit(
                scan_one_incremental,
                api,
                row.to_dict(),
                updated_cache.get(row["symbol"]),
                learning_model,
            ): row["symbol"]
            for _, row in universe.iterrows()
        }

        for future in as_completed(futures):
            sym = futures[future]
            setup, merged_df, api_called, err = future.result()

            if merged_df is not None and not merged_df.empty:
                updated_cache[sym] = merged_df

            if api_called:
                api_calls += 1
            else:
                cache_hits += 1

            if err:
                errors.append(err)
            elif setup:
                results.append(setup)

    stats = {
        "api_calls": api_calls,
        "cache_hits": cache_hits,
        "total_scanned": len(universe),
    }

    if not results:
        return pd.DataFrame(), errors, updated_cache, stats

    df = pd.DataFrame(results).sort_values(
        ["score", "est_accuracy", "symbol"],
        ascending=[False, False, True],
    )

    return df.reset_index(drop=True), errors, updated_cache, stats


def choose_option(api, setup):
    try:
        expiries = api.expiries(setup["symbol"])
        if not expiries:
            return None

        expiry = expiries[0]
        chain = api.option_chain(
            setup["equity_security_id"],
            expiry,
            strike_count=8,
        )

        underlying_ltp = float(chain.get("underlying_ltp") or setup["spot"])
        strikes = chain.get("strikes", {})
        candidates = []

        for strike_text, legs in strikes.items():
            try:
                strike = float(strike_text)
            except Exception:
                continue

            leg_key = "ce" if setup["direction"] == "BULLISH" else "pe"
            leg = legs.get(leg_key) or {}

            price = float(leg.get("last_price") or 0)
            bid = float(leg.get("top_bid_price") or 0)
            ask = float(leg.get("top_ask_price") or 0)
            volume = float(leg.get("volume") or 0)
            oi = float(leg.get("oi") or 0)
            delta = float((leg.get("greeks") or {}).get("delta") or 0)

            # Avoid dead/illiquid penny options that hurt real accuracy
            if price < 2.0:
                continue

            # Prefer options with Delta >= 0.30 (if API returns delta)
            if delta != 0 and abs(delta) < 0.30:
                continue

            spread = max(ask - bid, 0)
            spread_pct = spread / price if price else 999
            if spread_pct > 0.10:
                continue

            distance = abs(strike - underlying_ltp) / underlying_ltp
            delta_quality = abs(abs(delta) - 0.50) if delta != 0 else distance * 2

            option_rank_score = (
                distance * 100
                + delta_quality * 25
                + spread_pct * 40
                - min(volume / 100000, 10)
                - min(oi / 1000000, 10)
            )

            candidates.append({
                "option_score": round(option_rank_score, 3),
                "strike": strike,
                "expiry": expiry,
                "option_type": "CE" if leg_key == "ce" else "PE",
                "security_id": leg.get("security_id"),
                "trading_symbol": leg.get("trading_symbol"),
                "option_entry": price,
                "bid": bid,
                "ask": ask,
                "volume": volume,
                "oi": oi,
                "delta": round(delta, 3),
                "iv": leg.get("iv"),
            })

        if not candidates:
            return None

        return sorted(candidates, key=lambda x: x["option_score"])[0]

    except Exception:
        return None


def build_trade(setup, option, capital=10000, risk_per_trade=150):
    if not option:
        return None

    entry = float(option["option_entry"])
    stop = entry * 0.78
    target1 = entry * 1.35
    target2 = entry * 1.65

    risk_per_unit = entry - stop
    if risk_per_unit <= 0:
        return None

    qty_by_risk = math.floor(risk_per_trade / risk_per_unit)
    qty_by_capital = math.floor(capital / entry) if entry > 0 else 0
    quantity = max(min(qty_by_risk, qty_by_capital), 0)

    if quantity <= 0:
        return None

    max_loss = quantity * risk_per_unit
    reward = quantity * (target1 - entry)
    rr = reward / max_loss if max_loss else 0

    if rr < 1.5:
        return None

    trade = dict(setup)
    trade.update(option)

    trade.update({
        "entry": round(entry, 2),
        "stoploss": round(stop, 2),
        "target1": round(target1, 2),
        "target2": round(target2, 2),
        "quantity": quantity,
        "max_loss": round(max_loss, 2),
        "target1_profit": round(reward, 2),
        "risk_reward": round(rr, 2),
        "status": "PAPER_ONLY",
    })

    return trade
