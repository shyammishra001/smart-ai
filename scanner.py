import math
import re
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed

from indicators import add_indicators, score_setup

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
        raise RuntimeError(
            f"Equity CSV columns mismatch. Found columns: {list(equity.columns)}"
        )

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
        raise RuntimeError(
            f"F&O CSV columns mismatch. Found columns: {list(fno.columns)}"
        )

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
        fno_sample = fno[fno_sym_cols[0]].dropna().astype(str).head(3).tolist()
        eq_sample = equity[eq_sym_cols[0]].dropna().astype(str).head(3).tolist()
        raise RuntimeError(
            f"0 F&O stocks matched. "
            f"F&O cols={list(fno.columns)[:8]} sample({fno_sym_cols[0]})={fno_sample} | "
            f"Equity cols={list(equity.columns)[:8]} sample({eq_sym_cols[0]})={eq_sample}"
        )

    result = [
        {
            "symbol": name,
            "equity_security_id": eq_map[name],
            "scrip_code": f"NSE_{eq_map[name]}",
        }
        for name in sorted(matched_names)
    ]

    return pd.DataFrame(result)


def scan_one(api, stock):
    try:
        candles = api.historical(
            stock["scrip_code"],
            interval="5minute",
            lookback_minutes=900,
        )

        candles = add_indicators(candles)
        setup = score_setup(candles)

        if not setup:
            return None

        result = dict(stock)
        result.update(setup)
        return result

    except Exception as exc:
        return {
            "symbol": stock["symbol"],
            "error": str(exc),
        }


def scan_stocks(api, universe, max_workers=5):
    results = []
    errors = []

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = [
            executor.submit(scan_one, api, row)
            for _, row in universe.iterrows()
        ]

        for future in as_completed(futures):
            item = future.result()

            if item and "error" in item:
                errors.append(item)
            elif item:
                results.append(item)

    if not results:
        return pd.DataFrame(), errors

    df = pd.DataFrame(results)
    df = df.sort_values(
        ["score", "symbol"],
        ascending=[False, True],
    )

    return df.reset_index(drop=True), errors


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

        underlying_ltp = float(
            chain.get("underlying_ltp") or setup["spot"]
        )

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
            delta = float(
                (leg.get("greeks") or {}).get("delta") or 0
            )

            if price <= 0:
                continue

            spread = max(ask - bid, 0)
            spread_pct = spread / price if price else 999

            distance = abs(strike - underlying_ltp) / underlying_ltp
            delta_quality = abs(abs(delta) - 0.50)

            if spread_pct > 0.12:
                continue

            score = (
                distance * 100
                + delta_quality * 20
                - min(volume / 100000, 10)
                - min(oi / 1000000, 10)
            )

            candidates.append({
                "option_score": score,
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
                "delta": delta,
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
    quantity = max(qty_by_risk, 0)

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
