"""Làm lại ảnh đang có trên web (sản phẩm, bài viết) rồi thay lên đúng chỗ; nguồn "Bài viết trên web".

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("media_projects_source_check", "media_projects")
    op.create_check_constraint("media_projects_source_check", "media_projects",
                               "source_type in ('SAN_PHAM','BAI_WEB','BAI_VIET','TU_DO')")
    op.add_column("media_projects", sa.Column("target_kind", sa.String(10), nullable=False, server_default=""))
    op.add_column("media_projects", sa.Column("target_id", sa.String(30), nullable=False, server_default=""))
    op.add_column("media_projects", sa.Column("target_slot", sa.String(10), nullable=False, server_default=""))
    op.add_column("media_projects", sa.Column("target_src", sa.String(1000), nullable=False, server_default=""))
    op.add_column("media_projects", sa.Column("target_media_id", sa.Integer, nullable=True))
    op.add_column("media_projects", sa.Column("replaced", JSONB, nullable=False, server_default="{}"))
    op.create_index("media_projects_target", "media_projects", ["client_id", "target_kind", "target_id"])


def downgrade():
    op.drop_index("media_projects_target", "media_projects")
    for col in ("replaced", "target_media_id", "target_src", "target_slot", "target_id", "target_kind"):
        op.drop_column("media_projects", col)
    op.execute("delete from media_projects where source_type = 'BAI_WEB'")
    op.drop_constraint("media_projects_source_check", "media_projects")
    op.create_check_constraint("media_projects_source_check", "media_projects",
                               "source_type in ('SAN_PHAM','BAI_VIET','TU_DO')")
