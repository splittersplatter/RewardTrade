from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Currency(Base):
    __tablename__ = "currencies"
    code: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)


class ReferenceVersion(Base):
    __tablename__ = "reference_versions"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    sealed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class ReferenceValue(Base):
    __tablename__ = "reference_values"
    __table_args__ = (
        UniqueConstraint(
            "version_id", "currency_code", name="uq_reference_version_currency"
        ),
        CheckConstraint("value > 0", name="ck_reference_value_positive"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    version_id: Mapped[int] = mapped_column(
        ForeignKey("reference_versions.id"), nullable=False
    )
    currency_code: Mapped[str] = mapped_column(
        ForeignKey("currencies.code"), nullable=False
    )
    value: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint("reserved >= 0", name="ck_accounts_reserved_nonnegative"),
        CheckConstraint(
            "owner_type <> 'USER' OR available + reserved <= 99999999999999999999.99999999",
            name="ck_user_total_limit",
        ),
        CheckConstraint(
            "owner_type != 'USER' OR available >= 0",
            name="ck_user_available_nonnegative",
        ),
        CheckConstraint(
            "(owner_type = 'USER' AND user_id IS NOT NULL AND owner_key = 'user:' || CAST(user_id AS TEXT)) OR "
            "(owner_type = 'PLATFORM' AND user_id IS NULL AND owner_key IN ('platform:faucet', 'platform:exchange'))",
            name="ck_accounts_owner",
        ),
        UniqueConstraint(
            "owner_key", "currency_code", name="uq_account_owner_currency"
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_type: Mapped[str] = mapped_column(String(20), nullable=False)
    owner_key: Mapped[str] = mapped_column(String(80), nullable=False)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    currency_code: Mapped[str] = mapped_column(
        ForeignKey("currencies.code"), nullable=False
    )
    available: Mapped[Decimal] = mapped_column(
        Numeric(28, 8), nullable=False, default=Decimal(0)
    )
    reserved: Mapped[Decimal] = mapped_column(
        Numeric(28, 8), nullable=False, default=Decimal(0)
    )


class LedgerTransaction(Base):
    __tablename__ = "ledger_transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_transactions.id"), nullable=False
    )
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id"), nullable=False, index=True
    )
    available_delta: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)
    reserved_delta: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)


class ActivityEvent(Base):
    __tablename__ = "activity_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_transactions.id"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(
            "source_currency != destination_currency",
            name="ck_order_distinct_currencies",
        ),
        CheckConstraint(
            "offered > 0 AND remaining >= 0 AND remaining <= offered",
            name="ck_order_amounts",
        ),
        CheckConstraint(
            "status IN ('OPEN','PARTIALLY_FILLED','FILLED','CANCELED','EXPIRED')",
            name="ck_order_status",
        ),
        UniqueConstraint(
            "user_id", "idempotency_key", name="uq_order_user_idempotency"
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    source_currency: Mapped[str] = mapped_column(
        ForeignKey("currencies.code"), nullable=False
    )
    destination_currency: Mapped[str] = mapped_column(
        ForeignKey("currencies.code"), nullable=False
    )
    offered: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)
    remaining: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


class Reservation(Base):
    __tablename__ = "reservations"
    __table_args__ = (
        CheckConstraint("remaining >= 0", name="ck_reservation_nonnegative"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id"), unique=True, nullable=False
    )
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), nullable=False)
    remaining: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)


class Batch(Base):
    __tablename__ = "batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    reference_version_id: Mapped[int] = mapped_column(
        ForeignKey("reference_versions.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BatchOrder(Base):
    __tablename__ = "batch_orders"
    __table_args__ = (
        CheckConstraint(
            "captured_remaining > 0 AND remaining >= 0 AND remaining <= captured_remaining",
            name="ck_batch_order_amounts",
        ),
    )
    batch_id: Mapped[int] = mapped_column(ForeignKey("batches.id"), primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    captured_remaining: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)
    remaining: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)


class BatchSelection(Base):
    __tablename__ = "batch_selections"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("batches.id"), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(12), nullable=False)
    source_flow_numerator: Mapped[str] = mapped_column(Text, nullable=False)
    source_flow_denominator: Mapped[str] = mapped_column(Text, nullable=False)
    graph: Mapped[dict] = mapped_column(JSON, nullable=False)
    decomposition: Mapped[list] = mapped_column(JSON, nullable=False)
    planned_cycles: Mapped[list] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class CycleExecution(Base):
    __tablename__ = "cycle_executions"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(
        ForeignKey("batches.id"), nullable=False, index=True
    )
    selection_id: Mapped[int | None] = mapped_column(
        ForeignKey("batch_selections.id"), index=True
    )
    path: Mapped[list | None] = mapped_column(JSON)
    flow_numerator: Mapped[str] = mapped_column(Text, nullable=False)
    flow_denominator: Mapped[str] = mapped_column(Text, nullable=False)
    edge_count: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("ledger_transactions.id"), unique=True
    )


class OrderFill(Base):
    __tablename__ = "order_fills"
    __table_args__ = (
        CheckConstraint(
            "source_amount > 0 AND destination_amount > 0", name="ck_fill_positive"
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id"), nullable=False, index=True
    )
    cycle_id: Mapped[int] = mapped_column(
        ForeignKey("cycle_executions.id"), nullable=False, index=True
    )
    source_amount: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)
    destination_amount: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)


class InstantExchange(Base):
    __tablename__ = "instant_exchanges"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "idempotency_key", name="uq_exchange_user_idempotency"
        ),
        CheckConstraint(
            "source_amount > 0 AND destination_amount > 0 AND source_currency <> destination_currency",
            name="ck_exchange_amounts",
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    source_currency: Mapped[str] = mapped_column(
        ForeignKey("currencies.code"), nullable=False
    )
    destination_currency: Mapped[str] = mapped_column(
        ForeignKey("currencies.code"), nullable=False
    )
    source_amount: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)
    destination_amount: Mapped[Decimal] = mapped_column(Numeric(28, 8), nullable=False)
    reference_version_id: Mapped[int] = mapped_column(
        ForeignKey("reference_versions.id"), nullable=False
    )
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("ledger_transactions.id"), unique=True, nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class BenchmarkRun(Base):
    __tablename__ = "benchmark_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    configuration: Mapped[dict] = mapped_column(JSON, nullable=False)
    result: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoadRunOrder(Base):
    __tablename__ = "load_run_orders"
    __table_args__ = (
        UniqueConstraint("run_id", "ordinal", name="uq_load_run_ordinal"),
    )
    run_id: Mapped[int] = mapped_column(
        ForeignKey("benchmark_runs.id"), primary_key=True
    )
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), primary_key=True)
    ordinal: Mapped[int] = mapped_column(nullable=False)
