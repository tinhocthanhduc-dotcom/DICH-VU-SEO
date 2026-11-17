"""Tự đăng hoàn toàn Đợt 2: chính sách tự đăng thêm ô "Bài Facebook cũng tự lên Page" (social, mặc định tắt).

Anh Tuấn chốt 17/11/2026: bài web mới chờ 24 giờ (thay 48) và phải từ 75 điểm SEO. Khách đang có chính sách chờ lâu
hơn / điểm thấp hơn được thêm MỘT phiên bản mới theo mức đã chốt (không sửa phiên bản cũ; việc đã báo sẽ được báo lại).

Revision ID: 0059
Revises: 0058
"""
import sqlalchemy as sa
from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("autopublish_policies", sa.Column("social", sa.Boolean, nullable=False, server_default=sa.false()))
    op.execute("""
        insert into autopublish_policies (client_id, version, enabled, wait_edit_h, wait_new_h, new_posts, social,
                                          min_score, created_by)
        select p.client_id, p.version + 1, p.enabled, p.wait_edit_h, least(p.wait_new_h, 24), p.new_posts, false,
               greatest(p.min_score, 75), null
        from autopublish_policies p
        where p.version = (select max(q.version) from autopublish_policies q where q.client_id = p.client_id)
          and (p.wait_new_h > 24 or p.min_score < 75)
    """)


def downgrade():
    op.drop_column("autopublish_policies", "social")
