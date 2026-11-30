# RewardTrade Prototype Implementation Plan

## Goal and scope

Build an interview-ready, self-contained prototype for exchanging simulated loyalty points. It has two separate trading paths:

1. **Instant exchange:** users exchange points at a platform-set rate against simulated unlimited platform inventory.
2. **Cycle-based order matching:** users submit requests to exchange one currency for another. A batch engine builds a currency graph, applies a Dinic-based flow construction, decomposes the chosen flow into cycles, and settles cycles individually.

All points remain inside RewardTrade. There are no external merchant account links, real merchant settlements, fees, or real-world point valuations. Merchant-named currencies and platform inventory are simulated.

The existing repository is a TypeScript/Express/Prisma application with registration, login, currencies, rates, and basic account operations. It has preliminary trade and ledger models, but no matching engine or client. The target stack is Flask, SQLAlchemy, PostgreSQL, Celery, Redis, and React/TypeScript. Develop the replacement alongside the existing server and retire the old server only after the new workflow has been verified.

## Agreed product rules

### Currency and rates

- Each currency has a value in an internal **universal reference unit**. Users cannot hold or trade this unit.
- Derive pair rates from those values. For example, if 1 A = 2 reference units and 1 B = 1 reference unit, then 1 A = 2 B.
- Orders do not lock their rate. They execute at the current platform rate captured for their batch, even if the rate differs from the estimate shown when the order was placed.
- A batch uses one immutable reference-value snapshot. Changes to reference values take effect in a subsequent batch.
- Store point quantities with up to eight decimal places. Use exact decimals, scaled integers, or rational calculations; do not use binary floating point for balances or rate-sensitive matching.
- A cycle must balance exactly at the chosen precision. If only part of a requested amount can be settled exactly, leave the remainder open. Some rate combinations and precision constraints may leave no positive representable fill.

### Users, balances, and orders

- New accounts start with zero points. Demo mode provides a faucet with configurable preset amounts and a currency choice.
- An order specifies the source currency, destination currency, and maximum source amount. It reserves the offered amount, not an estimated destination amount.
- Orders are filled oldest first and may be partially filled. The unfilled amount remains reserved and open until filled, canceled, or expired.
- Orders expire after 24 hours by default; the duration is configurable. Cancellation during a selected cycle takes effect on the remainder after the cycle releases its lock.
- Self-matching is allowed for the prototype. Record it accurately and avoid presenting its volume as necessarily representing independent users.
- The demo starts with predefined currencies and reference values but no open orders. Users add demo balances with the faucet.
- Demo-only controls include the faucet, reference-value editor, load generator, and benchmark tools. Disable them outside demo mode.

### Flow and volume terminology

Keep these measures distinct in code, documentation, UI, and benchmarks:

- **Dinic source flow:** the source-to-sink flow returned by the selected construction.
- **Cycle flow:** the normalized amount allocated to one decomposed cycle.
- **Resolved trade volume:** normalized cycle flow multiplied by its number of edges, summed over settled cycles when reporting a total.

Standard Dinic maximizes source-to-sink flow; it does not by itself guarantee the globally largest individual cycle or the greatest edge-weighted volume. Verify and describe the actual guarantees of the chosen construction before making performance or optimality claims.

## Milestone 1: Validate the algorithm

This is the main technical uncertainty and should precede integrating the engine with the application.

### 1.1 Define inputs and graph representation

1. Capture eligible open orders and one reference-value snapshot for a batch.
2. Normalize each remaining order capacity into the universal reference unit.
3. Aggregate capacity by directed currency pair. Retain individual order IDs, remaining amounts, and creation order for allocation after graph processing.
4. Calculate per-currency total inflow and outflow for display. Keep directed pair capacities: currency totals alone do not identify which conversions are available.
5. Specify the precise representation of normalized quantities and conversion to eight-decimal point amounts.

### 1.2 Define and implement the Dinic construction

1. Define how each starting currency is represented as source and sink, including how returning paths correspond to valid currency cycles.
2. Ensure the construction cannot produce a meaningless zero-length return to the starting currency.
3. Run the construction from each currency and select the result with the greatest source-flow value. Resolve ties using stable currency-code ordering.
4. Decompose the selected flow into cycles and retain each cycle's allocated edge flow.
5. Process cycles sequentially. Limit each cycle by its allocated flow, current remaining capacity, and representable settlement amounts; update remaining capacities after each cycle.
6. Exhaust the selected flow result before rebuilding the graph and rerunning the selection.

There is no cycle-length cap initially. Measure the effect of graph size and allow long-running benchmark operations to be canceled. New matching batches must not overlap.

### 1.3 Verify the construction and settlement

Build an independent reference checker or exhaustive comparison for small graphs. Include:

- Two-currency and three-currency cycles.
- Multiple cycles through one starting currency and disconnected cycles.
- Cycles sharing an edge, unequal capacities, partial fills, and an acyclic graph.
- Cases where maximum source flow and edge-weighted volume rank results differently.
- Fractional rates and amounts that cannot settle exactly at eight decimal places.
- Multiple orders on one pair and oldest-first allocation.

**Decision gate:** document exactly what the construction optimizes, how decomposition works, and whether its output can always be allocated and settled under the agreed precision rules. If it cannot, revise the construction or use an additional algorithm. Do not claim an unverified guarantee.

**Acceptance:** standalone tests demonstrate valid cycle allocations, accurate capacity accounting, deterministic tie-breaking, and correct handling of unrepresentable remainders.

## Milestone 2: Application foundation

1. Create a Python backend alongside the existing `server/` directory, separating API, domain rules, matching, persistence, services, Celery tasks, and tests.
2. Create a Flask application factory, configuration validation, request IDs, consistent JSON errors, and health/readiness endpoints.
3. Configure SQLAlchemy, PostgreSQL, and Alembic migrations.
4. Configure Celery and Redis. PostgreSQL remains the authoritative record of balances, orders, and transactions.
5. Create a React/TypeScript frontend with routing, a shared API client, and loading, error, and empty states.
6. Extend Docker Compose to run PostgreSQL, Redis, Flask, Celery worker, scheduler, and frontend.
7. Document dependency installation, migrations, seeding, tests, and local startup.
8. Add formatting, linting, type checking, migration checks, and automated tests to CI.

**Acceptance:** a fresh clone can start the stack, apply migrations, seed predefined currencies and rates, run tests, and open the application using documented commands.

## Milestone 3: Ledger, users, and demo balances

### 3.1 Data model

Add migrations for users, currencies, immutable reference-value versions, accounts, ledger transactions and entries, orders, reservations, batches, cycle executions, order fills, instant exchanges, activity events, and benchmark runs.

### 3.2 Ledger and balances

1. Record faucet credits, reservations, releases, exchanges, and cycle fills as traceable business transactions.
2. Keep ledger entries immutable; correct errors with compensating entries.
3. Update balances and corresponding ledger records in the same database transaction.
4. Use explicit simulated platform accounts for the faucet and unlimited exchange pool. Clearly identify demo issuance and simulated inventory movements.
5. Prevent negative available balances and concurrent double spending using database constraints and appropriate locking.
6. Provide a reconciliation check between account balances and their ledger history.

### 3.3 Authentication and demo mode

1. Implement registration, login, token validation, and expiration.
2. Hash passwords, validate requests, and enforce user ownership of private account, order, and transaction data.
3. Seed predefined currencies and reference values without creating open orders.
4. Implement the demo-only faucet using preset amounts; record every credit in the ledger and activity timeline.
5. Ensure new users have zero balances until demo points are added.

**Acceptance:** a new user can register, see zero balances, add preset simulated points in demo mode, and inspect an auditable ledger history. Concurrent requests cannot spend the same balance twice.

## Milestone 4: Instant exchange

1. Provide a quote for source currency, destination currency, and source amount using one reference-value snapshot.
2. Return the derived rate, estimated destination amount, precision behavior, and reference-value version. Label the exchange as simulated.
3. On confirmation, validate and lock the user's accounts, apply a consistent rate snapshot, debit source points, credit destination points, and record the platform side in the ledger.
4. Persist the applied rate and exchange record atomically with the balance updates.
5. Require an idempotency key so a retry after a timeout cannot duplicate the exchange.
6. Publish a completion event after the transaction commits.

**Acceptance:** an exchange updates balances immediately, is fully traceable, and cannot be duplicated through a repeated submission.

## Milestone 5: Orders and reservations

1. Validate source and destination currencies, amount, and precision.
2. Lock the source account and reserve the offered amount before creating the order.
3. Display an estimated destination amount and explain that the batch's current rate applies at execution.
4. Support `OPEN`, `PARTIALLY_FILLED`, `FILLED`, `CANCELED`, and `EXPIRED` states, with multiple fills per order.
5. Implement cancellation and scheduled expiry; release only the unfilled reservation.
6. If a cycle holds a selected order lock, apply cancellation to the remainder after that cycle settles or releases the lock.
7. Record lifecycle events and use idempotency keys for order creation.

**Acceptance:** placement reserves points; partial fills preserve the remainder; cancellation and expiry release the correct amount.

## Milestone 6: Batch processing and atomic settlement

1. Schedule matching every second by default, with the interval configurable. Prevent overlapping matching batches.
2. Capture eligible orders and the reference-value version at batch start. Accept new orders immediately, but queue them for the next batch.
3. Build pair capacities, run the verified flow construction from each currency, select the greatest source-flow result, and decompose it into cycles.
4. Process selected cycles sequentially, updating capacity after each settlement. Rebuild the graph after the selected result is exhausted.
5. For each directed edge, select eligible underlying orders oldest first. Partially fill an order when the edge allocation is smaller than its remaining amount.
6. Start a database transaction; lock selected orders, reservations, and accounts in a consistent order; and revalidate amounts and the batch rate snapshot.
7. Create all fills and ledger entries, update orders and reservations, and mark the cycle settled in the same transaction.
8. Publish durable events after commit. If a cycle fails, roll it back, refresh the affected plan, and retry safely with bounded retries; leave unresolved orders open.
9. Show queue depth and batch duration. If processing takes over one second, start the next batch after the current one completes rather than overlapping runs.

**Acceptance:** a multi-currency cycle commits every participating leg or none; shared capacity cannot be spent twice; new arrivals remain safe in the next queue.

## Milestone 7: API and live interface

### API

Publish an OpenAPI specification covering authentication, authorization, validation, errors, pagination, idempotency, and state transitions. Initial endpoints can include:

| Area | Endpoints |
| --- | --- |
| Authentication | `POST /auth/register`, `POST /auth/login`, `GET /auth/me` |
| Accounts | `GET /accounts`, `GET /accounts/{id}/ledger` |
| Demo faucet | `POST /demo/faucet` |
| Currencies and rates | `GET /currencies`, `GET /rates` |
| Demo rate controls | `POST /demo/reference-values` |
| Instant exchange | `POST /exchanges/quote`, `POST /exchanges` |
| Orders | `POST /orders`, `GET /orders`, `POST /orders/{id}/cancel` |
| Graph and processing | `GET /market/graph`, `GET /batches`, `GET /cycles/{id}` |
| Benchmarks | `POST /demo/benchmarks`, `GET /demo/benchmarks/{id}` |

### User interface

1. Registration, login, balances, available versus reserved points, faucet, and ledger history.
2. Instant-exchange form with current rate, estimated output, confirmation, and result.
3. Order form with processing-time-rate notice, order history, partial fills, and cancellation.
4. An always-visible currency graph showing directed capacities, per-currency inflow/outflow, current rates, active batch, selected source, flow, cycles, and updated capacities.
5. A live activity timeline with expandable technical details for batch snapshots, flow decomposition, oldest-first allocation, fills, ledger updates, failures, and retries.
6. Live updates for graph, orders, balances, batch status, trades, and benchmarks. Refetch authoritative state after reconnecting.
7. Show private order and balance details only to the appropriate user or in an explicitly scoped demo view; do not expose passwords or tokens.

**Acceptance:** a user can complete both exchange paths and follow the matching process live without refreshing the page.

## Milestone 8: Load generation and benchmarks

### Funded end-to-end mode

1. Prepare demo users and simulated balances.
2. Generate valid orders at a configurable rate through the normal order and reservation flow.
3. Display incoming orders, queue depth, batch duration, fills, and settlement results.

### Synthetic mode

1. Generate isolated graphs and order workloads without changing live accounts.
2. Give each algorithm a separate identical copy of the starting workload.
3. Compare the Dinic-based engine, a simple cycle matcher, and a direct-pair matcher.
4. Allow clean cancellation of a long-running benchmark.
5. Show runtime, processing rate, memory usage where practical, source-flow value, resolved normalized volume, fills, unfilled orders, and workload configuration.
6. Explain that the direct-pair matcher cannot resolve longer cycles. Compare correctness and resolved volume as well as speed.

**Acceptance:** the dashboard shows reproducible, comparable results; performance claims are based on measured outcomes, not assumed improvements.

## Milestone 9: Verification and demo readiness

### Correctness

Test rate derivation, exact precision, flow construction and decomposition, oldest-first allocation, partial fills, shared capacities, self-matching, expiry, cancellation, instant exchange, and simulated platform accounting.

### Concurrency and recovery

Test simultaneous reservations, cancellation during settlement, duplicate submissions, worker restart, transaction failure, incoming orders during a batch, and a reference-value change while a batch runs. Verify that no duplicate credits, negative available balances, or partial cycle commits occur.

### End-to-end demonstration

1. Register a user and verify the initial balance is zero.
2. Add simulated points using a faucet preset.
3. Execute an instant exchange.
4. Generate orders forming a cycle and observe the live graph and batch.
5. Verify fills, balances, ledger entries, and the activity trace.
6. Run the same synthetic workload through all three benchmark algorithms.

### Documentation

Write a README covering architecture, local setup, demo steps, trading rules, the verified Dinic construction and its guarantees, source-flow and volume definitions, benchmark methodology and results, and known limitations such as self-matching and unlimited simulated inventory.

## Delivery order

1. Algorithm spike and known-answer tests.
2. Flask/React infrastructure, migrations, and local setup.
3. Ledger, accounts, authentication, and demo faucet.
4. Instant fixed-rate exchange.
5. Order lifecycle and reservations.
6. Batch engine, cycle allocation, and atomic settlement.
7. Live graph and activity view.
8. Load generator and three-way benchmark.
9. Concurrency tests, documentation, and interview rehearsal.
