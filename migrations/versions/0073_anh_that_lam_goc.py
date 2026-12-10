"""Ảnh thật làm gốc cho việc vẽ ảnh (10/12/2026): image_jobs.base_asset_id trỏ ảnh chụp thật trong Thư viện.

Revision ID: 0073
Revises: 0072
"""
import sqlalchemy as sa
from alembic import op

revision = "0073"
down_revision = "0072"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("image_jobs", sa.Column("base_asset_id", sa.Integer(), nullable=True))
    op.create_foreign_key("image_jobs_base_asset_id_fkey", "image_jobs", "media_assets", ["base_asset_id"], ["id"],
                          ondelete="SET NULL")


def downgrade():
    # Việc đang chờ chỉnh từ ảnh thật trở thành việc vẽ mới như cũ
    op.drop_constraint("image_jobs_base_asset_id_fkey", "image_jobs", type_="foreignkey")
    op.drop_column("image_jobs", "base_asset_id")
