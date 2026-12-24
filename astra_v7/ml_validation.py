import numpy as np
import pandas as pd

from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    brier_score_loss,
    roc_auc_score,
)


FEATURES = [
    "rsi",
    "rvol",
    "compression",
    "gap_atr",
    "vwap_distance",
    "ema_slope",
    "body",
]


def validate(samples):
    d = samples.copy()

    d["timestamp"] = pd.to_datetime(
        d["timestamp"],
        errors="coerce",
    )

    d["outcome_time"] = pd.to_datetime(
        d["outcome_time"],
        errors="coerce",
    )

    for col in FEATURES + ["target_first"]:
        d[col] = pd.to_numeric(
            d[col], errors="coerce"
        )

    d = d.replace([np.inf, -np.inf], np.nan)

    d = d.dropna(
        subset=FEATURES + [
            "timestamp", "outcome_time", "target_first",
        ]
    )

    d = d[
        d["target_first"].isin([0, 1])
        & (d["outcome_time"] > d["timestamp"])
    ]

    d = d.sort_values("timestamp")

    d = d.drop_duplicates(
        ["symbol", "timestamp", "direction"]
    )

    d["session"] = d["timestamp"].dt.date

    dates = sorted(d["session"].unique())

    if len(dates) < 30 or len(d) < 300:
        return {
            "status": "INSUFFICIENT_DATA",
            "samples": len(d),
            "sessions": len(dates),
        }

    predictions = []

    for i in range(20, len(dates), 5):
        test_dates = dates[i:i+5]

        test = d[d["session"].isin(test_dates)]

        cutoff = test["timestamp"].min()

        train = d[
            (d["timestamp"] < cutoff)
            & (d["outcome_time"] < cutoff)
        ]

        if len(train) < 100:
            continue

        if train["target_first"].nunique() < 2:
            continue

        model = make_pipeline(
            StandardScaler(),
            LogisticRegression(
                C=0.3,
                max_iter=1000,
            ),
        )

        model.fit(
            train[FEATURES],
            train["target_first"].astype(int),
        )

        p = model.predict_proba(test[FEATURES])[:, 1]

        baseline = float(train["target_first"].mean())

        for actual, probability in zip(
            test["target_first"], p
        ):
            predictions.append({
                "actual": int(actual),
                "probability": float(probability),
                "baseline": baseline,
            })

    result = pd.DataFrame(predictions)

    if result.empty or result["actual"].nunique() < 2:
        return {"status": "VALIDATION_UNAVAILABLE"}

    return {
        "status": "RESEARCH_ONLY",
        "out_of_sample_predictions": len(result),
        "brier_score": round(
            brier_score_loss(
                result["actual"], result["probability"]
            ), 4
        ),
        "baseline_brier": round(
            brier_score_loss(
                result["actual"], result["baseline"]
            ), 4
        ),
        "roc_auc": round(
            roc_auc_score(
                result["actual"], result["probability"]
            ), 4
        ),
    }
