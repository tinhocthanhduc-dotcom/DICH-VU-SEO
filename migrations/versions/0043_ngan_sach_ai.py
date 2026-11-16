"""Đợt 4 (D4-2): ngân sách AI (giữ chỗ → đối soát → trả dư), phí gói phân bổ, chỗ cho chính sách AI / khóa riêng (BYOK).

Revision ID: 0043
Revises: 0042
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("ai_policy", JSONB, nullable=False, server_default="{}"))
    op.add_column("ai_runs", sa.Column("credential_id", sa.Integer, nullable=True))
    op.add_column("ai_runs", sa.Column("cache_key", sa.String(64), nullable=False, server_default=""))
    op.create_table(
        "budgets",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period", sa.String(10), nullable=False),  # YYYY-MM, hoặc MAC_DINH = mức áp cho mọi tháng
        sa.Column("limit_calls", sa.Integer, nullable=True),
        sa.Column("limit_vnd", sa.BigInteger, nullable=True),
        sa.Column("used_calls", sa.Integer, nullable=False, server_default="0"),
        sa.Column("reserved_calls", sa.Integer, nullable=False, server_default="0"),
        sa.Column("spent_vnd", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("reserved_vnd", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("alert_pct", sa.Integer, nullable=False, server_default="80"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "period", name="budgets_client_period"),
        sa.UniqueConstraint("client_id", "id", name="budgets_client_id_id"),
        sa.CheckConstraint("used_calls >= 0 and reserved_calls >= 0 and spent_vnd >= 0 and reserved_vnd >= 0",
                           name="budgets_non_negative"),
    )
    op.create_table(
        "budget_reservations",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("client_id", sa.Integer, nullable=False),
        sa.Column("budget_id", sa.Integer, nullable=False),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("ref_id", sa.Integer, nullable=False),
        sa.Column("ai_run_id", sa.BigInteger, sa.ForeignKey("ai_runs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("est_calls", sa.Integer, nullable=False, server_default="1"),
        sa.Column("est_vnd", sa.BigInteger, nullable=False, server_default="0"),
        sa.Column("actual_vnd", sa.BigInteger, nullable=True),
        sa.Column("status", sa.String(10), nullable=False, server_default="HELD"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["client_id", "budget_id"], ["budgets.client_id", "budgets.id"],
                                name="budget_reservations_budget", ondelete="CASCADE"),
        sa.CheckConstraint("status in ('HELD','SETTLED','RELEASED')", name="budget_reservations_status_check"),
    )
    op.create_index("budget_reservations_held", "budget_reservations", ["kind", "ref_id"],
                    postgresql_where=sa.text("status = 'HELD'"))
    op.create_index("budget_reservations_run", "budget_reservations", ["ai_run_id"])
    op.create_table(
        "ai_plan_fees",
        sa.Column("month", sa.String(7), primary_key=True),
        sa.Column("writer", sa.String(20), primary_key=True),
        sa.Column("fee_vnd", sa.BigInteger, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table("ai_plan_fees")
    op.drop_table("budget_reservations")
    op.drop_table("budgets")
    op.drop_column("ai_runs", "cache_key")
    op.drop_column("ai_runs", "credential_id")
    op.drop_column("clients", "ai_policy")
