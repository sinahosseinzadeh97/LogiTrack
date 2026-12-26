"""As-of-morning snapshots: what was known about each open order at 00:00 on day D.

``known_by`` is the only door to the data: it removes every order bought on or
after D, blanks every event dated on or after D, and drops the columns that hold
an order's final state. All features are computed from what it returns.

Assumption: event time equals processing time. Olist gives one timestamp per event
(when it happened) and none for when the system learned about it, so a snapshot
treats an event as known from the moment it is dated. If the carrier's handoffs
were in fact uploaded a day later, a live system would know less than this one.

Two things an order's row reveals about its future are handled explicitly:
  * ``shipping_limit_ts`` is usually the approval time plus whole days, so the limit
    of an unapproved order gives away when it will be approved. It is masked like an
    event: a snapshot can only tell that the limit has passed, never when it will.
  * ``order_status`` is the final status and has no timestamp. Orders that ended up
    canceled or unavailable are left out of the queue, as in the backtest: they have
    no delivery outcome to score. A live queue would still contain some of them.

Recorded timestamps that run backwards are kept as recorded: an order counts as
handed over once its handoff is dated before D, even if it was approved later. A
handoff dated before the purchase counts from the purchase, and deliveries with an
impossible order of events are left out of the lane's usual transit time.
"""

from __future__ import annotations

import pandas as pd

from etl.features import INACTIVE_STATUSES
from ml.features import as_frame, build_pipeline, split

EVENTS = ["approved_ts", "shipping_limit_ts", "carrier_ts", "delivered_ts"]
FINAL_STATE = ["order_status", "is_late", "delay_days", "review_score"]
LANE = ["seller_state", "customer_state"]

LOOKBACK = pd.Timedelta(days=60)  # ignore orders stuck "in transit" for longer than this
LANE_WINDOW = pd.Timedelta(days=90)
LANE_MIN_ORDERS = 20  # below this, a lane's median is noise: use the network's
MIN_REFIT_ORDERS = 200  # too few labels to learn from: orders of that month get no score

SNAPSHOT_FEATURES = [
    "age_days",
    "approved",
    "handed_over",
    "days_since_handoff",
    "lane_transit_days",
    "transit_vs_lane_days",
    "limit_missed",
    "days_to_promise",
    "checkout_score",
]


def known_by(orders: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    """The orders table as it looked on the morning of ``as_of``."""
    seen = orders[orders["purchase_ts"] < as_of].drop(columns=FINAL_STATE)
    return seen.assign(**{col: seen[col].where(seen[col] < as_of) for col in EVENTS})


def _days(delta: pd.Series) -> pd.Series:
    return delta.dt.total_seconds() / 86_400


def _usual_transit(seen: pd.DataFrame, open_orders: pd.DataFrame, as_of: pd.Timestamp) -> pd.Series:
    """Median handoff-to-delivery days on each open order's lane, from recent deliveries."""
    done = seen[
        (seen["delivered_ts"] >= as_of - LANE_WINDOW)
        & (seen["delivered_ts"] >= seen["carrier_ts"])
        & (seen["carrier_ts"] >= seen["purchase_ts"])
    ]
    transit = _days(done["delivered_ts"] - done["carrier_ts"])
    lanes = transit.groupby([done[c] for c in LANE]).agg(["size", "median"])
    usual = lanes["median"].where(lanes["size"] >= LANE_MIN_ORDERS)
    mine = usual.reindex(pd.MultiIndex.from_frame(open_orders[LANE])).to_numpy()
    return pd.Series(mine, index=open_orders.index, dtype=float).fillna(transit.median())


def snapshot(orders: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    """One row per order in the queue on the morning of ``as_of``, indexed like ``orders``.

    The queue is the backtest's: bought in the last 60 days, not delivered, not yet due.
    ``orders`` needs a ``checkout_score`` that did not learn from the order itself.
    """
    active = orders.index[~orders["order_status"].isin(INACTIVE_STATUSES)]
    seen = known_by(orders, as_of)
    due = pd.to_datetime(seen["estimated_delivery"])
    q = seen[
        seen.index.isin(active)
        & (seen["purchase_ts"] >= as_of - LOOKBACK)
        & seen["delivered_ts"].isna()
        & (due >= as_of)
        & seen["checkout_score"].notna()
    ]
    handed_over = q["carrier_ts"].notna()
    since = _days(as_of - q["carrier_ts"].clip(lower=q["purchase_ts"]))
    usual = _usual_transit(seen, q, as_of)
    return pd.DataFrame(
        {
            "order_id": q["order_id"],
            "age_days": _days(as_of - q["purchase_ts"]),
            "approved": q["approved_ts"].notna().astype(float),
            "handed_over": handed_over.astype(float),
            "days_since_handoff": since,
            "lane_transit_days": usual,
            "transit_vs_lane_days": since - usual,
            "limit_missed": (q["shipping_limit_ts"].notna() & ~handed_over).astype(float),
            "days_to_promise": _days(due[q.index] - as_of),
            "checkout_score": q["checkout_score"].astype(float),
        }
    )


def rolling_checkout_scores(
    orders: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, numeric: list[str]
) -> pd.Series:
    """Out-of-sample checkout scores for orders bought in [start, end), NaN for the rest.

    ``shipments.delay_probability`` cannot be used for these orders: the final model was
    trained on them, so its scores already know how they ended. Here the checkout model is
    refitted every month, and an order is scored by the refit that came before its purchase.
    """
    scores = pd.Series(float("nan"), index=orders.index)
    has_items = orders["n_items"] > 0  # the rest were never fulfilled and get no score
    refit = start
    while refit < end:
        until = min(refit + pd.DateOffset(months=1), end)
        fit, _ = split(orders, refit)
        batch = orders[has_items & orders["purchase_ts"].between(refit, until, inclusive="left")]
        if len(fit) >= MIN_REFIT_ORDERS and len(batch):
            pipe = build_pipeline(numeric).fit(as_frame(fit), fit["is_late"].astype(bool))
            scores[batch.index] = pipe.predict_proba(as_frame(batch))[:, 1]
        refit = until
    return scores
