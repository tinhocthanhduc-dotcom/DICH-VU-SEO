"""Tự gỡ bài kẹt (09/12/2026): Codex tự sửa bài không đạt soát chéo, bài có câu bảo hành, bài sản phẩm có thông số
web đã đổi; giới hạn số lượt; bài chủ đề bảo hành / có giá / anh đã Hoãn thì vẫn chờ anh."""
from datetime import date, datetime, timedelta, timezone

from app import content, stuck_fix
from app.models import Campaign, ContentItem, TeamTask, WebItem
from app.product_post import fingerprint, prompt_lines
from tests.test_doi_ai_dot_2 import _ready, no_network, owner, td  # noqa: F401

NOW = datetime.now(timezone.utc)
BODY_ANH = "## Lỗi 10.00.10\n\n![Máy in Canon 623cdw](thu-vien:5)\n\nThay hộp mực đúng mã.\n\n![Hộp mực HP](thu-vien:6)"


def _item(db, owner, td, title="Sửa bài HP M404dn", body=BODY_ANH, channel="WEB", kind="BAI_SUA", qc=None,  # noqa: F811
          **kw):
    item = content.create_item(db, owner, td.id, title, channel=channel)
    item.body, item.ai_status, item.qc, item.status = body, None, qc or {}, "DRAFT"
    for k, v in kw.items():
        setattr(item, k, v)
    db.commit()
    t = _ready(db, td, kind, f"content:{item.id}", 30, NOW) if kind else None
    return item, t


def _khong_dat(note="Ảnh thu-vien:5 có alt Canon 623cdw, không khớp bài HP."):
    return {"status": "KHONG_DAT", "tries": 1, "by": "claude", "notes": [note], "score": 94}


def test_soat_chea_khong_dat_tu_sua_bo_anh_sai_va_soat_lai(db, owner, td):  # noqa: F811
    item, _ = _item(db, owner, td, qc=_khong_dat())
    assert stuck_fix.run(db, owner) == [item.id]
    db.refresh(item)
    assert item.ai_status == "QUEUED" and item.qc["status"] == "VIET_LAI"
    assert item.qc["tu_go"]["n"] == 1 and item.qc["tu_go"]["bo_anh"] == [5]
    [job] = content.ai_take_jobs(db, "codex")
    assert "XÓA hẳn dòng ảnh" in job["lenh"] and "ĐÂY LÀ BẢN SỬA THEO GÓP Ý" in job["lenh"]
    # Máy viết vẫn để ảnh 5 và tự bỏ ảnh 6: app bỏ ảnh 5, ghi nhớ cả hai để không chèn lại
    content.ai_submit(db, item.id, "TIÊU ĐỀ: Máy in HP M404dn báo lỗi 10.00.10\nMÔ TẢ: x\nNỘI DUNG:\n"
                                   "## Lỗi\n\n![Máy in Canon](thu-vien:5)\n\n[ẢNH: hộp mực HP 58A]\n\nThay hộp mực.")
    db.refresh(item)
    assert "thu-vien:5" not in item.body
    assert item.qc["status"] == "CHO" and item.qc["tu_go"]["dang"] is False   # giao máy kia soát lại
    assert set(item.qc["tu_go"]["bo_anh"]) == {5, 6} and stuck_fix.banned(item) == {5, 6}


def test_toi_da_hai_luot_roi_cho_anh(db, owner, td):  # noqa: F811
    item, _ = _item(db, owner, td, qc=_khong_dat())
    for n in range(1, stuck_fix.MAX_TRIES + 1):
        assert stuck_fix.run(db, owner) == [item.id]
        db.refresh(item)
        item.ai_status = None
        item.qc = {**item.qc, "status": "KHONG_DAT", "tu_go": {**item.qc["tu_go"], "dang": False}}
        db.commit()
    assert stuck_fix.run(db, owner) == []
    db.refresh(item)
    assert item.ai_status is None and item.qc["tu_go"]["het"] is True
    assert stuck_fix.run(db, owner) == []   # không ghi lịch sử lặp lại mỗi giờ


def test_bai_facebook_bao_hanh_tu_bo_cau_bao_hanh(db, owner, td):  # noqa: F811
    item, _ = _item(db, owner, td, title="Mua bán máy in cũ", channel="FACEBOOK", kind="BAI_MXH",
                    body="📞 Thành Đức có máy in cũ bảo hành, phục vụ Bình Tân.")
    assert stuck_fix.reasons(db, item) == ["BAO_HANH"]
    assert stuck_fix.run(db, owner) == [item.id]
    [job] = content.ai_take_jobs(db, "codex")
    assert "BỎ HẾT mọi câu" in job["lenh"] and "BẢN ĐÃ VIẾT:" in job["lenh"] and "máy in cũ bảo hành" in job["lenh"]
    content.ai_submit(db, item.id, "TIÊU ĐỀ: Mua bán máy in cũ\nNỘI DUNG:\n📞 Thành Đức có máy in cũ, phục vụ Bình Tân.")
    db.refresh(item)
    assert stuck_fix.reasons(db, item) == [] and item.qc["tu_go"]["dang"] is False


def test_khong_tu_sua_khi_chu_de_bao_hanh_co_gia_hoan_hoac_khong_phai_doi_ai(db, owner, td):  # noqa: F811
    topic, _ = _item(db, owner, td, title="Chính sách bảo hành máy in cũ", channel="FACEBOOK", kind="BAI_MXH",
                     body="Bảo hành 6 tháng.")
    price, _ = _item(db, owner, td, title="Mực HP 12A", channel="FACEBOOK", kind="BAI_MXH",
                     body="Giá chỉ 250.000đ, bảo hành 3 tháng.")
    held, t = _item(db, owner, td, title="Mực HP 80A", channel="FACEBOOK", kind="BAI_MXH", body="Bảo hành chính hãng.")
    t.hold = True
    manual, _ = _item(db, owner, td, title="Mực HP 05A", channel="FACEBOOK", kind=None, body="Bảo hành chính hãng.")
    db.commit()
    assert stuck_fix.run(db, owner) == []
    for i in (topic, price, held, manual):
        db.refresh(i)
        assert i.ai_status is None


def test_cam_khong_dua_dong_bao_hanh_cho_may_viet():
    item = ContentItem(title="HP M401dne", channel="FACEBOOK", target_url="https://thanhduc.vn/sp",
                       product_data={"name": "HP M401dne"}, specs=[["06 tháng", "Bảo hành"], ["A4", "Khổ giấy"]])
    text = "\n".join(prompt_lines(item))
    assert "Khổ giấy: A4" in text and "06 tháng" not in text


def test_chien_dich_thong_so_web_doi_lay_so_moi_roi_viet_lai(db, owner, td, monkeypatch):  # noqa: F811
    w = WebItem(client_id=td.id, kind="product", wp_id=5081, title="Canon LBP 3900", slug="lbp-3900",
                link="https://thanhduc.vn/lbp-3900", specs=[["A3", "Khổ giấy"], ["600 dpi", "Độ phân giải"],
                                                             ["USB", "Kết nối"]])
    db.add(w)
    db.commit()
    old_fp = fingerprint(w)
    item, _ = _item(db, owner, td, title="Canon LBP 3900 dùng hộp mực nào?", channel="FACEBOOK", kind=None,
                    body="Canon LBP 3900 in A3, 600 dpi.", product_ref="product:5081",
                    product_data={"name": w.title, "fp": old_fp}, purpose="QUANG_BA")
    c = Campaign(client_id=td.id, code="C-TEST-1", name="LBP 3900", start_date=date.today(),
                 end_date=date.today() + timedelta(days=14), status="DANG_CHAY",
                 auto={"content_id": item.id, "post_done": True, "pending": False,
                       "ran_at": (NOW - timedelta(days=2)).isoformat()})
    db.add(c)
    w.specs = [["A3", "Khổ giấy"], ["1200 dpi", "Độ phân giải"], ["USB", "Kết nối"]]
    db.commit()
    monkeypatch.setattr("app.images.rerender_specs", lambda *a, **k: 0)
    assert stuck_fix.reasons(db, item) == ["WEB_DOI"]
    assert stuck_fix.run(db, owner) == [item.id]
    db.refresh(item)
    db.refresh(c)
    assert item.product_data["fp"] == fingerprint(w) and ["1200 dpi", "Độ phân giải"] in item.specs
    assert item.ai_status == "QUEUED" and c.auto["pending"] is True and c.auto["post_done"] is False
    [job] = content.ai_take_jobs(db, "codex")
    assert "Thông số sản phẩm trên web vừa đổi" in job["lenh"] and "1200 dpi" in job["lenh"]


def test_huy_luot_tu_sua_thi_khong_gui_lai(db, owner, td):  # noqa: F811
    item, _ = _item(db, owner, td, qc=_khong_dat())
    stuck_fix.run(db, owner)
    content.cancel_ai(db, owner, item.id)
    db.refresh(item)
    item.qc = {**item.qc, "status": "KHONG_DAT"}
    db.commit()
    assert stuck_fix.run(db, owner) == []
    assert db.query(TeamTask).count() == 1


def test_tu_chen_anh_thu_vien_bo_anh_sai_hang_sai_may():
    from app.inline_images import fits
    from app.models import MediaAsset
    ctx = "Máy in HP M404dn báo lỗi 10.00.10 màn hình báo lỗi hộp mực"
    body = "Máy dùng hộp mực HP 58A (CF258A)."
    assert not fits(ctx, MediaAsset(description="Màn hình máy in Brother MFC-L2701DW báo lỗi"), body)
    assert not fits(ctx, MediaAsset(description="Máy in HP M255dw"), body)          # cùng hãng, khác máy
    assert fits(ctx, MediaAsset(description="Hộp mực HP 58A chính hãng"), body)       # mã có trong bài
    assert fits(ctx, MediaAsset(description="Kỹ thuật viên kiểm tra máy in"), body)   # ảnh chung, không hãng/mã
    assert not fits("Lắp camera cho ngân hàng vị trí giám sát", MediaAsset(description="Máy in Canon LBP 2900"))


def test_phieu_dang_giao_van_tu_sua_va_ve_cho_duyet(db, owner, td):  # noqa: F811
    item, t = _item(db, owner, td, qc=_khong_dat())
    t.status = "GIAO"   # phiếu đứng ở "Đang viết lại" vì chưa ai mở trang
    db.commit()
    assert stuck_fix.run(db, owner) == [item.id]
    content.ai_take_jobs(db, "codex")
    content.ai_submit(db, item.id, "TIÊU ĐỀ: HP M404dn\nMÔ TẢ: x\nNỘI DUNG:\n## Lỗi\n\n[ẢNH: hộp mực HP 58A]\n\nThay mực.")
    db.refresh(item)
    assert "[ẢNH: hộp mực HP 58A]" in item.body       # bài tự sửa: không tự chèn ảnh Thư viện, để Codex vẽ
    item.qc = {**item.qc, "status": "DAT", "score": 95}
    db.commit()
    stuck_fix.run(db, owner)                           # lượt sau cập nhật phiếu: về Chờ duyệt, tính lại giờ chờ
    db.refresh(t)
    assert t.status == "CHO_DUYET" and t.ready_at > NOW


def test_viet_xong_truoc_luot_cap_nhat_phieu_van_tinh_lai_24h(db, owner, td):  # noqa: F811
    item, t = _item(db, owner, td, title="Mua bán máy in cũ", channel="FACEBOOK", kind="BAI_MXH",
                    body="Máy in cũ có bảo hành.")
    t.notified_at = NOW - timedelta(hours=2)
    db.commit()
    stuck_fix.run(db, owner)
    content.ai_take_jobs(db, "codex")
    content.ai_submit(db, item.id, "TIÊU ĐỀ: Mua bán máy in cũ\nNỘI DUNG:\nMáy in cũ tuyển chọn.")
    db.refresh(t)
    assert t.status == "CHO_DUYET" and t.ready_at < NOW   # phiếu chưa từng rời Chờ duyệt
    stuck_fix.run(db, owner)
    db.refresh(t)
    assert t.ready_at > NOW and t.notified_at is None      # bản mới: báo lại Zalo, chờ đủ 24 giờ


def test_so_lieu_khong_can_cu_thi_tu_bo(db, owner, td):  # noqa: F811
    item, _ = _item(db, owner, td, title="Hộp mực Canon 2900 nên mua mới hay nạp", channel="FACEBOOK", kind="BAI_MXH",
                    body="Hộp mực Canon 303 in khoảng 2.000 trang ở độ phủ 5%.")
    assert stuck_fix.reasons(db, item) == ["SO_LIEU"]
    assert stuck_fix.run(db, owner) == [item.id]
    [job] = content.ai_take_jobs(db, "codex")
    assert "BỎ các con số sau" in job["lenh"] and "2.000 trang" in job["lenh"]


def test_bai_sua_so_da_co_tren_web_khong_chan(db, owner, td):  # noqa: F811
    from app.autopublish_policy import never_reason
    item, _ = _item(db, owner, td, title="Mực Ricoh MP 3590", update_ref="post:9",
                    update_source="Chai mực Ricoh 1 kg dùng cho MP 4000.", body="Chai mực 1kg đổ được nhiều lần.")
    assert never_reason(db, f"content:{item.id}") == "" and stuck_fix.reasons(db, item) == []


def test_ma_kho_chua_ghi_sku_tu_ghep_theo_model(db, td):  # noqa: F811
    from app.auto_campaigns import link_web
    from app.models import Product
    w = WebItem(client_id=td.id, kind="product", wp_id=10381, title="Trống từ Brother cụm drum DR-B027", slug="dr-b027",
                link="https://thanhduc.vn/dr-b027", sku="")
    other = WebItem(client_id=td.id, kind="product", wp_id=10382, title="Hộp mực Brother TN-B027", slug="tn-b027",
                    link="https://thanhduc.vn/tn-b027", sku="")
    p = Product(client_id=td.id, source="ERP", ext_code="TD-0097", name="Cụm Drum Brother DR-B027 Chính hãng - CH",
                unit="cái", sale_price=1, stock_available=2)
    db.add_all([w, other, p])
    db.flush()
    # "b027" có ở cả trang drum lẫn trang hộp mực: không chắc thì không ghép
    assert link_web(db, p) is None
    other.title = "Hộp mực Brother TN-2385"
    db.flush()
    assert link_web(db, p).id == w.id and p.web_item_id == w.id
