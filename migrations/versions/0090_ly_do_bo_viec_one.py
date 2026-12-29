"""Việc ONE giao (anh Tuấn 29/12/2026): mã lý do app bỏ bài / video ONE giao (content_items.one_reason, short_videos.one_reason),
báo về ONE. Dòng cũ để trống. Công tắc nhận và trần riêng nằm trong clients.team_quota, không cần cột mới.

Rollback: alembic downgrade 0089 (bỏ hai cột; chữ lý do vẫn còn trong lịch sử bài và ghi chú video).

Revision ID: 0090
Revises: 0089
"""
import sqlalchemy as sa
from alembic import op

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("content_items", "short_videos"):
        op.add_column(table, sa.Column("one_reason", sa.String(12), nullable=False, server_default=""))


def downgrade():
    for table in ("short_videos", "content_items"):
        op.drop_column(table, "one_reason")
