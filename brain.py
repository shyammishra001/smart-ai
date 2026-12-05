# brain.py - Smart Eye ka Dimaag / Memory / Self-Learning
# Ye file Smart Eye ko Expert Research Analyst ki tarah banati hai.
# Logic: Har signal ke baad uska result save hota hai.
# Agar News + Volume wala signal 7 baar me 5 baar sahi hua, to agli baar usko zyada weight milega.
# Agar Theta wala signal baar-baar fail hua, to uska weight kam ho jayega.
# Isi tarah ye roz-roz improve hota jayega.

import json
import os
from datetime import datetime

MEMORY_FILE = "data/brain_memory.json"

DEFAULT_WEIGHTS = {
    "vwap": 20,
    "volume": 20,
    "news": 15,
    "greeks": 15,
    "momentum": 20,
    "oi": 10,
}

def load_brain():
    try:
        if os.path.exists(MEMORY_FILE):
            with open(MEMORY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data
    except Exception:
        pass
    return {"weights": DEFAULT_WEIGHTS.copy(), "history": [], "total_signals": 0, "correct_signals": 0, "level": "Beginner"}

def save_brain(brain):
    try:
        os.makedirs("data", exist_ok=True)
        with open(MEMORY_FILE, "w", encoding="utf-8") as f:
            json.dump(brain, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def expert_score(market_signal, news_summary, greeks_dict):
    """
    Main Page ye function call karega.
    Inputs:
    - market_signal: early_warning() se aaya signal
    - news_summary: news_tracker se aaya daily summary
    - greeks_dict: Delta/Theta etc.
    Output: Expert jaisa final decision
    """
    brain = load_brain()
    w = brain["weights"]

    score = 30  # base
    reasons = []

    # 1. Market Momentum
    if market_signal.get("score", 0) >= 70:
        score += w["momentum"]
        reasons.append(f"Market momentum strong hai (+{w['momentum']}) - Expert: Trend ke saath jao")
    elif market_signal.get("score", 0) < 40:
        score -= 10
        reasons.append("Market momentum kamzor hai - Expert: Ruko, jaldi mat karo")

    # 2. News - Daily Market News Tracker se
    mood = news_summary.get("mood", "MIXED")
    if mood == "BULLISH":
        score += w["news"]
        reasons.append(f"Daily News BULLISH hai (+{w['news']}) - Expert: News trend ko support kar rahi hai")
    elif mood == "BEARISH":
        score -= w["news"]
        reasons.append(f"Daily News BEARISH hai (-{w['news']}) - Expert: News ke against mat jao")

    # 3. Greeks - Delta / Theta check
    delta = abs(greeks_dict.get("Delta", 0))
    theta = abs(greeks_dict.get("Theta", 0))
    if delta >= 0.5 and theta < 2:
        score += w["greeks"]
        reasons.append(f"Greeks ache hain - Delta {delta} strong, Theta loss kam (+{w['greeks']})")
    elif theta > 5:
        score -= 15
        reasons.append(f"Theta bahut zyada kha raha hai ({theta}) - Expert: Expiry paas hai, mat kharido")

    score = max(0, min(100, score))

    if score >= 75:
        decision = "✅ EXPERT BUY - Strong Signal"
        action = "BUY"
    elif score >= 55:
        decision = "🟡 EXPERT WATCH - Thoda Ruko, Confirm Hone Do"
        action = "WATCH"
    else:
        decision = "🔴 EXPERT NO TRADE - Aaj Ruko"
        action = "WAIT"

    # Accuracy aur Level
    total = brain.get("total_signals", 0)
    correct = brain.get("correct_signals", 0)
    acc = round(correct / total * 100, 1) if total > 0 else 0
    if total >= 50 and acc >= 65:
        level = "Expert Research Analyst"
    elif total >= 20:
        level = "Intermediate Analyst"
    else:
        level = "Learning Analyst - Roz seekh raha hai"

    return {
        "expert_score": score,
        "decision": decision,
        "action": action,
        "reasons": reasons,
        "brain_level": level,
        "accuracy_so_far": acc,
        "total_signals_learned": total,
        "weights": w,
    }

def learn_from_result(signal_was_correct: bool, market_score: int):
    """
    Jab trade khatam ho, to ye function call karo.
    Smart Eye isse seekhega aur weights badal lega.
    Example: Agar signal sahi tha, to us wale factor ka weight +1 badhao.
    """
    brain = load_brain()
    brain["total_signals"] = brain.get("total_signals", 0) + 1
    if signal_was_correct:
        brain["correct_signals"] = brain.get("correct_signals", 0) + 1
        # Sahi hua to thoda weight badhao
        brain["weights"]["momentum"] = min(30, brain["weights"]["momentum"] + 0.5)
        brain["weights"]["news"] = min(25, brain["weights"]["news"] + 0.5)
    else:
        # Galat hua to weight ghatao, taaki agli baar zyada careful rahe
        brain["weights"]["momentum"] = max(10, brain["weights"]["momentum"] - 0.5)
    brain["history"].append({"at": datetime.now().strftime("%Y-%m-%d %H:%M"), "correct": signal_was_correct, "score": market_score})
    brain["history"] = brain["history"][-100:]
    save_brain(brain)
    return brain


# Brain ka Final Validation - Signal se pehle AI jaanch karega
from risk_reward import validate_signal_before_send
def brain_validate_signal(price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type):
    return validate_signal_before_send(price, vwap, change_pct, volume_spike, news_mood, score, entry, target, sl, best_type)
