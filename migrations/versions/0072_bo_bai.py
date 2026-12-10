"""Bỏ bài (10/12/2026): thêm trạng thái DROPPED "Đã bỏ" cho bài trùng / không dùng (ẩn khỏi Lịch, không xóa).

Revision ID: 0072
Revises: 0071
"""
from alembic import op

revision = "0072"
down_revision = "0071"
branch_labels = None
depends_on = None

OLD = "'IDEA','DRAFT','TEAM_OK','CLIENT_REVIEW','CHANGES','APPROVED','ON_WEB_DRAFT','PUBLISHED'"


def upgrade():
    op.drop_constraint("content_status_check", "content_items")
    op.create_check_constraint("content_status_check", "content_items", f"status in ({OLD},'DROPPED')")


def downgrade():
    # Bài đã bỏ trả về Có nháp / Ý tưởng trước khi bỏ trạng thái
    op.execute("update content_items set status = case when body <> '' then 'DRAFT' else 'IDEA' end "
               "where status = 'DROPPED'")
    op.drop_constraint("content_status_check", "content_items")
    op.create_check_constraint("content_status_check", "content_items", f"status in ({OLD})")
