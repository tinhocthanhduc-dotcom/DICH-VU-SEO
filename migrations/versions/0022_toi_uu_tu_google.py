"""Gợi ý tối ưu từ Search Console và bài cập nhật bài cũ trên web.

Revision ID: 0022
Revises: 0021
"""
import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "seo_opportunities",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("page", sa.String(1000), nullable=False),
        sa.Column("query", sa.String(300), nullable=False, server_default=""),
        sa.Column("title", sa.String(500), nullable=False, server_default=""),
        sa.Column("wp_ref", sa.String(30), nullable=False, server_default=""),
        sa.Column("clicks", sa.Integer, nullable=False, server_default="0"),
        sa.Column("impressions", sa.Integer, nullable=False, server_default="0"),
        sa.Column("ctr", sa.Float, nullable=False, server_default="0"),
        sa.Column("position", sa.Float, nullable=False, server_default="0"),
        sa.Column("status", sa.String(10), nullable=False, server_default="NEW"),
        sa.Column("content_id", sa.Integer, sa.ForeignKey("content_items.id", ondelete="SET NULL"), nullable=True),
        sa.Column("found_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "kind", "page", name="seo_opportunities_unique"),
    )
    op.add_column("clients", sa.Column("gsc_scanned_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("clients", sa.Column("gsc_scan_error", sa.Text, nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("update_ref", sa.String(30), nullable=False, server_default=""))
    op.add_column("content_items", sa.Column("update_source", sa.Text, nullable=False, server_default=""))


def downgrade():
    op.drop_column("content_items", "update_source")
    op.drop_column("content_items", "update_ref")
    op.drop_column("clients", "gsc_scan_error")
    op.drop_column("clients", "gsc_scanned_at")
    op.drop_table("seo_opportunities")
