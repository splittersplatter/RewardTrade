"""Capture immutable reference-value snapshots and constrain account owners."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "bae13f097eca"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "reference_versions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("sealed", sa.Boolean, nullable=False),
    )
    op.add_column(
        "reference_values", sa.Column("version_id", sa.Integer, nullable=True)
    )
    # The old schema had only unversioned values. Preserve them as one baseline.
    op.execute(
        "INSERT INTO reference_versions (sealed) SELECT false WHERE EXISTS (SELECT 1 FROM reference_values)"
    )
    op.execute(
        "UPDATE reference_values SET version_id = (SELECT id FROM reference_versions LIMIT 1)"
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""DO $$ BEGIN
          IF EXISTS (SELECT 1 FROM reference_versions) AND
             (SELECT count(DISTINCT currency_code) FROM reference_values) <> (SELECT count(*) FROM currencies) THEN
            RAISE EXCEPTION 'Existing reference values do not cover all currencies';
          END IF;
        END $$""")
    op.execute("UPDATE reference_versions SET sealed = true")
    op.alter_column("reference_values", "version_id", nullable=False)
    op.create_foreign_key(
        "fk_reference_values_version_id",
        "reference_values",
        "reference_versions",
        ["version_id"],
        ["id"],
    )
    op.create_unique_constraint(
        "uq_reference_version_currency",
        "reference_values",
        ["version_id", "currency_code"],
    )
    op.create_check_constraint(
        "ck_reference_value_positive", "reference_values", "value > 0"
    )
    op.create_check_constraint(
        "ck_accounts_owner",
        "accounts",
        "(owner_type = 'USER' AND user_id IS NOT NULL AND owner_key = 'user:' || CAST(user_id AS TEXT)) OR (owner_type = 'PLATFORM' AND user_id IS NULL AND owner_key IN ('platform:faucet', 'platform:exchange'))",
    )
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION protect_reference_version() RETURNS trigger AS $$
        BEGIN
          IF TG_OP = 'INSERT' THEN
            IF NEW.sealed THEN RAISE EXCEPTION 'New reference version must be unsealed'; END IF;
            RETURN NEW;
          END IF;
          IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'Reference versions are immutable'; END IF;
          IF OLD.sealed OR NOT NEW.sealed OR NEW.id <> OLD.id OR NEW.created_at <> OLD.created_at THEN
            RAISE EXCEPTION 'Reference versions are immutable';
          END IF;
          IF (SELECT count(*) FROM reference_values WHERE version_id = OLD.id) = 0 OR
             (SELECT count(*) FROM reference_values WHERE version_id = OLD.id) <> (SELECT count(*) FROM currencies) THEN
            RAISE EXCEPTION 'Reference version must contain every currency';
          END IF;
          RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        op.execute(
            "CREATE TRIGGER reference_version_protection BEFORE INSERT OR UPDATE OR DELETE ON reference_versions FOR EACH ROW EXECUTE FUNCTION protect_reference_version()"
        )
        op.execute("""CREATE FUNCTION protect_reference_value() RETURNS trigger AS $$
        DECLARE is_sealed boolean;
        BEGIN
          IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'Reference values are immutable'; END IF;
          SELECT sealed INTO is_sealed FROM reference_versions WHERE id = NEW.version_id FOR UPDATE;
          IF is_sealed IS DISTINCT FROM false THEN RAISE EXCEPTION 'Reference version is sealed or absent'; END IF;
          RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        op.execute(
            "CREATE TRIGGER reference_value_protection BEFORE INSERT OR UPDATE OR DELETE ON reference_values FOR EACH ROW EXECUTE FUNCTION protect_reference_value()"
        )


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER reference_value_protection ON reference_values")
        op.execute("DROP FUNCTION protect_reference_value()")
        op.execute("DROP TRIGGER reference_version_protection ON reference_versions")
        op.execute("DROP FUNCTION protect_reference_version()")
    op.drop_constraint("ck_accounts_owner", "accounts", type_="check")
    op.drop_constraint("ck_reference_value_positive", "reference_values", type_="check")
    op.drop_constraint(
        "uq_reference_version_currency", "reference_values", type_="unique"
    )
    op.drop_constraint(
        "fk_reference_values_version_id", "reference_values", type_="foreignkey"
    )
    op.drop_column("reference_values", "version_id")
    op.drop_table("reference_versions")
