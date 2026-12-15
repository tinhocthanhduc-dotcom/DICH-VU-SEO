"""Đợt 2 dễ dùng: lỗi web nói nguyên nhân + cách xử lý, bài nhớ lần đăng lỗi, Lịch báo sớm thiết lập còn thiếu."""
import httpx
import pytest

from app import content, overview
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.web_publish import WordPress, explain_web_error
from tests.test_duyet_va_dang import _draft


@pytest.fixture(autouse=True)
def _bo_qua_quy_tac_anh(monkeypatch):
    """Test này xét luồng duyệt / đăng, không xét ảnh: bỏ qua quy tắc "bài đăng phải có ảnh sát nội dung" (15/12/2026,
    có test riêng ở test_anh_sat_noi_dung.py)."""
    monkeypatch.setattr("app.post_image.require", lambda *a, **k: None)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def noi_bo(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    content.save_connection(db, owner, c.id, "https://thanhduc.vn", "admin", "abcd efgh ijkl")
    return c


def _http(status, body=None, text=""):
    def handler(req):
        if body is not None:
            return httpx.Response(status, json=body)
        return httpx.Response(status, text=text)
    return httpx.Client(transport=httpx.MockTransport(handler))


def _err(http) -> str:
    with pytest.raises(BusinessError) as e:
        WordPress("https://a.vn", "u", "p", client=http).whoami()
    return e.value.message


def test_cac_loi_thuong_gap_noi_ro_cach_xu_ly():
    m = _err(_http(401, {"code": "incorrect_password", "message": "Sai"}))
    assert "mật khẩu ứng dụng" in m and "Kết nối web" in m and "lỗi 401" in m
    assert "không đủ quyền" in _err(_http(403, {"code": "rest_cannot_create", "message": "x"}))
    assert "tường lửa" in _err(_http(403, text="<html>Blocked</html>"))
    assert "REST API" in _err(_http(404, {"code": "rest_no_route", "message": "x"}))
    assert "thử lại sau vài phút" in _err(_http(502, text="Bad gateway"))
    assert "trang thường" in _err(_http(200, text="<html>trang chủ</html>"))
    assert explain_web_error(418, "", "").startswith("Web không nhận yêu cầu.")


def test_khong_vao_duoc_web():
    def handler(req):
        raise httpx.ConnectError("refused")
    m = _err(httpx.Client(transport=httpx.MockTransport(handler)))
    assert "Không vào được web" in m and "Chi tiết" in m


def test_dang_loi_duoc_ghi_lai_va_hien_vi_sao(db, owner, noi_bo):
    item = _draft(db, owner, noi_bo)
    with pytest.raises(BusinessError):
        content.approve_and_publish(db, owner, item.id, http=_http(401, {"code": "incorrect_password", "message": "x"}))
    db.expire_all()
    item = content.get_item(db, owner, item.id)
    item.client.web_sync_error = ""  # chỉ xét lỗi lúc bấm đăng
    assert item.status == "APPROVED"           # đã duyệt, chỉ chưa lên web
    assert item.events[0].action == content.PUBLISH_FAILED
    why = content.publish_blockers(db, item)
    assert len(why) == 1 and "mật khẩu ứng dụng" in why[0][0] and why[0][1].endswith("/ket-noi")


def test_chua_ket_noi_web_bao_truoc(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm", status="ACTIVE", package="NOI_BO"))
    item = _draft(db, owner, c)
    why = content.publish_blockers(db, item)
    assert why and "chưa có kết nối web" in why[0][0]


def test_lich_bao_som_thieu_ho_so_va_tu_khoa(db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm", status="ACTIVE", package="SEO_DIA_PHUONG"))
    c.weekly_posts = 3
    db.commit()
    texts = " ".join(t for t, _, _ in overview.warnings(db, c))
    assert "Máy tự viết đang bật" in texts and "chưa có từ khóa Đã chọn" in texts and "Kết nối web" in texts


def test_trang_bai_va_lich_hien_canh_bao(browser, db, owner):
    c = create_client(db, owner, ClientInput(name="Tiệm", status="ACTIVE", package="NOI_BO"))
    item = _draft(db, owner, c)
    browser.login("tuan")
    assert "Vì sao chưa lên web được" in browser.get(f"/bai/{item.id}").text
    assert "Nên sửa trước khi thêm bài" in browser.get(f"/khach-hang/{c.id}/lich").text
