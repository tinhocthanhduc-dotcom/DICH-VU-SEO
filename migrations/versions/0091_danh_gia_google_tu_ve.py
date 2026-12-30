"""App tự đọc đánh giá Google và đăng câu trả lời anh duyệt, không cần ONE (anh Tuấn 30/12/2026): mã đánh giá, địa điểm, giờ khách
viết, lỗi đăng của review_replies. Dòng dán tay để trống.

Rollback: alembic downgrade 0090 (bỏ bốn cột và chỉ mục; đánh giá app tự đọc về vẫn còn như dòng dán tay, dòng "Bỏ qua" thành đã đăng
để bản cũ hiện được).

Revision ID: 0091
Revises: 0090
"""
import sqlalchemy as sa
from alembic import op

revision = "0091"
down_revision = "0090"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("review_replies", sa.Column("google_review_id", sa.String(200), nullable=False, server_default=""))
    op.add_column("review_replies", sa.Column("google_location", sa.String(80), nullable=False, server_default=""))
    op.add_column("review_replies", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("review_replies", sa.Column("post_error", sa.Text(), nullable=False, server_default=""))
    op.create_index("uq_review_replies_google", "review_replies", ["client_id", "google_review_id"], unique=True,
                    postgresql_where=sa.text("google_review_id <> ''"))


def downgrade():
    op.execute("update review_replies set status = 'DA_DANG' where status = 'BO_QUA'")
    op.drop_index("uq_review_replies_google", table_name="review_replies")
    for column in ("post_error", "reviewed_at", "google_location", "google_review_id"):
        op.drop_column("review_replies", column)
