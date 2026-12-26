# Changelog

## 1.2.0 — unreleased

The at-risk queue is sized by what a team can handle, and a second model that re-scores open orders
every morning was tested against a bar fixed beforehand. It missed the bar, so it is published and not
used.

### Added

- **Capacity on the At-risk page**: "Our team can handle K orders a day" cuts the queue to the K
  riskiest orders and shows how many were late, precision@K, lift@K and the share of the queue's late
  orders caught.
- **Morning snapshots** (`backend/ml/snapshots.py`): what each open order looked like on a given
  morning, using only events recorded before it. Tests change everything that happened later and check
  that nothing moves.
- **In-flight comparison** (`backend/ml/inflight.py`): a model fitted on those snapshots against the
  checkout score and against a plain sort by due date, on the 30 Mondays from the cutoff to the last
  purchase. Its bar has five conditions, committed before the comparison was run. It met four: on
  12 March 2018 it found clearly fewer late orders than the checkout score among orders with 3 or more
  days left. The queue keeps the checkout score. The result is on the Model page and in
  `GET /api/v1/ml/model` under `inflight`.

### Changed

- `GET /api/v1/alerts` takes `capacity` (1 to 500, default 100) instead of `limit`. `items` are the
  `capacity` riskiest orders of the queue, whether or not they pass the model's threshold, and the new
  `at_capacity` holds the numbers for them. An item's `risk` can now also be `low`. `stats` is
  unchanged and still describes the threshold, for comparison.
- `GET /api/v1/alerts/window` also returns `default_capacity`.
- Training runs the comparison too, which adds about 10 seconds on the full data.

### Upgrading

There is no migration and nothing to reload. On the first start, the comparison is added to the model
card saved by 1.1; the model and its scores stay as they are. Coming from 1.0, reload the data and
retrain once, so that the comparison uses the shipping limits too, then restart the API:

```bash
docker compose exec api sh -c "python -m etl.run && python -m ml.train"
```

```bash
docker compose restart api
```

## 1.1.0 — 2026-12-09

Turns the dashboard from "how late are we" into "what lateness costs, who causes it, and how honest
the promise is".

### Added

- **Cost of lateness**: `GET /api/v1/kpi/lateness-impact` gives the review score, the share of 1–2★
  reviews and the goods value of delivered orders, bucketed by days late (on time, 1–3, 4–7, 8+). New
  "What lateness costs" panel on the Overview page.
- **Seller or carrier**: `GET /api/v1/kpi/delay-attribution` splits delivery time into approval,
  seller handling and carrier transit for on-time and late orders, and compares the late rate of orders
  handed to the carrier by vs after the seller's shipping limit. New "Where late orders lose time"
  panel on the Overview page.
- **Slowest lanes**: `GET /api/v1/kpi/lanes` gives late rate and median and 90th-percentile carrier
  transit per seller-state to customer-state lane. New table on the Regions page.
- **Seller SLA**: the seller scorecard has `sla_rate`, the share of orders handed to the carrier by the
  shipping limit, as a sortable column and a card on the seller page.
- **Promise accuracy**: `GET /api/v1/kpi/promise` gives promised vs actual delivery days and the share
  delivered a week or more early, per week or month. New chart on the Overview page.
- `shipments.shipping_limit_ts` (migration `0002`), read from the order items' `shipping_limit_date`.
- The ETL logs how many orders have out-of-order timestamps (carrier before purchase or approval,
  delivery before carrier). They are kept as recorded; stage averages leave those stages out.

### Changed

- The bundled sample was regenerated to carry `shipping_limit_date` (same seed, same 22,962 orders).

### Fixed

- Running the Alembic migrations in-process silenced every logger that already existed, such as the
  ETL's (`fileConfig` now keeps them).

### Upgrading

The migration runs on start, but `etl.run --if-empty` does not reload a database that already has
data, so the new column stays empty. Reload once; the second command re-scores the reloaded orders
with the saved model:

```bash
docker compose exec api sh -c "python -m etl.run && python -m ml.train --if-missing"
```

## 1.0.0 — 2026-10-18

A rewrite of the v0 prototype. The visual design is kept; the data pipeline, model, API, frontend
data layer, infrastructure and tests are new. See "Project history" in the README for why.

### Added

- **Point-in-time features** built from due events with `merge_asof`, so no order sees its own outcome
  or anything from its future: seller order history and smoothed miss rate, the 14-day network miss
  rate, 7-day order volume, and the promise compared with last week's typical promise.
- **Out-of-time evaluation**: train before 1 Feb 2018 (with labels knowable at the cutoff), test once on
  everything after; feature set chosen by rolling-origin CV inside the training window; threshold chosen
  on a time-based validation slice.
- **Model card** with metrics against single-feature baselines, a monthly breakdown that exposes drift,
  and permutation importance; served by `GET /api/v1/ml/model`.
- **Alert backtest**: `GET /api/v1/alerts?as_of=…` replays the in-transit queue of any morning after the
  cutoff and reports precision, recall and lift against the real outcomes; new At-risk queue page.
- **What-if scoring**: `POST /api/v1/ml/predict` (analyst role) and a form on the Model page.
- **Regions** tile map of the 27 states, a seller detail page, and an order drawer showing the features
  the model saw.
- **Demo accounts** (`viewer@`, `analyst@`, `admin@logitrack.dev`) created by `python -m app.seed`, with
  one-click fill on the sign-in page when built with `VITE_DEMO_PASSWORD`.
- **Bundled 25% sample** of the dataset (`data/sample/`, sampled by seller) so the demo runs without a
  download; `python -m etl.sample` regenerates it.
- **One-command Docker stack**: `docker compose up` migrates, loads, trains and seeds on first start and
  is idempotent afterwards; `WEB_PORT` picks the host port.
- **CI** that lints and tests both halves against PostgreSQL 16 and then boots the whole stack.
- Tests that fail if leakage is re-introduced, API tests against real PostgreSQL through the Alembic
  migration, and frontend unit tests.

### Changed

- One fact table, `shipments`, holds every order (all statuses), its outcome, features and model
  score. KPIs, scorecards and the backtest are SQL aggregates instead of pandas over the whole table.
- "Late" now means delivered on a later calendar day than promised (the promise is a date).
- Order totals sum all items instead of using the first item only.
- Model: `HistGradientBoostingClassifier` inside a single scikit-learn `Pipeline` (replacing a random
  forest with a separate dict of label encoders), unweighted so its probabilities stay meaningful.
- ETL loads with `TRUNCATE` + `COPY` in one transaction: about 3 seconds instead of about 25.
- Auth uses PyJWT and bcrypt directly (replacing python-jose and passlib), checks issuer and audience,
  rotates refresh tokens atomically, and keeps no raw tokens in the database.
- Frontend data layer rewritten against the new API: typed TanStack Query hooks, a single shared token
  refresh, lazily loaded pages, a responsive layout.
- The database schema is a single fresh Alembic migration.

### Removed

- MinIO, Redis, the MLflow server, the nginx SSL proxy, Adminer, three in-process APScheduler jobs, and
  the PDF report generator (it depended on Chrome through kaleido).
- The `kpi_daily`, `seller_stats`, `ml_model_versions` and `reports_log` tables.
- Reports, Settings and Prediction pages (prediction now lives on the Model page), a theme toggle
  that had no light theme, and 14 unused npm dependencies.
- Committed artefacts and local files: `mlflow.db`, `mlruns/`, `tsconfig.tsbuildinfo`,
  `.claude/settings.local.json`, and generated marketing documents.

### Fixed

- Target leakage in the seller delay-rate feature and a random split on time-ordered data, which had
  inflated ROC-AUC to 0.80 (the out-of-time value is 0.653).
- The Alerts page was always empty because the ETL never loaded undelivered orders.
- Fulfillment rate always read 100%.
- A fresh install had no way to create the first user.
- The frontend build (TypeScript errors, an undefined `setPage` that crashed the Alerts filters), all
  ESLint and ruff errors, and the 8 failing backend tests.
- The trend chart's y-axis showing "9608%".
- Seller rankings dominated by sellers with only one or two delivered orders.
- Missing `greenlet` dependency for SQLAlchemy's async engine, found by the first clean Docker build.

## 0.x — 2026-04

Initial prototype: ETL, KPI engine, random-forest delay classifier with MLflow tracking, FastAPI with
JWT auth, React dashboard, PDF reports and a multi-service Docker setup.
