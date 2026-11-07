"""Mật khẩu, phiên đăng nhập (cookie ký JWT) và mã chống giả mạo form."""
import hashlib
import hmac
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
    s = get_settings()
    now = datetime.now(UTC)
    payload = {"sub": str(user.id), "tv": user.token_version, "iat": now, "exp": now + timedelta(hours=s.session_hours)}
    return jwt.encode(payload, s.secret_key, algorithm="HS256")


def user_from_token(token: str | None, session: Session) -> User | None:
    if not token:
        return None
    try:
        payload = jwt.decode(token, get_settings().secret_key, algorithms=["HS256"])
        user = session.get(User, int(payload["sub"]))
    except (jwt.PyJWTError, KeyError, ValueError):
        return None
    if not user or not user.active or payload.get("tv") != user.token_version:
        return None
    return user


def csrf_token(session_token: str) -> str:
    """Mã form gắn với phiên: trang khác không đoán được nên không gửi form giả thay người dùng."""
    key = get_settings().secret_key.encode()
    return hmac.new(key, ("csrf:" + session_token).encode(), hashlib.sha256).hexdigest()


def csrf_ok(session_token: str | None, submitted: str | None) -> bool:
    return bool(session_token and submitted and hmac.compare_digest(csrf_token(session_token), submitted))
