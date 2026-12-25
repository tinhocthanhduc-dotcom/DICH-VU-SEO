"""Tự duyệt, tự đăng bài Zalo OA và Google Business giống Facebook (anh Tuấn 24/12/2026): hai ô bật riêng từng kênh trong
chính sách tự đăng (autopublish_policies.social_oa, social_google). Mặc định tắt, chính sách đang áp không đổi.

Rollback: alembic downgrade 0086 (bỏ hai cột; hai kênh trở lại chờ người duyệt).

Revision ID: 0087
Revises: 0086
"""
import sqlalchemy as sa
from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None

COLUMNS = ("social_oa", "social_google")


def upgrade():
    for name in COLUMNS:
        op.add_column("autopublish_policies", sa.Column(name, sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade():
    for name in COLUMNS:
        op.drop_column("autopublish_policies", name)
