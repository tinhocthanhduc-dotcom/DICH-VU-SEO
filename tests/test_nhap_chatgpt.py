"""Nhập bài từ cuộc chat ChatGPT: đọc link chia sẻ (kiểu cũ __NEXT_DATA__ và kiểu mới turbo-stream), ô dán dự phòng,
máy viết lọc kết luận cuối, gắn từ khóa + quét trùng theo tiêu đề máy đặt, vào Đội AI như bài mới."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import chat_import, content, team
from app.clients import ClientInput, create_client
from app.errors import BusinessError
from app.main import app
from app.models import ContentItem, Keyword, TeamTask

KEY = {"Authorization": "Bearer khoa-may-viet-bai-test"}
URL = "https://chatgpt.com/share/6788f6a0-0a3c-8008-8b6e-6a8a2a4b2f6c"
CHAT = [("user", "Máy in Brother HL-L2321D báo lỗi Drum, thay drum rồi vẫn báo. Sửa sao?"),
        ("assistant", "Có thể do chưa reset drum. Thử tắt mở máy."),
        ("user", "Tắt mở rồi vẫn báo."),
        ("assistant", "Kết luận: mở nắp trước, giữ nút Go 4 giây tới khi đèn Drum tắt rồi đóng nắp. "
                      "Nếu vẫn báo thì lau dây corona trên cụm drum.")]
LONG_TEXT = "\n\n".join(f"{chat_import.ROLES[r]}:\n{t}" for r, t in CHAT) * 3
AI = ("TIÊU ĐỀ: Cách reset drum máy in Brother khi thay xong vẫn báo lỗi\nMÔ TẢ: Mô tả ngắn\nNỘI DUNG:\n"
      "## Triệu chứng\nMáy báo lỗi Drum.\n## Cách xử lý\nGiữ nút Go 4 giây.")


def _msg(i, role, text):
    return {"id": f"n{i}", "message": {"id": f"m{i}", "author": {"role": role}, "create_time": 1000.0 + i,
                                       "content": {"content_type": "text", "parts": [text]}, "metadata": {}}}


def _data(with_image=False):
    conv = [_msg(0, "system", "ẩn")] + [_msg(i + 1, r, t) for i, (r, t) in enumerate(CHAT)]
    if with_image:  # ảnh ChatGPT vẽ nằm trong tin của công cụ vẽ
        conv.append({"id": "n9", "message": {"id": "m9", "author": {"role": "tool"}, "create_time": 2000.0, "metadata": {},
                     "content": {"content_type": "multimodal_text", "parts": [
                         {"content_type": "image_asset_pointer", "asset_pointer": "file-service://file-x",
                          "metadata": {"dalle": {"prompt": "Vị trí nút Go trên máy Brother"}}}]}}})
    return {"serverResponse": {"data": {"title": "Lỗi drum", "linear_conversation": conv}}}


def _flatten(value) -> list:
    """Mã hóa kiểu turbo-stream (mảng phẳng, khóa "_k", chuỗi dùng chung ô) để thử bộ giải."""
    arr: list = []
    strings: dict[str, int] = {}

    def enc(v):
        if isinstance(v, str):
            if v not in strings:
                strings[v] = len(arr)
                arr.append(v)
            return strings[v]
        i = len(arr)
        arr.append(None)
        if isinstance(v, dict):
            arr[i] = {f"_{enc(k)}": enc(x) for k, x in v.items()}
        elif isinstance(v, list):
            arr[i] = [enc(x) for x in v]
        else:
            arr[i] = v
        return i

    enc(value)
    return arr


def _page_turbo() -> str:
    stream = json.dumps(_flatten({"loaderData": {"routes/share.$shareId.($action)": _data()}}), ensure_ascii=False)
    half = len(stream) // 2  # ChatGPT gửi nhiều đoạn enqueue nối lại
    return ("<html><script>window.__reactRouterContext={};</script><script>"
            f"window.__reactRouterContext.streamController.enqueue({json.dumps(stream[:half])});</script><script>"
            f"window.__reactRouterContext.streamController.enqueue({json.dumps(stream[half:] + chr(10))});</script></html>")


def _page_next() -> str:
    data = {"props": {"pageProps": _data()}}
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data, ensure_ascii=False)}</script>'


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr("app.web_index.sync_if_stale", lambda *a, **k: None)


@pytest.fixture
def owner(make_user):
    return make_user("tuan", "owner")


@pytest.fixture
def td(db, owner):
    c = create_client(db, owner, ClientInput(name="Thành Đức", status="ACTIVE", package="NOI_BO"))
    c.team_on, c.auto_write = True, True
    db.add(Keyword(client_id=c.id, keyword="reset drum máy in brother", keyword_plain="reset drum may in brother",
                   status="NEW"))
    db.commit()
    return c


@pytest.mark.parametrize("page", [_page_turbo, _page_next])
def test_doc_trang_chia_se_ca_hai_kieu(page):
    msgs = chat_import.parse_share_html(page())
    assert msgs == CHAT  # bỏ tin hệ thống, đúng thứ tự


def test_link_phai_la_link_chia_se():
    assert chat_import.share_id(URL) == "6788f6a0-0a3c-8008-8b6e-6a8a2a4b2f6c"
    assert chat_import.share_id("https://chat.openai.com/share/6788f6a0-0a3c-8008-8b6e-6a8a2a4b2f6c?x=1")
    for bad in ("https://chatgpt.com/c/6788f6a0-0a3c-8008-8b6e-6a8a2a4b2f6c", "http://evil.com/share/123456789abcdef0",
                "https://chatgpt.com.evil.com/share/6788f6a0-0a3c-8008"):
        with pytest.raises(BusinessError):
            chat_import.share_id(bad)


def _http(status, body):
    return httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(status, text=body)))


def test_tai_link_duoc_va_bi_chan():
    text = chat_import.fetch_share(URL, _http(200, _page_turbo()))
    assert text.startswith("NGƯỜI HỎI:\nMáy in Brother") and "CHATGPT:\nKết luận" in text
    with pytest.raises(BusinessError) as e:
        chat_import.fetch_share(URL, _http(403, "<title>Just a moment...</title>"))
    assert "Dán toàn văn cuộc chat" in e.value.message
    with pytest.raises(BusinessError) as e:
        chat_import.fetch_share(URL, _http(200, "<html>trống</html>"))
    assert "Dán toàn văn cuộc chat" in e.value.message


def test_trang_xem_truoc_cho_may_bao_ro():
    """12/2026 ChatGPT trả cho máy chủ trang ~3 KB không có script, chỉ một link "Check out this chat"."""
    page = ('<html><head><title>Check out this chat</title><meta name="robots" content="noindex,nofollow">'
            '<meta property="og:image" content="https://ogimg.chatgpt.com/conversation/x/'
            'response_multicolor_v1.png?renderer=lightweight"></head>'
            f'<body><a href="{URL}">Check out this chat</a></body></html>')
    assert chat_import.is_preview_only(page)
    assert not chat_import.is_preview_only(_page_turbo())
    with pytest.raises(BusinessError) as e:
        chat_import.fetch_share(URL, _http(200, page))
    assert "trang giới thiệu" in e.value.message and "Dán toàn văn cuộc chat" in e.value.message


def test_chat_qua_dai_giu_dau_va_cuoi():
    text = "ĐẦU " + "x" * 100000 + " KẾT LUẬN CUỐI"
    out = chat_import.clean_text(text)
    assert len(out) <= chat_import.MAX_CHARS and out.startswith("ĐẦU") and out.endswith("KẾT LUẬN CUỐI")


def test_nhap_chat_vao_doi_ai_roi_may_viet(db, owner, td):
    with pytest.raises(BusinessError):
        chat_import.create(db, owner, td.id)
    item = chat_import.create(db, owner, td.id, url=URL, text=LONG_TEXT, note="Nhấn mạnh máy Brother")
    assert item.ai_status == "QUEUED" and item.channel == "WEB" and item.chat_url == URL
    t = db.query(TeamTask).filter_by(ref=f"content:{item.id}").one()
    assert t.kind == "BAI_MOI" and t.status == "GIAO"

    with TestClient(app) as api:
        jobs = api.get("/ai/viec", headers=KEY).json()
        assert [j["id"] for j in jobs] == [item.id]
        lenh = jobs[0]["lenh"]
        assert "GIỮ TOÀN BỘ" in lenh and "giữ nút Go 4 giây" in lenh and "chỉ giữ con số giá cuộc chat nói rõ" in lenh
        assert "HÌNH ĐÚNG VỊ TRÍ" in lenh and "SƠ ĐỒ KỸ THUẬT" in lenh and "bảng Markdown" in lenh
        assert "tự đặt tiêu đề" in lenh and "có mặt trong ngày" in lenh
        assert "Nhấn mạnh máy Brother" in lenh
        r = api.post(f"/ai/viec/{item.id}/tra-loi", headers=KEY, json={"tra_loi": AI})
        assert r.status_code == 200
    db.expire_all()
    it = db.get(ContentItem, item.id)
    assert it.title.startswith("Cách reset drum") and it.status == "DRAFT"
    assert it.keyword and it.keyword.keyword == "reset drum máy in brother" and it.keyword.status == "CHOSEN"
    assert it.dup_note == "" and (it.qc or {}).get("status") == "CHO"  # vào soát chéo như bài mới
    assert db.get(TeamTask, t.id).title == it.title


def test_trung_bai_cu_thi_khong_tu_dang(db, owner, td):
    old = content.create_item(db, owner, td.id, "Cách reset drum máy in Brother khi thay xong vẫn báo lỗi")
    old.ai_status = None
    db.commit()
    item = chat_import.create(db, owner, td.id, text=LONG_TEXT)
    with TestClient(app) as api:
        api.get("/ai/viec", headers=KEY)
        api.post(f"/ai/viec/{item.id}/tra-loi", headers=KEY, json={"tra_loi": AI})
    db.expire_all()
    it = db.get(ContentItem, item.id)
    assert "Cách reset drum" in it.dup_note
    t = db.query(TeamTask).filter_by(ref=f"content:{item.id}").one()
    assert team.block_reason(db, t, it, td) != ""


def test_form_tren_trang_lich(db, owner, td, browser):
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/lich"
    assert "Nhập bài từ chat ChatGPT" in browser.get(page).text
    r = browser.submit(f"/khach-hang/{td.id}/nhap-chat", {"url": "", "text": LONG_TEXT, "note": ""}, page=page)
    assert r.status_code == 303 and r.headers["location"].startswith("/bai/")
    r = browser.submit(f"/khach-hang/{td.id}/nhap-chat", {"url": "https://chatgpt.com/c/abc", "text": ""}, page=page)
    assert "link chia sẻ ChatGPT" in r.text


def test_trang_bai_hien_nguon_chat(db, owner, td, browser):
    item = chat_import.create(db, owner, td.id, url=URL, text=LONG_TEXT)
    browser.login("tuan")
    html = browser.get(f"/bai/{item.id}").text
    assert "Bài viết từ cuộc chat ChatGPT" in html and URL in html


def test_hinh_trong_chat_thanh_dau_dung_cho():
    page = f'<script id="__NEXT_DATA__">{json.dumps({"props": {"pageProps": _data(True)}}, ensure_ascii=False)}</script>'
    msgs = chat_import.parse_share_html(page)
    assert msgs[-1] == ("assistant", "[HÌNH TRONG CHAT: Vị trí nút Go trên máy Brother]")


def test_bang_markdown_thanh_bang_web():
    from app import markdown
    out = markdown.to_html("Mở đầu\n\n| Lỗi | Cách xử lý |\n|---|:---:|\n| Drum | **Reset** |\n| Kẹt giấy |\n\nKết")
    assert '<figure class="wp-block-table"><table><thead><tr><th>Lỗi</th><th>Cách xử lý</th></tr></thead>' in out
    assert "<td><strong>Reset</strong></td>" in out and "<tr><td>Kẹt giấy</td><td></td></tr>" in out
    assert out.startswith("<p>Mở đầu</p>") and out.endswith("<p>Kết</p>")
    assert "<table>" not in markdown.to_html("a | b không phải bảng")


def _png() -> bytes:
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 0, 0)).save(buf, "PNG")
    return buf.getvalue()


def test_tai_kem_hinh_dat_dung_cho_va_ve_toi_da_6(db, owner, td, browser):
    browser.login("tuan")
    page = f"/khach-hang/{td.id}/lich"
    r = browser.post(f"/khach-hang/{td.id}/nhap-chat", data={"url": "", "text": LONG_TEXT, "note": "",
                                                             "csrf": browser.csrf(page)},
                     files=[("photos", ("nut-go_brother.png", _png(), "image/png"))], follow_redirects=False)
    assert r.status_code == 303
    item = db.get(ContentItem, int(r.headers["location"].rsplit("/", 1)[1]))
    assert chat_import.PHOTOS_HEAD in item.chat_source
    asset_id = int(item.chat_source.split("thu-vien:")[1].split(":")[0])
    assert "nut go brother" in item.chat_source
    slots = "\n".join(f"## Bước {i}\n[ẢNH: Sơ đồ bước {i}]" for i in range(8))
    body = f"TIÊU ĐỀ: Reset drum Brother\nMÔ TẢ: x\nNỘI DUNG:\n## Nút Go\n![Nút Go máy Brother](thu-vien:{asset_id})\n{slots}"
    with TestClient(app) as api:
        api.get("/ai/viec", headers=KEY)
        assert api.post(f"/ai/viec/{item.id}/tra-loi", headers=KEY, json={"tra_loi": body}).status_code == 200
    db.expire_all()
    it = db.get(ContentItem, item.id)
    from app import markdown
    assert markdown.image_refs(it.body)[0] == (asset_id, "Nút Go máy Brother")
    assert len([j for j in it.image_jobs if j.slot]) == 6


def test_dan_lai_cung_cuoc_chat_bi_chan(db, owner, td, browser):
    """10/12/2026: cùng một cuộc chat dán 2 lần (lần sau thiếu đoạn đầu) ra 2 bài trùng. Nay chặn lúc dán."""
    first = chat_import.create(db, owner, td.id, text="Thông tin SEO\nTiêu đề: ...\n\n" + LONG_TEXT)
    with pytest.raises(BusinessError) as e:
        chat_import.create(db, owner, td.id, text=LONG_TEXT)
    assert e.value.code == "CHAT_DUP" and f"bài số {first.id}" in e.value.message
    assert db.query(ContentItem).filter(ContentItem.chat_source != "").count() == 1

    browser.login("tuan")
    page = f"/khach-hang/{td.id}/lich"
    r = browser.submit(f"/khach-hang/{td.id}/nhap-chat", {"url": "", "text": LONG_TEXT}, page=page)
    assert r.status_code == 409 and "đã nhập rồi" in r.text and f'href="/bai/{first.id}"' in r.text

    # cố ý vẫn nhập: được tạo nhưng ghi trùng, không tự đăng
    again = chat_import.create(db, owner, td.id, text=LONG_TEXT, force=True)
    assert "cùng cuộc chat" in again.dup_note
    other = "\n\n".join(f"NGƯỜI HỎI:\nMáy in HP {i} kẹt giấy liên tục ở khay sau, kéo giấy ra vẫn báo lỗi, "
                        f"phải làm gì với bánh xe lấy giấy số {i}?" for i in range(5))
    assert chat_import.create(db, owner, td.id, text=other).dup_note == ""  # chat khác thì bình thường


def test_cung_cuoc_chat_may_dat_tieu_de_khac_van_bao_trung(db, owner, td):
    """Máy viết lại ra tiêu đề khác hẳn: quét theo tiêu đề không bắt được, so đoạn chat thì bắt được."""
    first = chat_import.create(db, owner, td.id, text=LONG_TEXT)
    second = chat_import.create(db, owner, td.id, text=LONG_TEXT, force=True)
    second.dup_note = ""
    db.commit()
    other_ai = AI.replace("Cách reset drum máy in Brother khi thay xong vẫn báo lỗi", "Đèn Drum không tắt sau khi thay")
    with TestClient(app) as api:
        api.get("/ai/viec", headers=KEY)
        api.post(f"/ai/viec/{first.id}/tra-loi", headers=KEY, json={"tra_loi": AI})
        api.post(f"/ai/viec/{second.id}/tra-loi", headers=KEY, json={"tra_loi": other_ai})
    db.expire_all()
    assert db.get(ContentItem, first.id).dup_note == ""  # bài nhập trước giữ nguyên
    it = db.get(ContentItem, second.id)
    assert "cùng cuộc chat" in it.dup_note
    from app.overview import next_step
    from app.web_publish import today_vn
    assert next_step(it, today_vn()).startswith("Có thể trùng bài khác")
