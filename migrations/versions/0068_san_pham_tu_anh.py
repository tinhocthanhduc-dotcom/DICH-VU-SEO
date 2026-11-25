"""Sản phẩm từ ảnh (25/11/2026, Đợt 1): mỗi đợt ảnh tải lên có tick "Tạo trang sản phẩm trên web" thành một phiếu.

Phiếu giữ chữ model anh gõ, các ảnh của đợt, mã hàng TD khớp được và nhánh tiếp theo: MOI (web chưa có, chờ tạo trang,
Đợt 2) hay BO_SUNG (web đã có, chờ làm Bộ 5 ảnh, Đợt 3). Không khớp chắc thì CAN_CHON, chờ anh chọn mã.

Revision ID: 0068
Revises: 0067
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0068"
down_revision = "0067"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "product_intakes",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("batch", sa.String(32), nullable=False),
        sa.Column("model_text", sa.String(200), nullable=False, server_default=""),
        sa.Column("title", sa.String(200), nullable=False, server_default=""),
        sa.Column("asset_ids", JSONB, nullable=False, server_default="[]"),
        sa.Column("status", sa.String(10), nullable=False, server_default="TAI"),
        sa.Column("product_id", sa.Integer, nullable=True),
        sa.Column("web_item_id", sa.Integer, nullable=True),
        sa.Column("candidates", JSONB, nullable=False, server_default="[]"),
        sa.Column("note", sa.String(300), nullable=False, server_default=""),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("decided_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "batch", name="product_intakes_batch_unique"),
        # Khóa ghép cùng khách: phiếu của khách A không trỏ được sang mã hàng / trang web của khách B.
        sa.ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                                name="product_intakes_product_cung_khach", ondelete="SET NULL (product_id)"),
        sa.ForeignKeyConstraint(["client_id", "web_item_id"], ["web_items.client_id", "web_items.id"],
                                name="product_intakes_web_item_cung_khach", ondelete="SET NULL (web_item_id)"),
    )
    op.create_index("product_intakes_status", "product_intakes", ["client_id", "status"])


def downgrade():
    op.drop_table("product_intakes")
