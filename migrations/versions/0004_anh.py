"""Ảnh theo khung thương hiệu gắn với bài, logo tải lên của khách.

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("brand_profiles", sa.Column("logo_file", sa.String(200), nullable=False, server_default=""))
    op.create_table(
        "content_images",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("content_id", sa.Integer, sa.ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("template", sa.String(20), nullable=False),
        sa.Column("size", sa.String(10), nullable=False),
        sa.Column("tag", sa.String(60), nullable=False, server_default=""),
        sa.Column("headline", sa.String(200), nullable=False),
        sa.Column("subline", sa.String(300), nullable=False, server_default=""),
        sa.Column("show_phone", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("photo1", sa.String(200), nullable=False, server_default=""),
        sa.Column("photo2", sa.String(200), nullable=False, server_default=""),
        sa.Column("file", sa.String(200), nullable=False),
        sa.Column("wp_media_id", sa.Integer, nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("content_images_content", "content_images", ["content_id"])


def downgrade():
    op.drop_table("content_images")
    op.drop_column("brand_profiles", "logo_file")
