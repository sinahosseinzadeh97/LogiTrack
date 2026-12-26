"""In-flight model: re-score open orders each morning, and test that against the checkout score.

The bar below was fixed before the comparison was run on any morning after the
cutoff, and is not to be changed afterwards. Every modelling choice (features,
booster settings, K) was made on orders due before the cutoff only.

On every Monday from the cutoff to the last purchase in the data, each score ranks
that morning's queue. lift@K is the late rate among the K highest scores divided by
the late rate of the whole queue. The in-flight model replaces the checkout score in
the at-risk queue only if every one of these holds:

  1. its mean lift@K is at least MIN_GAIN above the checkout score's;
  2. on no morning is its lift@K more than MAX_LOSS below the checkout score's;
  3. its mean lift@K is at least MIN_GAIN above sorting the queue by promised date.
     On pre-cutoff data that sort, which needs no model, already met 1 and 2;
  4. 1 and 2 also hold among orders with at least ACT_DAYS days left, so the gain is
     not only orders due today or tomorrow, when it is too late to do much.

Decision on the full dataset, 2026-12-26: not adopted. 1, 2 and 3 held; 4 did not, because
of one morning in the March 2018 backlog. The queue keeps the checkout score, so the
in-flight model is fitted for this comparison only and is never saved or served.
"""

from __future__ import annotations

from typing import Any

import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.pipeline import Pipeline

from ml.features import as_frame
from ml.snapshots import SNAPSHOT_FEATURES, rolling_checkout_scores, snapshot

K = 100  # orders the team can handle in a day; close to the quietest day of the F1 threshold
MIN_GAIN = 0.3
MAX_LOSS = 0.2
ACT_DAYS = 3

HISTORY_MONTHS = 10  # training mornings start this long before the cutoff
RANKINGS = {
    "checkout": "checkout_score",
    "inflight": "inflight_score",
    "due_soonest": "due_soonest",
}


def mondays(start: pd.Timestamp, end: pd.Timestamp) -> pd.DatetimeIndex:
    return pd.date_range(start.normalize(), end.normalize(), freq="W-MON")


def _replay(orders: pd.DataFrame, days: pd.DatetimeIndex) -> pd.DataFrame:
    """The queue of every morning in ``days``, with how each order ended."""
    rows = pd.concat([snapshot(orders, day).assign(as_of=day) for day in days])
    # An order never delivered missed its promise too, as in the backtest.
    return rows.assign(late=orders["is_late"].fillna(True).astype(bool)[rows.index])


def training_rows(orders: pd.DataFrame, cutoff: pd.Timestamp, numeric: list[str]) -> pd.DataFrame:
    """Weekly snapshots before the cutoff, for orders whose outcome was known at the cutoff."""
    start = cutoff - pd.DateOffset(months=HISTORY_MONTHS)
    scores = rolling_checkout_scores(orders, start, cutoff, numeric)
    rows = _replay(orders.assign(checkout_score=scores), mondays(start, cutoff))
    due = pd.to_datetime(orders["estimated_delivery"])[rows.index]
    return rows[due < cutoff]


def fit(rows: pd.DataFrame) -> HistGradientBoostingClassifier:
    # No early stopping: its random validation split would put the same order, seen on
    # different mornings, on both sides.
    model = HistGradientBoostingClassifier(
        learning_rate=0.05,
        max_iter=100,
        max_leaf_nodes=15,
        min_samples_leaf=200,
        l2_regularization=1.0,
        early_stopping=False,
        random_state=42,
    )
    return model.fit(rows[SNAPSHOT_FEATURES], rows["late"])


def score(model: HistGradientBoostingClassifier, rows: pd.DataFrame) -> pd.DataFrame:
    """Add P(late) as of that morning; the queue is ranked by it, highest first."""
    return rows.assign(inflight_score=model.predict_proba(rows[SNAPSHOT_FEATURES])[:, 1])


def top_k(rows: pd.DataFrame, by: str, k: int = K) -> pd.DataFrame:
    """Per morning: how the k orders with the highest ``by`` turned out."""
    ranked = rows.sort_values(["as_of", by, "order_id"], ascending=[True, False, True])
    top = ranked.groupby("as_of").head(k).groupby("as_of")
    precision = top["late"].mean()
    return pd.DataFrame(
        {
            "caught": top["late"].sum(),
            "precision": precision,
            "lift": precision / rows.groupby("as_of")["late"].mean(),
            "days_left": top["days_to_promise"].median(),
        }
    )


def check_bar(rows: pd.DataFrame) -> list[dict[str, Any]]:
    """The conditions in the module docstring, each as value >= bar."""
    lift = {name: top_k(rows, col)["lift"] for name, col in RANKINGS.items()}
    in_time = rows[rows["days_to_promise"] >= ACT_DAYS]
    gain = lift["inflight"] - lift["checkout"]
    gain_in_time = (
        top_k(in_time, RANKINGS["inflight"])["lift"] - top_k(in_time, RANKINGS["checkout"])["lift"]
    )
    checks = [
        ("mean_gain_over_checkout", gain.mean(), MIN_GAIN),
        ("worst_morning_vs_checkout", gain.min(), -MAX_LOSS),
        ("mean_gain_over_due_soonest", (lift["inflight"] - lift["due_soonest"]).mean(), MIN_GAIN),
        ("mean_gain_over_checkout_in_time", gain_in_time.mean(), MIN_GAIN),
        ("worst_morning_vs_checkout_in_time", gain_in_time.min(), -MAX_LOSS),
    ]
    return [
        {"name": name, "value": float(value), "bar": bar, "passed": bool(value >= bar)}
        for name, value, bar in checks
    ]


def _summary(rows: pd.DataFrame) -> dict[str, dict[str, float]]:
    return {
        name: {f"mean_{metric}": float(v) for metric, v in top_k(rows, col).mean().items()}
        for name, col in RANKINGS.items()
    }


def evaluate(
    orders: pd.DataFrame, checkout: Pipeline, cutoff: pd.Timestamp, numeric: list[str]
) -> dict[str, Any]:
    """Fit on mornings before the cutoff, replay the ones after it, and apply the bar."""
    train = training_rows(orders, cutoff, numeric)
    model = fit(train)

    # Orders in a queue after the cutoff are due after it, so the checkout model was not
    # trained on them and its scores are out-of-sample.
    scored = orders[orders["n_items"] > 0]
    scored = scored.assign(checkout_score=checkout.predict_proba(as_frame(scored))[:, 1])
    last = orders.loc[orders["is_late"].notna(), "purchase_ts"].max()
    rows = score(model, _replay(scored, mondays(cutoff, last)))
    rows = rows.assign(due_soonest=-rows["days_to_promise"])

    in_time = rows[rows["days_to_promise"] >= ACT_DAYS]
    lifts = pd.DataFrame(
        {
            f"{name}_{suffix}": top_k(part, col)["lift"]
            for suffix, part in [("lift", rows), ("lift_in_time", in_time)]
            for name, col in RANKINGS.items()
        }
    )
    by_day = rows.groupby("as_of")["late"].agg(["size", "mean"])
    checks = check_bar(rows)
    return {
        "k": K,
        "act_days": ACT_DAYS,
        "features": SNAPSHOT_FEATURES,
        "training": {
            "rows": len(train),
            "orders": int(train["order_id"].nunique()),
            "mornings": int(train["as_of"].nunique()),
            "from": train["as_of"].min().date().isoformat(),
            "to": train["as_of"].max().date().isoformat(),
            "late_rate": float(train["late"].mean()),
        },
        "mornings": [
            {
                "as_of": day.date().isoformat(),
                "queue": int(q["size"]),
                "late_rate": float(q["mean"]),
                # Lift is undefined on a morning whose whole queue arrived on time.
                **{n: None if pd.isna(v) else float(v) for n, v in lifts.loc[day].items()},
            }
            for day, q in by_day.iterrows()
        ],
        "summary": _summary(rows),
        "summary_in_time": _summary(in_time),
        "checks": checks,
        "bar_met": all(c["passed"] for c in checks),
    }
