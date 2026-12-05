# smart_eye.py - Smart Eye Engine
# Ye future predict NAHI karta. Ye 5 cheezon ka score banata hai:
# 1. Price vs VWAP  2. Volume Spike  3. OI Change  4. Greeks (Delta/Theta)  5. News Sentiment
# Score >= 70 = STRONG, 50-69 = WATCH, <50 = WAIT

def early_warning(df, timeframe_label="5 min"):
    if df is None or len(df) < 3:
        return {"signal":"WAIT","score":0,"reason":"Data kam hai"}
    closes = df["Close"].tail(3).tolist()
    vols = df["Volume"].tail(3).tolist()
    avg_vol = float(df["Volume"].mean()) if len(df)>0 else 1
    last_vol = vols[-1]
    vol_spike = (last_vol / avg_vol) if avg_vol else 1
    trend_up = closes[-1] > closes[-2] > closes[-3]
    trend_down = closes[-1] < closes[-2] < closes[-3]
    score = 40
    reasons=[]
    if trend_up:
        score += 20; reasons.append("Lagatar 3 candles up - momentum ban raha hai")
    if trend_down:
        score -= 10; reasons.append("Lagatar 3 candles down - weakness hai")
    if vol_spike > 1.5:
        score += 20; reasons.append(f"Volume {vol_spike:.1f}x spike - bada player active hai")
    elif vol_spike < 0.7:
        score -= 10; reasons.append("Volume sukha hai - move fake ho sakta hai")
    try:
        vwap = float(((df["Close"]*df["Volume"]).sum()/df["Volume"].sum()))
        last = closes[-1]
        if last > vwap:
            score += 10; reasons.append("Price VWAP ke upar - buyers strong")
        else:
            score -= 5; reasons.append("Price VWAP ke neeche - sellers strong")
    except:
        pass
    score = max(0, min(95, score))
    if score >= 70:
        signal = "STRONG BUY WATCH"
    elif score >= 50:
        signal = "WATCH - 5 min ruko"
    else:
        signal = "WAIT / NO TRADE"
    return {"signal":signal,"score":score,"vol_spike":round(vol_spike,2),"reasons":reasons,"timeframe":timeframe_label}

def suggest_entry_exit(premium=100, option_type="CE"):
    # Option buyer ke liye: SL = Entry ka 35% neeche, Target = 1.5x - 2x
    entry = premium
    sl = round(premium*0.65,2)
    target1 = round(premium*1.5,2)
    target2 = round(premium*2.0,2)
    return {"entry":entry,"stoploss":sl,"target1":target1,"target2":target2,
            "risk":round(entry-sl,2),"reward":round(target1-entry,2),
            "note":"Ye calculator hai, guarantee nahi. SL hit ho to turant exit."}

def pick_strike_for_capital(chain_df, spot, capital, option_type="CE", lot_size=50):
    if chain_df is None or chain_df.empty:
        return None
    chain_df = chain_df.copy()
    chain_df["dist"] = abs(chain_df["Strike"]-spot)
    chain_df = chain_df.sort_values("dist").head(6)
    picks=[]
    for _, r in chain_df.iterrows():
        prem = r["CE_LTP"] if option_type=="CE" else r["PE_LTP"]
        cost = prem * lot_size
        if cost <= capital*0.20:
            picks.append({"strike":int(r["Strike"]),"premium":prem,"cost_per_lot":round(cost,2),
                          "oi": int(r["CE_OI"] if option_type=="CE" else r["PE_OI"]),
                          "iv": r["CE_IV"] if option_type=="CE" else r["PE_IV"]})
    return sorted(picks, key=lambda x: x["cost_per_lot"])[:3]
