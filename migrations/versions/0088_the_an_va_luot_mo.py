"""Marketing 2.0 Đợt 1 (anh Tuấn chốt 29/12/2026): ẩn/hiện thẻ theo khách (clients.hidden_tabs) và đếm lượt người mở từng
màn hình theo ngày (tab_views). Khách gói Nội bộ (Thành Đức) ẩn sẵn 8 thẻ anh đã chốt: Email, Shopee · TikTok, Cơ hội bán,
Trợ lý phân tích, Kế hoạch, Khách hỏi, Đơn hàng, Đánh giá Google. Khách khác không ẩn gì. Bật lại ở Cài đặt › Thẻ hiển thị.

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

AN_SAN = '["analyst", "email", "leads", "orders", "plan", "review", "sales_opps", "san"]'


def upgrade():
    op.add_column("clients", sa.Column("hidden_tabs", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.execute(f"update clients set hidden_tabs = '{AN_SAN}'::jsonb where package = 'NOI_BO'")
    op.create_table(
        "tab_views",
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("key", sa.String(60), primary_key=True),
        sa.Column("views", sa.Integer, nullable=False, server_default="0"),
    )


def downgrade():
    op.drop_table("tab_views")
    op.drop_column("clients", "hidden_tabs")
