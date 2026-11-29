"""Ghi một tin hệ thống vào hộp thư ra để Zalo báo cho Chủ (dùng bởi scripts/tu-len-z2.sh, scripts/seo_ky_thuat.py).

    docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec -T web \
        python -m scripts.bao_he_thong "Đã lên bản mới abc1234"

Tin quét SEO kỹ thuật (nhiều dòng, đọc từ stdin):

    ... exec -T web python -m scripts.bao_he_thong --chu-de SEO_KT - < tin.txt

Trùng nội dung thì chỉ báo một lần.
"""
import sys

from app import outbox
from app.db import new_session

CHU_DE = {"HE_THONG": 200, "SEO_KT": 1500}   # chủ đề được phép -> độ dài tối đa


def main(argv: list[str], stdin=None) -> int:
    topic = "HE_THONG"
    if argv[:1] == ["--chu-de"]:
        if len(argv) < 2 or argv[1] not in CHU_DE:
            print("Chủ đề chỉ nhận: " + ", ".join(CHU_DE))
            return 2
        topic, argv = argv[1], argv[2:]
    text = (stdin or sys.stdin).read() if argv == ["-"] else " ".join(argv)
    text = text.strip()
    if not text:
        print('Cách dùng: python -m scripts.bao_he_thong [--chu-de SEO_KT] "nội dung" (hoặc - để đọc stdin)')
        return 2
    with new_session() as s:
        outbox.add(s, topic, {"loi": text[:CHU_DE[topic]]}, dedupe_key=f"{topic}:{text[:150]}"
                   if topic != "HE_THONG" else f"he-thong:{text[:150]}")
        s.commit()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
