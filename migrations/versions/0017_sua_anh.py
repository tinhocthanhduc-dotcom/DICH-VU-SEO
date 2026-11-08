"""Trình sửa ảnh: mỗi lần lưu là một bản mới trong Thư viện, nhớ bản trước (để xem lịch sử và quay lại).

Revision ID: 0017
Revises: 0016
"""
import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_assets", sa.Column("parent_id", sa.Integer(),
                                            sa.ForeignKey("media_assets.id", ondelete="SET NULL"), nullable=True))
    op.add_column("media_assets", sa.Column("edit_note", sa.String(300), nullable=False, server_default=""))
    op.create_index("ix_media_assets_parent_id", "media_assets", ["parent_id"])


def downgrade():
    op.drop_index("ix_media_assets_parent_id", "media_assets")
    op.drop_column("media_assets", "edit_note")
    op.drop_column("media_assets", "parent_id")
