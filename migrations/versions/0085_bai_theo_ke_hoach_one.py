"""Bài theo kế hoạch ONE (ONE-190, L4 M1, 19/12/2026): content_items.one_plan_id (mục kế hoạch bên ONE đã sinh bài
này) + one_posted_url (link đã báo ONE "đã đăng"; trống = chưa báo). Một mục ONE chỉ sinh một bài mỗi khách.

Rollback: alembic downgrade 0084 (bỏ 2 cột; bài vẫn giữ, chỉ mất dấu nối với mục ONE; ONE vẫn giữ app_ref BAI-<id>).

Revision ID: 0085
Revises: 0084
"""
import sqlalchemy as sa
from alembic import op

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("content_items", sa.Column("one_plan_id", sa.String(64), nullable=True))
    op.add_column("content_items", sa.Column("one_posted_url", sa.String(500), nullable=True))
    op.create_index("content_items_one_plan", "content_items", ["client_id", "one_plan_id"], unique=True,
                    postgresql_where=sa.text("one_plan_id IS NOT NULL"))


def downgrade():
    op.drop_index("content_items_one_plan", table_name="content_items")
    op.drop_column("content_items", "one_posted_url")
    op.drop_column("content_items", "one_plan_id")
