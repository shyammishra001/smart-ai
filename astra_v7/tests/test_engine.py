import pandas as pd

from engine import closed_candles
from risk import size_trade, valid_option


def test_invalid_lot():
    assert size_trade(20, 16, 500, 10000, 150) == 0


def test_valid_lot():
    assert size_trade(20, 16, 500, 10000, 2000) == 500


def test_zero_bid():
    assert not valid_option(0, 20, 0.5, 100, 100)


def test_wide_spread():
    assert not valid_option(18, 20, 0.5, 100, 100)


def test_valid_spread():
    assert valid_option(19.9, 20, 0.5, 100, 100)


def test_incomplete_candle():
    df = pd.DataFrame({
        "timestamp": [
            "2026-12-23 10:10:00",
            "2026-12-23 10:15:00",
        ],
        "open": [100, 101],
        "high": [102, 103],
        "low": [99, 100],
        "close": [101, 102],
        "volume": [100, 200],
    })

    result = closed_candles(
        df,
        now="2026-12-23 10:17:00",
    )

    assert len(result) == 1
    assert result.iloc[0]["close"] == 101


def test_updated_candle():
    df = pd.DataFrame({
        "timestamp": [
            "2026-12-23 10:10:00",
            "2026-12-23 10:10:00",
        ],
        "open": [100, 100],
        "high": [102, 105],
        "low": [99, 99],
        "close": [101, 104],
        "volume": [100, 500],
    })

    result = closed_candles(
        df,
        now="2026-12-23 10:17:00",
    )

    assert len(result) == 1
    assert result.iloc[0]["close"] == 104
    assert result.iloc[0]["volume"] == 500


def test_invalid_delta():
    assert not valid_option(19.9, 20, 0.12, 100, 100)


def test_charges_reduce_quantity():
    assert size_trade(
        20, 16, 500, 10000, 2000, 50
    ) == 0
