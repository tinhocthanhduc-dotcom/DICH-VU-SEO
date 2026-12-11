"""Kênh Email Brevo: kết nối, danh bạ đồng ý / từ chối, lấy email từ app quản lý, thư soạn → Chủ duyệt → gửi, số mở/bấm."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app import email_brevo as eb
from app.clients import ClientInput, create_client
from app.config import get_settings
from app.errors import BusinessError
from app.models import EmailCampaign, EmailContact, OutboxEvent

KEY = "xkeysib-" + "a" * 40
DAY = datetime(2026, 12, 11, 3, 0, tzinfo=timezone.utc)      # 10:00 giờ VN
NIGHT = datetime(2026, 12, 11, 15, 0, tzinfo=timezone.utc)   # 22:00 giờ VN


class FakeBrevo:
    def __init__(self, domain_ok=True, sender_ok=True, status=None):
        self.calls, self.domain_ok, self.sender_ok, self.status = [], domain_ok, sender_ok, status
        self.blacklisted = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path.removeprefix("/v3")
        body = json.loads(req.content) if req.content else None
        self.calls.append((req.method, path, body, dict(req.url.params)))
        assert req.headers["api-key"] == KEY
        if self.status:
            return httpx.Response(self.status[0], json=self.status[1])
        if path == "/account":
            return httpx.Response(200, json={"email": "info@thanhduc.vn",
                                             "plan": [{"type": "free", "credits": 300, "creditsType": "sendLimit"}]})
        if path == "/senders":
            return httpx.Response(200, json={"senders": [{"email": "info@thanhduc.vn", "active": self.sender_ok}]})
        if path == "/senders/domains":
            return httpx.Response(200, json={"domains": [{"domain_name": "thanhduc.vn", "authenticated": self.domain_ok}]})
        if path == "/contacts/folders":
            return httpx.Response(201, json={"id": 7})
        if path == "/webhooks":
            return httpx.Response(201, json={"id": 9})
        if path == "/contacts/lists":
            return httpx.Response(201, json={"id": 33})
        if path == "/contacts" and req.method == "POST":
            return httpx.Response(201, json={"id": 1})
        if path == "/contacts" and req.method == "GET":
            return httpx.Response(200, json={"contacts": [{"email": e, "emailBlacklisted": True,
                                                           "modifiedAt": "2026-12-11T10:00:00.000+07:00"}
                                                          for e in self.blacklisted], "count": len(self.blacklisted)})
        if path == "/emailCampaigns":
            return httpx.Response(201, json={"id": 501})
        if path.endswith("/sendNow"):
            return httpx.Response(204)
        if path == "/emailCampaigns/501":
            return httpx.Response(200, json={"status": "sent", "statistics": {"globalStats": {
                "sent": 2, "delivered": 2, "uniqueViews": 1, "uniqueClicks": 1, "unsubscriptions": 0}}})
        if path == "/smtp/email":
            return httpx.Response(201, json={"messageId": "<x>"})
        return httpx.Response(404, json={"code": "not_found", "message": path})

    def paths(self, method=None):
        return [p for m, p, _, _ in self.calls if method in (None, m)]


@pytest.fixture
def fake(monkeypatch):
    f = FakeBrevo()
    real = eb.Api

    class Api(real):
        def __init__(self, key, http=None):
            super().__init__(key, httpx.Client(transport=httpx.MockTransport(f)))

    monkeypatch.setattr(eb, "Api", Api)
    return f


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    return create_client(db, owner, ClientInput(name="Tin Học Thành Đức", status="ACTIVE", package="NOI_BO",
                                                 weekly_posts="0", phone="0900 000 000", address="58 Mã Lò, Bình Tân",
                                                 website="https://thanhduc.vn", email="info@thanhduc.vn"))


def _connect(db, owner, td):
    return eb.save_connection(db, owner, td.id, {"api_key": KEY, "sender_name": "Tin Học Thành Đức",
                                                 "sender_email": "info@thanhduc.vn"})


def _contacts(db, owner, td, n=2, agree=True):
    out = []
    for i in range(n):
        c = eb.add_contact(db, owner, td.id, {"email": f"Khach{i}@Example.com", "name": f"Khách {i}",
                                              "consent_way": "GOI" if agree else ""})
        out.append(c)
    return out


def test_ket_noi_kiem_ten_mien_nguoi_gui(db, owner, td, fake, make_user):
    with pytest.raises(BusinessError):
        eb.save_connection(db, owner, td.id, {"api_key": "xsmtpsib-abc", "sender_email": "info@thanhduc.vn"})
    staff = make_user("nhanvien", "editor")
    with pytest.raises(BusinessError):
        eb.save_connection(db, staff, td.id, {"api_key": KEY, "sender_email": "info@thanhduc.vn"})
    fake.domain_ok = False
    conn = _connect(db, owner, td)
    assert conn.status == "THIEU" and "chưa xác thực" in conn.error and KEY not in conn.api_key_enc
    assert conn.folder_id == 7 and conn.plan.startswith("free")
    fake.domain_ok = True
    conn = eb.check_now(db, owner, td.id)
    assert conn.status == "SAN_SANG" and eb.ready(conn) and conn.error == ""
    assert fake.paths("POST").count("/contacts/folders") == 1  # thư mục chỉ tạo một lần


def test_loi_ip_la_va_khoa_sai(db, owner, td, fake):
    fake.status = (401, {"code": "unauthorized", "message": "We have detected you are using an unrecognised IP address 1.2.3.4"})
    conn = _connect(db, owner, td)
    assert conn.status == "LOI" and "IP" in conn.error
    fake.status = (401, {"code": "unauthorized", "message": "Key not found"})
    conn = eb.check_now(db, owner, td.id)
    assert "Khóa API Brevo sai" in conn.error


def test_dong_y_tu_choi_va_chan_dong_y_lai(db, owner, td, make_user):
    staff = make_user("nhanvien", "editor")
    from app.clients import assign_member
    assign_member(db, owner, td.id, staff.id, True)
    [c] = _contacts(db, owner, td, 1, agree=False)
    assert c.email == "khach0@example.com" and c.consent == "CHUA_HOI"
    with pytest.raises(BusinessError):  # đồng ý phải ghi cách hỏi
        eb.set_consent(db, staff, td.id, c.id, "DONG_Y")
    c = eb.set_consent(db, staff, td.id, c.id, "DONG_Y", "ZALO", "khách nhắn ok")
    assert c.consent == "DONG_Y" and c.consent_by == staff.full_name and c.consent_way == "ZALO"
    with pytest.raises(BusinessError):  # trùng email
        eb.add_contact(db, owner, td.id, {"email": "KHACH0@example.com"})
    eb.opt_out(db, td.id, "khach0@example.com", "unsubscribe")
    db.commit()
    with pytest.raises(BusinessError) as e:
        eb.set_consent(db, owner, td.id, c.id, "DONG_Y", "GOI")
    assert e.value.code == "OPTED_OUT"


def test_lay_email_tu_app_quan_ly(db, owner, td, monkeypatch):
    monkeypatch.setattr(get_settings(), "erp_email_api_key", "tdai_email")
    monkeypatch.setattr(get_settings(), "erp_client_code", td.code)
    pages = [{"as_of": "2026-12-11T10:00:00+07:00", "next_cursor": None, "items": [
        {"code": "KTD-1", "kind": "CONG_TY", "name": "Công ty A", "email": "KeToan@A.vn; giamdoc@a.vn", "active": True},
        {"code": "KTD-2", "kind": "CA_NHAN", "name": "Chị B", "email": "sai-dinh-dang", "active": True},
        {"code": "KTD-3", "kind": "CA_NHAN", "name": "Anh C", "email": "c@gmail.com", "active": True}]}]
    seen = []

    def erp(req):
        seen.append(dict(req.url.params))
        assert req.headers["authorization"] == "Bearer tdai_email" and req.url.path == "/marketing/v1/email-contacts"
        return httpx.Response(200, json=pages.pop(0))

    http = httpx.Client(base_url="http://api:8000", transport=httpx.MockTransport(erp))
    eb.add_contact(db, owner, td.id, {"email": "c@gmail.com", "consent_way": "QUAY"})  # đã thêm tay + đồng ý
    r = eb.sync_erp(db, http)
    assert r == {"moi": 1, "sua": 0, "gan": 1}
    rows = {c.email: c for c in db.scalars(select(EmailContact).where(EmailContact.client_id == td.id))}
    assert rows["ketoan@a.vn"].consent == "CHUA_HOI" and rows["ketoan@a.vn"].ext_code == "KTD-1"
    assert rows["c@gmail.com"].consent == "DONG_Y" and rows["c@gmail.com"].source == "ERP"  # giữ đồng ý
    # Lần sau: lấy theo mốc; KTD-1 đổi email → địa chỉ cũ ngừng, địa chỉ mới Chưa hỏi; KTD-3 ngừng dùng
    eb.set_consent(db, owner, td.id, rows["ketoan@a.vn"].id, "DONG_Y", "GOI")
    pages.append({"as_of": "2026-12-11T11:00:00+07:00", "next_cursor": None, "items": [
        {"code": "KTD-1", "kind": "CONG_TY", "name": "Công ty A", "email": "moi@a.vn", "active": True},
        {"code": "KTD-3", "kind": "CA_NHAN", "name": "Anh C", "email": "c@gmail.com", "active": False}]})
    eb.sync_erp(db, http)
    assert seen[1]["changed_since"].startswith("2026-12-11T09:55")
    db.expire_all()
    rows = {c.email: c for c in db.scalars(select(EmailContact).where(EmailContact.client_id == td.id))}
    assert rows["ketoan@a.vn"].active is False and rows["moi@a.vn"].consent == "CHUA_HOI"
    assert rows["c@gmail.com"].active is False
    assert [c.email for c in eb.recipients(db, td.id)] == []


def test_thu_soan_duyet_gui_trong_gio(db, owner, td, fake, make_user):
    _connect(db, owner, td)
    people = _contacts(db, owner, td, 2)
    eb.add_contact(db, owner, td.id, {"email": "chua@hoi.vn"})  # chưa hỏi: không nhận
    staff = make_user("nhanvien", "editor")
    from app.clients import assign_member
    assign_member(db, owner, td.id, staff.id, True)
    c = eb.save_campaign(db, staff, td.id, None, {"title": "Nhắc nạp mực", "subject": "[QC] Nạp mực tận nơi",
                                                   "body_md": "Chào anh/chị,\n\n**Nạp mực** tại Bình Tân.",
                                                   "button_text": "Xem", "button_url": "https://thanhduc.vn/nap-muc"})
    assert c.subject == "Nạp mực tận nơi"  # bỏ [QC] người gõ, app tự thêm khi gửi
    eb.submit(db, staff, td.id, c.id)
    assert db.scalar(select(OutboxEvent).where(OutboxEvent.topic == "EMAIL")) is not None
    with pytest.raises(BusinessError):  # nhân viên không duyệt được
        eb.approve_and_send(db, staff, td.id, c.id, now=DAY)
    c = eb.approve_and_send(db, owner, td.id, c.id, now=DAY)
    assert c.status == "DA_GUI" and c.recipients == 2 and c.brevo_campaign_id == 501 and c.approved_by
    added = [b["email"] for m, p, b, _ in fake.calls if p == "/contacts" and m == "POST"]
    assert sorted(added) == ["khach0@example.com", "khach1@example.com"]
    body = next(b for m, p, b, _ in fake.calls if p == "/emailCampaigns")
    assert body["subject"] == "[QC] Nạp mực tận nơi" and body["recipients"] == {"listIds": [33]}
    assert "{{ unsubscribe }}" in body["htmlContent"] and "58 Mã Lò" in body["htmlContent"]
    assert "0900 000 000" in body["htmlContent"] and "scheduledAt" not in body
    assert "/emailCampaigns/501/sendNow" in fake.paths("POST")
    # 24 giờ sau mới gửi thư tiếp cho cùng người
    assert eb.recipients(db, td.id, DAY + timedelta(hours=2)) == []
    assert len(eb.recipients(db, td.id, DAY + timedelta(hours=25))) == 2
    # Số mở/bấm
    eb.hourly(db)
    db.refresh(c)
    assert c.stats["uniqueViews"] == 1 and eb.rates(c) == {"mo": 50.0, "bam": 50.0}
    assert people


def test_ngoai_gio_hen_8h_va_tran_ngay(db, owner, td, fake):
    conn = _connect(db, owner, td)
    _contacts(db, owner, td, 3)
    c = eb.save_campaign(db, owner, td.id, None, {"subject": "Ưu đãi", "body_md": "Nội dung"})
    eb.submit(db, owner, td.id, c.id)
    conn.daily_limit = 2
    db.commit()
    with pytest.raises(BusinessError) as e:
        eb.approve_and_send(db, owner, td.id, c.id, now=NIGHT)
    assert e.value.code == "OVER_LIMIT"
    conn.daily_limit = 300
    db.commit()
    c = eb.approve_and_send(db, owner, td.id, c.id, now=NIGHT)
    assert c.status == "DA_LEN_LICH" and c.scheduled_at.astimezone(eb.VN).strftime("%d/%m %H:%M") == "12/12 08:00"
    body = next(b for m, p, b, _ in fake.calls if p == "/emailCampaigns")
    assert body["scheduledAt"].startswith("2026-12-12T08:00:00+07:00")
    assert not any(p.endswith("/sendNow") for p in fake.paths("POST"))


def test_sua_thu_cho_duyet_ve_nhap_va_ban_thu(db, owner, td, fake, monkeypatch):
    _connect(db, owner, td)
    _contacts(db, owner, td, 1)
    c = eb.save_campaign(db, owner, td.id, None, {"subject": "A", "body_md": "B"})
    eb.submit(db, owner, td.id, c.id)
    c = eb.save_campaign(db, owner, td.id, c.id, {"subject": "A2", "body_md": "B"})
    assert c.status == "NHAP"
    eb.submit(db, owner, td.id, c.id)
    monkeypatch.setattr(get_settings(), "env", "staging")
    with pytest.raises(BusinessError) as e:
        eb.approve_and_send(db, owner, td.id, c.id, now=DAY)
    assert e.value.code == "STAGING"


def test_webhook_tu_choi_gui_xac_nhan(db, owner, td, fake, browser):
    conn = _connect(db, owner, td)
    _contacts(db, owner, td, 2)
    r = browser.post("/email/brevo/sai-ma-bi-mat-dai-hon-hai-muoi", json={"event": "unsubscribe", "email": "khach0@example.com"})
    assert r.status_code == 404
    r = browser.post(f"/email/brevo/{conn.webhook_secret}", json={
        "event": "unsubscribe", "email": "Khach0@example.com", "date_event": "2026-12-11 10:05:00"})
    assert r.status_code == 200 and r.json()["n"] == 1
    db.expire_all()
    c0 = db.scalar(select(EmailContact).where(EmailContact.email == "khach0@example.com"))
    assert c0.consent == "HUY_NHAN" and c0.confirm_sent_at is not None
    mail = next(b for m, p, b, _ in fake.calls if p == "/smtp/email")
    assert mail["to"] == [{"email": "khach0@example.com"}] and "ngừng gửi" in mail["htmlContent"]
    assert "[QC]" not in mail["subject"]
    browser.post(f"/email/brevo/{conn.webhook_secret}", json={"event": "hard_bounce", "email": "khach1@example.com"})
    db.expire_all()
    assert db.scalar(select(EmailContact).where(EmailContact.email == "khach1@example.com")).consent == "LOI"
    assert eb.recipients(db, td.id) == []


def test_doi_chieu_danh_sach_chan_moi_gio(db, owner, td, fake):
    _connect(db, owner, td)
    _contacts(db, owner, td, 2)
    fake.blacklisted = ["khach1@example.com"]
    out = eb.hourly(db)
    assert out["chan"] == 1 and out["xac_nhan"] == 1
    assert [c.email for c in eb.recipients(db, td.id)] == ["khach0@example.com"]


def test_trang_email(db, owner, td, fake, browser):
    browser.login("tuan")
    base = f"/khach-hang/{td.id}/email"
    r = browser.get(base)
    assert r.status_code == 200 and "Chưa nối Brevo" in r.text
    r = browser.submit(f"{base}/ket-noi", {"api_key": KEY, "sender_name": "TD", "sender_email": "info@thanhduc.vn",
                                           "daily_limit": "300"}, page=f"{base}/ket-noi")
    assert r.status_code == 303 and "s%E1%BA%B5n%20s%C3%A0ng" in r.headers["location"]
    r = browser.submit(f"{base}/danh-ba/them", {"email": "a@b.vn", "name": "A", "consent_way": "GOI"}, page=f"{base}/danh-ba")
    assert r.status_code == 303
    r = browser.get(f"{base}/danh-ba?tt=DONG_Y")
    assert "a@b.vn" in r.text and "Gọi điện" in r.text
    r = browser.submit(f"{base}/thu", {"title": "T", "subject": "Chào", "body_md": "Xin chào"}, page=f"{base}/thu/moi")
    assert r.status_code == 303
    cid = db.scalar(select(EmailCampaign.id))
    r = browser.get(f"{base}/thu/{cid}")
    assert "[QC] Chào" in r.text and "Gửi duyệt" in r.text and "Từ chối nhận thư" in r.text
    browser.submit(f"{base}/thu/{cid}/gui-duyet", {}, page=f"{base}/thu/{cid}")
    r = browser.submit(f"{base}/thu/{cid}/duyet-gui", {}, page=f"{base}/thu/{cid}")
    assert r.status_code == 303
    r = browser.get(base)
    assert "Đã" in r.text and "T</b>" in r.text
    r = browser.submit(f"{base}/thu", {"subject": "", "body_md": ""}, page=f"{base}/thu/moi")
    assert r.status_code == 303  # lưu nháp rỗng được; gửi duyệt mới bắt có nội dung
    cid2 = max(db.scalars(select(EmailCampaign.id)))
    r = browser.submit(f"{base}/thu/{cid2}/gui-duyet", {}, page=f"{base}/thu/{cid2}")
    assert r.status_code == 400 and "tiêu đề và nội dung" in r.text
