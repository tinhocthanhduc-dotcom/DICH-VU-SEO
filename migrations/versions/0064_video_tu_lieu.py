"""Thư viện ảnh/video chụp thật: video (loại VID) cần thời lượng, dung lượng và trạng thái nén trên Z2.

Revision ID: 0064
Revises: 0063
"""
import sqlalchemy as sa
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("media_assets", sa.Column("duration", sa.Integer, nullable=True))
    op.add_column("media_assets", sa.Column("nbytes", sa.BigInteger, nullable=False, server_default="0"))
    op.add_column("media_assets", sa.Column("proc", sa.String(10), nullable=False, server_default=""))
    op.add_column("media_assets", sa.Column("proc_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("media_assets", sa.Column("proc_note", sa.String(300), nullable=False, server_default=""))
    op.drop_constraint("media_assets_kind_check", "media_assets", type_="check")
    op.create_check_constraint("media_assets_kind_check", "media_assets", "kind in ('ANH','GOC','VID')")


def downgrade():
    op.execute("DELETE FROM media_assets WHERE kind = 'VID'")
    op.drop_constraint("media_assets_kind_check", "media_assets", type_="check")
    op.create_check_constraint("media_assets_kind_check", "media_assets", "kind in ('ANH','GOC')")
    for col in ("proc_note", "proc_at", "proc", "nbytes", "duration"):
        op.drop_column("media_assets", col)
