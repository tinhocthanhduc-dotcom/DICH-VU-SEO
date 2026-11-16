"""Growth OS Đợt 2: bộ xuất bản (thứ được duyệt) + hành động nghiệp vụ (chống đăng trùng).

- publish_bundles: ảnh chụp những gì anh duyệt (chữ, ảnh, ngày đăng, kênh, tài khoản, dữ liệu sản phẩm) + mã băm.
  Đăng chỉ được khi mã băm hiện tại vẫn khớp bộ đã duyệt.
- actions: khóa nghiệp vụ VĨNH VIỄN, vd. "publish:bundle:12:WEB"; đã XONG thì bấm lại hay máy chạy lại cũng không đăng lần 2.

Revision ID: 0035
Revises: 0034
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("content_items_client_id_id", "content_items", ["client_id", "id"])
    op.create_table(
        "publish_bundles",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("content_id", sa.Integer, nullable=False),
        sa.Column("channel", sa.String(20), nullable=False),
        sa.Column("hash", sa.String(64), nullable=False),
        sa.Column("snapshot", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(12), nullable=False, server_default="DA_DUYET"),
        sa.Column("approved_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("approved_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["client_id", "content_id"], ["content_items.client_id", "content_items.id"],
                                name="publish_bundles_same_client", ondelete="CASCADE"),
        sa.CheckConstraint("status in ('DA_DUYET','HET_HIEU_LUC')", name="publish_bundles_status_check"),
    )
    op.create_index("ix_publish_bundles_content", "publish_bundles", ["content_id", "id"])
    op.create_table(
        "actions",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("business_key", sa.String(200), nullable=False, unique=True),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("status", sa.String(10), nullable=False, server_default="DANG_LAM"),
        sa.Column("tries", sa.Integer, nullable=False, server_default="1"),
        sa.Column("result", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("done_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status in ('DANG_LAM','XONG','LOI')", name="actions_status_check"),
    )


def downgrade():
    op.drop_table("actions")
    op.drop_index("ix_publish_bundles_content", "publish_bundles")
    op.drop_table("publish_bundles")
    op.drop_constraint("content_items_client_id_id", "content_items", type_="unique")
