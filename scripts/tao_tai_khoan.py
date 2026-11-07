"""Tạo tài khoản. Lần đầu tạo tài khoản Chủ:

    docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec web \
        python -m scripts.tao_tai_khoan tuan "Bùi Minh Tuấn" --chu

Mật khẩu hỏi khi chạy, không gõ trên dòng lệnh.
"""
import argparse
import getpass
import sys

from app.db import new_session
from app.errors import BusinessError
from app.users import create_user


def main() -> int:
    p = argparse.ArgumentParser(description="Tạo tài khoản đăng nhập")
    p.add_argument("username")
    p.add_argument("full_name")
    p.add_argument("--chu", action="store_true", help="Tài khoản Chủ (thấy mọi khách, quản lý tài khoản)")
    a = p.parse_args()
    pw = getpass.getpass("Mật khẩu (≥10 ký tự): ")
    if pw != getpass.getpass("Nhập lại: "):
        print("Hai lần nhập không khớp.")
        return 1
    with new_session() as s:
        try:
            u = create_user(s, None, a.username, a.full_name, pw, "owner" if a.chu else "editor")
        except BusinessError as e:
            print(e.message)
            return 1
    print(f"Đã tạo tài khoản {u.username}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
