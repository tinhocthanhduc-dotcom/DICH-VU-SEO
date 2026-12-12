"""BYOK (B31): lưu, kiểm tra, tắt, xóa khóa API AI của từng khách; đơn giá model; chọn khóa cho một mức model.

Quy tắc (PRD M1-8, SAD 6.5):
- Khóa mã hóa (Fernet) bằng khóa suy ra từ SECRET_KEY (nằm ngoài DB, sao lưu riêng). Sau khi lưu chỉ còn `last4`.
- Không có hàm nào trả khóa gốc cho giao diện / API; chỉ `_secret()` dùng nội bộ lúc kiểm tra và lúc máy gọi API.
- Không lùi về gói đăng nhập hay khóa khác khi khóa lỗi: việc nằm chờ (CHO_KEY) và báo.
"""
from __future__ import annotations

import base64
import hashlib
import re
from datetime import date, datetime, timezone

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import outbox
from .ai_providers import ADAPTERS, ProviderError, adapter
from .config import get_settings
from .errors import BusinessError
from .models import AI_PROVIDERS, AI_TIERS, AiCredential, AiPrice, Client

# Loại việc -> mức model (SAD 6.6). Vẽ ảnh nền chưa có bộ nối API ảnh nên không có ở đây.
KIND_TIER = {"ALT": "RE", "CHU_ANH": "RE", "VIET_BAI": "VUA", "TRA_LOI_DANH_GIA": "VUA",
             "SOAT_CHEO": "MANH", "KE_HOACH_CD": "MANH", "LANDING_CD": "VUA",
             "NHAN_XET_TUAN": "VUA", "NHAN_XET_CD": "VUA", "TRA_LOI_FB": "RE", "TRA_LOI_TIN": "RE",
             "PHAN_LOAI_TRUNG": "VUA", "GAN_THE": "RE", "VIDEO_NGAN": "RE"}
# Trần token đầu ra mỗi lượt và token vào ước tính, dùng để giữ chỗ ngân sách trước khi gọi.
MAX_OUT = {"ALT": 2000, "CHU_ANH": 6000, "VIET_BAI": 32000, "TRA_LOI_DANH_GIA": 4000, "SOAT_CHEO": 16000,
           "KE_HOACH_CD": 32000, "LANDING_CD": 16000, "NHAN_XET_TUAN": 3000, "NHAN_XET_CD": 3000, "TRA_LOI_FB": 2000, "TRA_LOI_TIN": 2000,
           "PHAN_LOAI_TRUNG": 2000, "GAN_THE": 2000, "VIDEO_NGAN": 3000}
EST_IN = {"ALT": 3000, "CHU_ANH": 6000, "VIET_BAI": 12000, "TRA_LOI_DANH_GIA": 3000, "SOAT_CHEO": 15000,
          "KE_HOACH_CD": 15000, "LANDING_CD": 8000, "NHAN_XET_TUAN": 4000, "NHAN_XET_CD": 3000,
          "TRA_LOI_FB": 2000, "TRA_LOI_TIN": 3000, "PHAN_LOAI_TRUNG": 7000, "GAN_THE": 3000, "VIDEO_NGAN": 4000}
_MODEL = re.compile(r"^[a-z0-9][a-z0-9._:-]{1,79}$")


def _fernet() -> Fernet:
    key = hashlib.sha256(("ai-credential:" + get_settings().secret_key).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def _secret(cred: AiCredential) -> str:
    """Giải mã khóa ngay lúc dùng. Chỉ gọi trong module này và app/api_worker.py; không trả ra giao diện."""
    if not cred.secret_enc:
        raise ProviderError("KEY_LOI", "Khóa đã bị xóa.")
    try:
        return _fernet().decrypt(cred.secret_enc.encode()).decode()
    except InvalidToken:
        raise ProviderError("KEY_LOI", "Không giải mã được khóa (SECRET_KEY máy chủ đã đổi). Nhập lại khóa.") from None


def _models(provider: str, raw: dict) -> dict:
    out = {}
    defaults = getattr(ADAPTERS.get(provider), "default_models", {})
    for tier in AI_TIERS:
        m = (raw.get(tier) or "").strip()
        if m and not _MODEL.match(m):
            raise BusinessError("INVALID", f"Tên model mức {AI_TIERS[tier]} không hợp lệ.")
        out[tier] = m or defaults.get(tier, "")
    return out


def add(session: Session, client: Client, provider: str, secret: str, label: str = "", models: dict | None = None,
        user_id: int | None = None) -> AiCredential:
    if provider not in AI_PROVIDERS:
        raise BusinessError("INVALID", "Chưa hỗ trợ nhà cung cấp này.")
    secret = (secret or "").strip()
    if len(secret) < 20 or any(c.isspace() for c in secret):
        raise BusinessError("INVALID", "Khóa API không hợp lệ (quá ngắn hoặc có khoảng trắng).")
    cred = AiCredential(client_id=client.id, provider=provider, label=(label or "").strip()[:80],
                        secret_enc=_fernet().encrypt(secret.encode()).decode(), last4=secret[-4:],
                        models=_models(provider, models or {}), status="CHUA_KIEM", created_by=user_id)
    session.add(cred)
    session.flush()
    return cred


def get(session: Session, client_id: int, cred_id: int) -> AiCredential:
    cred = session.get(AiCredential, cred_id)
    if cred is None or cred.client_id != client_id:
        raise BusinessError("NOT_FOUND", "Không có khóa này.", status=404)
    return cred


def set_models(cred: AiCredential, models: dict) -> None:
    new = _models(cred.provider, models)
    if new != cred.models:
        cred.models = new
        if cred.status == "OK":
            cred.status, cred.status_note = "CHUA_KIEM", "Đổi model, cần kiểm tra lại."


def disable(cred: AiCredential, on: bool) -> None:
    if not cred.secret_enc:
        raise BusinessError("INVALID", "Khóa đã xóa, thêm khóa mới.")
    cred.status = "TAT" if not on else "CHUA_KIEM"
    cred.status_note = "Đã tắt." if not on else "Bật lại, cần kiểm tra."


def delete(cred: AiCredential) -> None:
    """Xóa khóa gốc (không khôi phục được); giữ dòng để lượt AI cũ còn trỏ tới khi đối soát chi phí."""
    cred.secret_enc, cred.status, cred.status_note = "", "TAT", "Đã xóa khóa."


def mark(session: Session, cred: AiCredential, status: str, note: str = "") -> None:
    """Ghi trạng thái khóa sau khi kiểm / sau một lượt lỗi khóa. Lỗi khóa báo Zalo (mỗi khóa mỗi ngày một tin)."""
    cred.status, cred.status_note, cred.checked_at = status, note[:500], datetime.now(timezone.utc)
    if status in ("LOI", "HET_HAN_MUC"):
        outbox.add(session, "AI_CHO", {"loai": "CHO_KEY", "loi": f"Khóa AI …{cred.last4}: {note[:200]}"},
                   client_id=cred.client_id, dedupe_key=f"khoa_ai:{cred.id}:{status}:{date.today():%Y-%m-%d}")


def check(session: Session, cred: AiCredential) -> bool:
    """Nút "Kiểm tra khóa": gọi nhà cung cấp một yêu cầu rất nhỏ. Bản thử không bao giờ gọi ra ngoài."""
    if get_settings().is_staging:
        raise BusinessError("STAGING", "Bản thử không gọi nhà cung cấp AI thật.")
    if cred.status == "TAT":
        raise BusinessError("INVALID", "Khóa đang tắt.")
    try:
        adapter(cred.provider).check(_secret(cred), cred.models)
    except ProviderError as e:
        mark(session, cred, "HET_HAN_MUC" if e.kind == "HET_HAN_MUC" else "LOI", e.message)
        return False
    mark(session, cred, "OK", "Kiểm tra được.")
    return True


def for_tier(session: Session, client: Client, tier: str) -> AiCredential | None:
    """Khóa dùng cho một mức: khóa được chọn trong ai_policy["keys"] nếu có, không thì khóa OK đầu tiên có model mức
    đó. Khóa được chọn mà lỗi thì trả None (không tự chuyển sang khóa khác)."""
    chosen = ((client.ai_policy or {}).get("keys") or {}).get(tier)
    if chosen:
        cred = session.get(AiCredential, int(chosen))
        ok = cred is not None and cred.client_id == client.id and cred.status == "OK" and (cred.models or {}).get(tier)
        return cred if ok else None
    return session.scalar(select(AiCredential).where(AiCredential.client_id == client.id, AiCredential.status == "OK",
                                                     AiCredential.models[tier].astext != "")
                          .order_by(AiCredential.id).limit(1))


def missing_reason(session: Session, client: Client, kind: str) -> str:
    """Trống: khách có khóa dùng được cho loại việc này. Có chữ: vì sao việc phải nằm chờ."""
    tier = KIND_TIER.get(kind)
    if tier is None:
        return "Loại việc này chưa chạy được bằng khóa API (chưa có bộ nối)."
    if for_tier(session, client, tier) is None:
        return f"Chưa có khóa API dùng được cho mức {AI_TIERS[tier]} (thêm khóa hoặc bấm Kiểm tra ở trang Khóa AI)."
    return ""


def usable_client_ids(session: Session) -> set[int]:
    return set(session.scalars(select(AiCredential.client_id).where(AiCredential.status == "OK")))


# ---------- Đơn giá ----------

def price(session: Session, provider: str, model: str, on: date | None = None) -> AiPrice | None:
    on = on or date.today()
    return session.scalar(select(AiPrice).where(AiPrice.provider == provider, AiPrice.model == model,
                                                AiPrice.effective_from <= on)
                          .order_by(AiPrice.effective_from.desc()).limit(1))


def set_price(session: Session, provider: str, model: str, in_vnd: int, out_vnd: int, since: date) -> None:
    model = model.strip()
    if provider not in AI_PROVIDERS or not _MODEL.match(model):
        raise BusinessError("INVALID", "Nhà cung cấp hoặc tên model không hợp lệ.")
    row = session.scalar(select(AiPrice).where(AiPrice.provider == provider, AiPrice.model == model,
                                               AiPrice.effective_from == since))
    if row is None:
        row = AiPrice(provider=provider, model=model, effective_from=since)
        session.add(row)
    row.in_vnd_per_mtok, row.out_vnd_per_mtok = in_vnd, out_vnd


def cost_vnd(p: AiPrice | None, tokens_in: int, tokens_out: int) -> int | None:
    if p is None:
        return None
    return round((tokens_in * p.in_vnd_per_mtok + tokens_out * p.out_vnd_per_mtok) / 1_000_000)


def estimate(session: Session, cred: AiCredential, kind: str) -> tuple[int, bool]:
    """Ước tính tối đa một lượt (đồng) để giữ chỗ ngân sách. (est, có_đơn_giá)."""
    tier = KIND_TIER[kind]
    p = price(session, cred.provider, (cred.models or {}).get(tier, ""))
    if p is None:
        return 0, False
    return cost_vnd(p, EST_IN[kind], MAX_OUT[kind]) or 0, True


def prices(session: Session) -> list[AiPrice]:
    return list(session.scalars(select(AiPrice).order_by(AiPrice.provider, AiPrice.model,
                                                         AiPrice.effective_from.desc())))
