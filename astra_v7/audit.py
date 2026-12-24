from pathlib import Path

import pandas as pd


def audit_signals(df):
    d = df.copy()

    d["created_at"] = pd.to_datetime(
        d["created_at"],
        errors="coerce",
    )

    d["updated_at"] = pd.to_datetime(
        d["updated_at"],
        errors="coerce",
    )

    for col in [
        "entry", "pnl", "max_loss",
        "exit_price", "stoploss",
    ]:
        d[col] = pd.to_numeric(
            d[col],
            errors="coerce",
        )

    d["status"] = (
        d["status"].astype(str).str.upper().str.strip()
    )

    d["date"] = d["created_at"].dt.date

    clock = (
        d["created_at"].dt.hour * 60
        + d["created_at"].dt.minute
    )

    d["outside_window"] = ~clock.between(
        9 * 60 + 15,
        15 * 60 + 29,
    )

    d["same_day_exit"] = (
        d["date"] == d["updated_at"].dt.date
    )

    d["duplicate_candidate"] = (
        d.sort_values("created_at")
        .duplicated(
            ["date", "option_symbol", "entry", "direction"],
            keep="first",
        )
        .reindex(d.index)
    )

    d["closed"] = d["status"].isin(
        ["SL_HIT", "TP1_HIT", "TP2_HIT", "MANUAL_EXIT"]
    )

    d["inconsistent"] = (
        ((d["status"] == "SL_HIT")
         & (d["exit_price"] > d["stoploss"]))
        | (
            d["status"].isin(["TP1_HIT", "TP2_HIT"])
            & (d["pnl"] <= 0)
        )
    )

    d["risk_exceeded"] = (
        d["pnl"] < -d["max_loss"]
    )

    d["eligible_for_review"] = (
        d["closed"]
        & ~d["outside_window"]
        & d["same_day_exit"]
        & ~d["duplicate_candidate"]
        & ~d["inconsistent"]
        & d["pnl"].notna()
    )

    return d


def report(df):
    d = audit_signals(df)

    eligible = d[d["eligible_for_review"]]

    return {
        "Total records": len(d),
        "Closed records": int(d["closed"].sum()),
        "Outside review window": int(
            d["outside_window"].sum()
        ),
        "Duplicate candidates": int(
            d["duplicate_candidate"].sum()
        ),
        "Risk exceeded": int(
            d["risk_exceeded"].sum()
        ),
        "Inconsistent outcomes": int(
            d["inconsistent"].sum()
        ),
        "Eligible for further review": len(eligible),
        "Review sample P&L": round(
            float(eligible["pnl"].sum()), 2
        ),
        "Review sample win rate": (
            round(
                float((eligible["pnl"] > 0).mean() * 100),
                2,
            )
            if len(eligible) else None
        ),
    }


if __name__ == "__main__":
    path = Path(__file__).parent.parent / "data/signals_log.csv"

    if not path.exists():
        raise SystemExit("Old signals CSV not found.")

    df = pd.read_csv(path)

    print(report(df))

    audit_signals(df).to_csv(
        Path(__file__).parent / "data/audit_report.csv",
        index=False,
    )
