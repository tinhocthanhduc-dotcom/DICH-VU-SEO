"""Phạm vi bán hàng (26/12/2026): bán sản phẩm toàn quốc, thợ tận nơi chỉ ở TP.HCM. Máy trả lời khách lấy phạm vi từ Hồ sơ
thương hiệu, không ghi cứng; mẫu bán sản phẩm không nói như chỉ bán ở TP.HCM, mẫu dịch vụ giữ nguyên khu vực."""
import pytest

from app import campaign_templates as tpl
from app import content, facebook_comments as fc, facebook_messages as fm
from app import video_thanh_pham as vtp
from app.clients import ClientInput, create_client, reply_scope, save_brand
from app.models import ContentItem, FacebookComment, FacebookMessage, ShortVideo

GIOI_THIEU = "Bán máy in, mực in cho khách trên toàn quốc. Dịch vụ tận nơi chỉ làm ở nội thành TP.HCM."


@pytest.fixture
def kh(db, make_user):
    return create_client(db, make_user("tuan", "owner"), ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO",
                                                                     weekly_posts="1"))


def _brand(db, kh, **kw):
    from app.models import User
    save_brand(db, db.query(User).filter_by(username="tuan").one(), kh.id, kw)
    db.refresh(kh)
    return kh


def _lenh(kh):
    m = FacebookMessage(client=kh, message="Đà Nẵng có giao không?", history="")
    c = FacebookComment(client=kh, message="Đà Nẵng có giao không?", post_text="")
    return fm.prompt(m), fc.prompt(c)


def test_tin_nhan_va_binh_luan_biet_pham_vi_tu_ho_so(db, kh):
    _brand(db, kh, description=GIOI_THIEU, areas="Bình Tân, Quận 10", services="Sửa máy in\nMực in")
    for p in _lenh(kh):
        assert GIOI_THIEU in p and "Khu vực phục vụ: Bình Tân, Quận 10" in p and "Sửa máy in Mực in" in p
        assert "nhân viên sẽ báo cụ thể" in p and "chưa có thợ tới đó" in p
        assert "chỉ khi khách ở nơi thợ có tới" in p


def test_pham_vi_khong_ghi_cung_theo_khach(db, kh):
    assert reply_scope(kh) == []  # chưa có hồ sơ
    for p in _lenh(kh):
        assert "Hồ sơ cửa hàng" not in p and '"loai"' in p
    _brand(db, kh, description="Tiệm bánh ở Cần Thơ, chỉ bán tại quận Ninh Kiều.")
    scope = "\n".join(reply_scope(kh))
    assert "Ninh Kiều" in scope and "toàn quốc" not in scope and "TP.HCM" not in scope


@pytest.mark.parametrize("key", ["DAY_MA_HOP_MUC", "DAY_MA_SAN_PHAM"])
def test_mau_ban_san_pham_khong_bi_ep_chi_tphcm(key):
    t = tpl.TEMPLATES[key]
    assert "toàn quốc" in t["message"] and "toàn quốc" in t["landing"]["tieu_de"]
    assert len(t["landing"]["tieu_de"].replace("{sp}", "x" * 80)) <= 120  # tên sản phẩm dài nhất vẫn không bị cắt mất TP.HCM
    assert any("Ở tỉnh" in x["hoi"] and "toàn quốc" in x["dap"] for x in t["landing"]["hoi_dap"])
    for text in (t["message"], t["landing"]["mo_ta"], *t["landing"]["loi_ich"]):
        if "tận nơi" in text or "thợ" in text or "lắp đặt" in text:
            assert "TP.HCM" in text, text  # hứa giao / lắp tận nơi thì phải nói rõ ở đâu


@pytest.mark.parametrize("key", ["NAP_MUC_DINH_KY", "SUA_MAY_THEO_QUAN"])
def test_mau_dich_vu_van_giu_khu_vuc(key):
    t = tpl.TEMPLATES[key]
    assert "{kv}" in t["message"] and "{kv}" in t["landing"]["tieu_de"] and "toàn quốc" not in str(t)


def test_chu_dang_video_va_bai_viet_theo_ho_so(db, kh):
    _brand(db, kh, description=GIOI_THIEU)
    v = ShortVideo(client_id=kh.id, kind="THANH", title="Mực in Epson 003", channels=["REELS"], clips=[], plan={})
    db.add(v)
    db.flush()
    p = vtp.prompt(v, "a.jpg")
    assert f"Giới thiệu: {GIOI_THIEU}" in p and "không viết như thể chỉ bán ở TP.HCM" in p
    assert "nhắc TP.HCM hoặc quận một lần" in p  # video dịch vụ vẫn nhắc khu vực
    it = ContentItem(client_id=kh.id, title="Mua máy in", channel="WEB")
    db.add(it)
    db.flush()
    b = content.build_prompt(it)
    assert "doanh nghiệp địa phương" not in b and "theo đúng thông tin thương hiệu" in b and GIOI_THIEU in b
