"""Video thành phẩm tải lên + kế hoạch video từ ONE (13/12/2026): thêm cột cho bảng short_videos.

- kind: DUNG (Z2 dựng từ clip, như cũ) / THANH (video làm xong bằng Google Flow, CapCut tải lên, không dựng lại).
- planned_on, channels, plan: ngày dự kiến, kênh dự kiến, kế hoạch nội dung (chủ đề, sản phẩm, ý chính...).
- one_plan_id: id mục kế hoạch video bên ONE (một mục ONE = một mục app).

Rollback: alembic downgrade 0079 (xóa 5 cột trên; các mục video thành phẩm còn lại nhưng mất loại, ngày dự kiến, kế
hoạch; mục ở trạng thái CHO_KB / CHO_LAM nên Bỏ trước khi hạ bản). File video trong media/kh*/video-ngan/ giữ nguyên.

Revision ID: 0080
Revises: 0079
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0080"
down_revision = "0079"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("short_videos", sa.Column("kind", sa.String(6), nullable=False, server_default="DUNG"))
    op.add_column("short_videos", sa.Column("planned_on", sa.Date(), nullable=True))
    op.add_column("short_videos", sa.Column("channels", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")))
    op.add_column("short_videos", sa.Column("plan", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")))
    op.add_column("short_videos", sa.Column("one_plan_id", sa.String(64), nullable=True))
    op.create_index("ux_short_videos_one_plan", "short_videos", ["client_id", "one_plan_id"], unique=True,
                    postgresql_where=sa.text("one_plan_id IS NOT NULL"))


def downgrade():
    op.drop_index("ux_short_videos_one_plan", table_name="short_videos")
    for col in ("one_plan_id", "plan", "channels", "planned_on", "kind"):
        op.drop_column("short_videos", col)
