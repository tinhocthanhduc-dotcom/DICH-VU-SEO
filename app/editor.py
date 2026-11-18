"""Trình sửa ảnh trên trình duyệt (Xưởng ảnh, Thư viện): cắt, xoay, lật, chữ, màu, tẩy, layer, AI sửa ảnh.

Việc vẽ chạy hết trong trình duyệt (Fabric.js, miễn phí, để sẵn trong app/web/static). Máy chủ chỉ:
- Lưu ảnh đã sửa thành **bản mới** trong Tư liệu gốc, nhớ bản trước (parent_id) để xem lịch sử, quay lại bản cũ.
  Ảnh cũ không bị ghi đè.
- Ảnh sửa tay không tải về đăng thẳng được: phải qua phiếu Xưởng ảnh và được duyệt như mọi ảnh khác.
  · Sửa ảnh gốc của một phiếu đang làm: phiếu dùng bản mới và ghép lại ngay.
  · Sửa ảnh ghép của phiếu đang làm: phiếu chuyển sang mẫu "Giữ nguyên ảnh" đúng cỡ đó, dùng bản đã sửa.
  · Sửa ảnh thành phẩm trong Thư viện (hoặc chọn "Làm phiếu duyệt"): tạo phiếu mới "Giữ nguyên ảnh".
- AI sửa ảnh chạy trên Z2, không tốn API: tách nền (rembg, dùng chung cutout.py) và tự làm đẹp (cân sáng, làm nét).
"""
import io

from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import cutout
from .errors import BusinessError
from .images import SIZES, _clean, _open_upload, save_photo, size_dims
from .models import MEDIA_PURPOSES, MediaAsset, MediaProject, User
from .studio import EDITABLE, _back_to_draft, _log, get_asset, get_project

MODES = ("goc", "phieu")
HISTORY_MAX = 30


def _note(note: str) -> str:
    return _clean(note or "Sửa ảnh", 300) or "Sửa ảnh"


def size_key(w: int, h: int) -> str:
    """Cỡ của ảnh đã sửa: trùng cỡ có sẵn thì dùng mã đó, không thì cỡ tùy chỉnh, ngoài giới hạn thì rỗng."""
    for k, v in SIZES.items():
        if (v[1], v[2]) == (w, h):
            return k
    key = f"{w}x{h}"
    return key if size_dims(key) else ""


def context(session: Session, user: User, asset_id: int, project_id: int | None = None) -> dict:
    """Dữ liệu cho trang sửa: ảnh, phiếu đi kèm (nếu sửa từ phiếu), các bản trước/sau để xem lịch sử."""
    a = get_asset(session, user, asset_id)
    if a.kind == "VID":
        raise BusinessError("NOT_IMAGE", "Đây là video, trình sửa ảnh chỉ sửa ảnh.")
    p = None
    if project_id:
        p = get_project(session, user, project_id)
        if p.client_id != a.client_id:
            raise BusinessError("NOT_FOUND", "Ảnh này không thuộc phiếu đã chọn.", status=404)
    return {"asset": a, "project": p, "role": role(a, p), "versions": versions(session, a)}


def role(a: MediaAsset, p: MediaProject | None) -> str:
    """Lưu xong thì ảnh đi đâu: PHOTO (ảnh gốc của phiếu), PREVIEW (ảnh ghép của phiếu), NEW (phiếu mới) hay GOC."""
    if p is not None and p.status in EDITABLE:
        if a.file == p.photo1:
            return "PHOTO"
        if a.project_id == p.id and a.kind == "ANH":
            return "PREVIEW"
    return "NEW" if a.kind == "ANH" else "GOC"


def versions(session: Session, a: MediaAsset) -> list[MediaAsset]:
    """Mọi bản của cùng một ảnh gốc, cũ trước mới sau (tối đa HISTORY_MAX)."""
    root, seen = a, {a.id}
    while root.parent_id and len(seen) < HISTORY_MAX:
        parent = session.get(MediaAsset, root.parent_id)
        if parent is None or parent.id in seen:
            break
        seen.add(parent.id)
        root = parent
    out, todo = [root], [root.id]
    while todo and len(out) < HISTORY_MAX:
        kids = session.scalars(select(MediaAsset).where(MediaAsset.parent_id.in_(todo))
                               .order_by(MediaAsset.id)).all()
        kids = [k for k in kids if k.id not in {o.id for o in out}]
        out += kids
        todo = [k.id for k in kids]
    return sorted(out[:HISTORY_MAX], key=lambda x: x.id)


def save_edit(session: Session, user: User, asset_id: int, data: bytes | None, note: str = "",
              project_id: int | None = None, mode: str = "goc") -> str:
    """Lưu ảnh đã sửa thành bản mới, trả về địa chỉ trang mở tiếp."""
    if not data:
        raise BusinessError("NO_FILE", "Chưa nhận được ảnh đã sửa, anh bấm Lưu lại.")
    ctx = context(session, user, asset_id, project_id)
    src, p, where = ctx["asset"], ctx["project"], ctx["role"]
    note = _note(note)
    rel = save_photo(src.client_id, data, "ảnh đã sửa")
    new = MediaAsset(client_id=src.client_id, kind="GOC", file=rel, headline=src.headline,
                     description=(src.description or src.headline or "Ảnh đã sửa")[:500],
                     tags=list(dict.fromkeys([*(src.tags or []), "đã sửa"]))[:20], status="READY",
                     parent_id=src.id, edit_note=note, created_by=user.full_name)
    session.add(new)
    from .images import path_of
    with Image.open(path_of(rel)) as im:
        w, h = im.size
    if where == "PHOTO":
        p.photo1 = rel
        p.qc = {}
        _back_to_draft(session, p, user.full_name, f"Sửa tay ảnh gốc: {note}")
        _render(session, p, user)
        session.commit()
        return f"/xuong-anh/{p.id}#ket-qua"
    if where == "PREVIEW":
        size = src.size if size_dims(src.size) == (w, h) else size_key(w, h)
        if not size:
            raise BusinessError("BAD_SIZE", "Ảnh sau khi cắt quá nhỏ hoặc quá dài để làm ảnh đăng "
                                            "(mỗi cạnh 300–4000 điểm ảnh).")
        if p.ai_status == "QUEUED":
            p.ai_task = p.ai_status = p.ai_error = ""
        p.template, p.sizes, p.photo1, p.qc = "GIU_NGUYEN", [size], rel, {}
        _back_to_draft(session, p, user.full_name, f"Sửa tay ảnh ghép (chuyển sang Giữ nguyên ảnh): {note}")
        _render(session, p, user)
        session.commit()
        return f"/xuong-anh/{p.id}#ket-qua"
    if where == "NEW" or mode == "phieu":
        size = size_key(w, h)
        if not size:
            raise BusinessError("BAD_SIZE", "Ảnh quá nhỏ hoặc quá dài để làm ảnh đăng (mỗi cạnh 300–4000 điểm ảnh). "
                                            "Anh đổi cỡ khung ở cột Thuộc tính rồi lưu lại.")
        origin = src.project
        purpose = origin.purpose if origin is not None and origin.purpose in MEDIA_PURPOSES else "FACEBOOK"
        title = src.headline or src.description or f"Ảnh sửa từ #{src.id}"
        np = MediaProject(client_id=src.client_id, source_type="TU_DO", source_title=title[:300],
                          source_text=(origin.source_text if origin is not None else "")[:5000],
                          source_url=origin.source_url if origin is not None else "", purpose=purpose,
                          template="GIU_NGUYEN", sizes=[size], tag="", headline=src.headline, subline="",
                          show_phone=False, photo1=rel, status="DRAFT", history=[], qc={}, ai_tries=0,
                          created_by=user.full_name)
        _log(np, user.full_name, f"Tạo phiếu từ ảnh sửa tay #{src.id}", note)
        session.add(np)
        session.flush()
        _render(session, np, user)
        session.commit()
        return f"/xuong-anh/{np.id}#ket-qua"
    session.commit()
    return f"/thu-vien?khach={new.client_id}&loai=GOC#a{new.id}"


def _render(session: Session, p: MediaProject, user: User) -> None:
    from .studio_auto import _try_render
    _try_render(session, p, user.full_name)


# ---------- AI sửa ảnh trên Z2 ----------

def _png(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=False)
    return buf.getvalue()


def remove_background(data: bytes) -> bytes:
    """Tách nền, giữ nguyên khổ ảnh (để ảnh mới nằm đúng chỗ cũ trên khung). Trả PNG nền trong suốt."""
    im = _open_upload(data, "ảnh")
    has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    flat = im.convert("RGBA")
    if has_alpha:  # ảnh đã có chỗ trong suốt (vd. đã tách một lần): đặt lên nền trắng rồi tách lại
        bg = Image.new("RGB", flat.size, (255, 255, 255))
        bg.paste(flat, mask=flat)
        flat = bg
    rgb = flat.convert("RGB")
    rgba = cutout._rembg(rgb)
    if rgba is not None:
        rgba.putalpha(cutout.main_region(rgba.getchannel("A").point(lambda v: 0 if v < 24 else v)))
    else:
        rgba = cutout._on_white(rgb)
    if rgba is None:
        raise BusinessError("CUT_FAILED", "Không tách được nền ảnh này: nền lộn xộn mà máy chưa có mô hình tách nền. "
                                          "Anh dùng ảnh chụp trên nền trơn, hoặc dùng Tẩy.")
    box = rgba.getchannel("A").point(lambda v: 255 if v >= 24 else 0).getbbox()
    if not box or (box[2] - box[0]) * (box[3] - box[1]) < cutout.MIN_AREA * rgb.width * rgb.height:
        raise BusinessError("CUT_FAILED", "Không thấy vật chính trong ảnh để tách nền.")
    return _png(rgba)


def enhance(data: bytes) -> bytes:
    """Tự làm đẹp: cân sáng tối tự động, tăng màu nhẹ, làm nét. Giữ chỗ trong suốt nếu có."""
    im = _open_upload(data, "ảnh").convert("RGBA")
    alpha = im.getchannel("A")
    rgb = ImageOps.autocontrast(im.convert("RGB"), cutoff=1, preserve_tone=True)
    rgb = ImageEnhance.Color(rgb).enhance(1.08)
    rgb = rgb.filter(ImageFilter.UnsharpMask(radius=1.6, percent=60, threshold=3))
    rgb.putalpha(alpha)
    return _png(rgb)
