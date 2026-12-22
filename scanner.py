import math
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed

from indicators import add_indicators, score_setup


def clean_col(df, names):
    for name in names:
        if name in df.columns:
            return name
    return None


def get_stock_universe(fno_df, equity_df):
    fno = fno_df.copy()
    equity = equity_df.copy()

    fno.columns = [str(c).upper().strip() for c in fno.columns]
    equity.columns = [str(c).upper().strip() for c in equity.columns]

    symbol_col = clean_col(fno, [
        "UNDERLYING_SYMBOL",
        "UNDERLYING",
        "SYMBOL",
        "TRADING_SYMBOL",
    ])

    eq_symbol_col = clean_col(equity, [
        "SYMBOL",
        "TRADING_SYMBOL",
        "UNDERLYING_SYMBOL",
    ])

    id_col = clean_col(equity, [
        "SECURITY_ID",
        "SECURITYID",
    ])

    if not symbol_col or not eq_symbol_col or not id_col:
        raise RuntimeError(
            "Instrument CSV columns could not be identified. "
            "Please inspect the downloaded instruments files."
        )

    fno["UNDERLYING_CLEAN"] = (
        fno[symbol_col]
        .astype(str)
        .str.upper()
        .str.strip()
        .str.replace("-EQ", "", regex=False)
    )

    equity["UNDERLYING_CLEAN"] = (
        equity[eq_symbol_col]
        .astype(str)
        .str.upper()
        .str.strip()
        .str.replace("-EQ", "", regex=False)
    )

    exclude = {
        "NIFTY",
        "BANKNIFTY",
        "FINNIFTY",
        "MIDCPNIFTY",
        "NIFTYNXT50",
    }

    names = sorted(
        x for x in fno["UNDERLYING_CLEAN"].dropna().unique()
        if x not in exclude and len(x) > 1
    )

    eq_map = (
        equity.drop_duplicates("UNDERLYING_CLEAN")
        .set_index("UNDERLYING_CLEAN")[id_col]
        .astype(str)
        .to_dict()
    )

    result = []
    for name in names:
        if name in eq_map:
            result.append({
                "symbol": name,
                "equity_security_id": eq_map[name],
                "scrip_code": f"NSE_{eq_map[name]}",
            })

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
                "score": score,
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

        return sorted(candidates, key=lambda x: x["score"])[0]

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
