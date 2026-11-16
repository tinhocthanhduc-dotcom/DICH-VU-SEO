"""Đợt 4 (D4-1): giữ chỗ việc AI (claim_token, lease, nhịp báo sống), phân loại lỗi, hộp thư ra (outbox).

Revision ID: 0042
Revises: 0041
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ai_runs", sa.Column("claim_token", sa.String(32), nullable=True))
    op.add_column("ai_runs", sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ai_runs", sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("ai_runs", sa.Column("attempt", sa.Integer, nullable=False, server_default="1"))
    op.add_column("ai_runs", sa.Column("error_class", sa.String(20), nullable=False, server_default=""))
    op.create_index("ai_runs_claim", "ai_runs", ["claim_token"], unique=True,
                    postgresql_where=sa.text("claim_token is not null"))
    op.create_index("ai_runs_running", "ai_runs", ["kind", "ref_id"], postgresql_where=sa.text("status = 'RUNNING'"))
    op.create_table(
        "outbox",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=True),
        sa.Column("topic", sa.String(40), nullable=False),
        sa.Column("dedupe_key", sa.String(200), nullable=True),
        sa.Column("payload", JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(10), nullable=False, server_default="CHO"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status in ('CHO','DA_GUI','BO')", name="outbox_status_check"),
    )
    op.create_index("outbox_dedupe", "outbox", ["dedupe_key"], unique=True,
                    postgresql_where=sa.text("dedupe_key is not null"))
    op.create_index("outbox_waiting", "outbox", ["id"], postgresql_where=sa.text("status = 'CHO'"))


def downgrade():
    op.drop_table("outbox")
    op.drop_index("ai_runs_running", "ai_runs")
    op.drop_index("ai_runs_claim", "ai_runs")
    for col in ("error_class", "attempt", "heartbeat_at", "lease_until", "claim_token"):
        op.drop_column("ai_runs", col)
