"""Mật khẩu, phiên đăng nhập (cookie ký JWT) và mã chống giả mạo form."""
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from sqlalchemy.orm import Session

from .config import get_settings
from .errors import BusinessError
from .models import User

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    if len(password) < 10:
        raise BusinessError("WEAK_PASSWORD", "Mật khẩu phải có ít nhất 10 ký tự.")
    return _hasher.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _hasher.verify(hashed, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def issue_token(user: User) -> str:
    """Phiếu đăng nhập mới (lúc nhập mật khẩu). `lat` = lúc nhập mật khẩu, `cs` = mã chống form giả của phiên;
    cả hai giữ nguyên khi gia hạn để trang đang mở ở tab khác vẫn gửi form được."""
    now = datetime.now(UTC)
    return _sign({"sub": str(user.id), "tv": user.token_version, "lat": int(now.timestamp()),
                  "cs": secrets.token_hex(32)}, now)


def _sign(payload: dict, now: datetime) -> str:
    s = get_settings()
    data = {**payload, "iat": now, "exp": now + timedelta(days=s.web_idle_days)}
    return jwt.encode(data, s.secret_key, algorithm="HS256")


def _decode(token: str | None) -> dict | None:
    if not token:
        return None
    try:
        return jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


def user_from_token(token: str | None, session: Session) -> User | None:
    payload = _decode(token)
    if payload is None:
        return None
    try:
        user = session.get(User, int(payload["sub"]))
    except (KeyError, ValueError, TypeError):
        return None
    if not user or not user.active or payload.get("tv") != user.token_version:
        return None
    login_at = payload.get("lat") if type(payload.get("lat")) is int else payload.get("iat")
    if type(login_at) is not int or datetime.now(UTC).timestamp() - login_at > get_settings().web_max_days * 86400:
        return None
    return user


# Phiên tự gia hạn: phiếu ký quá 30 phút mà người dùng vẫn mở app thì ký lại, hạn mới tính từ bây giờ.
RENEW_AFTER_SECONDS = 30 * 60


def renewed_token(token: str | None) -> str | None:
    """Phiếu mới cho phiếu đã kiểm hợp lệ và đã ký quá RENEW_AFTER_SECONDS; còn mới thì None."""
    payload = _decode(token)
    if payload is None or type(payload.get("iat")) is not int:
        return None
    now = datetime.now(UTC)
    if now.timestamp() - payload["iat"] <= RENEW_AFTER_SECONDS:
        return None
    keep = {k: payload[k] for k in ("sub", "tv") if k in payload}
    keep["lat"] = payload["lat"] if type(payload.get("lat")) is int else payload["iat"]
    keep["cs"] = csrf_token(token)
    return _sign(keep, now)


def csrf_token(session_token: str) -> str:
    """Mã form gắn với phiên: trang khác không đoán được nên không gửi form giả thay người dùng.
    Phiếu mới mang sẵn mã (`cs`, giữ nguyên khi gia hạn); phiếu cũ (trước 18/11/2026) tính từ chính chuỗi phiếu."""
    payload = _decode(session_token)
    cs = payload.get("cs") if payload else None
    if isinstance(cs, str) and cs:
        return cs
    key = get_settings().secret_key.encode()
    return hmac.new(key, ("csrf:" + session_token).encode(), hashlib.sha256).hexdigest()


def csrf_ok(session_token: str | None, submitted: str | None) -> bool:
    return bool(session_token and submitted and hmac.compare_digest(csrf_token(session_token), submitted))
