# report_engine.py - Profit / Loss Report Auto Banane wala
# Kaam: Signal History CSV se apne aap Report banayega.
# Daily P&L, Total Profit, Total Loss, Win Rate, Kaise kaam kiya - sab.

import pandas as pd

def make_report(df):
    if df is None or df.empty:
        return {"total": 0, "msg": "Abhi koi signal nahi hai, isliye Report khali hai."}
    # PnL ko number banao
    df = df.copy()
    df["PnL_num"] = pd.to_numeric(df["PnL"], errors="coerce").fillna(0)
    total = len(df)
    closed = df[df["Status"] != "OPEN"]
    open_trades = df[df["Status"] == "OPEN"]
    target_hit = len(df[df["Target_Hit"] == "YES"])
    sl_hit = len(df[df["SL_Hit"] == "YES"])
    total_profit = df[df["PnL_num"] > 0]["PnL_num"].sum()
    total_loss = df[df["PnL_num"] < 0]["PnL_num"].sum()
    net = total_profit + total_loss
    win_rate = round(target_hit / len(closed) * 100, 1) if len(closed) > 0 else 0

    # Daily Report
    daily = df.groupby("Date").agg(
        Total_Signals=("Symbol", "count"),
        Target_Hit=("Target_Hit", lambda x: (x == "YES").sum()),
        SL_Hit=("SL_Hit", lambda x: (x == "YES").sum()),
        Net_PnL=("PnL_num", "sum")
    ).reset_index()

    # Kaise kaam kiya - Expert ki tarah summary
    if net > 0 and win_rate >= 60:
        verdict = "🟢 Bahut badhiya chal raha hai! Win Rate 60% se upar hai aur Net Profit me ho. Aise hi continue karo."
    elif net > 0:
        verdict = "🟡 Profit me ho lekin Win Rate kam hai. Matlab Target chhote rakho ya SL thoda tight karo."
    elif net < 0 and win_rate < 40:
        verdict = "🔴 Loss me ho aur Win Rate kam hai. 2 din paper trading karo, Brain ko seekhne do, phir real lagao."
    else:
        verdict = "🟡 Breakeven ke paas ho. Risk kam karo, sirf 70+ Score wale signal lo."

    return {
        "total": total,
        "closed": len(closed),
        "open": len(open_trades),
        "target_hit": target_hit,
        "sl_hit": sl_hit,
        "total_profit": round(total_profit, 2),
        "total_loss": round(total_loss, 2),
        "net": round(net, 2),
        "win_rate": win_rate,
        "daily": daily,
        "verdict": verdict
    }

def report_text(report):
    if report.get("total", 0) == 0:
        return "Abhi koi Report nahi hai."
    return f"""
📊 SMART EYE - PROFIT / LOSS REPORT
Total Signals: {report['total']} | Closed: {report['closed']} | Open: {report['open']}
Target Hit: {report['target_hit']} | SL Hit: {report['sl_hit']} | Win Rate: {report['win_rate']}%
Total Profit: Rs {report['total_profit']} | Total Loss: Rs {report['total_loss']} | Net: Rs {report['net']}
Verdict: {report['verdict']}
"""
