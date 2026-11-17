"""Z2 tự lên bản mới: tin hệ thống đi qua hộp thư ra, script đúng cú pháp và giữ các chốt an toàn."""
import os
import subprocess

from app import outbox
from scripts import bao_he_thong

ROOT = os.path.join(os.path.dirname(__file__), "..")


def test_tin_he_thong_vao_hop_thu_va_khong_trung(db):
    assert bao_he_thong.main(["Z2 đã tự lên bản abc1234"]) == 0
    assert bao_he_thong.main(["Z2 đã tự lên bản abc1234"]) == 0   # trùng: chỉ một tin
    res = outbox.take(db, "https://app")
    assert res["co_tin"] and len(res["ma"]) == 1
    assert res["tin"].startswith("Dịch vụ SEO: cập nhật hệ thống") and "abc1234" in res["tin"]
    assert bao_he_thong.main([]) == 2
    assert outbox.ack(db, res["ma"]) == 1   # dọn để không ảnh hưởng test khác


def test_script_dung_cu_phap_va_co_chot_an_toan():
    path = os.path.join(ROOT, "scripts", "tu-len-z2.sh")
    assert subprocess.run(["sh", "-n", path]).returncode == 0
    assert os.access(path, os.X_OK)
    text = open(path, encoding="utf-8").read()
    assert text.index("len-z2.sh \"$NEW\" thu") < text.index("pg_dump") < text.index("len-z2.sh \"$NEW\" that")
    assert "tu-len-z2.tat" in text and "origin/main" in text
    assert "cat deploy/.env" not in text and ". deploy/.env" not in text   # không đọc file khóa
