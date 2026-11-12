"""Bộ ảnh sản phẩm: mỗi sản phẩm một bộ 5 ảnh vuông cùng khung, tên file chuẩn, xuất PNG + WebP + ảnh tổng hợp.

Bộ = các phiếu Xưởng ảnh cùng mã lô (media_projects.batch = "BO-…"), mỗi phiếu một ô (set_slot "01".."05").
Thông số in lên ảnh lấy từ hồ sơ sản phẩm (product_sheets): mỗi dòng có nguồn, chỉ dòng người duyệt đã tick
"đã xác nhận" mới in. Không dựng ảnh mặt sau, không đoán mã mực: ô nào thiếu tư liệu thật thì để trống và báo.

Đợt 1 làm ảnh 01 (sản phẩm nền trắng) và 03 (thông số). Ảnh 02, 04, 05 là các mẫu của đợt 2.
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
MAX_ON_IMAGE = 5  # ảnh 03 tối đa 5 ô thông số để chữ đủ to khi xem trên điện thoại
MAX_ROWS = 30
CTAS = {"TU_VAN": "Liên hệ tư vấn", "BAO_GIA": "Yêu cầu báo giá"}
SOURCES = ("Web", "Hãng", "Nhập tay")
# Ô trong bộ: số → (đuôi tên file, tên ô, mẫu Xưởng ảnh; None = mẫu chưa có, làm ở đợt 2)
SLOTS = {
    "01": ("san-pham", "Ảnh sản phẩm", "ANH_SP"),
    "02": ("ket-noi", "Mặt sau và cổng kết nối", None),
    "03": ("thong-so", "Giới thiệu thông số", "THONG_SO"),
    "04": ("chon-mua", "Tư vấn chọn mua", None),
    "05": ("muc-tuong-thich", "Mực tương thích", None),
}
WAITING = {
    "02": "Cần ảnh chụp thật mặt sau máy (thấy rõ cổng). Mẫu chú thích cổng làm ở đợt 2.",
    "04": "Mẫu tư vấn chọn mua làm ở đợt 2, chữ soạn từ thông số đã xác nhận.",
    "05": "Cần ảnh hộp mực thật và mã mực đã xác nhận. Mẫu mực tương thích làm ở đợt 2.",
}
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


def confirmed(sheet: ProductSheet) -> list[list[str]]:
    """Thông số in lên ảnh 03: dòng đã xác nhận, theo thứ tự trong hồ sơ, tối đa MAX_ON_IMAGE ô."""
    return [[r["value"], r["label"]] for r in sheet.rows or [] if r.get("ok") and r.get("value")][:MAX_ON_IMAGE]


def get_sheet(session: Session, user: User, sheet_id: int) -> ProductSheet:
    sheet = session.get(ProductSheet, sheet_id)
    if sheet is None:
        raise BusinessError("NOT_FOUND", "Không thấy hồ sơ sản phẩm.", status=404)
    get_client(session, user, sheet.client_id)
    return sheet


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
    current = set_projects(session, sheet)
    if not current or all(p.status == "DONE" for p in current.values()):
        sheet.batch = f"BO-{datetime.now():%y%m%d}-{secrets.token_hex(2)}"
        _log(sheet, user.full_name, f"Mở bộ ảnh {sheet.batch}")
        current = {}
    session.flush()
    for slot in ("01", "03"):
        if slot not in current:
            _new_slot(session, user, sheet, slot)
    session.commit()
    return sheet


def _new_slot(session: Session, user: User, sheet: ProductSheet, slot: str) -> MediaProject:
    from .studio import _log as plog
    from .studio import _new
    p = _new(sheet.client_id, user.full_name, "SAN_PHAM", sheet.title, sheet.text, sheet.product_ref, sheet.url,
             "SAN_PHAM")
    p.template, p.sizes, p.batch, p.set_slot = SLOTS[slot][2], [SIZE], sheet.batch, slot
    p.headline, p.subline, p.tag, p.show_phone = sheet.title[:200], "", "", True
    p.photo1 = sheet.photo
    _sync(p, sheet)
    plog(p, user.full_name, f"Ảnh {slot} của bộ ảnh {sheet.batch}")
    session.add(p)
    session.flush()
    _render(session, p, user.full_name)
    return p


def _sync(p: MediaProject, sheet: ProductSheet) -> None:
    if p.template == "THONG_SO":
        p.specs = confirmed(sheet)
        p.cta = CTAS.get(sheet.cta, CTAS["TU_VAN"])


def _render(session: Session, p: MediaProject, actor: str) -> None:
    """Ghép thử; ảnh 03 chưa có thông số nào đã xác nhận thì chưa ghép (không in thông số chưa kiểm)."""
    from .studio_auto import _try_render
    if p.template == "THONG_SO" and not p.specs:
        return
    _try_render(session, p, actor)


# ---------- Hồ sơ thông số ----------

def save_sheet(session: Session, user: User, sheet_id: int, form: dict) -> ProductSheet:
    """Lưu bảng thông số + lời mời + tên file, rồi ghép lại ảnh 03 nếu phiếu còn đang làm.

    form: label/value/source là list cùng độ dài; ok là list số thứ tự dòng đã tick; up/down/drop: số dòng.
    """
    sheet = get_sheet(session, user, sheet_id)
    labels, values, srcs = (list(form.get(k) or []) for k in ("label", "value", "source"))
    ok = {str(i) for i in form.get("ok") or []}
    rows = []
    for i, (lab, val) in enumerate(zip(labels, values)):
        lab, val = _clean(lab, 60), _clean(val, 120)
        if not val:
            continue
        src = _clean(srcs[i] if i < len(srcs) else "", 60) or "Nhập tay"
        rows.append({"label": lab, "value": val, "source": src, "ok": str(i) in ok, "_i": str(i)})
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
    _log(sheet, user.full_name, f"Sửa thông số ({sum(r['ok'] for r in rows)} dòng đã xác nhận)")
    _refresh(session, user, sheet)
    session.commit()
    return sheet


class _Probe:
    """Đủ cho images.check_text khi bộ chưa có phiếu ảnh 03."""
    def __init__(self, sheet: ProductSheet):
        self.client = sheet.client


def _refresh(session: Session, user: User, sheet: ProductSheet) -> None:
    from .studio import EDITABLE, _back_to_draft
    p = set_projects(session, sheet).get("03")
    if p is None or p.status not in EDITABLE:
        return
    before = (list(p.specs or []), p.cta)
    _sync(p, sheet)
    if (list(p.specs or []), p.cta) != before or not [a for a in p.assets if a.kind == "ANH"]:
        _back_to_draft(session, p, user.full_name, "Thông số trong hồ sơ sản phẩm đổi")
        _render(session, p, user.full_name)


def add_slot(session: Session, user: User, sheet_id: int, slot: str) -> ProductSheet:
    """Làm lại một ô đã xóa phiếu (chỉ các ô có mẫu)."""
    sheet = get_sheet(session, user, sheet_id)
    if slot not in SLOTS or SLOTS[slot][2] is None:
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
        elif a is None:
            note = ("Tick xác nhận ít nhất một thông số để ghép ảnh."
                    if template == "THONG_SO" and not p.specs else "Chưa ghép được, mở phiếu để xem lý do.")
        out.append({"slot": slot, "key": key, "label": label, "template": template, "project": p, "asset": a,
                    "file": f"{sheet.file_slug}-{slot}-{key}", "note": note})
    return out


def ready_to_download(rows: list[dict]) -> tuple[bool, str]:
    made = [r for r in rows if r["project"]]
    if not made or any(r["asset"] is None for r in made):
        return False, "Còn ảnh chưa ghép xong."
    if any(r["project"].status != "DONE" for r in made):
        return False, "Duyệt các ảnh trong bộ rồi mới tải về đăng được."
    return True, ""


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
                 "o_thong_so": list(r["project"].specs or []) if r["project"] else []} for r in rows],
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


def contact_jpeg(session: Session, user: User, sheet_id: int) -> bytes:
    sheet = get_sheet(session, user, sheet_id)
    out = io.BytesIO()
    contact_sheet(sheet, overview(session, sheet)).save(out, "JPEG", quality=85)
    return out.getvalue()

