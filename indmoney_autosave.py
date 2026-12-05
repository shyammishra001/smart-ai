# indmoney_autosave.py - IND Money se apne aap Entry Save karne wala
# Kaam: Jab IND Money se data aayega, to Entry price apne aap CSV me save ho jayega.
# Tumhe manually Entry likhne ki zaroorat nahi.

from signal_memory_v2 import save_signal_v2

def autosave_from_indmoney(ind_data, symbol="NIFTY", strike=24500, otype="CE"):
    """
    ind_data = IND Money se aaya data jisme Entry / LTP ho
    Example: {"ltp": 112.5, "target": 170, "stoploss": 70}
    """
    if not ind_data or not isinstance(ind_data, dict):
        return None
    entry = ind_data.get("ltp") or ind_data.get("entry") or ind_data.get("price") or 0
    if entry == 0:
        return None
    target1 = ind_data.get("target") or round(entry * 1.5, 2)
    target2 = ind_data.get("target2") or round(entry * 2.0, 2)
    stoploss = ind_data.get("stoploss") or ind_data.get("sl") or round(entry * 0.65, 2)
    reason = ind_data.get("reason") or "IND Money se auto-save hua - Live Entry"
    saved = save_signal_v2(symbol=symbol, strike=strike, otype=otype, entry=entry,
                           target1=target1, target2=target2, stoploss=stoploss,
                           reason=reason, expert_score=ind_data.get("expert_score", 0),
                           news_mood=ind_data.get("news_mood", "MIXED"),
                           market_score=ind_data.get("market_score", 0),
                           ind_entry_saved="YES - IND Money")
    return saved
