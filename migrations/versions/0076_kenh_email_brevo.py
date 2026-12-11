"""Kênh Email Brevo (T2 lộ trình kênh 2027, làm sớm 11/12/2026): email_connections, email_contacts, email_campaigns.

Rollback: alembic downgrade 0075 (xóa 3 bảng: mất khóa Brevo đã lưu, danh bạ email + trạng thái đồng ý, thư đã soạn;
thư đã gửi vẫn còn bên Brevo). Nên xuất danh bạ trước khi quay lại vì trạng thái đồng ý chỉ lưu ở đây.

Revision ID: 0076
Revises: 0075
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0076"
down_revision = "0075"
branch_labels = None
depends_on = None


def _ts(name, nullable=True):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=nullable)


def _now(name):
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _s(name, n, default=""):
    return sa.Column(name, sa.String(n), nullable=False, server_default=default)


def upgrade():
    op.create_table(
        "email_connections",
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("api_key_enc", sa.Text(), nullable=False, server_default=""),
        _s("sender_name", 120), _s("sender_email", 200), _s("reply_to", 200), _s("account_email", 200), _s("plan", 120),
        sa.Column("domain_ok", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sender_ok", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("folder_id", sa.Integer(), nullable=True),
        sa.Column("webhook_id", sa.Integer(), nullable=True),
        _s("webhook_secret", 64),
        sa.Column("daily_limit", sa.Integer(), nullable=False, server_default="300"),
        _s("status", 12, "CHUA_NOI"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        _ts("checked_at"), _ts("erp_synced_at"),
        sa.Column("erp_error", sa.Text(), nullable=False, server_default=""),
        _ts("blocklist_synced_at"), _now("updated_at"),
    )
    op.create_table(
        "email_contacts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("email", sa.String(200), nullable=False),
        _s("name", 300), _s("kind", 10), _s("source", 6, "TAY"), _s("ext_code", 20),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _s("consent", 10, "CHUA_HOI"), _s("consent_way", 10), _s("consent_note", 300), _s("consent_by", 120),
        _ts("consent_at"), _ts("opt_out_at"), _ts("confirm_sent_at"), _ts("last_sent_at"),
        _now("created_at"), _now("updated_at"),
        sa.UniqueConstraint("client_id", "email", name="uq_email_contacts_email"),
    )
    op.create_index("ix_email_contacts_client_id", "email_contacts", ["client_id"])
    op.create_table(
        "email_campaigns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.Integer(), sa.ForeignKey("clients.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        _s("subject", 200), _s("preheader", 200),
        sa.Column("body_md", sa.Text(), nullable=False, server_default=""),
        _s("button_text", 60), _s("button_url", 500), _s("status", 12, "NHAP"),
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
        sa.Column("recipients", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("brevo_list_id", sa.Integer(), nullable=True),
        sa.Column("brevo_campaign_id", sa.Integer(), nullable=True),
        _ts("scheduled_at"), _ts("sent_at"),
        sa.Column("stats", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        _ts("stats_at"), _s("created_by", 120), _s("approved_by", 120),
        _now("created_at"), _now("updated_at"),
    )
    op.create_index("ix_email_campaigns_client_id", "email_campaigns", ["client_id"])


def downgrade():
    op.drop_index("ix_email_campaigns_client_id", table_name="email_campaigns")
    op.drop_table("email_campaigns")
    op.drop_index("ix_email_contacts_client_id", table_name="email_contacts")
    op.drop_table("email_contacts")
    op.drop_table("email_connections")
