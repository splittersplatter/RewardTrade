# RewardTrade

RewardTrade is a prototype for exchanging simulated loyalty points. The existing TypeScript server remains in `server/`; the implementation described here is in `backend/` and `frontend/`. Cycle orders are matched in scheduled PostgreSQL-backed batches using the verified Dinic-based construction; each cycle settles atomically. The new application supports registration, sign-in, simulated faucet credits, balances, ledger history, and instant simulated exchange. See [the algorithm notes](docs/algorithm-spike.md) and [implementation plan](IMPLEMENTATION_PLAN.md).

## Local stack

With Docker Compose installed, run:

```sh
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose exec api python -m app.seed
```

Open http://localhost:5173. API health and database readiness are at http://localhost:5000/health and http://localhost:5000/ready. The default Compose credentials and demo setting are for local development only. Run `docker compose down` to stop services; add `-v` only if you intend to delete the database volume.

To run the local checks with Python and Node installed:

```sh
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
PYTHONPATH=.:backend .venv/bin/pytest backend/tests tests
npm ci --prefix frontend
npm run build --prefix frontend
```

The migration and seed commands require PostgreSQL. The seed adds three simulated currencies and reference values, and is safe to run again. The Redis-backed Celery worker runs scheduled matching and expiry tasks.

CI also builds the Compose images, starts the full stack, applies migrations and seeds twice, checks both the API and frontend proxy, pings the Celery worker, and settles a scheduled three-currency cycle. The Compose smoke test needs a working Docker daemon; local process-based checks do not establish that the images themselves build or start successfully.

The Compose stack enables demo mode. New accounts start at zero; select a preset amount in the faucet to issue simulated points. The faucet and exchange inventory accounts represent simulated platform inventory. Set `TOKEN_SECRET` to a strong private value when running outside demo mode; demo mode uses a local development secret by default.

`FAUCET_PRESETS` accepts comma-separated positive decimal point amounts (at most eight fractional digits), for example `100,250.5,1000`. The public configuration endpoint exposes presets only when demo mode is enabled. Reference values are stored in sealed versions: a version must contain every currency before it is sealed, and sealed values cannot be changed or extended.

For the PostgreSQL integration tests, set `TEST_DATABASE_ADMIN_URL` to a PostgreSQL connection whose role can create and drop temporary test databases, then run the test command above. These tests exercise concurrent balance changes and database-enforced immutability; without that variable they are skipped.

Instant exchange quotes use one sealed reference-value snapshot and round the destination down to eight decimal places; quotes that would produce zero points are rejected. Confirmation requires the quoted version and a per-user idempotency key. If reference values change before confirmation, obtain a new quote. An exchange debits the full source amount, including any rounding remainder in reference value. Its four ledger entries and durable activity record commit together; a best-effort PostgreSQL notification follows commit, so consumers must refetch durable state after reconnecting.

Cycle orders reserve the offered source amount. Estimates use current reference values but do not lock a rate; the batch rate applies. Unfilled reservations are released on cancellation or expiry. `ORDER_TTL_SECONDS` controls order lifetime (default 86400); `ORDER_EXPIRY_INTERVAL_SECONDS` controls the Celery expiry scan (default 5). An order creation retry must reuse its idempotency key.

Matching runs every `MATCHING_INTERVAL_SECONDS` (default 1). A PostgreSQL advisory lock prevents overlapping batches. Each batch captures eligible orders and a sealed reference-value version; later orders wait for the next batch. Each cycle commits all fills and ledger entries together. The engine allocates oldest representable orders first; an individual order remainder too small for an exact source-to-destination tick conversion stays reserved. If a worker stops, the next batch marks the interrupted batch and continues from committed order balances. Matching maximizes Dinic source flow on representable pair capacities, not overall edge-weighted volume; see [the algorithm notes](docs/algorithm-spike.md).

The signed-in market panel shows current directed capacity, normalized inflow and outflow, the selected source flow, cycle flows, and edge-weighted resolved trade volume. Its expanded details show the batch snapshot and decomposition; the activity timeline exposes only the signed-in user’s fills and ledger entries. The interface polls authoritative state approximately every two seconds and refetches after a connection interruption. The [OpenAPI specification](backend/openapi.yaml) is also served at http://localhost:5000/openapi.yaml. Validate it with `.venv/bin/openapi-spec-validator backend/openapi.yaml`.


## Demo walkthrough

1. Register at the local site and verify the three balances are zero. Use the demo faucet to add a preset of AIR points.
2. In Instant exchange, request an AIR-to-SHOP quote and confirm it. Check the updated balances, ledger, and activity details.
3. In Load generation and benchmarks, select Funded load and start a run of at least three orders. Watch the queue and expand its generated orders to see their fills. Open the live graph's market and matching details for the cycle and batch trace.
4. Select Synthetic comparison and run the default seed. The dashboard reports measured runtime, processing rate, memory, source flow, resolved volume, fills, unfilled orders, and correctness for all three matchers. [Benchmark methodology and an example measurement](docs/benchmarks.md) explain the units and limitations.

The market uses polling, not a guaranteed real-time event stream; display updates can lag by a polling interval. The API exposes only aggregate market paths and a caller's own ledger and order details. Demo load users and funded orders are intentionally persisted; canceling a load run stops future generation, while submitted orders continue through their normal lifecycle. Worker concurrency defaults to two and can be set with `CELERY_CONCURRENCY` in Compose.

## Architecture and boundaries

The React/Vite client calls the Flask API; PostgreSQL stores accounts, sealed reference values, reservations, immutable ledger entries, orders, batches and activity. Redis carries Celery jobs, and a worker and scheduler process matching, expiry and demo workloads. Alembic owns schema migrations. Point amounts use exact eight-decimal precision. A batch uses one reference snapshot and an advisory lock; each cycle's fills and ledger entries commit atomically. Source flow, decomposed cycle flow and resolved edge-weighted volume are distinct quantities. The algorithm notes describe its guarantees and its potentially exponential simple-cycle fallback. It does not guarantee maximum overall settled volume.

Self-matching is allowed, simulated platform inventory is unlimited, demo accounts and points have no real-world value, and there is no external loyalty-provider integration. This is a prototype, not a production trading system. Scheduled work, including workloads in progress, requires the worker and Redis to remain available. A worker interruption can leave a benchmark run in RUNNING; cancel or restart a new run after checking worker status. Batch settlement has separate recovery on the next batch.

For a full stack smoke check after starting and seeding Compose, run `docker compose exec -T api python tests/compose_smoke.py` and `python3 backend/tests/compose_workloads_smoke.py`. The scheduled-cycle smoke test expects a fresh demo database with the default reference values and an empty order queue; existing orders can legitimately match its test orders. The PostgreSQL suite covers precision, reservations, concurrency, cancellation, snapshot changes and recovery. It requires the `TEST_DATABASE_ADMIN_URL` described above; ordinary SQLite-only checks are not a substitute.
