"""Lịch đăng Facebook do anh chọn (18/11/2026): thứ + giờ lưu trong clients.team_quota (fb_days, fb_time).

Khách nội bộ (Thành Đức) cài sẵn mỗi ngày 1 bài lúc 19:30: 7 bài Facebook + 1 bài Google mỗi tuần, nên hạn mức
"Bài mạng xã hội" nâng lên ít nhất 8. Khách ngoài giữ mặc định Thứ 3, Thứ 5.

Revision ID: 0067
Revises: 0066
"""
from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = None
depends_on = None


SQL_UP = """
        UPDATE clients SET team_quota = coalesce(team_quota, '{}'::jsonb)
            || jsonb_build_object('fb_days', '[0,1,2,3,4,5,6]'::jsonb, 'fb_time', '19:30',
                                  'mxh', greatest(coalesce((team_quota->>'mxh')::int, 3), 8))
        WHERE package = 'NOI_BO' AND NOT (coalesce(team_quota, '{}'::jsonb) ? 'fb_days')
"""


def upgrade():
    op.execute(SQL_UP)


def downgrade():
    op.execute("UPDATE clients SET team_quota = team_quota - 'fb_days' - 'fb_time' WHERE team_quota ? 'fb_days'")
