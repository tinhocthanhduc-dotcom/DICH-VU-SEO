"""Bộ ảnh sản phẩm: mỗi sản phẩm một bộ 5 ảnh vuông cùng khung, tên file chuẩn, xuất PNG + WebP + ảnh tổng hợp.

Bộ = các phiếu Xưởng ảnh cùng mã lô (media_projects.batch = "BO-…"), mỗi phiếu một ô (set_slot "01".."05").
Thông số in lên ảnh lấy từ hồ sơ sản phẩm (product_sheets): mỗi dòng có nguồn, chỉ dòng đã tick "đã xác nhận" mới in.
Từ 07/12/2026 AI trên Z2 tự đối chiếu với trang sản phẩm và tự tick (app/spec_confirm.py), người không phải tick tay. Không dựng ảnh mặt sau, không đoán mã mực: ô nào thiếu tư liệu thật thì để trống và báo.

Ảnh 01 sản phẩm nền trắng, 03 thông số; 02 cổng kết nối, 04 chọn mua, 05 mực tương thích (app/image_set.py) lấy
nội dung người duyệt nhập ở hồ sơ (product_sheets.extra). Ô chưa đủ tư liệu thì chưa tạo phiếu.
"""
import io
import json
import re
import secrets
import unicodedata
import zipfile
from datetime import datetime, timezone

from PIL import Image, ImageDraw
from sqlalchemy import select
from sqlalchemy.orm import Session

from .clients import get_client
from .content import wordpress_for
from .errors import BusinessError
from .image_render import font, palette
from .image_specs import maker_of, tidy_specs
from .images import check_text, path_of, save_photo
from .models import MediaAsset, MediaProject, ProductSheet, User

SIZE = "VUONG"  # anh Tuấn chốt 12/11/2026: bộ ảnh sản phẩm là ảnh vuông 1080 × 1080
MAX_ON_IMAGE = 8  # như mẫu Thông số cũ: 5 ô cột phải + 3 ô hàng dưới (anh Tuấn 12/11/2026)
MAX_ROWS = 30
CTAS = {"TU_VAN": "Liên hệ tư vấn", "BAO_GIA": "Yêu cầu báo giá"}
SOURCES = ("Web", "Hãng", "Nhập tay")
# Ô trong bộ: số → (đuôi tên file, tên ô, mẫu Xưởng ảnh)
SLOTS = {
    "01": ("san-pham", "Ảnh sản phẩm", "ANH_SP"),
    "02": ("gioi-thieu", "Ảnh giới thiệu (có khung)", "KHUNG_SP"),  # anh Tuấn 12/11: bỏ ô mặt sau
    "03": ("thong-so", "Giới thiệu thông số", "THONG_SO"),
    "04": ("chon-mua", "Tư vấn chọn mua", "CHON_MUA"),
    "05": ("muc-tuong-thich", "Hộp mực dùng cho máy", "MUC"),
}
WAITING = {
    "01": "Chưa có ảnh sản phẩm từ web.",
    "02": "Chưa có ảnh sản phẩm từ web.",
    "04": "Nhập ít nhất một dòng ở mục Ảnh 04 bên dưới (có sẵn gợi ý từ thông số đã xác nhận).",
    "05": "Cần ảnh hộp mực thật và tên mực: nhập ở mục Ảnh 05 bên dưới.",
}
EXTRA_KEY = {"04": "choose", "05": "toner"}
MAX_POINTS, MAX_LINES, MAX_TONER_ROWS = 6, 4, 5
# Ảnh tư vấn không dùng lời so sánh tuyệt đối khi không có căn cứ (anh Tuấn dặn 12/11/2026)
_SUPERLATIVE = re.compile(r"\b(rẻ|tốt|bền|tiết kiệm|nhanh|mạnh|xịn|êm|đẹp)\s+nhất\b|\bsố\s*1\b|\bhàng\s+đầu\b"
                          r"|\bnhất\s+(thị trường|hiện nay)\b", re.I)
WEBP_QUALITY = 82


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _log(sheet: ProductSheet, actor: str, action: str) -> None:
    sheet.history = [{"at": _now(), "actor": actor, "action": action}] + list(sheet.history or [])[:49]


def slugify(text: str) -> str:
    """Tên file không dấu: "Máy in HP Laser 108w" → "may-in-hp-laser-108w"."""
    text = (text or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:80]


def default_slug(title: str) -> str:
    """Đầu tên file mặc định: bỏ chữ chung chung trước tên hãng ("Máy in laser đen trắng HP 108W" → "hp-108w")."""
    parts = slugify(title).split("-")
    maker = slugify(maker_of(title)).split("-")
    for i in range(len(parts)):
        if maker != [""] and parts[i:i + len(maker)] == maker and i + len(maker) < len(parts):
            parts = parts[i:]
            break
    return "-".join(p for p in parts if p) or "san-pham"


def parse_rows(text: str) -> list[list[str]]:
    """Thông số dạng "giá trị | nhãn" mỗi dòng (studio.products trả về), không giới hạn số dòng."""
    out = []
    for line in (text or "").splitlines():
        val, _, lab = line.partition("|")
        if val.strip():
            out.append([val.strip(), lab.strip()])
    return out


def _clean(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def rows_from_specs(specs: list, source: str) -> list[dict]:
    return [{"label": _clean(lab, 60), "value": _clean(val, 120), "source": source, "ok": False}
            for val, lab in specs if _clean(val, 120)]


def check_claims(*texts: str) -> None:
    for t in texts:
        m = _SUPERLATIVE.search(t or "")
        if m:
            raise BusinessError("SUPERLATIVE", f"Không dùng lời so sánh tuyệt đối \"{m.group(0)}\" trên ảnh khi chưa "
                                               "có căn cứ. Viết đặc điểm cụ thể thay vào.")


def section(sheet: ProductSheet, slot: str) -> dict:
    return dict((sheet.extra or {}).get(EXTRA_KEY.get(slot, ""), {}) or {})


def ready(sheet: ProductSheet, slot: str) -> bool:
    """Ô đủ tư liệu thật để làm phiếu chưa."""
    data = section(sheet, slot)
    if slot in ("01", "02"):
        return bool(slot_photo(sheet, slot))
    if slot == "04":
        return any(data.get(k) for k in ("fit", "features", "notes"))
    if slot == "05":
        return bool(data.get("photo")) and bool(data.get("oem"))
    return True


def suggest_choose(sheet: ProductSheet) -> dict:
    """Gợi ý chữ ảnh 04 từ thông số đã xác nhận (theo luật, không AI): người duyệt sửa rồi mới lưu."""
    fit, features, notes = [], [], []
    for r in sheet.rows or []:
        if not r.get("ok"):
            continue
        lab, val = r.get("label", "").lower(), r.get("value", "")
        if "trang" in lab and ("tháng" in val.lower() or "khuyên" in lab or "khuyến" in lab):
            fit.append(f"Nhu cầu in khoảng {val}")
        elif "hai mặt" in lab or "2 mặt" in lab:
            (notes if val.strip().lower() in ("không", "no", "thủ công") else features).append(
                "Không in hai mặt tự động" if val.strip().lower() in ("không", "no") else f"In hai mặt: {val}")
        elif "kết nối" in lab:
            features.append(f"Kết nối {val}")
        elif "chức năng" in lab or "loại máy" in lab:
            features.append(val[:1].upper() + val[1:])
        elif "di động" in lab or "điện thoại" in lab:
            features.append(f"In từ điện thoại: {val}")
        elif "tốc độ" in lab:
            features.append(f"Tốc độ in {val}")
    if "đen trắng" in sheet.title.lower() and not any("đen trắng" in x.lower() for x in features):
        notes.append("Chỉ in đen trắng")
    return {"fit": fit[:MAX_LINES], "features": features[:MAX_LINES], "notes": notes[:MAX_LINES]}


def confirmed(sheet: ProductSheet) -> list[list[str]]:
    """Thông số in lên ảnh 03: dòng đã xác nhận, theo thứ tự trong hồ sơ, tối đa MAX_ON_IMAGE ô."""
    return [[r["value"], r["label"]] for r in sheet.rows or [] if r.get("ok") and r.get("value")][:MAX_ON_IMAGE]


def get_sheet(session: Session, user: User, sheet_id: int) -> ProductSheet:
    sheet = session.get(ProductSheet, sheet_id)
    if sheet is None:
        raise BusinessError("NOT_FOUND", "Không thấy hồ sơ sản phẩm.", status=404)
    get_client(session, user, sheet.client_id)
    return sheet


def slot_photo(sheet: ProductSheet, slot: str) -> str:
    """Ảnh gốc của ô 01/02/03: ảnh anh chọn riêng cho ô đó, không có thì dùng ảnh sản phẩm của hồ sơ."""
    return ((sheet.extra or {}).get("photos") or {}).get(slot) or sheet.photo


def remember_photo(session: Session, p: MediaProject) -> None:
    """Đổi ảnh ở phiếu lẻ của ô 01/02/03: ghi nhớ vào hồ sơ để lần lưu sau không bị đặt lại ảnh cũ."""
    sheet = sheet_of(session, p)
    if sheet is None or p.set_slot not in ("01", "02", "03"):
        return
    photos = dict((sheet.extra or {}).get("photos") or {})
    photos[p.set_slot] = p.photo1
    sheet.extra = {**(sheet.extra or {}), "photos": photos}
    _log(sheet, "Hệ thống", f"Ảnh {p.set_slot} dùng ảnh gốc riêng (đổi ở phiếu #{p.id})")


def _fetch_gallery(session: Session, user: User, sheet: ProductSheet, gallery: str, http=None) -> None:
    """Tải các ảnh album trên web vào Thư viện (một lần mỗi hồ sơ) để chọn làm ảnh gốc riêng cho 02, 03."""
    urls = [u.strip() for u in gallery.splitlines() if u.strip().startswith("https://")][:5]
    if not urls or (sheet.extra or {}).get("web_photos"):
        return
    wp, saved = wordpress_for(session, sheet.client_id, http), []
    for i, url in enumerate(urls, start=2):
        try:
            rel = save_photo(sheet.client_id, wp.fetch_image(url), "ảnh sản phẩm")
        except BusinessError as e:
            _log(sheet, user.full_name, f"Không tải được ảnh album {i} trên web: {e.message}")
            continue
        session.add(MediaAsset(client_id=sheet.client_id, kind="GOC", file=rel, headline=sheet.title,
                               description=f"Ảnh {i} trong album sản phẩm {sheet.title} (từ web)",
                               tags=["Sản phẩm", sheet.title[:80]], status="READY", created_by=user.full_name))
        saved.append(rel)
    if saved:
        sheet.extra = {**(sheet.extra or {}), "web_photos": saved}
        _log(sheet, user.full_name, f"Lấy thêm {len(saved)} ảnh album trên web vào Thư viện")


def set_projects(session: Session, sheet: ProductSheet) -> dict[str, MediaProject]:
    if not sheet.batch:
        return {}
    rows = session.scalars(select(MediaProject).where(MediaProject.client_id == sheet.client_id,
                                                      MediaProject.batch == sheet.batch,
                                                      MediaProject.set_slot != "")
                           .order_by(MediaProject.id)).all()
    return {p.set_slot: p for p in rows}  # trùng ô thì phiếu mới nhất thắng


def sheets(session: Session, user: User, client_id: int) -> list[ProductSheet]:
    client = get_client(session, user, client_id)
    return list(session.scalars(select(ProductSheet).where(ProductSheet.client_id == client.id)
                                .order_by(ProductSheet.updated_at.desc())).all())


# ---------- Tạo bộ ----------

def create_set(session: Session, user: User, client_id: int, product: dict, http=None) -> ProductSheet:
    """Bấm "Làm bộ ảnh" ở một sản phẩm trên web: tạo (hoặc mở lại) hồ sơ, tải ảnh sản phẩm, tạo phiếu ảnh 01 và 03."""
    client = get_client(session, user, client_id)
    ref, title = _clean(product.get("id"), 30), _clean(product.get("name"), 300)
    if not ref or not title:
        raise BusinessError("NOTHING_CHOSEN", "Chọn một sản phẩm trên web.")
    sheet = session.scalars(select(ProductSheet).where(ProductSheet.client_id == client.id,
                                                       ProductSheet.product_ref == ref)).first()
    if sheet is None:
        specs = tidy_specs(parse_rows(str(product.get("specs", ""))), title)
        sheet = ProductSheet(client_id=client.id, product_ref=ref, title=title, url=_clean(product.get("url"), 500),
                             text=str(product.get("text") or "")[:5000], file_slug=default_slug(title),
                             cta="TU_VAN", rows=rows_from_specs(specs, "Web"), history=[],
                             created_by=user.full_name)
        session.add(sheet)
        _log(sheet, user.full_name, "Tạo hồ sơ từ trang sản phẩm trên web")
    elif not sheet.rows:  # hồ sơ cũ còn trống thông số: điền từ dữ liệu web lần này
        sheet.rows = rows_from_specs(tidy_specs(parse_rows(str(product.get("specs", ""))), title), "Web")
        if sheet.rows:
            _log(sheet, user.full_name, f"Điền {len(sheet.rows)} dòng thông số từ trang sản phẩm trên web")
    if (sheet.extra or {}).get("paused"):  # người/luồng khác mở lại bộ đã dừng: chạy tiếp như thường
        sheet.extra = {k: v for k, v in sheet.extra.items() if k != "paused"}
        _log(sheet, user.full_name, "Mở lại bộ ảnh đã dừng")
    image_url = _clean(product.get("image"), 1000)
    if image_url and not sheet.photo:
        try:
            sheet.photo = save_photo(client.id, wordpress_for(session, client.id, http).fetch_image(image_url),
                                     "ảnh sản phẩm")
            session.add(MediaAsset(client_id=client.id, kind="GOC", file=sheet.photo, headline=title,
                                   description=f"Ảnh sản phẩm {title} (từ web)", tags=["Sản phẩm", title[:80]],
                                   status="READY", created_by=user.full_name))
        except BusinessError as e:
            _log(sheet, user.full_name, f"Không tải được ảnh sản phẩm: {e.message}")
    _fetch_gallery(session, user, sheet, str(product.get("gallery") or ""), http)
    session.flush()
    _auto_toner(session, user, sheet, http)
    current = set_projects(session, sheet)
    if not current or all(p.status == "DONE" or (slot == "04" and not p.layout) for slot, p in current.items()):
        sheet.batch = f"BO-{datetime.now():%y%m%d}-{secrets.token_hex(2)}"
        _log(sheet, user.full_name, f"Mở bộ ảnh {sheet.batch}")
        current = {}
    session.flush()
    for slot in SLOTS:
        if slot not in current and ready(sheet, slot):
            _new_slot(session, user, sheet, slot)
    session.flush()
    from . import spec_confirm
    spec_confirm.queue(session, sheet, user.full_name)  # AI trên Z2 tự đối chiếu + tick, không chờ người
    session.commit()
    return sheet


def _new_slot(session: Session, user: User, sheet: ProductSheet, slot: str) -> MediaProject:
    from .studio import _log as plog
    from .studio import _new
    p = _new(sheet.client_id, user.full_name, "SAN_PHAM", sheet.title, sheet.text, sheet.product_ref, sheet.url,
             "SAN_PHAM")
    p.template, p.sizes, p.batch, p.set_slot = SLOTS[slot][2], [SIZE], sheet.batch, slot
    p.headline, p.subline, p.tag, p.show_phone = sheet.title[:200], "", "", True
    _sync(p, sheet)
    plog(p, user.full_name, f"Ảnh {slot} của bộ ảnh {sheet.batch}")
    session.add(p)
    session.flush()
    _render(session, p, user.full_name)
    return p


def _sync(p: MediaProject, sheet: ProductSheet) -> None:
    """Chép dữ liệu từ hồ sơ sang phiếu: ảnh gốc, thông số, nội dung mẫu, chữ nút liên hệ."""
    slot = p.set_slot
    data = section(sheet, slot)
    p.photo1 = data.get("photo", "") if slot == "05" else slot_photo(sheet, slot) if slot in ("01", "02", "03") else ""
    p.cta = CTAS.get(sheet.cta, CTAS["TU_VAN"])
    p.template = SLOTS[slot][2]  # mẫu của ô cố định: lỡ đổi ở phiếu lẻ thì lần chép sau đặt lại
    if p.template == "THONG_SO":
        p.specs = confirmed(sheet)
        head = (sheet.extra or {}).get("head") or {}  # dòng dưới tên máy + khẩu hiệu dải đỏ như mẫu HP 108w
        p.subline, p.tag = head.get("subline", ""), head.get("tag", "")
    elif p.template == "KHUNG_SP":
        p.specs, p.layout, p.subline, p.tag = [], {}, "", ""
    elif slot in EXTRA_KEY:
        p.layout = {k: v for k, v in data.items() if k != "photo"}


def _render(session: Session, p: MediaProject, actor: str) -> None:
    """Ghép thử; ảnh 03 chưa có thông số nào đã xác nhận thì chưa ghép (không in thông số chưa kiểm)."""
    from .studio_auto import _try_render
    if p.template == "THONG_SO" and not p.specs:
        return
    if p.set_slot == "04" and not any((p.layout or {}).get(k) for k in ("fit", "features", "notes")):
        return  # ảnh 04 đang chờ Codex soạn chữ
    _try_render(session, p, actor)


# ---------- Hồ sơ thông số ----------

NO_WEB_SPECS = ("Trang sản phẩm trên web chưa có thông số máy đọc được (thuộc tính sản phẩm WooCommerce, hoặc dòng "
                "\"Nhãn: giá trị\" / bảng 2 cột trong mô tả). Anh thêm thông số vào trang sản phẩm rồi bấm lại, "
                "hoặc nhập tay ở bảng dưới.")


def web_specs(session: Session, user: User, sheet: ProductSheet, http=None) -> list[list[str]]:
    """Thông số mới nhất của sản phẩm: hỏi web trước (tìm theo tên, khớp mã), web lỗi thì dùng bản đã lấy về."""
    from .models import WebItem
    specs: list[list[str]] = []
    try:
        rows = wordpress_for(session, sheet.client_id, http).products(sheet.title)
        hit = next((p for p in rows if p["id"] == sheet.product_ref), None)
        if hit is not None:
            specs = parse_rows(hit.get("specs", ""))
    except BusinessError as e:
        if e.status == 403:
            raise
    if not specs and sheet.product_ref.isdigit():
        w = session.scalar(select(WebItem).where(WebItem.client_id == sheet.client_id, WebItem.kind == "product",
                                                 WebItem.wp_id == int(sheet.product_ref)))
        specs = [list(x) for x in (w.specs or [])] if w is not None else []
    return tidy_specs(specs, sheet.title)


def refill_from_web(session: Session, user: User, sheet_id: int, http=None) -> int:
    """Nút "Lấy thông số từ web": thêm các dòng web có mà hồ sơ chưa có (giữ nguyên dòng đã sửa / đã tick)."""
    sheet = get_sheet(session, user, sheet_id)
    have = {_clean(r.get("label"), 60).lower() for r in sheet.rows or []}
    new = [r for r in rows_from_specs(web_specs(session, user, sheet, http), "Web")
           if r["label"].lower() not in have]
    if not new and not sheet.rows:
        raise BusinessError("NO_WEB_SPECS", NO_WEB_SPECS)
    if new:
        sheet.rows = (list(sheet.rows or []) + new)[:MAX_ROWS]
        _log(sheet, user.full_name, f"Lấy thêm {len(new)} dòng thông số từ web")
        _auto_toner(session, user, sheet, http)
        if section(sheet, "05").get("photo"):
            _refresh(session, user, sheet, ("05",))
        from . import spec_confirm
        spec_confirm.queue(session, sheet, user.full_name)
    session.commit()
    return len(new)

# ---------- Ảnh 05: tự lấy hộp mực trên web của khách ----------

_TONER_LABEL = re.compile(r"\bmực\b|cartridge|toner", re.I)
_TONER_WORDS = re.compile(r"\bmực\b|cartridge|toner|\bdrum\b|\btrống\b", re.I)
_CODE = re.compile(r"\b[A-Z]{0,4}-?\d{2,5}[A-Z]{0,3}\b", re.I)
MAX_TONER_CANDS = 6
NO_TONER_NAME = ("Chưa biết máy dùng mực gì: thêm (hoặc lấy từ web) dòng thông số \"Mực sử dụng\" rồi bấm lại, "
                 "hoặc gõ tên mực vào ô Tên mực bên dưới rồi bấm lại.")


def toner_name(sheet: ProductSheet) -> str:
    """Tên mực theo thông số: ưu tiên dòng đã tick xác nhận. "Cartridge 333 (12.000 trang / phủ 5%)" → "Cartridge 333"."""
    rows = [r for r in sheet.rows or [] if _TONER_LABEL.search(r.get("label", "")) and r.get("value")]
    rows.sort(key=lambda r: not r.get("ok"))
    if not rows:
        return ""
    value = re.sub(r"\(.*?\)", " ", rows[0]["value"]).split(";")[0].split(",")[0]
    return _clean(value, 80)


def toner_codes(name: str) -> list[str]:
    """Mã nhận diện hộp mực trong tên: 333, 16A, W1112A, 110A… (có ít nhất 2 chữ số)."""
    out = []
    for m in _CODE.finditer(name or ""):
        code = m.group(0).upper().replace("-", "")
        if code not in out:
            out.append(code)
    return out


def _has_code(name: str, code: str) -> bool:
    flat = re.sub(r"[^0-9A-Z]+", " ", name.upper().replace("-", ""))
    return re.search(rf"(?<![0-9A-Z]){re.escape(code)}(?![0-9A-Z])", flat) is not None


def find_toner(session: Session, user: User, sheet: ProductSheet, name: str = "", http=None) -> list[dict]:
    """Tìm hộp mực đúng mã trên web của khách (WooCommerce): tên phải có chữ mực/cartridge/toner và đúng mã mực."""
    name = name or toner_name(sheet)
    codes = toner_codes(name)
    if not name or not codes:
        raise BusinessError("NO_TONER_NAME", NO_TONER_NAME)
    wp = wordpress_for(session, sheet.client_id, http)
    found: dict[str, dict] = {}
    for q in [name, *codes[:2]]:
        for p in wp.products(q, per_page=30):
            if p["id"] == sheet.product_ref or not p.get("image") or not _TONER_WORDS.search(p["name"]):
                continue
            hits = sum(_has_code(p["name"], c) for c in codes)
            if hits:
                found.setdefault(p["id"], {"id": p["id"], "name": p["name"][:200], "image": p["image"],
                                           "url": p.get("url", ""), "hits": hits})
        if found:
            break
    rows = sorted(found.values(), key=lambda c: (-c["hits"], bool(re.search(r"drum|trống", c["name"], re.I)),
                                                  len(c["name"])))
    return [{k: v for k, v in c.items() if k != "hits"} for c in rows[:MAX_TONER_CANDS]]


def _fill_toner(session: Session, user: User, sheet: ProductSheet, name: str = "", pick: str = "",
                http=None) -> dict:
    """Lấy ảnh hộp mực từ trang sản phẩm mực trên web vào hồ sơ ảnh 05 (chưa commit). Trả về sản phẩm đã dùng."""
    from .studio import save_raw
    data = section(sheet, "05")
    name = _clean(name, 80) or data.get("oem") or toner_name(sheet)
    cands = find_toner(session, user, sheet, name, http)
    if not cands:
        raise BusinessError("NO_TONER_WEB", f"Chưa thấy hộp mực \"{name}\" (có ảnh) trên web. Anh kiểm tra web đã có "
                                            "sản phẩm mực này chưa, hoặc tải ảnh hộp mực từ máy ở dưới.")
    hit = next((c for c in cands if c["id"] == pick), cands[0])
    raw = wordpress_for(session, sheet.client_id, http).fetch_image(hit["image"])
    data["photo"] = save_raw(session, sheet.client_id, user.full_name, raw, "ảnh hộp mực", hit["name"],
                             reuse=True).file
    data.setdefault("oem", "")
    if not data["oem"]:
        data["oem"] = name
        check_text(_Probe(sheet), name)
    data.update(compat="", rows=[], web={"id": hit["id"], "name": hit["name"], "url": hit["url"]}, cands=cands)
    sheet.extra = {**(sheet.extra or {}), EXTRA_KEY["05"]: data}
    _log(sheet, user.full_name, f"Lấy ảnh hộp mực từ web: {hit['name']}")
    return hit


def toner_from_web(session: Session, user: User, sheet_id: int, name: str = "", pick: str = "",
                   http=None, note=None) -> dict:
    """Nút "Tự lấy hộp mực trên web" ở mục Ảnh 05 (hoặc chọn sản phẩm mực khác trong danh sách tìm được)."""
    sheet = get_sheet(session, user, sheet_id)
    if name:
        data = section(sheet, "05")
        if _clean(name, 80) != data.get("oem"):
            check_claims(name)
            check_text(_Probe(sheet), name)
            sheet.extra = {**(sheet.extra or {}), EXTRA_KEY["05"]: {**data, "oem": _clean(name, 80)}}
    if note is not None:
        note = _clean(note, 140)
        check_claims(note)
        if note:
            check_text(_Probe(sheet), note)
        sheet.extra = {**(sheet.extra or {}), EXTRA_KEY["05"]: {**section(sheet, "05"), "note": note}}
    hit = _fill_toner(session, user, sheet, name, pick, http)
    if not sheet.batch:
        sheet.batch = f"BO-{datetime.now():%y%m%d}-{secrets.token_hex(2)}"
    locked = _refresh(session, user, sheet, ("05",))
    session.commit()
    if locked:
        raise BusinessError("LOCKED", "Đã lấy ảnh hộp mực, nhưng ảnh 05 đã duyệt nên chưa ghép lại. Mở phiếu bấm "
                                      "\"Về đang làm\" rồi bấm lại ở đây để ghép bản mới.")
    return hit


def _auto_toner(session: Session, user: User, sheet: ProductSheet, http=None) -> None:
    """Làm bộ / lấy thông số xong: chưa có ảnh hộp mực thì thử tự lấy trên web (lỗi thì bỏ qua, nhập tay sau)."""
    if section(sheet, "05").get("photo") or not toner_codes(toner_name(sheet)):
        return
    try:
        _fill_toner(session, user, sheet, http=http)
    except BusinessError as e:
        _log(sheet, user.full_name, f"Chưa tự lấy được ảnh hộp mực: {e.message}")


def save_sheet(session: Session, user: User, sheet_id: int, form: dict) -> ProductSheet:
    """Lưu bảng thông số + lời mời + tên file, rồi ghép lại ảnh 03 nếu phiếu còn đang làm.

    form: label/value/source là list cùng độ dài; ok là list số thứ tự dòng đã tick; up/down/drop: số dòng.
    """
    sheet = get_sheet(session, user, sheet_id)
    labels, values, srcs = (list(form.get(k) or []) for k in ("label", "value", "source"))
    ok = {str(i) for i in form.get("ok") or []}
    # Giữ kết quả AI đối chiếu của dòng không đổi giá trị (AI không xét lại; người bỏ tick thì AI không tick lại)
    verdicts = {(_clean(r.get("label"), 60), r.get("value")): r["ai"] for r in sheet.rows or [] if r.get("ai")}
    rows = []
    for i, (lab, val) in enumerate(zip(labels, values)):
        lab, val = _clean(lab, 60), _clean(val, 120)
        if not val:
            continue
        src = _clean(srcs[i] if i < len(srcs) else "", 60) or "Nhập tay"
        rows.append({"label": lab, "value": val, "source": src, "ok": str(i) in ok, "_i": str(i)})
        if (lab, val) in verdicts:
            rows[-1]["ai"] = verdicts[(lab, val)]
    move = str(form.get("move") or "")
    m = re.fullmatch(r"(up|down|drop):(\d+)", move)
    if m:
        idx = next((k for k, r in enumerate(rows) if r["_i"] == m.group(2)), None)
        if idx is not None:
            if m.group(1) == "drop":
                rows.pop(idx)
            else:
                j = idx - 1 if m.group(1) == "up" else idx + 1
                if 0 <= j < len(rows):
                    rows[idx], rows[j] = rows[j], rows[idx]
    rows = [{k: v for k, v in r.items() if k != "_i"} for r in rows][:MAX_ROWS]
    on_image = [[r["value"], r["label"]] for r in rows if r["ok"]]
    if on_image:
        p03 = set_projects(session, sheet).get("03")
        check_text(p03 or _Probe(sheet), *(v for row in on_image for v in row))
    slug = slugify(str(form.get("file_slug") or "")) or default_slug(sheet.title)
    cta = str(form.get("cta") or sheet.cta)
    sheet.rows, sheet.file_slug, sheet.cta = rows, slug, cta if cta in CTAS else "TU_VAN"
    if "subline" in form or "tag" in form:
        head = {"subline": _clean(form.get("subline"), 80), "tag": _clean(form.get("tag"), 60)}
        check_claims(head["subline"], head["tag"])
        if head["subline"] or head["tag"]:
            check_text(_Probe(sheet), head["subline"], head["tag"])
        sheet.extra = {**(sheet.extra or {}), "head": head}
    _log(sheet, user.full_name, f"Sửa thông số ({sum(r['ok'] for r in rows)} dòng đã xác nhận)")
    _refresh(session, user, sheet, tuple(SLOTS))  # lời mời trên nút đổi thì cả bộ đổi; phiếu lệch mẫu thì về đúng mẫu
    _auto_choose(session, user, sheet)
    from . import spec_confirm
    spec_confirm.queue(session, sheet, user.full_name)  # dòng mới thêm / sửa giá trị: AI đối chiếu lại
    session.commit()
    return sheet


class _Probe:
    """Đủ cho images.check_text khi bộ chưa có phiếu ảnh 03."""
    def __init__(self, sheet: ProductSheet):
        self.client = sheet.client


def _snapshot(p) -> tuple:
    return (p.template, list(p.specs or []), p.cta, dict(p.layout or {}), p.photo1, p.subline, p.tag)


def stale(p: MediaProject, sheet: ProductSheet) -> bool:
    """Ảnh đã duyệt nhưng hồ sơ đã đổi sau đó (vd tick thêm thông số): cần làm lại ô này."""
    from types import SimpleNamespace
    probe = SimpleNamespace(set_slot=p.set_slot, template=p.template, specs=list(p.specs or []), cta=p.cta,
                            layout=dict(p.layout or {}), photo1=p.photo1, subline=p.subline, tag=p.tag)
    _sync(probe, sheet)
    return _snapshot(probe) != _snapshot(p)


def redo_slot(session: Session, user: User, sheet_id: int, slot: str) -> ProductSheet:
    """Ô đã duyệt mà hồ sơ đổi: làm phiếu mới cho ô đó trong cùng bộ (ảnh đã duyệt cũ vẫn ở Thư viện)."""
    sheet = get_sheet(session, user, sheet_id)
    p = set_projects(session, sheet).get(slot)
    if slot not in SLOTS or p is None or p.status != "DONE":
        raise BusinessError("BAD_STEP", "Ô này không cần làm lại.")
    if not ready(sheet, slot) or (slot == "03" and not confirmed(sheet)):
        raise BusinessError("NOT_READY", WAITING.get(slot, "Chưa có thông số nào được xác nhận (AI trên Z2 đang đối chiếu với web)."))
    _new_slot(session, user, sheet, slot)
    _log(sheet, user.full_name, f"Làm lại ảnh {slot} theo hồ sơ mới")
    session.commit()
    return sheet


def _refresh(session: Session, user: User, sheet: ProductSheet, slots=("03",)) -> list[str]:
    """Hồ sơ đổi: phiếu còn đang làm thì chép lại và ghép lại; ô vừa đủ tư liệu thì tạo phiếu. Trả về ô đã khóa
    (phiếu đã duyệt, phải bấm "Làm lại" mới đổi)."""
    from .studio import EDITABLE, _back_to_draft
    projects = set_projects(session, sheet)
    locked = []
    for slot in slots:
        p = projects.get(slot)
        if p is None:
            if sheet.batch and ready(sheet, slot):
                _new_slot(session, user, sheet, slot)
            continue
        if p.status not in EDITABLE:
            locked.append(slot)
            continue
        before = _snapshot(p)
        _sync(p, sheet)
        if _snapshot(p) != before \
                or (ready(sheet, slot) and not [a for a in p.assets if a.kind == "ANH"]):
            _back_to_draft(session, p, user.full_name, "Nội dung trong hồ sơ sản phẩm đổi")
            _render(session, p, user.full_name)
    return locked


# ---------- Ảnh 04: Codex trên Z2 soạn chữ tư vấn chọn mua, người xem lại và duyệt ----------

CHOOSE_TASK = "CHON_MUA"
CHOOSE_KEYS = {"phu_hop": "fit", "dac_diem": "features", "luu_y": "notes"}


class _Actor:
    def __init__(self, name: str):
        self.full_name = name


def _has_choose(sheet: ProductSheet) -> bool:
    return any(section(sheet, "04").get(k) for k in ("fit", "features", "notes"))


def _queue_choose(session: Session, user, sheet: ProductSheet) -> MediaProject:
    from .studio import EDITABLE
    from .studio_auto import queue_ai
    if not confirmed(sheet):
        raise BusinessError("NO_SPECS", "Chưa có thông số nào được xác nhận (AI trên Z2 đang đối chiếu với web), Codex chỉ soạn từ thông số đã xác nhận.")
    if not sheet.batch:
        sheet.batch = f"BO-{datetime.now():%y%m%d}-{secrets.token_hex(2)}"
    p = set_projects(session, sheet).get("04") or _new_slot(session, user, sheet, "04")
    if p.status not in EDITABLE:
        raise BusinessError("LOCKED", "Ảnh 04 đã duyệt. Mở phiếu bấm Làm lại rồi mới nhờ Codex soạn lại.")
    queue_ai(p, CHOOSE_TASK)
    return p


def _auto_choose(session: Session, user: User, sheet: ProductSheet) -> None:
    """Có thông số đã xác nhận mà ảnh 04 chưa có chữ: tự giao Codex soạn (một lần, không giao lặp)."""
    if _has_choose(sheet) or not confirmed(sheet):
        return
    p = set_projects(session, sheet).get("04")
    if p is not None and (p.ai_status or p.status != "DRAFT"):
        return
    _queue_choose(session, user, sheet)
    _log(sheet, user.full_name, "Giao Codex (Z2) soạn chữ ảnh 04")


def ask_choose(session: Session, user: User, sheet_id: int) -> ProductSheet:
    sheet = get_sheet(session, user, sheet_id)
    _queue_choose(session, user, sheet)
    _log(sheet, user.full_name, "Nhờ Codex (Z2) soạn lại chữ ảnh 04")
    session.commit()
    return sheet


def sheet_of(session: Session, p: MediaProject) -> ProductSheet | None:
    if not p.batch:
        return None
    return session.scalar(select(ProductSheet).where(ProductSheet.client_id == p.client_id,
                                                     ProductSheet.batch == p.batch))


def choose_prompt(session: Session, p: MediaProject) -> str:
    sheet = sheet_of(session, p)
    if sheet is None:
        raise BusinessError("NOT_FOUND", "Không thấy hồ sơ sản phẩm của phiếu này.")
    specs = [f"- {r['label']}: {r['value']}" + (f" (nguồn: {r['source']})" if r.get("source") else "")
             for r in sheet.rows or [] if r.get("ok") and r.get("value")]
    return "\n".join([
        f"Bạn soạn chữ cho ảnh \"Tư vấn chọn mua\" (ảnh 04 trong bộ 5 ảnh sản phẩm) của {sheet.client.name}.",
        f"Sản phẩm: {sheet.title}." + (f" Trang sản phẩm: {sheet.url}" if sheet.url else ""),
        "Thông số ĐÃ XÁC NHẬN (chỉ được dựa vào các dòng này):",
        *specs,
        "",
        "Viết 3 khối, mỗi khối 2–4 dòng, mỗi dòng một ý ngắn dưới 60 ký tự, tiếng Việt có dấu, không chấm cuối câu:",
        "- phu_hop: máy hợp với ai / nhu cầu nào (vd văn phòng nhỏ, in tài liệu đen trắng hằng ngày).",
        "- dac_diem: điều người dùng thấy khi dùng, suy ra trực tiếp từ thông số.",
        "- luu_y: điều nên biết trước khi mua (máy không làm được gì, cần mua riêng gì), chỉ khi thông số cho thấy.",
        "Cấm: \"rẻ nhất\", \"tốt nhất\", \"tiết kiệm nhất\", \"bền nhất\", \"số 1\", \"hàng đầu\" và mọi so sánh nhất;"
        " giá, ưu đãi, khuyến mãi, quà tặng, bảo hành, địa chỉ, phí giao hàng; số liệu, mã mực, số trang không có"
        " trong thông số trên; nhắc hãng hoặc cửa hàng khác. Không chắc thì bỏ ý đó.",
        'Trả về đúng một dòng JSON: {"phu_hop": ["..."], "dac_diem": ["..."], "luu_y": ["..."]}',
    ])


def apply_choose(session: Session, p: MediaProject, data: dict, actor: str) -> dict:
    from .studio import EDITABLE
    p.ai_task = p.ai_status = p.ai_error = ""
    if p.status not in EDITABLE:
        return {"ok": True, "bo_qua": "phiếu đã gửi duyệt"}
    sheet = sheet_of(session, p)
    if sheet is None:
        raise BusinessError("NOT_FOUND", "không thấy hồ sơ sản phẩm")
    new = {dst: _lines(data.get(src)) for src, dst in CHOOSE_KEYS.items()}
    texts = [t for lines in new.values() for t in lines]
    if not texts:
        raise BusinessError("BAD_ANSWER", "không có dòng nào cho phu_hop / dac_diem / luu_y")
    check_claims(*texts)
    check_text(_Probe(sheet), *texts)
    old = section(sheet, "04")
    sheet.extra = {**(sheet.extra or {}), EXTRA_KEY["04"]: {**old, **new}}
    _log(sheet, actor, "Soạn chữ ảnh 04 (chờ người xem lại và duyệt)")
    _refresh(session, _Actor(actor), sheet, ("04",))
    return {"ok": True}


def _lines(value, limit: int = 90) -> list[str]:
    raw = value if isinstance(value, list) else str(value or "").splitlines()
    return [_clean(x, limit) for x in raw if _clean(x, limit)][:MAX_LINES]


def save_slot(session: Session, user: User, sheet_id: int, slot: str, form: dict,
              photo: bytes | None = None) -> ProductSheet:
    """Lưu nội dung ảnh 04 / 05 vào hồ sơ rồi ghép lại (hoặc tạo phiếu khi vừa đủ tư liệu).

    04: fit/features/notes (mỗi dòng một ý).
    05: photo + oem, compat, note, row_label/row_oem/row_compat (list)."""
    sheet = get_sheet(session, user, sheet_id)
    if slot not in EXTRA_KEY:
        raise BusinessError("BAD_SLOT", "Ô ảnh này không có nội dung để nhập.")
    data = section(sheet, slot)
    if photo:
        from .studio import save_raw
        data["photo"] = save_raw(session, sheet.client_id, user.full_name, photo,
                                 "ảnh hộp mực", sheet.title).file
    texts: list[str] = []
    if slot == "04":
        for k in ("fit", "features", "notes"):
            data[k] = _lines(form.get(k))
            texts += data[k]
    else:
        data.update(oem=_clean(form.get("oem"), 80), note=_clean(form.get("note"), 140), compat="", rows=[])
        texts = [data["oem"], data["note"]]
    check_claims(*texts)
    if texts:
        check_text(_Probe(sheet), *texts)
    sheet.extra = {**(sheet.extra or {}), EXTRA_KEY[slot]: data}
    _log(sheet, user.full_name, f"Sửa nội dung ảnh {slot}")
    if not sheet.batch:
        sheet.batch = f"BO-{datetime.now():%y%m%d}-{secrets.token_hex(2)}"
    locked = _refresh(session, user, sheet, (slot,))
    session.commit()
    if not ready(sheet, slot):
        raise BusinessError("NOT_READY", "Đã lưu, nhưng chưa ghép được ảnh " + slot + ". " + WAITING.get(slot, ""))
    if locked:
        raise BusinessError("LOCKED", f"Đã lưu nội dung, nhưng ảnh {slot} đã duyệt nên chưa ghép lại. Mở phiếu bấm "
                                      "\"Về đang làm\" rồi lưu lại ở đây để ghép bản mới.")
    return sheet


def add_slot(session: Session, user: User, sheet_id: int, slot: str) -> ProductSheet:
    """Làm lại một ô đã xóa phiếu (chỉ các ô có mẫu)."""
    sheet = get_sheet(session, user, sheet_id)
    if slot not in SLOTS or not ready(sheet, slot):
        raise BusinessError("NOT_READY", WAITING.get(slot, "Ô này chưa làm được."))
    if slot in set_projects(session, sheet):
        raise BusinessError("EXISTS", f"Ảnh {slot} đã có phiếu.")
    _new_slot(session, user, sheet, slot)
    session.commit()
    return sheet


# ---------- Xem bộ ----------

def latest_image(p: MediaProject) -> MediaAsset | None:
    imgs = [a for a in p.assets if a.kind == "ANH" and a.size == SIZE]
    return imgs[-1] if imgs else None


def overview(session: Session, sheet: ProductSheet) -> list[dict]:
    projects = set_projects(session, sheet)
    out = []
    for slot, (key, label, template) in SLOTS.items():
        p = projects.get(slot)
        a = latest_image(p) if p else None
        note = ""
        if p is None:
            note = WAITING.get(slot, "Phiếu ảnh này đã bị xóa.")
        elif a is None and p.ai_task == CHOOSE_TASK and p.ai_status != "FAILED":
            note = "Codex trên Z2 đang soạn chữ, xong sẽ tự ghép."
        elif a is None:
            note = ("AI trên Z2 đang đối chiếu thông số với web, xong sẽ tự tick và ghép ảnh."
                    if template == "THONG_SO" and not p.specs else "Chưa ghép được, mở phiếu để xem lý do.")
        if p is None and sheet.batch and ready(sheet, slot):
            note = "Đã đủ tư liệu, bấm Tạo lại phiếu."
        is_stale = bool(p is not None and p.status == "DONE" and stale(p, sheet))
        if is_stale:
            note = "Hồ sơ đã đổi sau khi duyệt ảnh này: bấm Làm lại ảnh để ghép bản mới."
        out.append({"slot": slot, "key": key, "label": label, "template": template, "project": p, "asset": a,
                    "file": f"{sheet.file_slug}-{slot}-{key}", "note": note, "stale": is_stale})
    return out


def ready_to_download(rows: list[dict]) -> tuple[bool, str]:
    made = [r for r in rows if r["project"] and (r["slot"] != "04" or r["asset"] or r["project"].layout)]
    if not made or any(r["asset"] is None for r in made):
        return False, "Còn ảnh chưa ghép xong."
    if any(r["project"].status != "DONE" for r in made):
        return False, "Duyệt các ảnh trong bộ rồi mới tải về đăng được."
    return True, ""


# ---------- Đưa cả bộ lên web ----------

def approved_rows(rows: list[dict]) -> list[dict]:
    """Ảnh đã duyệt xong (vào Thư viện) theo thứ tự ô: chỉ những ảnh này mới được đưa lên web."""
    return [r for r in rows if r["project"] is not None and r["project"].status == "DONE" and r["asset"] is not None]


def web_state(sheet: ProductSheet) -> dict:
    return dict((sheet.extra or {}).get("web") or {})


def publish(session: Session, user: User, sheet_id: int, drop_old: bool = False, http=None) -> ProductSheet:
    """Đưa các ảnh đã duyệt lên trang sản phẩm (không cần đủ bộ): ảnh đầu (thường là 01) làm ảnh đại diện, các ảnh
    sau đầu album theo thứ tự; ảnh cũ để sau
    (hoặc gỡ khỏi album nếu `drop_old`, ảnh vẫn còn trong thư viện WordPress). Ghi danh sách ảnh cũ để hoàn tác."""
    from .alt_seo import clean_alt
    from .studio import _owner
    sheet = get_sheet(session, user, sheet_id)
    _owner(user)
    rows = approved_rows(overview(session, sheet))  # không cần đủ bộ (anh Tuấn 13/11): ảnh nào đã duyệt thì đưa ảnh đó
    if not rows:
        raise BusinessError("NOT_APPROVED", "Chưa có ảnh nào được duyệt. Duyệt ít nhất một ảnh rồi mới đưa lên web.")
    if web_state(sheet).get("new"):
        raise BusinessError("ALREADY", "Bộ ảnh này đã đưa lên web. Bấm Hoàn tác trước nếu muốn đưa lại.")
    wp = wordpress_for(session, sheet.client_id, http)
    old = wp.product_image_ids(sheet.product_ref)
    new_ids, srcs = [], []
    for r in rows:
        with Image.open(path_of(r["asset"].file)) as src:
            data = _webp(src.convert("RGB"))
        alt = clean_alt(f"{sheet.title} - {r['label']}")
        media = wp.upload_media(data, f"{r['file']}.webp", alt, "image/webp")
        r["asset"].wp_media_id = media["id"]
        new_ids.append(media["id"])
        srcs.append(media["src"])
    keep = [] if drop_old else [i for i in old if i not in new_ids]
    wp.set_product_images(sheet.product_ref, new_ids + keep)
    sheet.extra = {**(sheet.extra or {}), "web": {"old": old, "new": new_ids, "srcs": srcs, "drop_old": drop_old,
                                                   "at": _now(), "by": user.full_name}}
    _log(sheet, user.full_name, f"Đưa {len(new_ids)} ảnh lên trang sản phẩm"
                                + (" (gỡ ảnh cũ khỏi album)" if drop_old else ""))
    from . import audit
    audit.log(session, user.id, "media.set_publish", sheet.client_id, sheet_id=sheet.id, product=sheet.product_ref,
              old=old, new=new_ids)
    session.commit()
    return sheet


def undo_publish(session: Session, user: User, sheet_id: int, http=None) -> ProductSheet:
    """Đặt lại đúng danh sách ảnh cũ của sản phẩm. Ai đó đã sửa ảnh trên web sau khi đưa lên thì không đụng."""
    from .studio import _owner
    sheet = get_sheet(session, user, sheet_id)
    _owner(user)
    state = web_state(sheet)
    if not state.get("new"):
        raise BusinessError("NOT_PUBLISHED", "Bộ ảnh chưa đưa lên web.")
    wp = wordpress_for(session, sheet.client_id, http)
    now = wp.product_image_ids(sheet.product_ref)
    if now[:len(state["new"])] != state["new"]:
        raise BusinessError("WEB_CHANGED", "Ảnh sản phẩm trên web đã bị sửa sau khi đưa bộ ảnh lên. Sửa tay trong "
                                           "wp-admin để không mất thay đổi đó.")
    wp.set_product_images(sheet.product_ref, state["old"])
    extra = dict(sheet.extra or {})
    extra.pop("web", None)
    sheet.extra = extra
    _log(sheet, user.full_name, "Hoàn tác: đặt lại ảnh cũ của sản phẩm trên web")
    from . import audit
    audit.log(session, user.id, "media.set_undo", sheet.client_id, sheet_id=sheet.id, product=sheet.product_ref)
    session.commit()
    return sheet


# ---------- Làm nhiều sản phẩm một lượt ----------

MANY_MAX = 20


def create_many(session: Session, user: User, client_id: int, products: list[dict], http=None) -> tuple[int, list[str]]:
    """Làm bộ ảnh cho nhiều sản phẩm: mỗi sản phẩm một hồ sơ + phiếu ảnh 01 (và các ô đã đủ tư liệu)."""
    if not products:
        raise BusinessError("NOTHING_CHOSEN", "Tick chọn ít nhất một sản phẩm.")
    if len(products) > MANY_MAX:
        raise BusinessError("TOO_MANY", f"Mỗi lượt tối đa {MANY_MAX} sản phẩm.")
    done, skipped = 0, []
    for pr in products:
        try:
            create_set(session, user, client_id, pr, http)
            done += 1
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
            skipped.append(f"{pr.get('name', '')[:60]}: {e.message}")
    return done, skipped


def progress(session: Session, sheet: ProductSheet) -> dict:
    rows = overview(session, sheet)
    made = [r for r in rows if r["asset"] is not None]
    return {"made": len(made), "approved": sum(1 for r in made if r["project"].status == "DONE"),
            "on_web": bool(web_state(sheet).get("new"))}


# ---------- Xuất file ----------

def contact_sheet(sheet: ProductSheet, rows: list[dict], tile: int = 540) -> Image.Image:
    """Ảnh tổng hợp xem cả bộ: 3 ô trên, 2 ô dưới, ô chưa có ảnh ghi lý do."""
    brand = sheet.client.brand
    primary, navy = palette(list(brand.colors or []) if brand else [])
    gap, head, cap = 24, 96, 56
    W = tile * 3 + gap * 4
    H = head + (tile + cap) * 2 + gap * 3
    im = Image.new("RGB", (W, H), (242, 244, 247))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, W, head), fill=navy)
    d.text((gap, head / 2), f"{sheet.title} · bộ ảnh sản phẩm", font=font("Bold", 34), fill=(255, 255, 255),
           anchor="lm")
    for i, r in enumerate(rows):
        row, col = divmod(i, 3)
        x = gap + col * (tile + gap) + (row * (tile + gap) // 2 if row else 0)
        y = head + gap + row * (tile + cap + gap)
        if r["asset"] is not None:
            with Image.open(path_of(r["asset"].file)) as src:
                im.paste(src.convert("RGB").resize((tile, tile), Image.LANCZOS), (x, y))
        else:
            d.rectangle((x, y, x + tile, y + tile), fill=(255, 255, 255), outline=(208, 213, 221), width=3)
            _wrap(d, r["note"] or "Chưa có ảnh", x + 36, y + tile / 2, tile - 72)
        d.rectangle((x, y + tile, x + tile, y + tile + cap), fill=primary if r["asset"] is not None else (152, 162, 179))
        d.text((x + 20, y + tile + cap / 2), f"{r['slot']} · {r['label']}", font=font("Bold", 26),
               fill=(255, 255, 255), anchor="lm")
    return im


def _wrap(d, text: str, x: float, cy: float, width: float) -> None:
    f = font("Regular", 26)
    lines, cur = [], ""
    for w in text.split():
        trial = f"{cur} {w}".strip()
        if d.textlength(trial, font=f) > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    lines.append(cur)
    y = cy - len(lines) * 19
    for ln in lines:
        d.text((x, y), ln, font=f, fill=(102, 112, 133))
        y += 38


def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _webp(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "WEBP", quality=WEBP_QUALITY, method=6)
    return buf.getvalue()


def source_json(sheet: ProductSheet, rows: list[dict]) -> dict:
    """File nguồn của bộ: đủ để làm lại hoặc nhân bản sang sản phẩm khác."""
    return {
        "san_pham": {"ma": sheet.product_ref, "ten": sheet.title, "link": sheet.url},
        "ten_file": sheet.file_slug, "loi_moi": CTAS.get(sheet.cta, ""), "co_anh": "1080x1080",
        "thong_so": [{"nhan": r["label"], "gia_tri": r["value"], "nguon": r["source"], "da_xac_nhan": r["ok"]}
                     for r in sheet.rows or []],
        "anh": [{"so": r["slot"], "ten": r["label"], "file": r["file"], "mau": r["template"],
                 "phieu": r["project"].id if r["project"] else None,
                 "chu_lon": r["project"].headline if r["project"] else "",
                 "o_thong_so": list(r["project"].specs or []) if r["project"] else [],
                 "noi_dung": dict(r["project"].layout or {}) if r["project"] else {}} for r in rows],
    }


def zip_set(session: Session, user: User, sheet_id: int) -> tuple[bytes, str]:
    """Tải cả bộ: mỗi ảnh PNG + WebP đúng tên, ảnh tổng hợp, file nguồn JSON."""
    sheet = get_sheet(session, user, sheet_id)
    rows = overview(session, sheet)
    ok, why = ready_to_download(rows)
    if not ok:
        raise BusinessError("NOT_APPROVED", why)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in rows:
            if r["asset"] is None:
                continue
            with Image.open(path_of(r["asset"].file)) as src:
                im = src.convert("RGB")
            z.writestr(f"png/{r['file']}.png", _png(im))
            z.writestr(f"webp/{r['file']}.webp", _webp(im))
        sheet_im = contact_sheet(sheet, rows)
        out = io.BytesIO()
        sheet_im.save(out, "JPEG", quality=88, optimize=True)
        z.writestr(f"{sheet.file_slug}-tong-hop.jpg", out.getvalue())
        z.writestr(f"{sheet.file_slug}-nguon.json", json.dumps(source_json(sheet, rows), ensure_ascii=False, indent=2))
    return buf.getvalue(), f"{sheet.file_slug}-bo-anh.zip"


def zip_zalo(session: Session, user: User, sheet_id: int) -> tuple[bytes, str]:
    """Bộ ảnh nhẹ để nhân viên gửi khách qua Zalo: JPG 1080, đánh số theo thứ tự, chỉ ảnh đã duyệt."""
    sheet = get_sheet(session, user, sheet_id)
    rows = overview(session, sheet)
    ok, why = ready_to_download(rows)
    if not ok:
        raise BusinessError("NOT_APPROVED", why)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for r in rows:
            if r["asset"] is None:
                continue
            with Image.open(path_of(r["asset"].file)) as src:
                out = io.BytesIO()
                src.convert("RGB").save(out, "JPEG", quality=85, optimize=True, progressive=True)
            z.writestr(f"{r['file']}.jpg", out.getvalue())
    return buf.getvalue(), f"{sheet.file_slug}-zalo.zip"


def contact_jpeg(session: Session, user: User, sheet_id: int) -> bytes:
    sheet = get_sheet(session, user, sheet_id)
    out = io.BytesIO()
    contact_sheet(sheet, overview(session, sheet)).save(out, "JPEG", quality=85)
    return out.getvalue()

