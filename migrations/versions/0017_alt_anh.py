"""Alt ảnh chuẩn SEO: ảnh trên web khách, alt hiện tại, alt máy AI trên Z2 viết và ghi lên web (giữ alt cũ để hoàn tác).

Revision ID: 0017
Revises: 0016
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "image_alts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("wp_media_id", sa.BigInteger, nullable=False),
        sa.Column("src", sa.String(1000), nullable=False, server_default=""),
        sa.Column("file_name", sa.String(300), nullable=False, server_default=""),
        sa.Column("wp_title", sa.String(500), nullable=False, server_default=""),
        sa.Column("alt", sa.String(500), nullable=False, server_default=""),
        sa.Column("problem", sa.String(10), nullable=False, server_default=""),
        sa.Column("used_in", JSONB, nullable=False, server_default="[]"),
        sa.Column("status", sa.String(10), nullable=False, server_default="CAN_SUA"),
        sa.Column("suggested", sa.String(300), nullable=False, server_default=""),
        sa.Column("ai_status", sa.String(10), nullable=True),
        sa.Column("ai_tries", sa.Integer, nullable=False, server_default="0"),
        sa.Column("ai_error", sa.Text, nullable=False, server_default=""),
        sa.Column("ai_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("applied", JSONB, nullable=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "wp_media_id", name="image_alts_unique"),
    )
    op.create_index("image_alts_ai", "image_alts", ["status", "ai_status"])
    op.add_column("clients", sa.Column("alt_scanned_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("clients", "alt_scanned_at")
    op.drop_index("image_alts_ai", table_name="image_alts")
    op.drop_table("image_alts")
