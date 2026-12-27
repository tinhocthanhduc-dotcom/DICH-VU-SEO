"""Bớt duyệt tay (27/12/2026, anh Tuấn chọn): trần bài mới / Facebook 2 bài/ngày, phiếu nhận bài có mã kế hoạch ONE
được tính là việc ONE giao, máy tự bỏ chỗ trống [điền giá] và giá trong bài Zalo OA, mỗi lý do tự sửa có lượt riêng,
"giá bán" không kèm số không còn là giá, bài sản phẩm không nêu thông số thì trang web ít thông số không chặn."""
from datetime import datetime, timezone

from app import autopublish_policy, content, stuck_fix, team
from app.models import WebItem
from tests.test_doi_ai_dot_2 import _ready, no_network, owner, td  # noqa: F401

NOW = datetime.now(timezone.utc)


def _item(db, owner, td, title, body, channel="WEB", kind="BAI_SUA", qc=None, **kw):  # noqa: F811
    item = content.create_item(db, owner, td.id, title, channel=channel)
    item.body, item.ai_status, item.qc, item.status = body, None, qc or {}, "DRAFT"
    for k, v in kw.items():
        setattr(item, k, v)
    db.commit()
    t = _ready(db, td, kind, f"content:{item.id}", 30, NOW) if kind else None
    return item, t


def test_tran_moi_ngay_bai_moi_va_facebook_2():
    assert team.DAILY_CAP["BAI_MOI"] == 2 and team.DAILY_CAP["BAI_MXH"] == 2


def test_phieu_tay_cua_bai_ke_hoach_one_la_viec_one(db, owner, td):  # noqa: F811
    one, t1 = _item(db, owner, td, "Giới thiệu HP 4103fdw", "Bài.", kind="BAI_MOI", one_plan_id="e6ee7f4b")
    tay, t2 = _item(db, owner, td, "Bài tự viết", "Bài.", kind="BAI_MOI")
    t1.data = {"nguon": "tay"}
    db.commit()
    assert team.from_one(t1) and not team.from_one(t2)


def test_gia_ban_khong_kem_so_khong_phai_gia():
    tr = autopublish_policy.text_reason
    assert tr("Hỏi giá bán hiện tại trước khi mua.") == ""
    assert tr("Gọi để xác nhận giá bán, quà tặng.") == ""
    assert tr("Giá bán: 680.000đ") == "có giá tiền"
    assert tr("Giá chỉ 250k") == "có giá tiền"
    assert tr("giá từ 300") == "có giá tiền"


def test_tu_bo_cho_trong_dien_gia(db, owner, td):  # noqa: F811
    item, _ = _item(db, owner, td, "Hộp mực HP 78A", "| Mã | Giá |\n|---|---|\n| HP 78A | [điền giá] |")
    assert stuck_fix.reasons(db, item) == ["DIEN_GIA"]
    assert stuck_fix.run(db, owner) == [item.id]
    [job] = content.ai_take_jobs(db, "codex")
    assert "Bỏ mọi chỗ trống [điền giá]" in job["lenh"] and "KHÔNG tự đoán" in job["lenh"]


def test_bai_google_dien_gia_va_zalo_co_gia_tu_sua(db, owner, td):  # noqa: F811
    gg, _ = _item(db, owner, td, "Bảo mật thông tin", "Thành Đức giữ kín thông tin. Giá: [điền giá] đ", channel="GOOGLE",
                  kind="BAI_MXH")
    zl, _ = _item(db, owner, td, "Nạp mực tận nơi", "Nạp mực chỉ 80.000đ, có mặt trong ngày.", channel="ZALO",
                  kind="BAI_MXH")
    fb, _ = _item(db, owner, td, "Nạp mực tận nơi", "Nạp mực chỉ 80.000đ.", channel="FACEBOOK", kind="BAI_MXH")
    assert stuck_fix.reasons(db, gg) == ["DIEN_GIA"]
    assert stuck_fix.reasons(db, zl) == ["GIA_ZALO"]
    assert stuck_fix.reasons(db, fb) == []          # Facebook có giá thật: vẫn chờ anh duyệt
    assert set(stuck_fix.run(db, owner)) == {gg.id, zl.id}


def test_het_luot_soat_cheo_van_tu_bo_cau_bao_hanh(db, owner, td):  # noqa: F811
    old = {"n": 3, "ly_do": ["SOAT_CHEO"], "het": True, "dang": False}
    item, _ = _item(db, owner, td, "Máy in cũ quận 6", "Hỏi rõ hộp mực, bảo hành trước khi chốt.",
                    qc={"status": "DAT", "score": 90, "tu_go": old})
    assert stuck_fix.tries(old, "SOAT_CHEO") == 3 and stuck_fix.tries(old, "BAO_HANH") == 0
    assert stuck_fix.run(db, owner) == [item.id]
    db.refresh(item)
    st = item.qc["tu_go"]
    assert st["ly_do"] == ["BAO_HANH"] and st["luot"] == {"SOAT_CHEO": 3, "BAO_HANH": 1} and st["het"] is False


def test_anh_huy_tu_sua_thi_khong_gui_lai(db, owner, td):  # noqa: F811
    item, _ = _item(db, owner, td, "Máy in cũ", "Có bảo hành.", qc={"tu_go": {"n": 99, "het": True, "luot": {}}})
    assert stuck_fix.run(db, owner) == []


def test_bai_san_pham_khong_neu_thong_so_khong_bi_chan_vi_web_it_thong_so(db, owner, td):  # noqa: F811
    from app.spec_verify import problems
    db.add(WebItem(client_id=td.id, kind="product", wp_id=11999, title="Mực HP W2110A", slug="w2110a",
                   link="https://thanhduc.vn/w2110a", specs=[["Đen", "Màu"]]))
    db.commit()
    plain, _ = _item(db, owner, td, "Mực HP W2110A chính hãng", "Mực in đều, giao trong ngày ở Bình Tân.",
                     channel="FACEBOOK", kind=None, product_ref="product:11999", product_data={"name": "Mực HP W2110A"})
    nums, _ = _item(db, owner, td, "Mực HP W2110A", "In được 1.350 trang.", channel="FACEBOOK", kind=None,
                    product_ref="product:11999", product_data={"name": "Mực HP W2110A"})
    assert problems(db, plain) == []
    assert "cần từ" in problems(db, nums)[0]
