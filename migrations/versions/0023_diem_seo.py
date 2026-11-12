"""Điểm SEO từng bài trên web: lưu thân bài, tiêu đề/mô tả Yoast, số liệu Search Console theo trang, bài tranh từ khóa.

Revision ID: 0023
Revises: 0022
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("web_items", sa.Column("content", sa.Text, nullable=False, server_default=""))
    op.add_column("web_items", sa.Column("seo", postgresql.JSONB, nullable=False, server_default="{}"))
    op.add_column("web_items", sa.Column("gsc", postgresql.JSONB, nullable=False, server_default="{}"))
    op.add_column("web_items", sa.Column("conflicts", postgresql.JSONB, nullable=False, server_default="[]"))
    op.add_column("web_items", sa.Column("score", sa.Integer, nullable=True))
    op.add_column("web_items", sa.Column("score_detail", postgresql.JSONB, nullable=False, server_default="[]"))
    op.add_column("web_items", sa.Column("main_keyword", sa.String(300), nullable=False, server_default=""))


def downgrade():
    for col in ("main_keyword", "score_detail", "score", "conflicts", "gsc", "seo", "content"):
        op.drop_column("web_items", col)
