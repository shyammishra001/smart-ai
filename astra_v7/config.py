from datetime import time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

WATCH_START = time(9, 30)
ENTRY_START = time(9, 45)
ENTRY_END = time(14, 45)
EXIT_TIME = time(15, 15)

MIN_BARS = 80
MAX_SPREAD = 0.025

MIN_DELTA = 0.40
MAX_DELTA = 0.70

MIN_RR = 1.50
MAX_OPTIONS = 5

MAX_CHASE_ATR = 0.35
MAX_VWAP_DISTANCE = 2.0

LOOKBACK_MINUTES = 6 * 24 * 60
