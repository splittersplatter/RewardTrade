"""Create initial simulated currencies and reference values."""

from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "currencies",
        sa.Column("code", sa.String(12), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
    )
    op.create_table(
        "reference_values",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "currency_code",
            sa.String(12),
            sa.ForeignKey("currencies.code"),
            nullable=False,
        ),
        sa.Column("value", sa.Numeric(28, 8), nullable=False),
    )


def downgrade():
    op.drop_table("reference_values")
    op.drop_table("currencies")
