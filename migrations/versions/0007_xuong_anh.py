"""Xưởng ảnh và Thư viện: phiếu làm ảnh, link duyệt gộp, thư viện ảnh theo khách; việc vẽ ảnh nền cho phiếu.

Ảnh của các bài khách đã duyệt được chép sang Thư viện (Sẵn dùng). Bảng content_images giữ nguyên.

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY, JSONB

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "media_reviews",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("token", sa.String(64), nullable=False, unique=True),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "media_projects",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_type", sa.String(10), nullable=False),
        sa.Column("source_ref", sa.String(60), nullable=False, server_default=""),
        sa.Column("source_title", sa.String(300), nullable=False),
        sa.Column("source_text", sa.Text, nullable=False, server_default=""),
        sa.Column("source_url", sa.String(500), nullable=False, server_default=""),
        sa.Column("purpose", sa.String(10), nullable=False, server_default="FACEBOOK"),
        sa.Column("template", sa.String(20), nullable=False, server_default="SAN_PHAM"),
        sa.Column("sizes", ARRAY(sa.String(10)), nullable=False, server_default="{}"),
        sa.Column("tag", sa.String(60), nullable=False, server_default=""),
        sa.Column("headline", sa.String(200), nullable=False, server_default=""),
        sa.Column("subline", sa.String(300), nullable=False, server_default=""),
        sa.Column("show_phone", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("photo1", sa.String(200), nullable=False, server_default=""),
        sa.Column("photo2", sa.String(200), nullable=False, server_default=""),
        sa.Column("status", sa.String(15), nullable=False, server_default="DRAFT"),
        sa.Column("review_id", sa.Integer, sa.ForeignKey("media_reviews.id", ondelete="SET NULL"), nullable=True),
        sa.Column("client_feedback", sa.Text, nullable=False, server_default=""),
        sa.Column("history", JSONB, nullable=False, server_default="[]"),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status in ('DRAFT','TEAM_OK','CLIENT_REVIEW','CHANGES','DONE')",
                           name="media_projects_status_check"),
        sa.CheckConstraint("source_type in ('SAN_PHAM','BAI_VIET','TU_DO')", name="media_projects_source_check"),
    )
    op.create_index("media_projects_client", "media_projects", ["client_id", "status"])
    op.create_table(
        "media_assets",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(5), nullable=False, server_default="ANH"),
        sa.Column("project_id", sa.Integer, sa.ForeignKey("media_projects.id", ondelete="SET NULL"), nullable=True),
        sa.Column("content_image_id", sa.Integer, sa.ForeignKey("content_images.id", ondelete="SET NULL"),
                  nullable=True, unique=True),
        sa.Column("template", sa.String(20), nullable=False, server_default=""),
        sa.Column("size", sa.String(10), nullable=False, server_default=""),
        sa.Column("file", sa.String(200), nullable=False),
        sa.Column("headline", sa.String(200), nullable=False, server_default=""),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("tags", ARRAY(sa.String(80)), nullable=False, server_default="{}"),
        sa.Column("status", sa.String(10), nullable=False, server_default="DRAFT"),
        sa.Column("expires_on", sa.Date, nullable=True),
        sa.Column("wp_media_id", sa.Integer, nullable=True),
        sa.Column("used_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_by", sa.String(120), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("kind in ('ANH','GOC')", name="media_assets_kind_check"),
        sa.CheckConstraint("status in ('DRAFT','READY','RETIRED')", name="media_assets_status_check"),
    )
    op.create_index("media_assets_client", "media_assets", ["client_id", "kind", "status"])

    op.alter_column("image_jobs", "content_id", nullable=True)
    op.add_column("image_jobs", sa.Column("project_id", sa.Integer,
                                          sa.ForeignKey("media_projects.id", ondelete="CASCADE"), nullable=True))
    op.create_check_constraint("image_jobs_owner_check", "image_jobs",
                               "(content_id is null) <> (project_id is null)")

    # Ảnh của bài khách đã duyệt: chép sang Thư viện để dùng lại.
    op.execute("""
        insert into media_assets (client_id, kind, content_image_id, template, size, file, headline, description,
                                  tags, status, wp_media_id, created_by, created_at)
        select ci.client_id, 'ANH', im.id, im.template, im.size, im.file, im.headline,
               left(im.headline || case when im.subline <> '' then '. ' || im.subline else '' end, 500),
               array['Từ bài: ' || left(ci.title, 70)], 'READY', im.wp_media_id, im.created_by, im.created_at
        from content_images im join content_items ci on ci.id = im.content_id
        where ci.status in ('APPROVED', 'ON_WEB_DRAFT', 'PUBLISHED')
    """)


def downgrade():
    op.drop_constraint("image_jobs_owner_check", "image_jobs")
    op.drop_column("image_jobs", "project_id")
    op.execute("delete from image_jobs where content_id is null")
    op.alter_column("image_jobs", "content_id", nullable=False)
    op.drop_table("media_assets")
    op.drop_table("media_projects")
    op.drop_table("media_reviews")
