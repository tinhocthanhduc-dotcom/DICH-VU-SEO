"""Bài viết Zalo OA (việc #9, 15/12/2026): bảng zalo_oa_articles (bài app đăng + bài đọc về từ OA để ẩn/hiện, đếm số).

Rollback: alembic downgrade 0083 (xóa bảng zalo_oa_articles; bài trên OA vẫn giữ nguyên, link bài app đăng vẫn còn ở
publications và lịch sử bài; bấm "Đồng bộ từ OA" sau khi nâng lại là có danh sách).

Revision ID: 0084
Revises: 0083
"""
import sqlalchemy as sa
from alembic import op

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "zalo_oa_articles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("zl_id", sa.String(40), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False, server_default="normal"),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("status", sa.String(10), nullable=False, server_default="show"),
        sa.Column("link", sa.String(500), nullable=False, server_default=""),
        sa.Column("thumb", sa.String(1000), nullable=False, server_default=""),
        sa.Column("views", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("shares", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_on", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_id", sa.Integer(), nullable=True),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "zl_id", name="zalo_oa_articles_client_zl"),
        sa.ForeignKeyConstraint(["client_id", "content_id"], ["content_items.client_id", "content_items.id"],
                                name="zalo_oa_articles_bai_cung_khach", ondelete="SET NULL (content_id)"),
    )


def downgrade():
    op.drop_table("zalo_oa_articles")
