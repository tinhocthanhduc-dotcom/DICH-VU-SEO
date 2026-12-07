"""AI tự duyệt thông số có kiểm chứng: bài sản phẩm chỉ tự đăng khi mọi số + đơn vị khớp trang sản phẩm trên web;
giá / bảo hành vẫn duyệt tay; lệch thì báo rõ số nào."""
from datetime import datetime, timedelta, timezone

import pytest

from app import autopublish_policy as ap, content, n8n_api, spec_verify, team
from app.models import ContentEvent, TeamTask, WebItem
from app.product_post import snapshot
from tests.test_doi_ai_dot_2 import MON, no_network, owner, td  # noqa: F401

NOW = datetime(2026, 11, 20, 1, 0, tzinfo=timezone.utc)
SPECS = [["HP Laser 108w", "Model"], ["20 trang/phút", "Tốc độ in"], ["1200 x 1200 dpi", "Độ phân giải"],
         ["150 tờ", "Khay giấy"], ["Wifi, USB 2.0", "Kết nối"]]
BODY = ("Máy in HP Laser 108w in 20 trang/phút, độ phân giải 1.200 dpi, khay chứa 150 tờ, có Wifi.\n\n"
        "Xem sản phẩm: https://thanhduc.vn/san-pham/may-in-laser-108w")


@pytest.fixture
def web(db, td):  # noqa: F811
    w = WebItem(client_id=td.id, kind="product", wp_id=5, title="Máy in HP Laser 108w", link="https://thanhduc.vn/san-pham/may-in-laser-108w",
                specs=SPECS)
    db.add(w)
    db.commit()
    return w


def _post(db, owner, td, w, body=BODY, specs=None):  # noqa: F811
    item = content.create_item(db, owner, td.id, "Máy in HP Laser 108w in nhanh 20 trang/phút")
    item.body, item.ai_status, item.status = body, None, "DRAFT"
    item.product_ref, item.product_data, item.purpose = "product:5", snapshot(w), "QUANG_BA"
    item.target_url = w.link
    item.specs = specs if specs is not None else [["20 trang/phút", "Tốc độ in"], ["150 tờ", "Sức chứa giấy"]]
    db.commit()
    return item


def test_khop_web_thi_qua(db, owner, td, web):  # noqa: F811
    item = _post(db, owner, td, web)
    assert spec_verify.problems(db, item) == []
    assert ap.never_reason(db, f"content:{item.id}") == ""


def test_lech_so_thi_bao_ro(db, owner, td, web):  # noqa: F811
    item = _post(db, owner, td, web, body=BODY.replace("20 trang", "30 trang"))
    why = ap.never_reason(db, f"content:{item.id}")
    assert why.startswith("thông số chưa khớp") and "30 trang" in why


def test_gia_bao_hanh_van_duyet_tay(db, owner, td, web):  # noqa: F811
    item = _post(db, owner, td, web, body=BODY + "\n\nGiá chỉ 2.990.000đ.")
    assert ap.never_reason(db, f"content:{item.id}") == "có giá tiền"
    item.body = BODY + "\n\nBảo hành 12 tháng."
    assert ap.never_reason(db, f"content:{item.id}") == "có nội dung bảo hành"


def test_web_doi_hoac_it_thong_so(db, owner, td, web):  # noqa: F811
    item = _post(db, owner, td, web)
    web.specs = SPECS[:1] + [["18 trang/phút", "Tốc độ in"]] + SPECS[2:]
    db.commit()
    assert spec_verify.problems(db, item) == ["thông số trên web đã đổi sau khi tạo bài"]
    web.specs = SPECS[:2]
    item.product_data = snapshot(web)
    db.commit()
    assert "chỉ có 2 thông số" in spec_verify.problems(db, item)[0]


def test_tu_dang_tu_danh_dau_da_kiem_va_bao_so_lech(db, owner, td, web, monkeypatch):  # noqa: F811
    ap.save(db, None, td, True, 24, 24, 75)
    db.commit()
    ok = _post(db, owner, td, web)
    bad = _post(db, owner, td, web, body=BODY.replace("150 tờ", "250 tờ"))
    t_ok, t_bad = (TeamTask(client_id=td.id, week_start=MON, role="SEO", kind="BAI_SUA", ref=f"content:{i.id}",
                            title=i.title, status="CHO_DUYET", ready_at=NOW - timedelta(hours=30)) for i in (ok, bad))
    db.add_all([t_ok, t_bad])
    db.commit()
    seen = []
    monkeypatch.setattr("app.content.approve_and_publish", lambda s, u, i, http=None, **kw: seen.append(i))
    r = team.autopublish(db, owner, NOW)
    assert [x.id for x, _ in r.upcoming] == [t_ok.id] and [x.id for x, _ in r.spec_blocked] == [t_bad.id]
    assert "250 tờ" in "\n".join(n8n_api._auto_lines("https://app", r))
    assert team.autopublish(db, owner, NOW + timedelta(hours=1)).spec_blocked == []   # báo một lần
    r = team.autopublish(db, owner, NOW + timedelta(hours=8))
    assert [x.id for x in r.published] == [t_ok.id] and seen == [ok.id]
    db.expire_all()
    item = db.get(type(ok), ok.id)
    assert item.specs_checked is True
    assert db.query(ContentEvent).filter(ContentEvent.action.like("Đã kiểm thông số (AI%")).count() == 1


def test_bai_sua_diem_thap_khong_bi_coi_la_bai_san_pham(db, owner, td):  # noqa: F811
    """07/12/2026: bài sửa điểm SEO thấp (purpose SUA_DIEM_THAP) bị chặn nhầm "bài giới thiệu sản phẩm"."""
    item = content.create_item(db, owner, td.id, "Cách chia sẻ máy in qua mạng LAN")
    item.body, item.purpose = "Mở Control Panel, chọn Devices and Printers rồi bật Sharing.", "SUA_DIEM_THAP"
    db.commit()
    assert ap.never_reason(db, f"content:{item.id}") == ""
    item.purpose = "QUANG_BA"
    db.commit()
    assert ap.never_reason(db, f"content:{item.id}") == "bài giới thiệu sản phẩm (có thông số / giá)"
