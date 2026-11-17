"""Tự đăng hoàn toàn Đợt 1: bảng app_flags (công tắc Dừng tự đăng, đếm lỗi liên tiếp).

Phiếu đang chờ tự đăng bị xóa mốc "đã báo trước": trước bản này app ghi "đã báo" cả khi Zalo không gửi được, nên mọi
phiếu phải được Zalo báo lại (gửi thành công) rồi mới được tự đăng.

Revision ID: 0058
Revises: 0057
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0058"
down_revision = "0057"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "app_flags",
        sa.Column("name", sa.String(50), primary_key=True),
        sa.Column("value", JSONB, nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.execute("update team_tasks set notified_at = null where status = 'CHO_DUYET' and notified_at is not null")


def downgrade():
    op.drop_table("app_flags")
