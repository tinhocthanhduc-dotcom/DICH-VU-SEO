"""Bộ luật an toàn dùng chung (Marketing 2.0 Đợt 2, 29/12/2026): bộ CÂU MẪU THỬ cho app/safety_rules.py.

Thêm / sửa luật thì thêm câu mẫu ở đây. Câu mẫu lấy từ các lần luật bắt nhầm hoặc bỏ sót đã gặp (ghi ngày ở
safety_rules), không dùng dữ liệu thật của khách."""
import pytest

from app import autopublish_policy, google_posts, safety_rules, stuck_fix, zalo_article
from app import content as content_mod

# (câu, mã luật đầu tiên phải dính; None = không dính luật nào)
MAU = [
    ("Giá nạp mực: [điền giá] đ một hộp.", "DIEN_GIA"),
    ("Giá: [ Điền Giá ]", "DIEN_GIA"),
    ("Nạp mực tận nơi chỉ 80.000đ một hộp.", "GIA"),
    ("Máy in cũ giá từ 1,5 triệu.", "GIA"),
    ("Thay drum 250k có ngay.", "GIA"),
    ("Giá bán 2.450.000 cho bản wifi.", "GIA"),
    ("Giá chỉ: 990 nghìn.", "GIA"),
    ("Phí kiểm tra 50.000 VNĐ.", "GIA"),
    ("Nhận báo giá từ Thành Đức qua Zalo.", None),               # 22/11/2026: "giá từ" không kèm số
    ("Anh chị nhắn để hỏi giá bán hiện tại.", None),             # 27/12/2026
    ("Thợ xác nhận giá bán trước khi làm.", None),
    ("Hộp mực in được khoảng 2.6k bản.", None),                  # 2.6k là số bản in, không phải giá
    ("Máy được bảo hành 12 tháng.", "BAO_HANH"),
    ("Chính sách bảo  hành rõ ràng.", "BAO_HANH"),
    ("Tốc độ 20 ppm, khay 150 tờ.", "THONG_SO"),
    ("Độ phân giải 600 dpi.", "THONG_SO"),
    ("Xem tem thông số dán sau máy.", None),                     # 09/12/2026: chữ "thông số" đứng một mình
    ("Thợ có mặt trong ngày tại Bình Tân.", None),
    ("Máy Canon LBP2900 và HP 107a đang có sẵn.", None),          # mã máy không phải giá, không phải thông số
]
# Luật giá riêng của Zalo OA (việc #9): (câu, có bị coi là giá không)
MAU_OA = [
    ("Máy in HP giá 1.200.000₫", True),
    ("Chỉ 1tr5 có máy in cũ.", True),
    ("Khoảng 2,5 tr là có máy.", True),
    ("Phí nạp mực 80.000 một hộp.", True),
    ("Trọn gói 350.000 d.", True),
    ("Hộp mực in được 1.000 trang.", False),
    ("Đã phục vụ hơn 2.000 khách.", False),
    ("Nhắn OA để nhận báo giá 24 giờ.", False),
    ("Máy Canon LBP 6030 in bền.", False),
]


@pytest.mark.parametrize("cau,luat", MAU)
def test_cau_mau_dinh_dung_luat(cau, luat):
    f = safety_rules.first(cau)
    assert (f.rule if f else None) == luat, cau
    assert autopublish_policy.text_reason(cau) == (safety_rules.LABELS[luat] if luat else "")


@pytest.mark.parametrize("cau,gia", MAU_OA)
def test_cau_mau_gia_zalo_oa(cau, gia):
    assert safety_rules.has_price(cau, oa=True) is gia, cau


def test_ghi_dung_cau_bi_chan():
    bai = ("# Nạp mực máy in tại nhà\n\nThợ có mặt trong ngày. Mực dùng cho máy 12A in khoảng 2.6k bản.\n"
           "- **Nạp mực 12A chỉ 80.000đ**, làm tại chỗ.\nMáy được bảo hành 3 tháng sau khi sửa. Gọi ngay để đặt lịch.")
    got = {f.rule: f for f in safety_rules.findings(bai)}
    assert list(got) == ["GIA", "BAO_HANH"]                      # theo thứ tự ưu tiên, mỗi luật một dòng
    assert got["GIA"].quote == "Nạp mực 12A chỉ 80.000đ , làm tại chỗ." and got["GIA"].hit == "80.000đ"
    assert got["BAO_HANH"].quote == "Máy được bảo hành 3 tháng sau khi sửa."
    dai = "Chữ đệm " * 60 + "giá chỉ 99.000đ " + "chữ đệm " * 60
    q = safety_rules.first(dai).quote
    assert len(q) <= safety_rules.QUOTE_MAX + 2 and "99.000đ" in q and q.startswith("…")


def test_bon_cho_cu_dung_chung_mot_bo_luat():
    assert autopublish_policy._PRICE is safety_rules.PRICE and autopublish_policy._SPEC is safety_rules.SPEC
    assert autopublish_policy._PRICE_GAP is safety_rules.PRICE_GAP
    assert stuck_fix._WARRANTY is safety_rules.WARRANTY is autopublish_policy._WARRANTY
    assert content_mod._PRICE is safety_rules.MONEY and zalo_article._ZL_PRICE is safety_rules.PRICE_OA
    assert google_posts.safety_rules is safety_rules


def test_bai_sua_chi_tinh_thong_so_moi_them():
    f = autopublish_policy.text_finding("Bài mới ghi khay 250 tờ và tốc độ 20 ppm.", old="Máy in tốc độ 20 ppm")
    assert f.rule == "THONG_SO" and f.hit == "250 tờ" and "khay 250 tờ" in f.quote
    assert autopublish_policy.text_finding("Tốc độ 20 ppm.", old="Máy in tốc độ 20 ppm") is None


# ---------- Nối vào app: thẻ việc ghi rõ câu bị chặn, máy tự sửa được chỉ đúng câu ----------

from app import content, ops_center  # noqa: E402
from tests.test_bot_duyet_tay import _item  # noqa: E402
from tests.test_doi_ai_dot_2 import no_network, owner, td  # noqa: E402,F401


def test_phieu_ghi_ro_cau_bi_chan(db, owner, td, browser):  # noqa: F811
    item, t = _item(db, owner, td, "Nạp mực tận nơi Bình Tân", "Thợ có mặt trong ngày.\nNạp mực 12A chỉ 80.000đ một hộp.\nGọi ngay.",
                    channel="FACEBOOK", kind="BAI_MXH")
    ref = f"content:{item.id}"
    assert autopublish_policy.never_reason(db, ref) == "có giá tiền"
    assert autopublish_policy.never_quote(db, ref) == "Nạp mực 12A chỉ 80.000đ một hộp."
    cards = [q for q in ops_center.build(db, owner).queue if q.never_auto]
    assert cards and cards[0].never_quote == "Nạp mực 12A chỉ 80.000đ một hộp."
    browser.login("tuan")
    page = browser.get("/dieu-hanh").text
    assert "Câu bị chặn: <q>Nạp mực 12A chỉ 80.000đ một hộp.</q>" in page


def test_may_tu_sua_duoc_chi_dung_cau(db, owner, td):  # noqa: F811
    item, _ = _item(db, owner, td, "Máy in cũ quận 6", "Máy chạy êm.\nHỏi rõ hộp mực, bảo hành trước khi chốt.\nGọi ngay.",
                    qc={"status": "DAT", "score": 90})
    assert stuck_fix.run(db, owner) == [item.id]
    [job] = content.ai_take_jobs(db, "codex")
    assert 'Câu đang bị chặn (có câu bảo hành): "Hỏi rõ hộp mực, bảo hành trước khi chốt."' in job["lenh"]
