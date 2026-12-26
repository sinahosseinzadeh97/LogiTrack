"""The in-flight model: what it may learn from, and how it is judged against the bar."""

from __future__ import annotations

import pandas as pd
import pytest

from etl.features import add_point_in_time_features
from etl.transform import build_orders
from ml.features import NUMERIC, as_frame, build_pipeline, split
from ml.inflight import K, check_bar, evaluate, top_k, training_rows
from tests.factory import make_raw

CUTOFF = pd.Timestamp("2018-01-01")


@pytest.fixture(scope="module")
def orders() -> pd.DataFrame:
    # Enough orders for a morning's queue to be longer than K; otherwise every lift is 1.
    return add_point_in_time_features(build_orders(make_raw(8_000)))


def _morning(day: str, late: list[int], **scores: list[float]) -> pd.DataFrame:
    n = len(late)
    return pd.DataFrame(
        {
            "as_of": pd.Timestamp(day),
            "order_id": [f"{day}-{i}" for i in range(n)],
            "late": [bool(x) for x in late],
            "days_to_promise": [float(i) for i in range(n)],
            **scores,
        }
    )


def test_top_k_counts_late_orders_among_the_k_highest_scores() -> None:
    rows = pd.concat(
        [
            _morning("2018-02-05", [1, 0, 1, 0], score=[0.9, 0.8, 0.1, 0.2]),
            # Three-way tie for one place: the lowest order_id wins, so results are reproducible.
            _morning("2018-02-12", [0, 1, 1, 1], score=[0.5, 0.5, 0.5, 0.1]),
        ]
    )
    got = top_k(rows, "score", 2)
    assert got["caught"].tolist() == [1, 1]
    assert got["precision"].tolist() == [0.5, 0.5]
    assert got["lift"].tolist() == pytest.approx([0.5 / 0.5, 0.5 / 0.75])
    assert got["days_left"].tolist() == [0.5, 0.5]


def _rows(inflight_beats_rule: bool, one_bad_morning: bool) -> pd.DataFrame:
    """Mornings of 1,000 orders, 200 of them late, where each score finds a known number."""
    late = [1] * 200 + [0] * 800

    def finding(hits: int) -> list[float]:
        # Rank ``hits`` late orders and K - hits on-time ones first.
        return [1.0 if i < hits or 200 <= i < 200 + K - hits else 0.0 for i in range(1_000)]

    mornings = []
    for week in range(4):
        bad = one_bad_morning and week == 0
        rows = _morning(
            f"2018-02-{5 + 7 * week:02d}",
            late,
            checkout_score=finding(30),
            inflight_score=finding(20 if bad else 60),
            due_soonest=finding(40 if inflight_beats_rule else 58),
        )
        mornings.append(rows.assign(days_to_promise=10.0))
    return pd.concat(mornings)


def test_every_condition_of_the_bar_must_hold() -> None:
    good = check_bar(_rows(inflight_beats_rule=True, one_bad_morning=False))
    assert all(c["passed"] for c in good) and len(good) == 5
    # 60% late in the top K against 30%, in a queue that is 20% late: 3.0x against 1.5x.
    assert good[0]["value"] == pytest.approx(1.5) and good[0]["bar"] == 0.3

    bad_morning = check_bar(_rows(inflight_beats_rule=True, one_bad_morning=True))
    assert [c["passed"] for c in bad_morning] == [True, False, True, True, False]
    no_better_than_a_sort = check_bar(_rows(inflight_beats_rule=False, one_bad_morning=False))
    assert [c["passed"] for c in no_better_than_a_sort] == [True, True, False, True, True]


def test_training_rows_only_use_labels_knowable_at_the_cutoff(orders: pd.DataFrame) -> None:
    rows = training_rows(orders, CUTOFF, ["promised_days"])
    due = pd.to_datetime(orders["estimated_delivery"])
    assert len(rows) > 500 and rows["late"].nunique() == 2
    assert (due[rows.index] < CUTOFF).all() and (rows["as_of"] < CUTOFF).all()

    # Whatever happens to orders due on or after the cutoff, the training rows stay the same.
    changed = orders.copy()
    changed.loc[due >= CUTOFF, "is_late"] = ~changed.loc[due >= CUTOFF, "is_late"]
    later = changed["delivered_ts"] >= CUTOFF
    changed.loc[later, "delivered_ts"] = pd.NaT
    pd.testing.assert_frame_equal(rows, training_rows(changed, CUTOFF, ["promised_days"]))


def test_evaluation_replays_every_monday_on_orders_neither_model_was_trained_on(
    orders: pd.DataFrame,
) -> None:
    train_df, _ = split(orders, CUTOFF)
    pipe = build_pipeline(NUMERIC).fit(as_frame(train_df), train_df["is_late"].astype(bool))
    report = evaluate(orders, pipe, CUTOFF, NUMERIC)

    days = [m["as_of"] for m in report["mornings"]]
    last = orders.loc[orders["is_late"].notna(), "purchase_ts"].max()
    expected = pd.date_range(CUTOFF, last.normalize(), freq="W-MON")
    assert days == [d.date().isoformat() for d in expected]
    assert report["k"] == K and report["bar_met"] == all(c["passed"] for c in report["checks"])
    assert report["training"]["to"] < "2018-01-01"

    # One morning against a plain recount of the queue and its late rate.
    day = expected[6]
    due = pd.to_datetime(orders["estimated_delivery"])
    queue = orders[
        (orders["purchase_ts"] < day)
        & (orders["purchase_ts"] >= day - pd.Timedelta(days=60))
        & ~orders["order_status"].isin(["canceled", "unavailable"])
        & ~(orders["delivered_ts"] < day)
        & (due >= day)
    ]
    assert not set(queue["order_id"]) & set(train_df["order_id"])
    morning = report["mornings"][6]
    assert morning["queue"] == len(queue)
    late = queue["is_late"].fillna(True).astype(bool)
    assert morning["late_rate"] == pytest.approx(late.mean())

    # Its checkout lift, among all orders and among those with days left to act.
    scored = queue.assign(late=late, p=pipe.predict_proba(as_frame(queue))[:, 1])
    in_time = scored[due[scored.index] >= day + pd.Timedelta(days=3)]
    for key, part in [("checkout_lift", scored), ("checkout_lift_in_time", in_time)]:
        assert len(part) > K
        top = part.sort_values(["p", "order_id"], ascending=[False, True]).head(K)
        assert morning[key] == pytest.approx(top["late"].mean() / part["late"].mean())
