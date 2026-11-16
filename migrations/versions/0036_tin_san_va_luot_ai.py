"""Growth OS Đợt 2: tin đăng sàn (Shopee, TikTok Shop) xuất để đăng tay + nhật ký lượt chạy AI.

- listings: một tin cho mỗi sản phẩm mỗi sàn. Tên, mô tả, giá, mã lấy từ sản phẩm + hồ sơ đã xác nhận; ảnh lấy từ bộ
  ảnh sản phẩm đã duyệt. Anh duyệt (mã băm như bộ xuất bản), tải gói về đăng tay, dán link tin.
- ai_runs: mỗi lượt máy AI nhận việc: loại việc, máy, thời gian, kết quả. Không lưu nội dung lệnh (chỉ mã băm, độ dài).

Revision ID: 0036
Revises: 0035
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "listings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.Integer, nullable=False),
        sa.Column("channel", sa.String(10), nullable=False),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("description", sa.Text, nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="NHAP"),
        sa.Column("hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("snapshot", postgresql.JSONB, nullable=False, server_default="{}"),
        sa.Column("approved_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("link", sa.String(500), nullable=False, server_default=""),
        sa.Column("posted_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["client_id", "product_id"], ["products.client_id", "products.id"],
                                name="listings_same_client", ondelete="CASCADE"),
        sa.UniqueConstraint("product_id", "channel", name="listings_one_per_channel"),
        sa.CheckConstraint("channel in ('SHOPEE','TIKTOK')", name="listings_channel_check"),
        sa.CheckConstraint("status in ('NHAP','DA_DUYET','DA_DANG')", name="listings_status_check"),
    )
    op.create_table(
        "ai_runs",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=True),
        sa.Column("kind", sa.String(30), nullable=False),
        sa.Column("ref_id", sa.Integer, nullable=False),
        sa.Column("writer", sa.String(20), nullable=False, server_default=""),
        sa.Column("provider", sa.String(20), nullable=False, server_default="CLI"),
        sa.Column("prompt_version", sa.String(20), nullable=False, server_default=""),
        sa.Column("input_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column("input_chars", sa.Integer, nullable=False, server_default="0"),
        sa.Column("output_chars", sa.Integer, nullable=True),
        sa.Column("tokens_in", sa.Integer, nullable=True),
        sa.Column("tokens_out", sa.Integer, nullable=True),
        sa.Column("cost_vnd", sa.Integer, nullable=True),
        sa.Column("status", sa.String(10), nullable=False, server_default="RUNNING"),
        sa.Column("ms", sa.Integer, nullable=True),
        sa.Column("error", sa.Text, nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status in ('RUNNING','DONE','FAILED')", name="ai_runs_status_check"),
    )
    op.create_index("ix_ai_runs_ref", "ai_runs", ["kind", "ref_id", "id"])
    op.create_index("ix_ai_runs_client_month", "ai_runs", ["client_id", "created_at"])


def downgrade():
    op.drop_index("ix_ai_runs_client_month", "ai_runs")
    op.drop_index("ix_ai_runs_ref", "ai_runs")
    op.drop_table("ai_runs")
    op.drop_table("listings")
