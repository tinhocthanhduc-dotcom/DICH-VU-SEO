"""Sản phẩm từ ảnh Đợt 2 (25/11/2026): phiếu MOI gửi sang màn Đăng web của app quản lý, theo dõi tới khi lên web.

Thêm mã việc bên app quản lý, trạng thái việc bên đó, link trang trên web, giờ đã nhắn Zalo cho anh.

Revision ID: 0069
Revises: 0068
"""
import sqlalchemy as sa
from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("product_intakes", sa.Column("ext_job", sa.String(40), nullable=False, server_default=""))
    op.add_column("product_intakes", sa.Column("ext_state", sa.String(20), nullable=False, server_default=""))
    op.add_column("product_intakes", sa.Column("ext_link", sa.String(300), nullable=False, server_default=""))
    op.add_column("product_intakes", sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("product_intakes", sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    for col in ("notified_at", "sent_at", "ext_link", "ext_state", "ext_job"):
        op.drop_column("product_intakes", col)
