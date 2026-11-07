"""Bài, trang, sản phẩm có sẵn trên web khách; quét trùng trước khi viết.

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "web_items",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("wp_id", sa.BigInteger, nullable=False),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("slug", sa.String(300), nullable=False, server_default=""),
        sa.Column("link", sa.String(1000), nullable=False, server_default=""),
        sa.Column("excerpt", sa.Text, nullable=False, server_default=""),
        sa.Column("featured_image", sa.String(1000), nullable=False, server_default=""),
        sa.Column("gallery", JSONB, nullable=False, server_default="[]"),
        sa.Column("body_images", JSONB, nullable=False, server_default="[]"),
        sa.Column("modified_at", sa.DateTime(timezone=True)),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "kind", "wp_id", name="web_items_unique"),
        sa.CheckConstraint("kind in ('post','page','product')", name="web_items_kind_check"),
    )
    op.create_index("ix_web_items_client_id", "web_items", ["client_id"])
    op.add_column("clients", sa.Column("web_synced_at", sa.DateTime(timezone=True)))
    op.add_column("clients", sa.Column("web_sync_error", sa.Text, nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("dup_note", sa.Text, nullable=False, server_default=""))


def downgrade():
    op.drop_column("content_items", "dup_note")
    op.drop_column("clients", "web_sync_error")
    op.drop_column("clients", "web_synced_at")
    op.drop_table("web_items")
