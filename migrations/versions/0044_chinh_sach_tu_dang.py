"""Đợt 4 (D4-3): chính sách tự đăng có phiên bản (thay các khóa tu_dang/cho_sua/cho_moi/diem_moi trong team_quota).

Mỗi lần đổi là một phiên bản mới, không sửa phiên bản cũ; mỗi lượt tự đăng ghi phiên bản đã áp.

Revision ID: 0044
Revises: 0043
"""
import sqlalchemy as sa
from alembic import op

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

KEYS = ("tu_dang", "cho_sua", "cho_moi", "diem_moi")


def upgrade():
    op.create_table(
        "autopublish_policies",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("wait_edit_h", sa.Integer, nullable=False, server_default="24"),
        sa.Column("wait_new_h", sa.Integer, nullable=False, server_default="48"),
        sa.Column("min_score", sa.Integer, nullable=False, server_default="70"),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "version", name="autopublish_policies_version"),
        sa.CheckConstraint("wait_edit_h between 4 and 240 and wait_new_h between 12 and 336 "
                           "and min_score between 40 and 100", name="autopublish_policies_range"),
    )
    # Chép cài đặt cũ thành phiên bản 1 (chỉ khách đã từng lưu cài đặt), rồi bỏ khóa cũ khỏi team_quota.
    op.execute("""
        insert into autopublish_policies (client_id, version, enabled, wait_edit_h, wait_new_h, min_score)
        select id, 1,
               coalesce((team_quota->>'tu_dang')::int, 0) = 1 and package = 'NOI_BO',
               least(greatest(coalesce((team_quota->>'cho_sua')::int, 24), 4), 240),
               least(greatest(coalesce((team_quota->>'cho_moi')::int, 48), 12), 336),
               least(greatest(coalesce((team_quota->>'diem_moi')::int, 70), 40), 100)
        from clients
        where team_quota ?| array['tu_dang','cho_sua','cho_moi','diem_moi']
    """)
    op.execute("update clients set team_quota = team_quota - 'tu_dang' - 'cho_sua' - 'cho_moi' - 'diem_moi'")


def downgrade():
    op.execute("""
        update clients c set team_quota = c.team_quota || jsonb_build_object(
            'tu_dang', p.enabled::int, 'cho_sua', p.wait_edit_h, 'cho_moi', p.wait_new_h, 'diem_moi', p.min_score)
        from (select distinct on (client_id) * from autopublish_policies order by client_id, version desc) p
        where p.client_id = c.id
    """)
    op.drop_table("autopublish_policies")
