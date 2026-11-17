"""Ghi một tin hệ thống vào hộp thư ra để Zalo báo cho Chủ (dùng bởi scripts/tu-len-z2.sh).

    docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T web \
        python -m scripts.bao_he_thong "Đã lên bản mới abc1234"

Trùng nội dung thì chỉ báo một lần.
"""
import sys

from app import outbox
from app.db import new_session


def main(argv: list[str]) -> int:
    text = " ".join(argv).strip()
    if not text:
        print('Cách dùng: python -m scripts.bao_he_thong "nội dung"')
        return 2
    with new_session() as s:
        outbox.add(s, "HE_THONG", {"loi": text[:200]}, dedupe_key=f"he-thong:{text[:150]}")
        s.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
