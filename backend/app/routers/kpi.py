"""Headline KPIs, trend, and breakdowns by category and region — all aggregated in SQL."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.auth.service import ViewerUser
from app.routers.common import EndDate, Session, StartDate, purchase_window, rows
from app.schemas import (
    CategoryRow,
    DelayAttribution,
    KPISummary,
    LaneRow,
    LatenessImpactRow,
    PromisePoint,
    RegionRow,
    TrendPoint,
)

router = APIRouter(prefix="/api/v1/kpi", tags=["kpi"])

MIN_PERIOD_ORDERS = 30  # hide weeks/months too small to read a rate from
MIN_CATEGORY_ORDERS = 100
MIN_LANE_ORDERS = 50

# Recorded timestamps are sometimes out of order (see etl.transform.timeline_issues);
# a stage with a negative duration is skipped rather than averaged in.
VALID_HANDOFF = "carrier_ts >= purchase_ts"
VALID_TRANSIT = f"delivered_ts >= carrier_ts AND {VALID_HANDOFF}"


def _days(later: str, earlier: str) -> str:
    return f"EXTRACT(EPOCH FROM {later} - {earlier}) / 86400"


def _avg_days(later: str, earlier: str, valid: str) -> str:
    """Mean days from ``earlier`` to ``later`` over rows where ``valid`` holds."""
    return f"ROUND((AVG({_days(later, earlier)}) FILTER (WHERE {valid}))::numeric, 2)::float"


ON_TIME_RATE = (
    "ROUND(100.0 * COUNT(*) FILTER (WHERE NOT is_late) / NULLIF(COUNT(is_late), 0), 2)::float"
)
DELIVERY_DAYS = (
    "ROUND((AVG(EXTRACT(EPOCH FROM delivered_ts - purchase_ts) / 86400)"
    " FILTER (WHERE is_late IS NOT NULL))::numeric, 2)::float"
)


@router.get("/summary", response_model=KPISummary)
async def summary(_: ViewerUser, db: Session, start: StartDate = None, end: EndDate = None) -> dict:
    where, params = purchase_window(start, end)
    [row] = await rows(
        db,
        f"""
        SELECT COUNT(*) AS total_orders,
               COUNT(is_late) AS delivered,
               COUNT(*) FILTER (WHERE is_late) AS late,
               {ON_TIME_RATE} AS on_time_rate,
               ROUND(100.0 * COUNT(is_late) / NULLIF(COUNT(*), 0), 2)::float AS fulfillment_rate,
               ROUND(AVG(delay_days) FILTER (WHERE is_late), 2)::float AS avg_delay_days_late,
               {DELIVERY_DAYS} AS avg_delivery_days,
               ROUND(AVG(freight_value), 2)::float AS avg_freight,
               MIN(purchase_ts)::date AS first_order,
               MAX(purchase_ts)::date AS last_order
        FROM shipments WHERE {where}""",
        params,
    )
    return row


@router.get("/trend", response_model=list[TrendPoint])
async def trend(
    _: ViewerUser,
    db: Session,
    start: StartDate = None,
    end: EndDate = None,
    granularity: Annotated[Literal["week", "month"], Query()] = "week",
) -> list[dict]:
    where, params = purchase_window(start, end)
    # granularity is validated by the Literal above, so it is safe to inline.
    return await rows(
        db,
        f"""
        SELECT DATE_TRUNC('{granularity}', purchase_ts)::date AS period,
               COUNT(is_late) AS orders,
               {ON_TIME_RATE} AS on_time_rate,
               {DELIVERY_DAYS} AS avg_delivery_days
        FROM shipments WHERE {where}
        GROUP BY 1 HAVING COUNT(is_late) >= {MIN_PERIOD_ORDERS}
        ORDER BY 1""",
        params,
    )


@router.get("/categories", response_model=list[CategoryRow])
async def categories(
    _: ViewerUser,
    db: Session,
    start: StartDate = None,
    end: EndDate = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> list[dict]:
    where, params = purchase_window(start, end)
    return await rows(
        db,
        f"""
        SELECT category,
               COUNT(is_late) AS orders,
               ROUND(AVG(is_late::int), 4)::float AS late_rate,
               ROUND(AVG(delay_days) FILTER (WHERE is_late), 2)::float AS avg_delay_days_late
        FROM shipments WHERE {where} AND category IS NOT NULL
        GROUP BY category HAVING COUNT(is_late) >= {MIN_CATEGORY_ORDERS}
        ORDER BY late_rate DESC LIMIT :limit""",
        {**params, "limit": limit},
    )


@router.get("/regions", response_model=list[RegionRow])
async def regions(
    _: ViewerUser, db: Session, start: StartDate = None, end: EndDate = None
) -> list[dict]:
    """Delivery performance by customer (destination) state."""
    where, params = purchase_window(start, end)
    return await rows(
        db,
        f"""
        SELECT customer_state AS state,
               COUNT(*) AS orders,
               {ON_TIME_RATE} AS on_time_rate,
               {DELIVERY_DAYS} AS avg_delivery_days,
               ROUND(AVG(freight_value), 2)::float AS avg_freight,
               ROUND(AVG(distance_km)::numeric, 1)::float AS avg_distance_km
        FROM shipments WHERE {where} AND customer_state IS NOT NULL
        GROUP BY customer_state ORDER BY orders DESC""",
        params,
    )


@router.get("/lateness-impact", response_model=list[LatenessImpactRow])
async def lateness_impact(
    _: ViewerUser, db: Session, start: StartDate = None, end: EndDate = None
) -> list[dict]:
    """Review scores by how late the order was: what a broken promise costs."""
    where, params = purchase_window(start, end)
    return await rows(
        db,
        f"""
        SELECT CASE WHEN delay_days <= 0 THEN 'on_time'
                    WHEN delay_days <= 3 THEN '1-3'
                    WHEN delay_days <= 7 THEN '4-7'
                    ELSE '8+' END AS bucket,
               COUNT(*) AS orders,
               ROUND(AVG(review_score), 2)::float AS avg_review,
               ROUND(AVG((review_score <= 2)::int), 4)::float AS low_review_share,
               ROUND(SUM(price), 2)::float AS goods_value
        FROM shipments WHERE {where} AND is_late IS NOT NULL AND review_score IS NOT NULL
        GROUP BY 1 ORDER BY MIN(delay_days)""",
        params,
    )


@router.get("/delay-attribution", response_model=DelayAttribution)
async def delay_attribution(
    _: ViewerUser, db: Session, start: StartDate = None, end: EndDate = None
) -> dict:
    """Time per stage for delivered orders, and lateness by seller handoff vs the limit."""
    where, params = purchase_window(start, end)
    stages = await rows(
        db,
        f"""
        SELECT CASE WHEN is_late THEN 'late' ELSE 'on_time' END AS outcome,
               COUNT(*) AS orders,
               {_avg_days("approved_ts", "purchase_ts", "approved_ts >= purchase_ts")}
                 AS approval_days,
               {_avg_days("carrier_ts", "approved_ts", "carrier_ts >= approved_ts")}
                 AS handling_days,
               {_avg_days("delivered_ts", "carrier_ts", VALID_TRANSIT)} AS transit_days
        FROM shipments WHERE {where} AND is_late IS NOT NULL
        GROUP BY 1 ORDER BY 1 DESC""",
        params,
    )
    handoff = await rows(
        db,
        f"""
        SELECT CASE WHEN carrier_ts > shipping_limit_ts THEN 'after_limit' ELSE 'by_limit' END
                 AS handoff,
               COUNT(*) AS orders,
               COUNT(*) FILTER (WHERE is_late) AS late,
               ROUND(AVG(is_late::int), 4)::float AS late_rate,
               ROUND(COUNT(*) FILTER (WHERE is_late)
                     / NULLIF(SUM(COUNT(*) FILTER (WHERE is_late)) OVER (), 0), 4)::float
                 AS share_of_late
        FROM shipments
        WHERE {where} AND is_late IS NOT NULL AND shipping_limit_ts IS NOT NULL
          AND {VALID_HANDOFF}
        GROUP BY 1 ORDER BY 1 DESC""",
        params,
    )
    return {"stages": stages, "handoff": handoff}


@router.get("/lanes", response_model=list[LaneRow])
async def lanes(
    _: ViewerUser,
    db: Session,
    start: StartDate = None,
    end: EndDate = None,
    min_orders: Annotated[int, Query(ge=1)] = MIN_LANE_ORDERS,
    limit: Annotated[int, Query(ge=1, le=100)] = 15,
) -> list[dict]:
    """Seller-state to customer-state lanes, slowest carrier transit (p90) first."""
    where, params = purchase_window(start, end)
    transit = _days("delivered_ts", "carrier_ts")
    return await rows(
        db,
        f"""
        SELECT seller_state, customer_state,
               COUNT(*) AS orders,
               ROUND(AVG(is_late::int), 4)::float AS late_rate,
               ROUND((PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY {transit}))::numeric, 1)::float
                 AS transit_p50_days,
               ROUND((PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY {transit}))::numeric, 1)::float
                 AS transit_p90_days
        FROM shipments
        WHERE {where} AND is_late IS NOT NULL AND {VALID_TRANSIT}
          AND seller_state IS NOT NULL AND customer_state IS NOT NULL
        GROUP BY seller_state, customer_state HAVING COUNT(*) >= :min_orders
        ORDER BY transit_p90_days DESC, orders DESC LIMIT :limit""",
        {**params, "min_orders": min_orders, "limit": limit},
    )


@router.get("/promise", response_model=list[PromisePoint])
async def promise(
    _: ViewerUser,
    db: Session,
    start: StartDate = None,
    end: EndDate = None,
    granularity: Annotated[Literal["week", "month"], Query()] = "week",
) -> list[dict]:
    """Promised vs actual delivery time per period: how much slack the promise carries."""
    where, params = purchase_window(start, end)
    # granularity is validated by the Literal above, so it is safe to inline.
    return await rows(
        db,
        f"""
        SELECT DATE_TRUNC('{granularity}', purchase_ts)::date AS period,
               COUNT(*) AS orders,
               ROUND(AVG(promised_days)::numeric, 2)::float AS avg_promised_days,
               {DELIVERY_DAYS} AS avg_actual_days,
               ROUND(AVG((delay_days <= -7)::int), 4)::float AS early_7d_share
        FROM shipments WHERE {where} AND is_late IS NOT NULL
        GROUP BY 1 HAVING COUNT(*) >= {MIN_PERIOD_ORDERS}
        ORDER BY 1""",
        params,
    )
