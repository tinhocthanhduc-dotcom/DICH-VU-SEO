"""Tự tạo liên kết nội bộ: đề xuất chèn link bài ↔ bài, mỗi lần chèn lên một bài là một lô (hoàn tác được).

Revision ID: 0027
Revises: 0026
"""
import sqlalchemy as sa
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "link_batches",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("source_ref", sa.String(30), nullable=False),
        sa.Column("source_title", sa.String(500), nullable=False, server_default=""),
        sa.Column("source_link", sa.String(1000), nullable=False, server_default=""),
        sa.Column("applied_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("applied_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "link_suggestions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("source_id", sa.Integer, sa.ForeignKey("web_items.id", ondelete="CASCADE"), nullable=True),
        sa.Column("target_id", sa.Integer, sa.ForeignKey("web_items.id", ondelete="CASCADE"), nullable=True),
        sa.Column("anchor", sa.String(200), nullable=False),
        sa.Column("context", sa.Text, nullable=False, server_default=""),
        sa.Column("target_link", sa.String(1000), nullable=False, server_default=""),
        sa.Column("inserted", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="NEW"),
        sa.Column("batch_id", sa.Integer, sa.ForeignKey("link_batches.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )


def downgrade():
    op.drop_table("link_suggestions")
    op.drop_table("link_batches")
