"""Ảnh theo khung thương hiệu, gắn với bài. Duyệt bài là duyệt luôn ảnh; thêm hay xóa ảnh thì bài quay về Có nháp.

Ảnh gốc tải lên, logo và ảnh đã ghép nằm trong thư mục ảnh (SEO_MEDIA_DIR), chia theo khách: kh<id>/...
Tên file do app tự đặt, không dùng tên người dùng gửi lên.
"""
import io
import re
import uuid
import warnings
from pathlib import Path

from PIL import Image, ImageOps

try:  # ảnh HEIC của iPhone (Thư viện ảnh chụp thật)
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:  # pragma: no cover - máy chưa cài pillow-heif thì chỉ nhận JPG/PNG/WebP
    pass
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .config import get_settings
from .content import _PRICE, _MINUTES, EDITABLE, _event, get_item
from .errors import BusinessError
from .image_render import Design, render
from .models import BrandProfile, ContentImage, ContentItem, User

# Mẫu: (tên, mô tả, số ảnh cần, nhãn gợi ý)
TEMPLATES = {
    "SAN_PHAM": ("Sản phẩm", "1 ảnh sản phẩm (nên nền trắng) + tên sản phẩm, dải màu thương hiệu, hotline", 1, ""),
    "TRUOC_SAU": ("Trước và sau", "2 ảnh thợ chụp đặt cạnh nhau + tên lỗi đã xử lý", 2, ""),
    "MEO": ("Mẹo / bài viết", "Ảnh minh họa phủ kín + tiêu đề bài chữ lớn (không có ảnh thì nền màu)", 0, "Mẹo hay"),
    "UU_DAI": ("Ưu đãi / thông báo", "Nền màu thương hiệu, chữ lớn, hotline nổi bật; ảnh không bắt buộc", 0, "Ưu đãi"),
    "CHI_LOGO": ("Chỉ logo (ảnh web)", "Ảnh gốc trên nền trắng, logo nhỏ ở góc, không có chữ: ảnh đại diện, album, "
                 "ảnh trong bài trên web", 1, ""),
    "SP_NEN": ("Sản phẩm trên nền AI", "Ảnh sản phẩm thật (tự tách nền) đặt lên nền AI vẽ, chữ và hotline in bằng "
               "máy: banner, ảnh bìa, bài mạng xã hội. AI chỉ vẽ nền, không vẽ sản phẩm", 1, ""),
    "THONG_SO": ("Thông số sản phẩm", "Ảnh sản phẩm thật (tự tách nền) + tối đa 8 ô thông số có icon, khẩu hiệu dải "
                 "màu chính, chân trang có web, hotline và nút liên hệ: ảnh sản phẩm web, Facebook, Zalo", 1,
                 ""),
    "GIU_NGUYEN": ("Giữ nguyên ảnh (ảnh web)", "Ảnh gốc đặt vừa khung trên nền trắng, không logo, không chữ: dùng khi "
                   "thay hoặc thêm ảnh trên web bằng ảnh có sẵn", 1, ""),
    "ANH_SP": ("Ảnh sản phẩm nền trắng (bộ ảnh)", "Ảnh sản phẩm thật, cắt bỏ lề trắng thừa rồi đặt giữa khung trắng, "
               "máy chiếm phần lớn khung, không logo, không chữ: ảnh 01 của bộ ảnh sản phẩm", 1, ""),
    "KHUNG_SP": ("Ảnh sản phẩm có khung (bộ ảnh)", "Ảnh sản phẩm thật trong khung cùng kiểu mẫu Thông số: logo, logo hãng,"
                 " tên máy, chân trang web, hotline, nút liên hệ; không có ô thông số: ảnh 02 của bộ ảnh sản phẩm", 1, ""),
    "KET_NOI": ("Mặt sau và cổng kết nối (bộ ảnh)", "Ảnh chụp thật mặt sau máy + điểm đánh số và chú thích cổng, "
                "cùng khung với mẫu Thông số: ảnh 02 của bộ ảnh sản phẩm", 1, ""),
    "CHON_MUA": ("Tư vấn chọn mua (bộ ảnh)", "Ba khối Phù hợp với / Đặc điểm khi dùng / Lưu ý trước khi mua, chữ người "
                 "duyệt nhập: ảnh 04 của bộ ảnh sản phẩm", 0, ""),
    "MUC": ("Hộp mực (bộ ảnh)", "Ảnh hộp mực thật lớn + tên mực + ghi chú ngắn, cùng khung với mẫu Thông số: ảnh 05 của bộ ảnh sản phẩm", 1, ""),
}
# Mẫu đã bỏ khỏi danh sách chọn (anh Tuấn 12/11/2026). Phiếu cũ đang dùng vẫn ghép được, không chọn mới.
RETIRED = {"TRUOC_SAU", "UU_DAI", "CHI_LOGO", "SP_NEN", "KET_NOI"}  # KET_NOI: bỏ ô mặt sau khỏi bộ ảnh
PICKABLE = {k: v for k, v in TEMPLATES.items() if k not in RETIRED}
NO_TEXT = {"CHI_LOGO", "GIU_NGUYEN", "ANH_SP"}
CUT_TEMPLATES = {"SAN_PHAM", "CHI_LOGO", "SP_NEN", "THONG_SO", "KHUNG_SP"}  # mẫu sản phẩm: ảnh 1 được tách nền (khóa sản phẩm thật)
# Mẫu nền sáng: ảnh sản phẩm chụp sẵn trên nền trắng thì giữ nguyên ảnh gốc, không tách (máy in màu trắng trên nền
# trắng tách hay bị khoét mất thân máy, nhìn lóa). Chỉ mẫu đặt lên nền AI (SP_NEN) mới bắt buộc tách.
KEEP_WHITE = {"SAN_PHAM", "CHI_LOGO", "THONG_SO", "ANH_SP", "KHUNG_SP"}
# Cỡ có sẵn theo chỗ đăng: mã (tối đa 10 ký tự) → (tên, rộng, cao). Cỡ tùy chỉnh lưu dạng "1600x900".
SIZES = {
    "NGANG": ("Ảnh đại diện bài web", 1200, 630),
    "VUONG": ("Vuông (Facebook, Zalo, sản phẩm web)", 1080, 1080),
    "DOC": ("Dọc (Facebook, Instagram)", 1080, 1350),
    "STORY": ("Story / Reels (Facebook, Zalo, TikTok)", 1080, 1920),
    "BANNER": ("Banner web trang chủ", 1920, 600),
    "BANNER_NHO": ("Banner giữa trang / cuối bài", 1200, 400),
    "BIA_FB": ("Ảnh bìa Facebook / Zalo OA", 1640, 624),
    "GBP": ("Bài đăng Google Business", 1200, 900),
    "YOUTUBE": ("Ảnh bìa video YouTube", 1280, 720),
}
SIZE_GROUPS = {
    "Web": ["NGANG", "VUONG", "BANNER", "BANNER_NHO"],
    "Mạng xã hội": ["DOC", "STORY", "BIA_FB"],
    "Google, video": ["GBP", "YOUTUBE"],
}
CUSTOM_MIN, CUSTOM_MAX, CUSTOM_RATIO = 300, 4000, 5  # cỡ tùy chỉnh: mỗi cạnh 300–4000 px, dài gấp tối đa 5 lần rộng
_CUSTOM = re.compile(r"^(\d{3,4})x(\d{3,4})$")


def size_dims(key: str) -> tuple[int, int] | None:
    """(rộng, cao) của một cỡ có sẵn hoặc cỡ tùy chỉnh "RỘNGxCAO"; sai thì None."""
    if key in SIZES:
        return SIZES[key][1], SIZES[key][2]
    m = _CUSTOM.match(key or "")
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    if not (CUSTOM_MIN <= w <= CUSTOM_MAX and CUSTOM_MIN <= h <= CUSTOM_MAX) or max(w, h) > CUSTOM_RATIO * min(w, h):
        return None
    return w, h


def size_name(key: str) -> str:
    """Tên ngắn để hiện: "Ảnh đại diện bài web 1200×630", "Tùy chỉnh 1600×900"."""
    dims = size_dims(key)
    if dims is None:
        return key or ""
    return f"{SIZES[key][0] if key in SIZES else 'Tùy chỉnh'} {dims[0]}×{dims[1]}"


def size_short(key: str) -> str:
    """Nhãn gọn cho thẻ ảnh trong Thư viện: "Ngang 1200×630", "Dọc 1080×1350", "Vuông 1080×1080"."""
    dims = size_dims(key)
    if dims is None:
        return key or ""
    w, h = dims
    shape = "Vuông" if w == h else ("Ngang" if w > h else "Dọc")
    return f"{shape} {w}×{h}"


def custom_size(width, height) -> str:
    """Cỡ tùy chỉnh anh gõ vào → mã "RỘNGxCAO", báo lỗi dễ hiểu nếu ngoài giới hạn."""
    try:
        w, h = int(str(width).strip()), int(str(height).strip())
    except ValueError:
        raise BusinessError("BAD_SIZE", "Cỡ tùy chỉnh: gõ số điểm ảnh, ví dụ rộng 1600, cao 900.")
    key = f"{w}x{h}"
    if size_dims(key) is None:
        raise BusinessError("BAD_SIZE", f"Cỡ tùy chỉnh mỗi cạnh từ {CUSTOM_MIN} đến {CUSTOM_MAX} điểm ảnh, "
                                        f"cạnh dài không quá {CUSTOM_RATIO} lần cạnh ngắn.")
    return key


APPROVED = {"APPROVED", "ON_WEB_DRAFT", "PUBLISHED"}
MAX_UPLOAD = 15 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 50_000_000  # chặn ảnh "bom" làm tràn RAM máy chủ


def media_root() -> Path:
    return Path(get_settings().media_dir).resolve()


def path_of(rel: str) -> Path:
    p = (media_root() / rel).resolve()
    if media_root() not in p.parents:
        raise BusinessError("BAD_PATH", "Đường dẫn ảnh không hợp lệ.", status=404)
    return p


def _save(img: Image.Image, client_id: int, folder: str, fmt: str = "JPEG") -> str:
    ext = "png" if fmt == "PNG" else "jpg"
    rel = f"kh{client_id}/{folder}/{uuid.uuid4().hex}.{ext}"
    p = path_of(rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "PNG":
        img.save(p, "PNG", optimize=True)
    else:
        img.save(p, "JPEG", quality=90, optimize=True, progressive=True)
    return rel


def _open_upload(data: bytes, label: str = "ảnh") -> Image.Image:
    """Mở ảnh tải lên: kiểm tra đúng là ảnh, xoay theo EXIF (ảnh điện thoại), giới hạn cỡ."""
    if len(data) > MAX_UPLOAD:
        raise BusinessError("TOO_BIG", f"File {label} quá lớn (tối đa 15 MB).")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            img = Image.open(io.BytesIO(data))
            img.load()
        img = ImageOps.exif_transpose(img)
    except BusinessError:
        raise
    except Exception:
        raise BusinessError("NOT_IMAGE", f"File {label} không phải ảnh JPG/PNG/WebP/HEIC đọc được.")
    return img


def save_photo(client_id: int, data: bytes, label: str = "ảnh") -> str:
    img = _open_upload(data, label)
    if img.mode in ("RGBA", "LA", "P"):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba)
        img = bg
    img = img.convert("RGB")
    img.thumbnail((2400, 2400), Image.LANCZOS)
    return _save(img, client_id, "goc")


THUMB_SIDE = 480


def thumb(rel: str) -> str:
    """Ảnh thu nhỏ (cạnh dài 480px) để hiện lưới chọn ảnh cho nhanh; làm một lần rồi để sẵn cạnh ảnh gốc."""
    small = rel.rsplit(".", 1)[0] + "-nho.jpg"
    p = path_of(small)
    if p.exists():
        return small
    src = path_of(rel)
    if not src.exists():
        return rel
    try:
        with Image.open(src) as im:
            im.draft("RGB", (THUMB_SIDE * 2, THUMB_SIDE * 2))
            im = im.convert("RGBA")
            im.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.LANCZOS)
            bg = Image.new("RGB", im.size, (255, 255, 255))
            bg.paste(im, mask=im)
            bg.save(p, "JPEG", quality=82, optimize=True)
    except (OSError, ValueError, Image.DecompressionBombError):
        return rel
    return small


def _load(rel: str) -> Image.Image | None:
    if not rel:
        return None
    p = path_of(rel)
    if not p.exists():
        return None
    with Image.open(p) as im:
        im.load()
        return im.copy()


def _remove(rel: str) -> None:
    if rel:
        try:
            path_of(rel).unlink(missing_ok=True)
        except BusinessError:
            pass


# ---------- Logo khách ----------

def key_white(img: Image.Image) -> Image.Image:
    """Logo JPG nền trắng (không có nền trong suốt): biến nền trắng thành trong suốt, viền mềm, để đặt lên mọi nền."""
    from PIL import ImageChops
    from .cutout import white_border
    rgba = img.convert("RGBA")
    if rgba.getchannel("A").getextrema()[0] < 250 or not white_border(rgba.convert("RGB")):
        return rgba  # đã có nền trong suốt, hoặc nền không phải trắng: giữ nguyên
    level = ImageChops.invert(rgba.convert("RGB")).split()
    far = ImageChops.lighter(ImageChops.lighter(level[0], level[1]), level[2])  # xa màu trắng nhất trong 3 kênh
    alpha = far.point(lambda v: 0 if v < 12 else min(255, (v - 12) * 255 // 40))
    rgba.putalpha(alpha)
    box = alpha.point(lambda v: 255 if v > 40 else 0).getbbox()
    return rgba.crop(box) if box else rgba


def save_logo(session: Session, user: User, client_id: int, data: bytes) -> BrandProfile:
    client = get_client(session, user, client_id)
    img = key_white(_open_upload(data, "logo"))
    img.thumbnail((1200, 900), Image.LANCZOS)
    brand = client.brand or BrandProfile(client_id=client.id)
    old = brand.logo_file
    brand.logo_file = _save(img, client.id, "logo", "PNG")
    session.add(brand)
    audit.log(session, user.id, "brand.logo", client.id)
    session.commit()
    _remove(old)
    return brand


def save_maker_logo(session: Session, user: User, client_id: int, maker: str, data: bytes) -> BrandProfile:
    """Logo hãng (HP, Canon...) in cạnh tên máy ở mẫu Thông số sản phẩm. Tên hãng khớp không phân biệt hoa thường."""
    from .image_specs import MAKERS
    client = get_client(session, user, client_id)
    maker = " ".join((maker or "").split())[:40]
    if not maker:
        raise BusinessError("MAKER_REQUIRED", "Ghi tên hãng, ví dụ HP, Canon, Brother.")
    maker = next((m for m in MAKERS if m.lower() == maker.lower()), maker)
    img = key_white(_open_upload(data, "logo hãng"))
    img.thumbnail((900, 900), Image.LANCZOS)
    brand = client.brand or BrandProfile(client_id=client.id)
    logos = dict(brand.maker_logos or {})
    old = next((logos.pop(k) for k in list(logos) if k.lower() == maker.lower()), "")
    logos[maker] = _save(img, client.id, "logo", "PNG")
    brand.maker_logos = logos
    session.add(brand)
    audit.log(session, user.id, "brand.maker_logo", client.id, maker=maker)
    session.commit()
    _remove(old)
    return brand


def remove_maker_logo(session: Session, user: User, client_id: int, maker: str) -> None:
    client = get_client(session, user, client_id)
    if not client.brand:
        return
    logos = dict(client.brand.maker_logos or {})
    old = logos.pop(maker, "")
    client.brand.maker_logos = logos
    session.commit()
    _remove(old)


def maker_logo_file(brand, maker: str) -> str:
    logos = (brand.maker_logos if brand else None) or {}
    return next((f for k, f in logos.items() if maker and k.lower() == maker.lower()), "")


def remove_logo(session: Session, user: User, client_id: int) -> None:
    client = get_client(session, user, client_id)
    if client.brand and client.brand.logo_file:
        old = client.brand.logo_file
        client.brand.logo_file = ""
        audit.log(session, user.id, "brand.logo_remove", client.id)
        session.commit()
        _remove(old)


# ---------- Ảnh của bài ----------

def check_text(item: ContentItem, *texts: str) -> None:
    """Chữ trên ảnh không sửa được sau khi đăng, nên chặn hẳn (không chỉ nhắc) nếu vi phạm điều khách cấm."""
    forbidden = (item.client.brand.forbidden if item.client.brand else "").lower()
    joined = " ".join(t for t in texts if t)
    if "giá" in forbidden and _PRICE.search(joined):
        raise BusinessError("PRICE_IN_IMAGE", f"Chữ trên ảnh có vẻ ghi giá (\"{_PRICE.search(joined).group(0)}\") "
                                              "trong khi khách không cho ghi giá. Sửa lại chữ.")
    if "phút" in forbidden and _MINUTES.search(joined):
        raise BusinessError("MINUTES_IN_IMAGE", f"Chữ trên ảnh hứa thời gian tính bằng phút "
                                                f"(\"{_MINUTES.search(joined).group(0)}\"), khách không cho.")


def _clean(value: str, limit: int) -> str:
    return re.sub(r"[ \t]+", " ", (value or "").replace("\r", "")).strip()[:limit]


def _design(item: ContentItem, template: str, size: str, headline: str, subline: str, tag: str, show_phone: bool,
            photo1: str, photo2: str, background: str = "") -> Design:
    client = item.client
    brand = client.brand or BrandProfile()
    w, h = size_dims(size)
    extra = {}
    from .image_frame import FRAME_TEMPLATES
    if template in FRAME_TEMPLATES and getattr(item, "frame", None):
        extra["frame"] = dict(item.frame)
    if template in ("THONG_SO", "KHUNG_SP", "KET_NOI", "CHON_MUA", "MUC"):
        from .image_specs import footer_note_of, maker_of, website_of
        maker = getattr(item, "maker", "") or maker_of(headline)
        note = brand.tagline.upper() if brand.tagline else footer_note_of(brand.services)
        if "PHÍ GIAO" in note.upper():  # anh Tuấn dặn: không đưa "Phí giao hàng báo riêng" vào ảnh
            note = ""
        extra = dict(specs=list(getattr(item, "specs", None) or []), maker=maker, website=website_of(client.website),
                     footer_note=note, cta=getattr(item, "cta", "") or "",
                     short_name=brand.short_name, tagline=brand.tagline,
                     maker_logo=_load(maker_logo_file(brand, maker)))
        if template == "KHUNG_SP":
            extra["specs"] = []
        elif template != "THONG_SO":
            from .image_set import SECTION
            extra.update(layout=dict(getattr(item, "layout", None) or {}), specs=[])
            subline = subline or SECTION[template]
    return Design(template=template, width=w, height=h, headline=headline, subline=subline, tag=tag,
                  phone=client.phone if show_phone else "", brand_name=client.name, colors=list(brand.colors or []),
                  logo=_load(brand.logo_file), photo1=_load(photo1), photo2=_load(photo2),
                  cutout=_cutout(photo1) if template in CUT_TEMPLATES and not keep_original(template, photo1) else None,
                  background=_load(background), **extra)


def keep_original(template: str, rel: str) -> bool:
    """Ảnh 1 chụp trên nền trắng và mẫu nền sáng: giữ nguyên ảnh gốc, không tách nền."""
    if template not in KEEP_WHITE or not rel:
        return False
    from .cutout import white_border
    im = _load(rel)
    return im is not None and white_border(im.convert("RGB"))


def _cutout(rel: str):
    """Ảnh sản phẩm đã tách nền. Tách bằng mô hình (chậm) thì không chờ ở đây: studio.render_preview đã giao tách
    nền sau và tự ghép lại khi xong."""
    from .cutout import cutout_for, slow
    return cutout_for(rel, wait=not slow())


def _validate(item: ContentItem, template: str, sizes: list[str], headline: str, subline: str,
              tag: str) -> tuple[list[str], str, str, str]:
    if item.status not in EDITABLE:
        raise BusinessError("LOCKED", "Bài đang chờ khách hoặc đã duyệt. Bấm \"Đưa về nháp\" rồi mới sửa ảnh.")
    if template not in TEMPLATES:
        raise BusinessError("BAD_TEMPLATE", "Chọn mẫu ảnh.")
    if template in RETIRED:
        raise BusinessError("BAD_TEMPLATE", f"Mẫu \"{TEMPLATES[template][0]}\" đã bỏ, chọn mẫu khác.")
    sizes = [s for s in dict.fromkeys(sizes) if size_dims(s)]
    if not sizes:
        raise BusinessError("BAD_SIZE", "Chọn ít nhất một cỡ ảnh.")
    headline = _clean(headline, 200)
    subline, tag = _clean(subline, 300), _clean(tag, 60)
    if not headline and template not in NO_TEXT:
        raise BusinessError("HEADLINE_REQUIRED", "Cần dòng chữ lớn (tên sản phẩm, tên lỗi hoặc tiêu đề).")
    check_text(item, headline, subline, tag)
    return sizes, headline, subline, tag


def _make(item: ContentItem, actor: str, template: str, sizes: list[str], headline: str, subline: str, tag: str,
          show_phone: bool, p1: str, p2: str) -> list[ContentImage]:
    made = []
    for size in sizes:
        out = render(_design(item, template, size, headline, subline, tag, show_phone, p1, p2))
        img = ContentImage(content_id=item.id, template=template, size=size, tag=tag, headline=headline,
                           subline=subline, show_phone=show_phone, photo1=p1, photo2=p2,
                           file=_save(out, item.client_id, "anh"), created_by=actor)
        item.images.append(img)
        made.append(img)
    return made


def rerender_specs(item: ContentItem, actor: str) -> int:
    """Thông số của bài giới thiệu sản phẩm đổi: ghép lại các ảnh mẫu Thông số (giữ ảnh gốc, cỡ, chữ)."""
    n = 0
    for im in item.images:
        if im.template != "THONG_SO":
            continue
        out = render(_design(item, im.template, im.size, im.headline, im.subline, im.tag, im.show_phone, im.photo1,
                             im.photo2))
        old, im.file = im.file, _save(out, item.client_id, "anh")
        _remove(old)
        n += 1
    return n


def create_images(session: Session, user: User, item_id: int, template: str, sizes: list[str], headline: str,
                  subline: str = "", tag: str = "", show_phone: bool = True, photo1: bytes | None = None,
                  photo2: bytes | None = None, reuse_from: int | None = None) -> list[ContentImage]:
    """Ghép ảnh theo mẫu ở một hoặc nhiều cỡ. reuse_from: dùng lại ảnh gốc của một ảnh đã làm (đổi chữ, đổi cỡ)."""
    item = get_item(session, user, item_id)
    sizes, headline, subline, tag = _validate(item, template, sizes, headline, subline, tag)
    p1 = p2 = ""
    if reuse_from:
        src = session.get(ContentImage, reuse_from)
        if src is None or src.content_id != item.id:
            raise BusinessError("NOT_FOUND", "Không thấy ảnh cũ để dùng lại.", status=404)
        p1, p2 = src.photo1, src.photo2
    if photo1:
        p1 = save_photo(item.client_id, photo1, "ảnh 1")
    if photo2:
        p2 = save_photo(item.client_id, photo2, "ảnh 2")
    need = TEMPLATES[template][2]
    if need >= 1 and not p1 or need >= 2 and not p2:
        raise BusinessError("PHOTO_REQUIRED", f"Mẫu \"{TEMPLATES[template][0]}\" cần {need} ảnh chụp.")
    made = _make(item, user.full_name, template, sizes, headline, subline, tag, show_phone, p1, p2)
    _back_to_draft(item, user.full_name, f"Tạo {len(made)} ảnh mẫu {TEMPLATES[template][0]}")
    session.commit()
    return made


def _back_to_draft(item: ContentItem, actor: str, action: str) -> None:
    was = item.status
    if was == "TEAM_OK":  # nhóm đã duyệt bản cũ, ảnh đổi thì phải duyệt lại
        item.status = "DRAFT"
    _event(item, actor, action + (" (bài quay về Có nháp)" if was == "TEAM_OK" else ""))


def get_image(session: Session, user: User, image_id: int) -> tuple[ContentImage, ContentItem]:
    img = session.get(ContentImage, image_id)
    if img is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy ảnh.", status=404)
    return img, get_item(session, user, img.content_id)  # kiểm tra quyền xem khách


def delete_image(session: Session, user: User, image_id: int) -> ContentItem:
    img, item = get_image(session, user, image_id)
    if item.status not in EDITABLE:
        raise BusinessError("LOCKED", "Bài đang chờ khách hoặc đã duyệt. Bấm \"Đưa về nháp\" rồi mới xóa ảnh.")
    files = [img.file, img.photo1, img.photo2]
    item.images.remove(img)
    session.delete(img)
    _back_to_draft(item, user.full_name, "Xóa ảnh")
    session.flush()
    for rel in files[1:]:  # ảnh gốc còn ảnh khác dùng (cùng lần tải, cỡ khác) thì giữ
        if rel and not session.scalar(select(func.count()).select_from(ContentImage).where(
                (ContentImage.photo1 == rel) | (ContentImage.photo2 == rel))) and not _raw_in_use(session, rel):
            _remove(rel)
    from .studio import file_in_use
    if not file_in_use(session, files[0]):  # ảnh đã vào Thư viện thì giữ file cho thư viện
        _remove(files[0])
    session.commit()
    return item


def _raw_in_use(session: Session, rel: str) -> bool:
    """Ảnh gốc còn là tư liệu trong Thư viện hoặc phiếu Xưởng ảnh đang dùng thì không xóa."""
    from .models import MediaAsset, MediaProject
    return bool(session.scalar(select(func.count()).select_from(MediaAsset).where(MediaAsset.file == rel))
                or session.scalar(select(func.count()).select_from(MediaProject).where(
                    (MediaProject.photo1 == rel) | (MediaProject.photo2 == rel))))


def download_name(img: ContentImage, item: ContentItem) -> str:
    return f"{item.client.code}-bai{item.id}-anh{img.id}-{img.size.lower()}.jpg"


def can_download(item: ContentItem) -> bool:
    """Tải ảnh để đăng chỉ khi bài (gồm cả ảnh) đã được khách duyệt."""
    return item.status in APPROVED
