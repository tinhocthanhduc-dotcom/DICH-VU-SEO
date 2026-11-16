"""Growth OS Đợt 2: sản phẩm (nguồn ERP / nhập tay) + hồ sơ sản phẩm có phiên bản, nhãn đã kiểm / giả định.

- products: không lưu giá vốn, chỉ nhóm biên. Khóa (client_id, source, ext_code).
- Khóa ngoại kép (client_id, id): hồ sơ / ghép web chỉ trỏ được tới dòng CÙNG khách, kể cả khi code lỗi.

Revision ID: 0034
Revises: 0033
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint("web_items_client_id_id", "web_items", ["client_id", "id"])
    op.create_table(
        "products",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("source", sa.String(5), nullable=False),
        sa.Column("ext_code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("brand", sa.String(60), nullable=False, server_default=""),
        sa.Column("model", sa.String(120), nullable=False, server_default=""),
        sa.Column("group_name", sa.String(120), nullable=False, server_default=""),
        sa.Column("unit", sa.String(30), nullable=False, server_default=""),
        sa.Column("sale_price", sa.BigInteger, nullable=True),
        sa.Column("price_includes_vat", sa.Boolean, nullable=True),
        sa.Column("stock_available", sa.Integer, nullable=True),
        sa.Column("margin_band", sa.String(5), nullable=True),
        sa.Column("active", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("web_item_id", sa.Integer, nullable=True),
        sa.Column("data_version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("data", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "source", "ext_code", name="products_code_unique"),
        sa.UniqueConstraint("client_id", "id", name="products_client_id_id"),
        sa.ForeignKeyConstraint(["client_id", "web_item_id"], ["web_items.client_id", "web_items.id"],
                                name="products_web_item_same_client", ondelete="SET NULL (web_item_id)"),
        sa.CheckConstraint("source in ('ERP','TAY')", name="products_source_check"),
        sa.CheckConstraint("margin_band is null or margin_band in ('CAO','VUA','THAP','AM')", name="products_band_check"),
        sa.CheckConstraint("sale_price is null or sale_price >= 0", name="products_price_check"),
    )
    op.create_table(
        "product_briefs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.Integer, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("facts", postgresql.JSONB, nullable=False, server_default="[]"),
        sa.Column("audience", sa.Text, nullable=False, server_default=""),
        sa.Column("messages", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="NHAP"),
        sa.Column("made_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("checked_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("product_id", "version", name="product_briefs_version_unique"),
        sa.ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                                name="product_briefs_same_client", ondelete="CASCADE"),
        sa.CheckConstraint("status in ('NHAP','DA_KIEM')", name="product_briefs_status_check"),
    )


def downgrade():
    op.drop_table("product_briefs")
    op.drop_table("products")
    op.drop_constraint("web_items_client_id_id", "web_items", type_="unique")
