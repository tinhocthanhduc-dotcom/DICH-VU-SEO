"""Marketing 2.0 Đợt 1 (anh Tuấn chốt 29/12/2026): ẩn/hiện thẻ theo khách (clients.hidden_tabs) và đếm lượt người mở từng
màn hình theo ngày (tab_views). Mặc định không ẩn thẻ nào nên menu hiện tại không đổi.

Rollback: alembic downgrade 0087 (bỏ cột và bảng; mọi thẻ hiện lại, mất số đếm lượt mở).

Revision ID: 0088
Revises: 0087
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("clients", sa.Column("hidden_tabs", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.create_table(
        "tab_views",
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("key", sa.String(60), primary_key=True),
        sa.Column("views", sa.Integer, nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_table("tab_views")
    op.drop_column("clients", "hidden_tabs")
