"""Ảnh 05: tự lấy tên mực từ thông số và ảnh hộp mực từ trang sản phẩm mực trên web của khách."""
import httpx
import pytest

from app import product_sets
from app.errors import BusinessError
from tests.test_thong_so import PRODUCT, _jpeg, noi_bo, owner  # noqa: F401  (fixture dùng chung)

PRINTER = {**PRODUCT, "description": PRODUCT["description"] + "<p>Mực sử dụng: Cartridge 333 (12.000 trang / phủ 5%)</p>"}
TONER = {"id": 90, "name": "Hộp mực Canon 333 chính hãng", "permalink": "https://thanhduc.vn/sp/muc-333",
         "attributes": [], "description": "", "images": [{"src": "https://thanhduc.vn/wp-content/uploads/m333.jpg"}]}
DRUM = {"id": 91, "name": "Cụm trống (drum) Canon 333", "permalink": "https://thanhduc.vn/sp/drum-333",
        "attributes": [], "description": "", "images": [{"src": "https://thanhduc.vn/wp-content/uploads/d333.jpg"}]}
OTHER = {"id": 92, "name": "Hộp mực Canon 3330 tương thích", "permalink": "https://thanhduc.vn/sp/muc-3330",
         "attributes": [], "description": "", "images": [{"src": "https://thanhduc.vn/wp-content/uploads/x.jpg"}]}


def _web(products, seen=None):
    def handler(req: httpx.Request):
        if req.url.path == "/wp-json/wc/store/v1/products":
            q = req.url.params.get("search", "")
            if seen is not None:
                seen.append(q)
            return httpx.Response(200, json=products)
        if req.url.path.endswith(".jpg"):
            return httpx.Response(200, content=_jpeg(size=(800, 800)))
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_ten_muc_va_ma_tu_thong_so():
    from app.models import ProductSheet
    s = ProductSheet(rows=[{"label": "Bộ nhớ", "value": "768MB", "ok": True},
                           {"label": "Mực sử dụng", "value": "Cartridge 333 (12.000 trang / phủ 5%)", "ok": False}])
    assert product_sets.toner_name(s) == "Cartridge 333"
    assert product_sets.toner_codes("Cartridge 333") == ["333"]
    assert product_sets.toner_codes("HP 110A (W1112A)") == ["110A", "W1112A"]
    assert product_sets.toner_name(ProductSheet(rows=[{"label": "Mực dùng", "value": "Mực in 16A", "ok": True}])) == "Mực in 16A"
    assert product_sets.toner_name(ProductSheet(rows=[])) == ""


def test_lam_bo_tu_lay_anh_hop_muc_dung_ma(db, owner, noi_bo):
    web = _web([PRINTER, DRUM, OTHER, TONER])
    pr = next(p for p in __import__("app.studio", fromlist=["x"]).products(db, owner, noi_bo.id, "108w", http=web)
              if p["id"] == "21")
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=web)
    toner = product_sets.section(sheet, "05")
    assert toner["photo"] and toner["oem"] == "Cartridge 333"
    assert toner["web"]["id"] == "90"                    # hộp mực đúng mã trước, drum sau, 3330 không khớp
    assert [c["id"] for c in toner["cands"]] == ["90", "91"]
    p05 = product_sets.set_projects(db, sheet)["05"]     # đủ tư liệu nên ghép luôn, vẫn chờ duyệt
    assert p05.layout["oem"] == "Cartridge 333" and p05.status != "DONE"
    assert product_sets.latest_image(p05) is not None

    # Chọn sản phẩm mực khác trong danh sách, đổi tên mực
    hit = product_sets.toner_from_web(db, owner, sheet.id, "Canon 333", pick="91", http=web)
    assert hit["id"] == "91"
    db.refresh(sheet)
    assert product_sets.section(sheet, "05")["oem"] == "Canon 333"
    assert product_sets.set_projects(db, sheet)["05"].layout["oem"] == "Canon 333"


def test_khong_co_ten_muc_hoac_web_khong_co_hop_muc(db, owner, noi_bo):
    from app import studio
    pr = studio.products(db, owner, noi_bo.id, "108w", http=_web([PRODUCT]))[0]
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_web([PRODUCT]))
    assert "05" not in product_sets.set_projects(db, sheet)
    with pytest.raises(BusinessError) as e:
        product_sets.toner_from_web(db, owner, sheet.id, http=_web([PRODUCT]))
    assert e.value.code == "NO_TONER_NAME"
    with pytest.raises(BusinessError) as e:
        product_sets.toner_from_web(db, owner, sheet.id, "HP 110A (W1112A)", http=_web([PRODUCT]))
    assert e.value.code == "NO_TONER_WEB"


def test_trang_bo_anh_nut_tu_lay_hop_muc(browser, db, owner, noi_bo, monkeypatch):
    from app import studio
    web = _web([PRINTER, TONER])
    pr = studio.products(db, owner, noi_bo.id, "108w", http=web)[0]
    sheet = product_sets.create_set(db, owner, noi_bo.id, pr, http=_web([PRINTER]))   # web chưa có mực lúc làm bộ
    assert not product_sets.section(sheet, "05").get("photo")
    browser.login("tuan")
    page = browser.get(f"/xuong-anh/bo/{sheet.id}").text
    assert "Tự lấy ảnh hộp mực trên web" in page and 'value="Cartridge 333"' in page
    real = product_sets.wordpress_for
    monkeypatch.setattr(product_sets, "wordpress_for", lambda s, cid, http=None: real(s, cid, web))
    r = browser.submit(f"/xuong-anh/bo/{sheet.id}/muc-tu-web", {"oem": "Cartridge 333", "note": "Dùng cho LBP 8730i"},
                       page=f"/xuong-anh/bo/{sheet.id}")
    assert r.status_code == 303
    db.expire_all()
    toner = product_sets.section(product_sets.get_sheet(db, owner, sheet.id), "05")
    assert toner["web"]["name"] == "Hộp mực Canon 333 chính hãng" and toner["note"] == "Dùng cho LBP 8730i"
    page = browser.get(f"/xuong-anh/bo/{sheet.id}").text
    assert "Ảnh lấy từ:" in page and "Tìm lại ảnh hộp mực trên web" in page
