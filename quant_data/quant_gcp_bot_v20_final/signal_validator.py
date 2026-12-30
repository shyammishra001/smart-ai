"""
QuantPulse Signal Validator
Independent validation for long-entry trade plans.
"""

from dataclasses import dataclass
from math import isfinite
import time


@dataclass(frozen=True)
class ValidationResult:
    approved: bool
    reason: str


def validate_signal(
    signal: dict,
    *,
    max_signal_age_seconds: float,
    max_quote_age_seconds: float,
    now: float | None = None,
) -> ValidationResult:
    def reject(reason):
        return ValidationResult(False, reason)

    def number(value):
        result = float(value)
        if not isfinite(result):
            raise ValueError("Invalid number")
        return result

    if not isinstance(signal, dict):
        return reject("INVALID_SIGNAL")

    try:
        now = number(time.time() if now is None else now)
        max_signal_age = number(max_signal_age_seconds)
        max_quote_age = number(max_quote_age_seconds)
        generated_at = number(signal["generated_at"])
        quote_timestamp = number(signal["quote_timestamp"])
        expires_at = number(signal["expires_at"])
        entry_low = number(signal["entry_low"])
        entry_high = number(signal["entry_high"])
        current_ask = number(signal["ask"])
        current_bid = number(signal["bid"])
        stop_loss = number(signal["sl"])
        target = number(signal["target"])
    except (KeyError, ValueError, TypeError, OverflowError):
        return reject("MISSING_OR_INVALID_DATA")

    if max_signal_age <= 0 or max_quote_age <= 0:
        return reject("INVALID_AGE_LIMIT")
    if signal.get("market_open") is not True:
        return reject("MARKET_CLOSED")
    if signal.get("data_healthy") is not True:
        return reject("DATA_UNHEALTHY")
    if signal.get("broker_verified") is not True:
        return reject("BROKER_NOT_VERIFIED")
    if signal.get("scan_success") is not True:
        return reject("SCAN_NOT_VERIFIED")
    if signal.get("pipeline_decision") != "EXECUTE":
        return reject("PIPELINE_FAILED")
    if signal.get("quote_status") != "LIVE_VERIFIED":
        return reject("QUOTE_NOT_VERIFIED")
    if generated_at <= 0 or quote_timestamp <= 0:
        return reject("INVALID_TIMESTAMP")
    if generated_at > now or quote_timestamp > now:
        return reject("FUTURE_TIMESTAMP")
    if now - generated_at > max_signal_age:
        return reject("STALE_SIGNAL")
    if now - quote_timestamp > max_quote_age:
        return reject("STALE_QUOTE")
    if expires_at <= now:
        return reject("SIGNAL_EXPIRED")
    if current_bid <= 0 or current_ask <= 0:
        return reject("NO_LIQUIDITY")
    if current_bid > current_ask:
        return reject("INVALID_BID_ASK")
    if not (0 < stop_loss < entry_low <= entry_high < target):
        return reject("INVALID_TRADE_PLAN")
    if not entry_low <= current_ask <= entry_high:
        return reject("OUTSIDE_ENTRY_ZONE")

    segment = str(signal.get("segment", "")).upper()
    if segment not in ("EQ", "FO"):
        return reject("INVALID_SEGMENT")

    security_id = str(signal.get("security_id") or "").strip()
    if not security_id:
        return reject("MISSING_SECURITY_ID")
    if signal.get("instrument_verified") is not True:
        return reject("INSTRUMENT_NOT_VERIFIED")

    direction = str(signal.get("direction_call", "")).upper()
    if segment == "FO":
        if direction not in ("CE", "PE"):
            return reject("NO_TRADE")
        if signal.get("option_side") != direction:
            return reject("DIRECTION_MISMATCH")
        if signal.get("expiry_verified") is not True:
            return reject("EXPIRY_NOT_VERIFIED")
        if signal.get("lot_size_verified") is not True:
            return reject("LOT_SIZE_NOT_VERIFIED")
    elif direction not in ("CE", "BUY", "BULLISH"):
        return reject("NOT_A_LONG_EQUITY_SIGNAL")

    if signal.get("existing_position") is not False:
        return reject("POSITION_NOT_CLEAR")
    if signal.get("pending_order") is not False:
        return reject("ORDER_NOT_CLEAR")
    if signal.get("risk_approved") is not True:
        return reject("RISK_NOT_APPROVED")

    return ValidationResult(approved=True, reason="SIGNAL_VALIDATED")
