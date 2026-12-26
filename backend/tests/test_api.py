"""End-to-end API tests against PostgreSQL (see conftest.py)."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from httpx import AsyncClient

from tests.conftest import CUTOFF, auth_headers, login

# --------------------------------------------------------------------------- auth


async def test_health_reports_database_and_model(client: AsyncClient) -> None:
    body = (await client.get("/health")).json()
    assert body == {"status": "ok", "database": True, "model_loaded": True}


async def test_login_then_me_returns_the_profile_without_secrets(client: AsyncClient) -> None:
    headers = await auth_headers(client, "analyst")
    me = (await client.get("/auth/me", headers=headers)).json()
    assert me["email"] == "analyst@logitrack.dev" and me["role"] == "analyst"
    assert "hashed_password" not in me


@pytest.mark.parametrize("email", ["admin@logitrack.dev", "nobody@logitrack.dev"])
async def test_bad_credentials_get_the_same_401(client: AsyncClient, email: str) -> None:
    response = await client.post("/auth/login", json={"email": email, "password": "wrong-pass"})
    assert response.status_code == 401
    assert response.json()["detail"] == "Incorrect e-mail or password."


async def test_endpoints_require_a_token(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/kpi/summary")).status_code == 401


async def test_refresh_tokens_are_single_use(client: AsyncClient) -> None:
    tokens = await login(client, "viewer")
    first = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert first.status_code == 200
    replay = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert replay.status_code == 401


async def test_logout_revokes_the_refresh_token(client: AsyncClient) -> None:
    tokens = await login(client, "viewer")
    out = await client.post("/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    assert out.status_code == 204
    again = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert again.status_code == 401


async def test_an_access_token_is_not_accepted_as_a_refresh_token(client: AsyncClient) -> None:
    tokens = await login(client, "viewer")
    response = await client.post("/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert response.status_code == 401


async def test_login_is_rate_limited(client: AsyncClient) -> None:
    body = {"email": "viewer@logitrack.dev", "password": "wrong-pass"}
    codes = [(await client.post("/auth/login", json=body)).status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]


async def test_roles_gate_export_and_predict(client: AsyncClient) -> None:
    viewer = await auth_headers(client, "viewer")
    analyst = await auth_headers(client, "analyst")
    assert (await client.get("/api/v1/shipments/export", headers=viewer)).status_code == 403
    assert (await client.post("/api/v1/ml/predict", json={}, headers=viewer)).status_code == 403
    export = await client.get("/api/v1/shipments/export?customer_state=BA", headers=analyst)
    assert export.status_code == 200
    assert export.text.splitlines()[0].startswith("order_id,order_status")


async def test_only_admins_create_users(client: AsyncClient) -> None:
    new_user = {"email": "new@logitrack.dev", "password": "long-enough-pw", "full_name": "New"}
    analyst = await auth_headers(client, "analyst")
    admin = await auth_headers(client, "admin")
    assert (await client.post("/auth/users", json=new_user, headers=analyst)).status_code == 403
    assert (await client.post("/auth/users", json=new_user, headers=admin)).status_code == 201
    assert (await client.post("/auth/users", json=new_user, headers=admin)).status_code == 409


# --------------------------------------------------------------------------- KPIs


async def test_kpi_summary_matches_a_pandas_recount(
    client: AsyncClient, database: pd.DataFrame
) -> None:
    kpi = (
        await client.get("/api/v1/kpi/summary", headers=await auth_headers(client, "viewer"))
    ).json()
    delivered = database[database["is_late"].notna()]
    assert kpi["total_orders"] == len(database)
    assert kpi["delivered"] == len(delivered)
    assert kpi["late"] == int(delivered["is_late"].sum())
    assert kpi["on_time_rate"] == pytest.approx(100 * (1 - delivered["is_late"].mean()), abs=0.01)
    assert kpi["fulfillment_rate"] == pytest.approx(100 * len(delivered) / len(database), abs=0.01)


async def test_summary_respects_the_date_range(client: AsyncClient, database: pd.DataFrame) -> None:
    headers = await auth_headers(client, "viewer")
    kpi = (
        await client.get("/api/v1/kpi/summary?start=2017-03-01&end=2017-03-31", headers=headers)
    ).json()
    in_march = database["purchase_ts"].between("2017-03-01", "2017-03-31 23:59:59")
    assert kpi["total_orders"] == int(in_march.sum())


async def test_trend_and_regions(client: AsyncClient, database: pd.DataFrame) -> None:
    headers = await auth_headers(client, "viewer")
    trend = (await client.get("/api/v1/kpi/trend?granularity=month", headers=headers)).json()
    assert all(point["orders"] >= 30 for point in trend)
    assert [p["period"] for p in trend] == sorted(p["period"] for p in trend)

    regions = {
        r["state"]: r for r in (await client.get("/api/v1/kpi/regions", headers=headers)).json()
    }
    assert set(regions) == set(database["customer_state"])
    # The factory makes deliveries to BA slower, so BA must be the worst state.
    assert min(regions.values(), key=lambda r: r["on_time_rate"])["state"] == "BA"


async def test_lateness_impact_matches_a_pandas_recount(
    client: AsyncClient, database: pd.DataFrame
) -> None:
    headers = await auth_headers(client, "viewer")
    got = (await client.get("/api/v1/kpi/lateness-impact", headers=headers)).json()

    reviewed = database[database["is_late"].notna() & database["review_score"].notna()]
    bucket = pd.cut(
        reviewed["delay_days"].astype(float),
        bins=[-float("inf"), 0, 3, 7, float("inf")],
        labels=["on_time", "1-3", "4-7", "8+"],
    )
    expected = reviewed.groupby(bucket, observed=True).agg(
        orders=("order_id", "size"),
        avg_review=("review_score", "mean"),
        low_review_share=("review_score", lambda s: (s <= 2).mean()),
        goods_value=("price", "sum"),
    )
    assert [row["bucket"] for row in got] == list(expected.index)
    for row in got:
        want = expected.loc[row["bucket"]]
        assert row["orders"] == want["orders"]
        assert row["avg_review"] == pytest.approx(want["avg_review"], abs=0.005)
        assert row["low_review_share"] == pytest.approx(want["low_review_share"], abs=0.00005)
        assert row["goods_value"] == pytest.approx(want["goods_value"], abs=0.01)


async def test_promise_accuracy_matches_a_pandas_recount(
    client: AsyncClient, database: pd.DataFrame
) -> None:
    headers = await auth_headers(client, "viewer")
    got = (await client.get("/api/v1/kpi/promise?granularity=month", headers=headers)).json()

    d = database[database["is_late"].notna()]
    month = d["purchase_ts"].dt.to_period("M").dt.start_time.dt.strftime("%Y-%m-%d")
    expected = (
        d.assign(actual=_days_between(d["delivered_ts"], d["purchase_ts"]))
        .groupby(month)
        .agg(
            orders=("order_id", "size"),
            promised=("promised_days", "mean"),
            actual=("actual", "mean"),
            early=("delay_days", lambda s: (s <= -7).mean()),
        )
    )
    expected = expected[expected["orders"] >= 30]
    assert [p["period"] for p in got] == list(expected.index)
    for point in got:
        want = expected.loc[point["period"]]
        assert point["orders"] == want["orders"]
        assert point["avg_promised_days"] == pytest.approx(want["promised"], abs=0.005)
        assert point["avg_actual_days"] == pytest.approx(want["actual"], abs=0.005)
        assert point["early_7d_share"] == pytest.approx(want["early"], abs=0.00005)


def _days_between(later: pd.Series, earlier: pd.Series) -> pd.Series:
    return (later - earlier).dt.total_seconds() / 86_400


async def test_delay_attribution_matches_a_pandas_recount(
    client: AsyncClient, database: pd.DataFrame
) -> None:
    headers = await auth_headers(client, "viewer")
    got = (await client.get("/api/v1/kpi/delay-attribution", headers=headers)).json()
    d = database[database["is_late"].notna()]

    stages = {row["outcome"]: row for row in got["stages"]}
    assert list(stages) == ["on_time", "late"]
    outcome = pd.Series(np.where(d["is_late"].astype(bool), "late", "on_time"), index=d.index)
    for name, g in d.groupby(outcome):
        handling = _days_between(g["carrier_ts"], g["approved_ts"])
        transit = _days_between(g["delivered_ts"], g["carrier_ts"])
        valid_transit = (g["delivered_ts"] >= g["carrier_ts"]) & (
            g["carrier_ts"] >= g["purchase_ts"]
        )
        assert stages[name]["orders"] == len(g)
        assert stages[name]["handling_days"] == pytest.approx(
            handling[handling >= 0].mean(), abs=0.005
        )
        assert stages[name]["transit_days"] == pytest.approx(
            transit[valid_transit].mean(), abs=0.005
        )

    h = d[(d["carrier_ts"] >= d["purchase_ts"]) & d["shipping_limit_ts"].notna()]
    after = h["carrier_ts"] > h["shipping_limit_ts"]
    handoff = {row["handoff"]: row for row in got["handoff"]}
    assert list(handoff) == ["by_limit", "after_limit"]
    for name, part in (("by_limit", h[~after]), ("after_limit", h[after])):
        assert handoff[name]["orders"] == len(part)
        assert handoff[name]["late"] == int(part["is_late"].sum())
        assert handoff[name]["share_of_late"] == pytest.approx(
            part["is_late"].sum() / h["is_late"].sum(), abs=0.00005
        )
    # The factory ties a late handoff to a longer trip, so those orders are late more often.
    assert handoff["after_limit"]["late_rate"] > handoff["by_limit"]["late_rate"]


async def test_lanes_match_a_pandas_recount(client: AsyncClient, database: pd.DataFrame) -> None:
    headers = await auth_headers(client, "viewer")
    got = (await client.get("/api/v1/kpi/lanes?min_orders=1&limit=100", headers=headers)).json()

    d = database[database["is_late"].notna()]
    d = d[(d["delivered_ts"] >= d["carrier_ts"]) & (d["carrier_ts"] >= d["purchase_ts"])]
    expected = (
        d.assign(transit=_days_between(d["delivered_ts"], d["carrier_ts"]))
        .groupby(["seller_state", "customer_state"])
        .agg(
            orders=("order_id", "size"),
            late_rate=("is_late", "mean"),
            p50=("transit", lambda t: t.quantile(0.5)),  # linear, like PERCENTILE_CONT
            p90=("transit", lambda t: t.quantile(0.9)),
        )
    )
    assert len(got) == len(expected)
    p90s = [row["transit_p90_days"] for row in got]
    assert p90s == sorted(p90s, reverse=True)
    for row in got:
        want = expected.loc[(row["seller_state"], row["customer_state"])]
        assert row["orders"] == want["orders"]
        assert row["late_rate"] == pytest.approx(want["late_rate"], abs=0.00005)
        assert row["transit_p50_days"] == pytest.approx(want["p50"], abs=0.051)
        assert row["transit_p90_days"] == pytest.approx(want["p90"], abs=0.051)

    top = (await client.get("/api/v1/kpi/lanes?limit=3", headers=headers)).json()
    assert len(top) == 3 and all(row["orders"] >= 50 for row in top)

    empty = await client.get("/api/v1/kpi/lateness-impact?start=2030-01-01", headers=headers)
    assert empty.status_code == 200 and empty.json() == []


# --------------------------------------------------------------------------- shipments & sellers


async def test_shipment_filters_and_pagination(client: AsyncClient, database: pd.DataFrame) -> None:
    headers = await auth_headers(client, "viewer")
    page = (
        await client.get(
            "/api/v1/shipments?customer_state=BA&is_late=true&page_size=7", headers=headers
        )
    ).json()
    expected = database[(database["customer_state"] == "BA") & (database["is_late"] == True)]  # noqa: E712
    assert page["total"] == len(expected)
    assert len(page["items"]) == 7
    assert all(item["customer_state"] == "BA" and item["is_late"] for item in page["items"])


async def test_shipment_detail(client: AsyncClient) -> None:
    headers = await auth_headers(client, "viewer")
    detail = (await client.get("/api/v1/shipments/o00001", headers=headers)).json()
    assert detail["order_id"] == "o00001" and "seller_prior_late_rate" in detail
    assert (await client.get("/api/v1/shipments/missing", headers=headers)).status_code == 404


async def test_seller_scorecard_and_detail(client: AsyncClient) -> None:
    headers = await auth_headers(client, "viewer")
    sellers = (await client.get("/api/v1/sellers?sort=orders&page_size=3", headers=headers)).json()
    orders = [s["orders"] for s in sellers["items"]]
    assert orders == sorted(orders, reverse=True) and sellers["total"] == 8
    seller_id = sellers["items"][0]["seller_id"]
    detail = (await client.get(f"/api/v1/sellers/{seller_id}", headers=headers)).json()
    assert detail["orders"] == orders[0] and detail["trend"]
    assert (await client.get("/api/v1/sellers/missing", headers=headers)).status_code == 404


async def test_seller_sla_rate_matches_a_pandas_recount(
    client: AsyncClient, database: pd.DataFrame
) -> None:
    headers = await auth_headers(client, "viewer")
    page = (
        await client.get("/api/v1/sellers?sort=sla_rate&order=asc&page_size=100", headers=headers)
    ).json()

    d = database[(database["carrier_ts"] >= database["purchase_ts"])]
    d = d[d["shipping_limit_ts"].notna()]
    expected = (d["carrier_ts"] <= d["shipping_limit_ts"]).groupby(d["seller_id"]).mean()
    rates = [s["sla_rate"] for s in page["items"]]
    assert rates == sorted(rates) and len(rates) == 8
    for seller in page["items"]:
        assert seller["sla_rate"] == pytest.approx(expected[seller["seller_id"]], abs=0.00005)


# --------------------------------------------------------------------------- alerts & model


def _expected_queue(orders: pd.DataFrame, as_of: date, threshold: float) -> pd.DataFrame:
    """Independent pandas version of the backtest rules in app/routers/alerts.py."""
    t = pd.Timestamp(as_of)
    promised = pd.to_datetime(orders["estimated_delivery"])
    in_training = (orders["purchase_ts"] < CUTOFF) & (promised < CUTOFF)
    queue = orders[
        (orders["purchase_ts"] < t)
        & (orders["purchase_ts"] >= t - timedelta(days=60))
        & ~orders["order_status"].isin(["canceled", "unavailable"])
        & (orders["delivered_ts"].isna() | (orders["delivered_ts"] >= t))
        & ~in_training
        & (promised >= t)
    ]
    return queue.assign(
        flagged=queue["delay_probability"] >= threshold,
        missed=queue["is_late"].fillna(True).astype(bool),
    )


@pytest.mark.parametrize("as_of", [date(2018, 2, 15), date(2018, 4, 2)])
async def test_backtest_matches_an_independent_recount(
    client: AsyncClient, scored: tuple[pd.DataFrame, object], as_of: date
) -> None:
    orders, model = scored
    headers = await auth_headers(client, "viewer")
    window = (await client.get("/api/v1/alerts/window", headers=headers)).json()
    assert window["cutoff"] == "2018-01-01" and window["default_capacity"] == 100

    queue = _expected_queue(orders, as_of, model.threshold)
    ranked = queue.sort_values(["delay_probability", "order_id"], ascending=[False, True])
    assert 40 < len(queue) < 100
    # A handful, about half, and the default, which is more than this small queue holds.
    for k in (7, 40, 100):
        url = f"/api/v1/alerts?as_of={as_of}" + (f"&capacity={k}" if k != 100 else "")
        body = (await client.get(url, headers=headers)).json()
        stats, team, top = body["stats"], body["at_capacity"], ranked.head(k)
        assert stats["in_transit"] == len(queue)
        assert stats["flagged"] == int(queue["flagged"].sum())
        assert stats["flagged_late"] == int((queue["flagged"] & queue["missed"]).sum())

        assert [i["order_id"] for i in body["items"]] == top["order_id"].tolist()
        assert team["capacity"] == k and team["checked"] == min(k, len(queue))
        assert team["late_caught"] == int(top["missed"].sum())
        assert team["precision"] == pytest.approx(top["missed"].mean())
        assert team["lift"] == pytest.approx(top["missed"].mean() / queue["missed"].mean())
        assert team["recall"] == pytest.approx(top["missed"].sum() / queue["missed"].sum())


async def test_capacity_must_be_a_sensible_number_of_orders(client: AsyncClient) -> None:
    headers = await auth_headers(client, "viewer")
    for bad in ("0", "501", "many"):
        url = f"/api/v1/alerts?as_of=2018-02-15&capacity={bad}"
        assert (await client.get(url, headers=headers)).status_code == 422


async def test_backtest_refuses_dates_inside_the_training_window(client: AsyncClient) -> None:
    headers = await auth_headers(client, "viewer")
    assert (await client.get("/api/v1/alerts?as_of=2017-06-01", headers=headers)).status_code == 422


async def test_what_if_prediction_and_model_card(client: AsyncClient) -> None:
    analyst = await auth_headers(client, "analyst")
    slow = await client.post("/api/v1/ml/predict", json={"customer_state": "BA"}, headers=analyst)
    fast = await client.post("/api/v1/ml/predict", json={"customer_state": "SP"}, headers=analyst)
    assert slow.status_code == fast.status_code == 200
    assert slow.json()["delay_probability"] > fast.json()["delay_probability"]
    bad = await client.post("/api/v1/ml/predict", json={"price": -5}, headers=analyst)
    assert bad.status_code == 422

    card = (
        await client.get("/api/v1/ml/model", headers=await auth_headers(client, "viewer"))
    ).json()
    assert card["cutoff"] == "2018-01-01" and "roc_auc" in card["metrics"]


async def test_a_model_card_saved_by_version_1_1_gains_the_inflight_comparison(
    scored: tuple[pd.DataFrame, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import get_settings
    from ml import model_store
    from ml.train import main

    _, model = scored
    monkeypatch.setattr(get_settings(), "MODEL_DIR", tmp_path)
    old_card = {k: v for k, v in model.card.items() if k != "inflight"}
    model_store.save(tmp_path, model.pipeline, old_card)

    main(["--if-missing"])
    upgraded = model_store.load(tmp_path)[1]
    # Same model, same cutoff; the comparison read from the database matches the one in memory.
    assert {k: v for k, v in upgraded.items() if k != "inflight"} == old_card
    assert upgraded["inflight"]["checks"] == [
        c | {"value": pytest.approx(c["value"])} for c in model.card["inflight"]["checks"]
    ]
