"""Tài khoản người làm: chủ tạo tài khoản biên tập viên, khóa/mở, đổi mật khẩu."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import ROLES, User
from .security import hash_password, verify_password


def create_user(session: Session, actor: User | None, username: str, full_name: str, password: str,
                role: str = "editor") -> User:
    if actor is not None and not actor.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới tạo được tài khoản.", status=403)
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9._-]{3,50}", username):
        raise BusinessError("BAD_USERNAME", "Tên đăng nhập 3–50 ký tự, chỉ gồm chữ không dấu, số, dấu chấm, gạch.", field="username")
    if role not in ROLES:
        raise BusinessError("BAD_ROLE", "Vai trò không hợp lệ.")
    if not full_name.strip():
        raise BusinessError("NAME_REQUIRED", "Cần nhập họ tên.", field="full_name")
    if session.scalar(select(User).where(User.username == username)):
        raise BusinessError("DUPLICATE_USERNAME", "Tên đăng nhập đã có người dùng.", field="username")
    user = User(username=username, full_name=full_name.strip(), password_hash=hash_password(password), role=role)
    session.add(user)
    session.flush()
    audit.log(session, actor.id if actor else None, "user.create", username=username, role=role)
    session.commit()
    return user


def set_active(session: Session, actor: User, user_id: int, active: bool) -> None:
    if not actor.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới khóa/mở được tài khoản.", status=403)
    if actor.id == user_id:
        raise BusinessError("SELF_LOCK", "Không tự khóa tài khoản của mình.")
    user = session.get(User, user_id)
    if user is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy tài khoản.", status=404)
    user.active = active
    user.token_version += 1
    audit.log(session, actor.id, "user.active", target=user.username, active=active)
    session.commit()


def set_role(session: Session, actor: User, user_id: int, role: str) -> User:
    """Chủ đổi vai của người làm (Nhân viên <-> Người duyệt). Không đổi vai của chính mình, không tạo thêm Chủ ở đây."""
    if not actor.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới đổi được vai trò.", status=403)
    if actor.id == user_id:
        raise BusinessError("SELF_ROLE", "Không tự đổi vai trò của mình.")
    if role not in ("approver", "editor"):
        raise BusinessError("BAD_ROLE", "Chỉ đổi giữa Nhân viên và Người duyệt.")
    user = session.get(User, user_id)
    if user is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy tài khoản.", status=404)
    if user.is_owner:
        raise BusinessError("BAD_ROLE", "Không hạ vai tài khoản Chủ ở đây.")
    old, user.role = user.role, role
    audit.log(session, actor.id, "user.role", target=user.username, old=old, new=role)
    session.commit()
    return user


def change_password(session: Session, user: User, old: str, new: str) -> None:
    if not verify_password(old, user.password_hash):
        raise BusinessError("BAD_PASSWORD", "Mật khẩu hiện tại không đúng.")
    user.password_hash = hash_password(new)
    user.token_version += 1
    audit.log(session, user.id, "user.password")
    session.commit()


def editors(session: Session) -> list[User]:
    return list(session.scalars(select(User).where(User.role != "owner", User.active).order_by(User.full_name)))


def all_users(session: Session) -> list[User]:
    return list(session.scalars(select(User).order_by(User.role.desc(), User.full_name)))
