
# risk_reward.py - Har Signal se pehle AI ka Final Check
# AI pehle jaanch karega: Market ki jaankari sahi hai kya? Suitable hai kya? Risk-Reward sahi hai kya? Tabhi Signal dega

def calculate_rr(entry, target, sl):
    try:
        risk = abs(entry - sl)
        reward = abs(target - entry)
        if risk == 0:
            return 0, False
        rr = round(reward/risk, 2)
        return rr, rr >= 1.5
    except Exception:
        return 0, False

def validate_signal_before_send(price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type):
    """
    Returns: (is_valid, rr, reasons_list)
    - Price VWAP check, Volume check, News opposite check, RR check, Score check
    """
    reasons = []
    rr, rr_ok = calculate_rr(entry, target, sl)
    reasons.append(f"Risk-Reward: {rr}:1 - {'OK' if rr_ok else 'KAM HAI, Signal nahi dena chahiye'}")
    # 1. Score check
    if score < 55:
        reasons.append(f"Score {score} kam hai (<55) - NO TRADE")
        return False, rr, reasons
    # 2. RR check
    if not rr_ok:
        reasons.append("RR 1.5 se kam hai - Risk zyada, Reward kam - NO TRADE")
        return False, rr, reasons
    # 3. VWAP vs Direction check
    if best_type == "CE" and price < vwap:
        reasons.append("CE chahiye lekin Price VWAP ke neeche hai - Galat Signal ho sakta hai")
        return False, rr, reasons
    if best_type == "PE" and price > vwap:
        reasons.append("PE chahiye lekin Price VWAP ke upar hai - Galat Signal ho sakta hai")
        return False, rr, reasons
    # 4. News opposite check
    if best_type == "CE" and news_mood == "BEARISH":
        reasons.append("News BEARISH hai, CE ka Signal risky hai - Ruko")
        return False, rr, reasons
    if best_type == "PE" and news_mood == "BULLISH":
        reasons.append("News BULLISH hai, PE ka Signal risky hai - Ruko")
        return False, rr, reasons
    # 5. Volume check - Volume sukha ho to signal kamzor
    if volume_spike < 0.6:
        reasons.append("Volume bahut sukha hai - Movement aane ki sambhavna kam hai")
        return False, rr, reasons
    reasons.append("✅ AI Check Pass - Market Data sahi hai, RR sahi hai, Signal dene layak hai")
    return True, rr, reasons
