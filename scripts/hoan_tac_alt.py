"""Trả lại alt cũ cho ảnh máy đã sửa trên web khách. Chạy trên máy chủ app:

    python -m scripts.hoan_tac_alt <mã dòng image_alts> [...]

Ảnh đã hoàn tác thì máy không tự sửa lại nữa.
"""
import sys

from app.alt_seo import undo
from app.db import new_session
from app.errors import BusinessError


def main(argv=None) -> int:
    ids = [int(x) for x in (argv if argv is not None else sys.argv[1:]) if x.isdigit()]
    if not ids:
        print(__doc__)
        return 2
    loi = 0
    with new_session() as s:
        for i in ids:
            try:
                r = undo(s, i)
                print(f"{i}: đã trả alt cũ \"{r.alt}\" cho {r.file_name}")
            except BusinessError as e:
                s.rollback()
                print(f"{i}: {e.message}")
                loi += 1
    return 1 if loi else 0


if __name__ == "__main__":
    sys.exit(main())
