from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN, ROUND_UP


def get_tick_size(price: float, segment: str = "FO", symbol: str = "") -> float:
    """
    Returns valid NSE tick size:
    - NSE F&O Options & Futures (segment='FO'): strictly Rs 0.05 (5 paise)
    - NSE Cash Equity (segment='EQ'): Rs 0.01 (1 paisa) below Rs 250, Rs 0.05 (5 paise) at/above Rs 250
    """
    seg = (segment or "FO").upper()
    if seg in ("FO", "NFO", "OPT", "OPTION", "FUT"):
        return 0.05
    return 0.01 if float(price) < 250.0 else 0.05


def round_to_tick(price: float, tick: float = 0.05, mode: str = "nearest") -> float:
    """
    Snap any price strictly to a valid multiple of tick size using Decimal (zero float drift).
    Examples (tick=0.05): 90.62 -> 90.60, 65.27 -> 65.25, 0.81 -> 0.80.
    Examples (tick=0.01): 120.81 -> 120.81.
    """
    if price <= 0:
        return round(tick, 2)
    d_price = Decimal(str(price))
    d_tick = Decimal(str(tick))
    if d_tick <= 0:
        d_tick = Decimal("0.05")

    quotient = d_price / d_tick
    if mode == "down":
        steps = quotient.to_integral_value(rounding=ROUND_DOWN)
    elif mode == "up":
        steps = quotient.to_integral_value(rounding=ROUND_UP)
    else:
        steps = quotient.to_integral_value(rounding=ROUND_HALF_UP)

    snapped = steps * d_tick
    if snapped <= 0:
        snapped = d_tick
    return float(snapped.quantize(Decimal("0.01")))


def build_valid_trade_levels(entry_raw: float, sl_pct: float = 0.10, tp_pct: float = 0.25, segment: str = "FO", symbol: str = "") -> tuple[float, float, float, float]:
    """
    Returns (entry, sl, target, tick_size) all strictly aligned to exchange tick size,
    guaranteeing sl < entry < target.
    """
    tick = get_tick_size(entry_raw, segment=segment, symbol=symbol)
    entry = round_to_tick(entry_raw, tick, mode="nearest")
    sl = round_to_tick(entry * (1.0 - sl_pct), tick, mode="down")
    target = round_to_tick(entry * (1.0 + tp_pct), tick, mode="up")

    # Enforce strict separation of at least 1 tick
    if sl >= entry:
        sl = round_to_tick(max(tick, entry - tick), tick, mode="down")
    if target <= entry:
        target = round_to_tick(entry + tick * 2, tick, mode="up")
    return entry, sl, target, tick
