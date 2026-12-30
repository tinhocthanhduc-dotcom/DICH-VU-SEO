"""Cổng tải lên trong mạng cửa hàng (TUẤN 18/11/2026).

Điện thoại ở cửa hàng tải ảnh, video thẳng vào Z2 qua Wi-Fi (http://<IP Z2>:8025), không đi vòng Cloudflare nên nhanh
và không tốn 4G. Cổng này là một app riêng (app/upload_gate.py) chạy ở tiến trình riêng:
- chỉ nhận máy có địa chỉ mạng nội bộ (mặc định 192.168.x.x, 10.x.x.x, 172.16–31.x.x), từ chối mọi yêu cầu đi qua
  Cloudflare hay proxy;
- chỉ có trang tải ảnh/video, không mở được trang nào khác của app;
- vì là http (không có HTTPS), đăng nhập bằng MÃ TẢI LÊN riêng 8 số, không bao giờ dùng mật khẩu app. Ai nghe lén Wi-Fi
  lấy được mã thì cũng chỉ tải được ảnh vào Thư viện khi đang ở trong mạng cửa hàng; tài khoản app vẫn an toàn.

Chủ tạo mã ở Cài đặt › Cổng tải lên cửa hàng: mỗi mã gắn một người (ghi tên người tải) và một khách (ảnh vào Thư viện
khách đó). Thu hồi mã thì điện thoại đang dùng mã đó bị đẩy ra ngay.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import DateTime, ForeignKey, Integer, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from . import audit
from .clients import get_client
from .config import get_settings
from .db import Base
from .errors import BusinessError
from .models import Client, User

COOKIE = "seo_lan"
TOKEN_DAYS = 30
CODE_DIGITS = 8
DEFAULT_NETS = "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
# Gặp các đầu này nghĩa là yêu cầu đi qua Cloudflare hoặc một proxy: không phải máy trong cửa hàng nói thẳng với Z2.
PROXY_HEADERS = ("cf-connecting-ip", "cf-ray", "cf-ipcountry", "x-forwarded-for", "x-real-ip", "forwarded",
                 "true-client-ip")

# Đoán mã: mỗi máy sai tối đa 8 lần / 15 phút; cả cổng tối đa 40 lần sai / 15 phút.
FAIL_WINDOW = 15 * 60
FAIL_PER_IP = 8
FAIL_TOTAL = 40


class LanUploadCode(Base):
    __tablename__ = "lan_upload_codes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(120))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ---------- Mạng nội bộ ----------

def allowed_nets() -> list[ipaddress._BaseNetwork]:
    raw = (get_settings().lan_upload_nets or "").strip() or DEFAULT_NETS
    out = []
    for part in raw.split(","):
        part = part.strip()
        if part:
            try:
                out.append(ipaddress.ip_network(part, strict=False))
            except ValueError:
                continue
    return out


def ip_allowed(host: str | None) -> bool:
    try:
        ip = ipaddress.ip_address((host or "").strip())
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in net for net in allowed_nets())


def via_proxy(headers) -> bool:
    return any(h in headers for h in PROXY_HEADERS)


# ---------- Mã tải lên ----------

def normalize(code: str) -> str:
    return "".join(ch for ch in (code or "") if ch.isdigit())


def _hash(code: str) -> str:
    key = get_settings().secret_key.encode()
    return hmac.new(key, ("lan-upload:" + code).encode(), hashlib.sha256).hexdigest()


def pretty(code: str) -> str:
    return f"{code[:4]} {code[4:]}"


def _owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới quản lý mã tải lên.", status=403)


def list_codes(session: Session) -> list[tuple[LanUploadCode, User, Client]]:
    return list(session.execute(
        select(LanUploadCode, User, Client).join(User, User.id == LanUploadCode.user_id)
        .join(Client, Client.id == LanUploadCode.client_id)
        .order_by(LanUploadCode.revoked_at.is_not(None), LanUploadCode.id.desc())).all())


def create_code(session: Session, owner: User, label: str, user_id: int, client_id: int) -> tuple[LanUploadCode, str]:
    """Tạo mã mới. Trả (dòng, mã 8 số); mã chỉ hiện một lần, database chỉ giữ dấu băm."""
    _owner(owner)
    label = " ".join((label or "").split())[:120]
    if not label:
        raise BusinessError("NO_LABEL", "Ghi tên cho mã, ví dụ: Điện thoại thợ Hùng.")
    who = session.get(User, user_id)
    if who is None or not who.active:
        raise BusinessError("NO_USER", "Chọn tài khoản đứng tên người tải lên.")
    client = get_client(session, who, client_id)  # người đứng tên phải được giao khách này
    for _ in range(5):
        code = f"{secrets.randbelow(10 ** CODE_DIGITS):0{CODE_DIGITS}d}"
        if session.scalar(select(LanUploadCode.id).where(LanUploadCode.code_hash == _hash(code))) is None:
            break
    row = LanUploadCode(label=label, user_id=who.id, client_id=client.id, code_hash=_hash(code), created_by=owner.id)
    session.add(row)
    session.flush()
    audit.log(session, owner.id, "lan_upload.code_create", client.id, code_id=row.id, nguoi=who.username, ten=label)
    session.commit()
    return row, code


def revoke_code(session: Session, owner: User, code_id: int) -> LanUploadCode:
    _owner(owner)
    row = session.get(LanUploadCode, code_id)
    if row is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy mã này.", status=404)
    if row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
        audit.log(session, owner.id, "lan_upload.code_revoke", row.client_id, code_id=row.id, ten=row.label)
        session.commit()
    return row


# ---------- Đoán mã ----------

_fail_lock = threading.Lock()
_fails: dict[str, list[float]] = {}


def _recent(now: float) -> None:
    for ip in list(_fails):
        _fails[ip] = [t for t in _fails[ip] if now - t < FAIL_WINDOW]
        if not _fails[ip]:
            del _fails[ip]


def blocked(ip: str) -> bool:
    now = time.monotonic()
    with _fail_lock:
        _recent(now)
        return len(_fails.get(ip, [])) >= FAIL_PER_IP or sum(len(v) for v in _fails.values()) >= FAIL_TOTAL


def _note_fail(ip: str) -> None:
    with _fail_lock:
        _fails.setdefault(ip, []).append(time.monotonic())


def note_fail(ip: str) -> None:
    """Đếm một lần sai khóa (dùng chung bộ đếm với mã 8 số: sai nhiều thì khóa 15 phút)."""
    _note_fail(ip)


def reset_fails() -> None:
    with _fail_lock:
        _fails.clear()


def check_code(session: Session, ip: str, code: str) -> LanUploadCode:
    """Đổi mã 8 số lấy dòng mã còn hiệu lực. Sai thì đếm, sai nhiều thì khóa 15 phút."""
    if blocked(ip):
        raise BusinessError("LOCKED", "Nhập sai quá nhiều lần. Đợi 15 phút rồi thử lại.", status=429)
    code = normalize(code)
    row = session.scalar(select(LanUploadCode).where(LanUploadCode.code_hash == _hash(code))) \
        if len(code) == CODE_DIGITS else None
    user = session.get(User, row.user_id) if row else None
    if row is None or row.revoked_at is not None or user is None or not user.active:
        _note_fail(ip)
        raise BusinessError("BAD_CODE", "Mã không đúng hoặc đã bị thu hồi.", status=400)
    row.last_used_at = datetime.now(UTC)
    audit.log(session, user.id, "lan_upload.enter", row.client_id, code_id=row.id, ip=ip)
    session.commit()
    return row


# ---------- Phiếu của điện thoại (cookie riêng, không phải phiên đăng nhập app) ----------

def issue_token(row: LanUploadCode) -> str:
    now = datetime.now(UTC)
    data = {"lan": row.id, "cs": secrets.token_hex(16), "iat": now, "exp": now + timedelta(days=TOKEN_DAYS)}
    return jwt.encode(data, get_settings().secret_key, algorithm="HS256")


def _payload(token: str | None) -> dict | None:
    if not token:
        return None
    try:
        p = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    return p if type(p.get("lan")) is int and isinstance(p.get("cs"), str) else None


def from_token(session: Session, token: str | None) -> tuple[LanUploadCode, User, Client] | None:
    """Phiếu còn hạn, mã chưa thu hồi, người đứng tên còn hoạt động và còn được giao khách."""
    p = _payload(token)
    if p is None:
        return None
    row = session.get(LanUploadCode, p["lan"])
    if row is None or row.revoked_at is not None:
        return None
    user = session.get(User, row.user_id)
    if user is None or not user.active:
        return None
    try:
        client = get_client(session, user, row.client_id)
    except BusinessError:
        return None
    return row, user, client


def csrf_of(token: str | None) -> str:
    p = _payload(token)
    return p["cs"] if p else ""


def csrf_ok(token: str | None, submitted: str | None) -> bool:
    cs = csrf_of(token)
    return bool(cs and submitted and hmac.compare_digest(cs, str(submitted)))
