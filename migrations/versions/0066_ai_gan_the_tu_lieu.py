"""Thư viện ảnh/video chụp thật Đợt 2: máy AI trên Z2 tự viết mô tả + gắn thẻ cho tư liệu gốc và video.

ai_tag: "" không cần, CHO chờ máy, DANG máy đang xem, XONG đã gắn, LOI thôi (quá số lần thử).
Tư liệu gốc cũ chưa có thẻ cũng xếp hàng để máy gắn dần.

Revision ID: 0066
Revises: 0065
"""
import sqlalchemy as sa
from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_assets", sa.Column("ai_tag", sa.String(10), nullable=False, server_default=""))
    op.add_column("media_assets", sa.Column("ai_tag_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("media_assets", sa.Column("ai_tag_tries", sa.Integer, nullable=False, server_default="0"))
    op.add_column("media_assets", sa.Column("ai_tag_error", sa.String(300), nullable=False, server_default=""))
    op.create_index("media_assets_ai_tag", "media_assets", ["ai_tag"], postgresql_where=sa.text("ai_tag in ('CHO','DANG')"))
    op.execute("UPDATE media_assets SET ai_tag = 'CHO' WHERE kind = 'GOC' AND status = 'READY' AND parent_id IS NULL"
               " AND coalesce(array_length(tags, 1), 0) = 0")


def downgrade():
    op.drop_index("media_assets_ai_tag", "media_assets")
    for col in ("ai_tag_error", "ai_tag_tries", "ai_tag_at", "ai_tag"):
        op.drop_column("media_assets", col)
