"""Tăng tốc sửa bài điểm SEO thấp (10/12/2026, anh Tuấn duyệt): khách đang để hạn mức "sua" dưới 14 bài/tuần thì nâng
lên 14. Chỉ đổi số liệu trong clients.team_quota, không đổi cấu trúc bảng.

Revision ID: 0074
Revises: 0073
"""
from alembic import op

revision = "0074"
down_revision = "0073"
branch_labels = None
depends_on = None


def upgrade():
    # Ghi số cũ vào "sua_truoc_10_12" để quay lại được.
    op.execute("""
        update clients
           set team_quota = team_quota || jsonb_build_object('sua', 14, 'sua_truoc_10_12', team_quota->'sua')
         where team_quota ? 'sua' and (team_quota->>'sua')::int < 14
    """)


def downgrade():
    op.execute("""
        update clients
           set team_quota = (team_quota - 'sua_truoc_10_12') || jsonb_build_object('sua', team_quota->'sua_truoc_10_12')
         where team_quota ? 'sua_truoc_10_12'
    """)
