"""Nội dung: từ khóa, bài viết, lịch sử duyệt, kết nối WordPress.

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "keywords",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("keyword", sa.String(200), nullable=False),
        sa.Column("keyword_plain", sa.String(200), nullable=False),
        sa.Column("area", sa.String(100), nullable=False, server_default=""),
        sa.Column("source", sa.String(20), nullable=False, server_default="NHAP_TAY"),
        sa.Column("status", sa.String(10), nullable=False, server_default="NEW"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "keyword_plain"),
        sa.CheckConstraint("status in ('NEW','CHOSEN','SKIPPED')", name="keywords_status_check"),
    )
    op.create_table(
        "content_items",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("keyword_id", sa.Integer, sa.ForeignKey("keywords.id", ondelete="SET NULL"), nullable=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("channel", sa.String(20), nullable=False, server_default="WEB"),
        sa.Column("planned_date", sa.Date, nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="IDEA"),
        sa.Column("request_note", sa.Text, nullable=False, server_default=""),
        sa.Column("meta_description", sa.String(300), nullable=False, server_default=""),
        sa.Column("body", sa.Text, nullable=False, server_default=""),
        sa.Column("review_token", sa.String(64), nullable=True, unique=True),
        sa.Column("client_feedback", sa.Text, nullable=False, server_default=""),
        sa.Column("wp_post_id", sa.Integer, nullable=True),
        sa.Column("wp_edit_link", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("channel in ('WEB','FACEBOOK','ZALO','GOOGLE')", name="content_channel_check"),
        sa.CheckConstraint("status in ('IDEA','DRAFT','TEAM_OK','CLIENT_REVIEW','CHANGES','APPROVED',"
                           "'ON_WEB_DRAFT','PUBLISHED')", name="content_status_check"),
    )
    op.create_index("content_client_date", "content_items", ["client_id", "planned_date"])
    op.create_table(
        "content_events",
        sa.Column("id", sa.BigInteger, primary_key=True),
        sa.Column("content_id", sa.Integer, sa.ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("action", sa.String(200), nullable=False),
        sa.Column("note", sa.Text, nullable=False, server_default=""),
    )
    op.create_table(
        "web_connections",
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("wp_url", sa.String(300), nullable=False),
        sa.Column("wp_user", sa.String(100), nullable=False),
        sa.Column("wp_password_enc", sa.Text, nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    for t in ("web_connections", "content_events", "content_items", "keywords"):
        op.drop_table(t)
