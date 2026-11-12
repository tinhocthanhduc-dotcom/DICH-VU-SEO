"""Đánh giá Google: link xin đánh giá của khách + số sao/số đánh giá ghi theo ngày.

Revision ID: 0023
Revises: 0022
"""
import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("review_link", sa.String(300), nullable=False, server_default=""))
    op.create_table(
        "review_snapshots",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("taken_on", sa.Date, nullable=False),
        sa.Column("rating", sa.Float, nullable=False),
        sa.Column("count", sa.Integer, nullable=False),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "taken_on", name="review_snapshots_client_day"),
    )


def downgrade():
    op.drop_table("review_snapshots")
    op.drop_column("clients", "review_link")
