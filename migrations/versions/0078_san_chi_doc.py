"""Sàn TMĐT chỉ đọc (Shopee, TikTok Shop), 11/12/2026: bảng marketplace_connections + marketplace_products.

Đơn sàn đọc về ghi vào bảng có sẵn erp_orders (source_system SHOPEE / TIKTOK), không thêm cột.

Rollback: alembic downgrade 0077 (xóa 2 bảng: mất kết nối sàn và danh sách sản phẩm sàn đã đọc). Đơn sàn đã vào
erp_orders vẫn còn; muốn bỏ thì xóa các dòng source_system in ('SHOPEE','TIKTOK') của erp_orders (bản sao từ sàn,
đọc lại được).

Revision ID: 0078
Revises: 0077
"""
import sqlalchemy as sa
from alembic import op

revision = "0078"
down_revision = "0077"
branch_labels = None
depends_on = None


def _s(name, n, default=""):
    return sa.Column(name, sa.String(n), nullable=False, server_default=default)


def _t(name):
    return sa.Column(name, sa.Text(), nullable=False, server_default="")


def _ts(name):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade():
    op.create_table(
        "marketplace_connections",
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("channel", sa.String(8), primary_key=True),
        _s("app_id", 40), _s("service_id", 40), _t("app_secret_enc"), _s("shop_id", 40), _s("shop_name", 200),
        _s("shop_cipher", 200), _t("access_token_enc"), _t("refresh_token_enc"), _ts("access_expires_at"),
        _ts("refresh_expires_at"), _s("oauth_state", 64), _s("connected_by", 120), _ts("connected_at"),
        _ts("orders_since"), _ts("orders_synced_at"), _ts("products_synced_at"), _s("last_summary", 300), _t("error"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "marketplace_products",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("channel", sa.String(8), nullable=False),
        sa.Column("item_id", sa.String(40), nullable=False),
        _s("sku", 80), _s("name", 300),
        sa.Column("price", sa.BigInteger(), nullable=True),
        sa.Column("stock", sa.Integer(), nullable=True),
        _s("status", 20),
        sa.Column("product_id", sa.Integer(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "channel", "item_id", "sku", name="marketplace_products_key"),
    )
    # sản phẩm ghép phải cùng khách (khóa ghép client_id + id như các bảng khác); xóa sản phẩm thì chỉ bỏ ghép
    op.execute("alter table marketplace_products add constraint marketplace_products_product_cung_khach "
               "foreign key (client_id, product_id) references products (client_id, id) "
               "on delete set null (product_id)")
    op.create_index("ix_marketplace_products_client_id", "marketplace_products", ["client_id"])


def downgrade():
    op.drop_index("ix_marketplace_products_client_id", table_name="marketplace_products")
    op.drop_table("marketplace_products")
    op.drop_table("marketplace_connections")
