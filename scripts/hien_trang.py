"""In biên bản hiện trạng + số mốc (Đợt 1 Growth OS). Chỉ đọc database, chỉ in số tổng hợp.

    docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec web python -m scripts.hien_trang [--ngay 30] > hien-trang.md
"""
import argparse

from app.db import new_session
from app.hien_trang import collect, render


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--ngay", type=int, default=30, help="số ngày gần nhất (mặc định 30)")
    a = p.parse_args()
    with new_session() as s:
        print(render(collect(s, a.ngay)), end="")


if __name__ == "__main__":
    main()
