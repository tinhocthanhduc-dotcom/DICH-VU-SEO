"""Video theo kế hoạch ONE báo "đã đăng" (ONE-191, L4 M2, 19/12/2026): short_videos.one_posted_url (link đã báo ONE;
"" = đã báo không có link, NULL = chưa báo).

Rollback: alembic downgrade 0085 (bỏ cột; lượt sau app báo lại một lần, ONE giữ thời điểm đăng đầu tiên).

Revision ID: 0086
Revises: 0085
"""
import sqlalchemy as sa
from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("short_videos", sa.Column("one_posted_url", sa.String(500), nullable=True))


def downgrade():
    op.drop_column("short_videos", "one_posted_url")
