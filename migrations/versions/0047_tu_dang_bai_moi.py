"""Tự đăng: tách công tắc bài web mới (48h) khỏi bài sửa / ảnh đại diện / link nội bộ (24h).

Anh Tuấn 17/11/2026: bỏ chạy thử, bật tự đăng 24h nhưng bài mới vẫn chờ duyệt tay. Phiên bản cũ giữ nghĩa cũ (bật thì
gồm cả bài mới) bị đặt lại thành bài mới KHÔNG tự đăng, đúng quyết định của anh (anh vừa tick tự đăng trên bản cũ với ý
chỉ bật 24h). Phiên bản mới lưu từ trang Đội AI theo ô "Bài web mới cũng tự đăng".

Revision ID: 0047
Revises: 0046
"""
import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("autopublish_policies", sa.Column("new_posts", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("autopublish_policies", "new_posts")
