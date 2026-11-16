"""Đợt 4 (D4-5): khóa chéo khách (client_id, ...) cho các quan hệ giữa hai bảng của khách còn thiếu.

Một dòng của khách A không thể trỏ tới dòng của khách B ngay ở database, kể cả khi code quên kiểm.
Giữ khóa ngoại cũ (lo việc xóa), thêm khóa ghép (client_id, cột) → (client_id, id). Thêm ở dạng NOT VALID (kiểm mọi
dòng mới / sửa) rồi thử VALIDATE: dữ liệu cũ lệch (nếu có) không làm hỏng lần cập nhật Z2, chỉ ghi NOTICE; chạy
`scripts/len-z2.sh` xong xem log, hoặc test tests/test_khoa_cheo_khach.py trên bản sao dữ liệu.

Revision ID: 0045
Revises: 0044
"""
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

# Bảng được trỏ tới cần UNIQUE (client_id, id).
TARGETS = ("ai_runs", "keywords", "link_batches", "media_reviews", "media_projects", "media_assets", "listings")
# (bảng, cột, bảng được trỏ, hành động khi xóa dòng được trỏ)
LINKS = (
    ("budget_reservations", "ai_run_id", "ai_runs", "SET NULL (ai_run_id)"),
    ("content_items", "keyword_id", "keywords", "SET NULL (keyword_id)"),
    ("link_suggestions", "batch_id", "link_batches", "SET NULL (batch_id)"),
    ("link_suggestions", "target_id", "web_items", "CASCADE"),
    ("link_suggestions", "source_id", "web_items", "CASCADE"),
    ("media_projects", "review_id", "media_reviews", "SET NULL (review_id)"),
    ("seo_opportunities", "content_id", "content_items", "SET NULL (content_id)"),
    ("media_assets", "project_id", "media_projects", "SET NULL (project_id)"),
    ("media_assets", "parent_id", "media_assets", "SET NULL (parent_id)"),
    ("publications", "listing_id", "listings", "CASCADE"),
    ("publications", "content_id", "content_items", "CASCADE"),
)


def _name(table, col):
    return f"{table}_{col}_cung_khach"[:63]


def upgrade():
    for t in TARGETS:
        op.create_unique_constraint(f"{t}_client_id_id", t, ["client_id", "id"])
    for table, col, ref, on_delete in LINKS:
        name = _name(table, col)
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} FOREIGN KEY (client_id, {col}) "
                   f"REFERENCES {ref} (client_id, id) ON DELETE {on_delete} NOT VALID")
        op.execute(f"""
            DO $$ BEGIN
                ALTER TABLE {table} VALIDATE CONSTRAINT {name};
            EXCEPTION WHEN foreign_key_violation THEN
                RAISE NOTICE 'Dữ liệu cũ của {table}.{col} trỏ sang khách khác: khóa {name} chỉ kiểm dòng mới';
            END $$;
        """)


def downgrade():
    for table, col, _, _ in LINKS:
        op.drop_constraint(_name(table, col), table, type_="foreignkey")
    for t in TARGETS:
        op.drop_constraint(f"{t}_client_id_id", t, type_="unique")
