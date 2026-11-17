"""BYOK (B31): khóa API AI riêng của từng khách (mã hóa, chỉ giữ 4 ký tự cuối) + đơn giá model để ước tính chi phí.

Revision ID: 0046
Revises: 0045
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ai_credentials",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("client_id", sa.Integer, sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("label", sa.String(80), nullable=False, server_default=""),
        sa.Column("secret_enc", sa.Text, nullable=False),  # Fernet, khóa giải mã suy ra từ SECRET_KEY (ngoài DB)
        sa.Column("last4", sa.String(4), nullable=False),
        sa.Column("models", JSONB, nullable=False, server_default="{}"),  # {"RE": model, "VUA": ..., "MANH": ...}
        sa.Column("status", sa.String(12), nullable=False, server_default="CHUA_KIEM"),
        sa.Column("status_note", sa.Text, nullable=False, server_default=""),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("client_id", "id", name="ai_credentials_client_id_id"),
        sa.CheckConstraint("status in ('CHUA_KIEM','OK','LOI','HET_HAN_MUC','TAT')", name="ai_credentials_status_check"),
    )
    op.create_foreign_key("ai_runs_credential_id_cung_khach", "ai_runs", "ai_credentials",
                          ["client_id", "credential_id"], ["client_id", "id"])
    op.create_table(
        "ai_prices",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("model", sa.String(80), nullable=False),
        sa.Column("in_vnd_per_mtok", sa.BigInteger, nullable=False),
        sa.Column("out_vnd_per_mtok", sa.BigInteger, nullable=False),
        sa.Column("effective_from", sa.Date, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("provider", "model", "effective_from", name="ai_prices_model_day"),
    )


def downgrade():
    op.drop_table("ai_prices")
    op.drop_constraint("ai_runs_credential_id_cung_khach", "ai_runs", type_="foreignkey")
    op.drop_table("ai_credentials")
