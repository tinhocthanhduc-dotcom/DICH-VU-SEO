"""Video ngắn Reels/TikTok/Shorts dựng từ clip thật (11/12/2026): bảng short_videos.

Rollback: alembic downgrade 0076 (xóa bảng short_videos: mất các video ngắn đã soạn, caption, link đã đăng; file MP4 đã
dựng vẫn nằm trong thư mục media/kh*/video-ngan/, xóa tay nếu cần). Clip gốc trong Thư viện không bị ảnh hưởng.

Revision ID: 0077
Revises: 0076
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0077"
down_revision = "0076"
branch_labels = None
depends_on = None


def _s(name, n, default=""):
    return sa.Column(name, sa.String(n), nullable=False, server_default=default)


def _ts(name):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade():
    op.create_table(
        "short_videos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("brief", sa.Text(), nullable=False, server_default=""),
        sa.Column("clips", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        _s("hook", 120), _s("cta", 120), _s("music", 200),
        sa.Column("keep_sound", sa.Boolean(), nullable=False, server_default=sa.true()),
        _s("status", 12, "NHAP"), _s("render", 6), _ts("render_at"), _s("render_note", 300), _s("file", 200),
        sa.Column("dirty", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("duration", sa.Integer(), nullable=True),
        sa.Column("nbytes", sa.BigInteger(), nullable=False, server_default="0"),
        _s("ai", 6), _ts("ai_at"),
        sa.Column("ai_tries", sa.Integer(), nullable=False, server_default="0"),
        _s("ai_error", 300),
        sa.Column("caption", sa.Text(), nullable=False, server_default=""),
        _s("hashtags", 500),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("posts", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        _s("created_by", 120), _s("approved_by", 120), _ts("approved_at"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_short_videos_client_id", "short_videos", ["client_id"])


def downgrade():
    op.drop_index("ix_short_videos_client_id", table_name="short_videos")
    op.drop_table("short_videos")
