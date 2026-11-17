"""Phân quyền theo rủi ro: thêm vai Người duyệt (approver) vào users.role.

Revision ID: 0055
Revises: 0054
"""
from alembic import op

revision = "0055"
down_revision = "0054"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("users_role_check", "users", type_="check")
    op.create_check_constraint("users_role_check", "users", "role in ('owner','approver','editor')")


def downgrade():
    op.execute("update users set role = 'editor' where role = 'approver'")
    op.drop_constraint("users_role_check", "users", type_="check")
    op.create_check_constraint("users_role_check", "users", "role in ('owner','editor')")
