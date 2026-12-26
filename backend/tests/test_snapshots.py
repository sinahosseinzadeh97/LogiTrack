"""Leakage tests for the as-of-morning snapshots: nothing dated on or after D may leak in."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from etl.features import add_point_in_time_features
from etl.transform import build_orders
from ml.snapshots import (
    LANE_MIN_ORDERS,
    LANE_WINDOW,
    SNAPSHOT_FEATURES,
    known_by,
    rolling_checkout_scores,
    snapshot,
)
from tests.factory import make_raw

MORNINGS = [pd.Timestamp("2017-07-03"), pd.Timestamp("2017-11-13"), pd.Timestamp("2018-03-05")]
EVENT_COLUMNS = ["approved_ts", "carrier_ts", "delivered_ts", "shipping_limit_ts"]
DAY = pd.Timedelta(days=1)


@pytest.fixture(scope="module")
def orders() -> pd.DataFrame:
    df = add_point_in_time_features(build_orders(make_raw()))
    # Payment clears some hours or days after the purchase; the factory approves instantly.
    rng = np.random.default_rng(3)
    approved = df["purchase_ts"] + pd.to_timedelta(rng.uniform(0, 4, len(df)), unit="D")
    return df.assign(approved_ts=approved, checkout_score=rng.uniform(0, 1, len(df)))


def _days(delta: pd.Timedelta) -> float:
    return delta.total_seconds() / 86_400


def _recount(orders: pd.DataFrame, as_of: pd.Timestamp) -> dict[str, dict[str, float]]:
    """The snapshot rules again, one order at a time, sharing no code with ml.snapshots."""
    rows = orders.to_dict("records")
    transits: dict[tuple, list[float]] = {}
    everywhere: list[float] = []
    for o in rows:
        bought, carrier, delivered = o["purchase_ts"], o["carrier_ts"], o["delivered_ts"]
        if pd.isna(carrier) or pd.isna(delivered) or not bought <= carrier <= delivered:
            continue
        if as_of - pd.Timedelta(days=90) <= delivered < as_of:
            lane = (o["seller_state"], o["customer_state"])
            transits.setdefault(lane, []).append(_days(delivered - carrier))
            everywhere.append(_days(delivered - carrier))

    out = {}
    for o in rows:
        bought, delivered = o["purchase_ts"], o["delivered_ts"]
        if not as_of - pd.Timedelta(days=60) <= bought < as_of:
            continue
        if o["order_status"] in ("canceled", "unavailable"):
            continue
        if delivered < as_of or pd.Timestamp(o["estimated_delivery"]) < as_of:
            continue
        handed = o["carrier_ts"] < as_of  # False for NaT
        since = _days(as_of - max(o["carrier_ts"], bought)) if handed else np.nan
        lane = transits.get((o["seller_state"], o["customer_state"]), [])
        usual = float(np.median(lane if len(lane) >= LANE_MIN_ORDERS else everywhere))
        out[o["order_id"]] = {
            "age_days": _days(as_of - bought),
            "approved": float(o["approved_ts"] < as_of),
            "handed_over": float(handed),
            "days_since_handoff": since,
            "lane_transit_days": usual,
            "transit_vs_lane_days": since - usual,
            "limit_missed": float(o["shipping_limit_ts"] < as_of and not handed),
            "days_to_promise": float((pd.Timestamp(o["estimated_delivery"]) - as_of).days),
            "checkout_score": o["checkout_score"],
        }
    return out


@pytest.mark.parametrize("as_of", MORNINGS)
def test_snapshot_matches_a_brute_force_recount(orders: pd.DataFrame, as_of: pd.Timestamp) -> None:
    got = snapshot(orders, as_of)
    want = pd.DataFrame.from_dict(_recount(orders, as_of), orient="index")
    assert len(got) > 50
    assert set(got["order_id"]) == set(want.index)
    pd.testing.assert_frame_equal(
        got.set_index("order_id")[SNAPSHOT_FEATURES],
        want.loc[got["order_id"], SNAPSHOT_FEATURES],
        check_names=False,
    )
    # Every state must really occur, or the comparison above proves nothing.
    for flag in ("approved", "handed_over", "limit_missed"):
        assert got[flag].nunique() == 2, flag
    # Some lanes use their own median and some the network's, so both branches are compared.
    assert got["lane_transit_days"].nunique() > 1


@pytest.mark.parametrize("as_of", MORNINGS)
def test_events_on_or_after_the_morning_never_change_a_snapshot(
    orders: pd.DataFrame, as_of: pd.Timestamp
) -> None:
    before = snapshot(orders, as_of)
    rng = np.random.default_rng(11)
    future = orders.copy()
    # Move every event dated on or after the morning to another moment on or after it
    # (including exactly midnight), and drop some of them altogether.
    for col in EVENT_COLUMNS:
        later = future[col] >= as_of
        moved = as_of + pd.to_timedelta(rng.integers(0, 90, later.sum()), unit="D")
        future.loc[later, col] = moved
        future.loc[later & (rng.random(len(future)) < 0.2), col] = pd.NaT
    # Outcomes only become known later, so an open order may end in any way at all.
    is_open = ~(orders["delivered_ts"] < as_of)
    flipped = ~orders.loc[is_open, "is_late"].fillna(True).astype(bool)
    future.loc[is_open, "is_late"] = flipped.astype("boolean")
    future.loc[is_open, "delay_days"] = 99
    future.loc[is_open, "review_score"] = 1
    # Orders bought on or after the morning do not exist yet.
    future = future[(future["purchase_ts"] < as_of) | (rng.random(len(future)) < 0.5)]

    pd.testing.assert_frame_equal(before, snapshot(future, as_of))


def test_an_event_at_midnight_is_not_known_that_morning(orders: pd.DataFrame) -> None:
    as_of = MORNINGS[1]
    target = snapshot(orders, as_of).query("handed_over == 0 and approved == 0")["order_id"].iloc[0]
    at = orders["order_id"] == target

    def with_events_at(ts: pd.Timestamp) -> pd.Series:
        changed = orders.copy()
        changed.loc[at, ["approved_ts", "carrier_ts", "shipping_limit_ts"]] = ts
        return snapshot(changed, as_of).set_index("order_id").loc[target]

    midnight = with_events_at(as_of)
    assert midnight["approved"] == midnight["handed_over"] == midnight["limit_missed"] == 0
    just_before = with_events_at(as_of - pd.Timedelta(seconds=1))
    assert just_before["approved"] == just_before["handed_over"] == 1


def test_known_by_hides_the_future_and_the_outcome(orders: pd.DataFrame) -> None:
    as_of = MORNINGS[1]
    seen = known_by(orders, as_of)
    assert (seen["purchase_ts"] < as_of).all()
    for col in EVENT_COLUMNS:
        assert not (seen[col] >= as_of).any() and seen[col].notna().any()
    # The final status and the outcome carry no timestamp, so none of those columns may survive.
    assert not {"order_status", "is_late", "delay_days", "review_score"} & set(seen.columns)


def test_backwards_timestamps_are_clamped_and_kept_out_of_lane_transit(
    orders: pd.DataFrame,
) -> None:
    as_of = MORNINGS[1]
    # An open, handed-over order on a lane busy enough to have its own median.
    in_window = orders["delivered_ts"].between(as_of - LANE_WINDOW, as_of - DAY)
    lane = orders["seller_state"] + ">" + orders["customer_state"]
    busy = lane[in_window].value_counts().index[0]
    open_now = snapshot(orders, as_of).query("handed_over == 1")
    target = open_now.loc[lane[open_now.index] == busy, "order_id"].iloc[0]
    at = orders["order_id"] == target
    bought = orders.loc[at, "purchase_ts"].iloc[0]

    # Recorded as handed over before it was bought, and approved only after the handoff.
    odd = orders.copy()
    odd.loc[at, "carrier_ts"] = bought - 5 * DAY
    odd.loc[at, "approved_ts"] = as_of + DAY
    row = snapshot(odd, as_of).set_index("order_id").loc[target]
    assert row["handed_over"] == 1 and row["approved"] == 0
    assert row["days_since_handoff"] == pytest.approx(row["age_days"])

    # A delivery whose timestamps run backwards says nothing about how long the lane takes.
    done = orders.index[in_window & (lane == busy)]
    assert len(done) >= LANE_MIN_ORDERS + 3
    backwards = orders.copy()
    backwards.loc[done[:2], "carrier_ts"] = backwards.loc[done[:2], "purchase_ts"] - 40 * DAY
    backwards.loc[done[2], "carrier_ts"] = backwards.loc[done[2], "delivered_ts"] + 0.5 * DAY
    without = orders.drop(index=done[:3])
    kept, dropped = (snapshot(o, as_of).set_index("order_id") for o in (backwards, without))
    assert kept.loc[target, "lane_transit_days"] == dropped.loc[target, "lane_transit_days"]


def test_thin_lanes_fall_back_to_the_network_median(orders: pd.DataFrame) -> None:
    as_of = MORNINGS[1]
    lonely = orders.copy()
    target = snapshot(orders, as_of)["order_id"].iloc[0]
    lonely.loc[lonely["order_id"] == target, "customer_state"] = "AC"  # nobody else ships there
    snap = snapshot(lonely, as_of).set_index("order_id")
    done = orders[
        orders["delivered_ts"].between(as_of - LANE_WINDOW, as_of, inclusive="left")
        & (orders["carrier_ts"] >= orders["purchase_ts"])
        & (orders["delivered_ts"] >= orders["carrier_ts"])
    ]
    network = (done["delivered_ts"] - done["carrier_ts"]).dt.total_seconds().median() / 86_400
    assert snap.loc[target, "lane_transit_days"] == pytest.approx(network)


def test_rolling_checkout_scores_only_learn_from_labels_known_at_the_refit(
    orders: pd.DataFrame,
) -> None:
    start, end = pd.Timestamp("2017-10-01"), pd.Timestamp("2017-12-01")
    numeric = ["promised_days", "distance_km"]
    scores = rolling_checkout_scores(orders, start, end, numeric)
    in_range = (orders["purchase_ts"] >= start) & (orders["purchase_ts"] < end)
    assert (scores.notna() == in_range).all()

    # Flip every outcome that was not yet known on 1 October: orders bought before November
    # are scored by models fitted by then, so their scores must not move.
    unknown = pd.to_datetime(orders["estimated_delivery"]) >= pd.Timestamp("2017-10-01")
    flipped = orders.copy()
    flipped.loc[unknown, "is_late"] = ~flipped.loc[unknown, "is_late"]
    again = rolling_checkout_scores(flipped, start, end, numeric)
    early = in_range & (orders["purchase_ts"] < pd.Timestamp("2017-11-01"))
    pd.testing.assert_series_equal(scores[early], again[early])
    # November's model did see some of those flipped labels, so the test has teeth.
    assert not np.allclose(scores[in_range & ~early], again[in_range & ~early])


def test_orders_bought_before_there_is_enough_history_get_no_score(orders: pd.DataFrame) -> None:
    first = orders["purchase_ts"].min().normalize()
    scores = rolling_checkout_scores(orders, first, first + 31 * DAY, ["promised_days"])
    assert scores.isna().all()
