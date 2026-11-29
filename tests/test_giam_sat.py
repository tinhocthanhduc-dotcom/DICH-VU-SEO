"""Giám sát Z2 (docs/GIAM-SAT.md): file compose an toàn, tóm tắt SEOnaut tiếng Việt, tin SEO_KT qua hộp thư ra."""
import io
import os
import re

from app import outbox
from scripts import bao_he_thong, seo_ky_thuat as kt

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _doc(*p):
    return open(os.path.join(ROOT, *p), encoding="utf-8").read()


def test_compose_giam_sat_khong_ra_internet_va_ghim_phien_ban():
    text = _doc("deploy", "docker-compose.giam-sat.yml")
    assert re.search(r"^name: giamsat$", text, re.M)          # dự án Docker riêng, không đụng "dichvuseo"
    assert "cloudflared" not in text and "TUNNEL_TOKEN" not in text
    ports = re.findall(r'- "(.+?):(\d+):(\d+)"', text)
    assert {p[1] for p in ports} == {"8026", "8027"}
    assert all(p[0] == "${GS_BIND:-127.0.0.1}" for p in ports)   # mặc định chỉ trong máy, không 0.0.0.0
    images = re.findall(r"image: (\S+)", text)
    assert images and all(":" in i and not i.endswith((":latest", ":main")) for i in images)
    assert "pgdata" not in text and "media:" not in text      # không dùng ổ dữ liệu của app
    assert "deploy/.env.giam-sat" in _doc(".gitignore")


def test_mau_zalo_uptime_kuma_co_cho_dien_ma_chat_va_json():
    text = _doc("deploy", "giam-sat", "zalo-uptime-kuma.liquid")
    assert "MA_CHAT_CUA_ANH" in text and "| json" in text and "heartbeatJSON.status == 0" in text


def test_doc_bang_mysql():
    assert kt.doc_bang("1\thttps://thanhduc.vn/\n2\tNULL\n\n") == [["1", "https://thanhduc.vn/"], ["2", None]]


def test_tom_tat_tieng_viet_so_voi_tuan_truoc():
    crawl = {"id": 9, "ngay": "29/11 14:00", "xong": True, "so_trang": 1240}
    now = {"ERROR_30x": (1, 5), "ERROR_40x": (1, 2), "ERROR_DUPLICATED_TITLE": (2, 18),
           "ERROR_IMAGES_NO_ALT": (2, 9), "ERROR_EXTERNAL_WITHOUT_NOFOLLOW": (3, 500)}
    truoc = {"ERROR_30x": 12, "ERROR_DUPLICATED_TITLE": 18, "ERROR_IMAGES_NO_ALT": 40, "ERROR_NO_H1": 3}
    tin = kt.soan_tin("https://www.thanhduc.vn/", crawl, now, truoc, "http://192.168.10.200:8026")
    dong = tin.splitlines()
    assert dong[0] == "thanhduc.vn, quét 29/11 14:00: 1.240 trang. lỗi nặng 7 · cảnh báo 27 · nên xem 0"
    assert dong[1] == "  ! Link trỏ vào trang đã chuyển hướng (301/302): 5 (tuần trước 12)"   # lỗi nặng lên đầu
    assert dong[2] == "  ! Trang không tồn tại (404, link hỏng): 2 (mới)"
    assert "  · Tiêu đề trùng nhau: 18" in dong                  # không đổi thì không ghi tuần trước
    assert "  · Ảnh thiếu alt: 9 (tuần trước 40)" in dong
    assert "Đã hết: Thiếu tiêu đề H1" in tin
    assert "500" not in tin                                     # loại ồn không lên Zalo
    assert dong[-1].endswith("http://192.168.10.200:8026 (Wi-Fi cửa hàng)")


def test_tom_tat_truong_hop_dac_biet():
    assert "chưa quét lần nào" in kt.soan_tin("https://thanhduc.vn/", None, {}, None)
    assert "chưa xong" in kt.soan_tin("https://thanhduc.vn/", {"xong": False, "bat_dau": "29/11 14:00"}, {}, None)
    tin = kt.soan_tin("https://thanhduc.vn/", {"xong": True, "so_trang": 1, "ngay": ""}, {}, None)
    assert "chặn" in tin and "Bị chặn" in tin
    tin = kt.soan_tin("https://thanhduc.vn/", {"xong": True, "so_trang": 50, "ngay": "x"}, {}, None)
    assert "Không còn lỗi đáng kể" in tin and "(mới)" not in tin
    many = {f"LOAI_{i}": (2, i + 1) for i in range(12)}
    assert "và 4 loại khác" in kt.soan_tin("https://thanhduc.vn/", {"xong": True, "so_trang": 50, "ngay": "x"}, many, None)


def test_doc_env_bo_ngoac_va_chu_thich(tmp_path):
    p = tmp_path / ".env"
    p.write_text("# chú thích\nSEONAUT_EMAIL='a@b.vn'\r\nSEONAUT_URL=http://x:8026\nRONG\n", encoding="utf-8")
    assert kt.doc_env(p) == {"SEONAUT_EMAIL": "a@b.vn", "SEONAUT_URL": "http://x:8026"}
    assert kt.doc_env(tmp_path / "khong-co") == {}


def test_lenh_sai_va_thieu_env():
    assert kt.main([]) == 2 and kt.main(["xoa"]) == 2


def test_tin_seo_kt_qua_hop_thu_ra_nhieu_dong(db):
    tin = "thanhduc.vn, quét 29/11: 1.240 trang.\n  ! Trang không tồn tại (404, link hỏng): 2"
    assert bao_he_thong.main(["--chu-de", "SEO_KT", "-"], stdin=io.StringIO(tin)) == 0
    assert bao_he_thong.main(["--chu-de", "SEO_KT", "-"], stdin=io.StringIO(tin)) == 0   # trùng: một tin
    assert bao_he_thong.main(["--chu-de", "XOA"]) == 2
    res = outbox.take(db, "https://app")
    assert res["co_tin"] and len(res["ma"]) == 1
    assert res["tin"].startswith("Dịch vụ SEO: kết quả quét SEO kỹ thuật tuần này\n- thanhduc.vn")
    assert "404, link hỏng): 2" in res["tin"]
    assert outbox.ack(db, res["ma"]) == 1


def test_quet_dung_dia_chi_seonaut_trong_env(monkeypatch):
    seen = []

    class _Opener:
        def open(self, url, data=None, timeout=None):
            seen.append(url)
            raise OSError("dừng thử")

    monkeypatch.setattr(kt.urllib.request, "build_opener", lambda *a: _Opener())
    env = {"SEONAUT_EMAIL": "a@b.vn", "SEONAUT_PASSWORD": "x", "SEONAUT_URL": "http://192.168.10.200:8026/"}
    try:
        kt.quet(env)
    except OSError:
        pass
    assert seen == ["http://192.168.10.200:8026/signin"]   # không gọi 127.0.0.1 (SEOnaut chỉ mở trên IP LAN)
