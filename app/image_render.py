"""Ghép ảnh theo khung thương hiệu bằng Pillow, chạy ngay trên Z2, không tốn phí.

Chữ do máy đặt bằng font Be Vietnam Pro (đủ dấu tiếng Việt), không để AI vẽ chữ vì AI hay viết sai dấu.
Màu lấy từ hồ sơ thương hiệu: màu 1 là màu chính, màu 2 là màu nhấn. Chữ dài tự xuống dòng và thu nhỏ cho vừa ô.
"""
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

FONT_DIR = Path(__file__).parent / "fonts"
DEFAULT_PRIMARY = "#1F4E9E"
DEFAULT_ACCENT = "#F5A524"
WHITE = (255, 255, 255)
DARK = (17, 24, 39)


@dataclass
class Design:
    """Mọi thứ cần để ghép một ảnh. Ảnh truyền vào đã mở sẵn (PIL), máy không tự tải gì từ mạng."""
    template: str
    width: int
    height: int
    headline: str
    subline: str = ""
    tag: str = ""
    phone: str = ""
    brand_name: str = ""
    colors: list[str] = field(default_factory=list)
    logo: Image.Image | None = None
    photo1: Image.Image | None = None
    photo2: Image.Image | None = None
    cutout: Image.Image | None = None      # ảnh 1 đã tách nền (RGBA), có thì mẫu sản phẩm dùng thay ảnh nguyên
    background: Image.Image | None = None  # nền AI vẽ cho mẫu Sản phẩm trên nền AI
    # Mẫu Thông số sản phẩm (app/image_specs.py)
    specs: list = field(default_factory=list)  # [[giá trị, nhãn], ...]
    maker: str = ""        # hãng: HP, Canon...
    website: str = ""      # thanhduc.vn
    footer_note: str = ""  # dòng nhỏ dưới tên web, vd "Máy tính • Máy in • Mực in"
    short_name: str = ""   # tên in to cạnh biểu tượng logo, vd "Thành Đức"
    tagline: str = ""      # khẩu hiệu ngắn dưới tên, vd "Máy tính - Máy in - Mực in"
    maker_logo: Image.Image | None = None  # logo hãng (HP, Canon...) anh tải lên
    layout: dict | None = None  # nội dung mẫu Kết nối / Chọn mua / Mực tương thích (app/image_set.py)
    cta: str = ""          # chữ trên nút chân trang mẫu Thông số; trống = "Liên hệ tư vấn"
    frame: dict | None = None  # sửa nhanh ảnh web (mẫu Giữ nguyên / Chỉ logo): app/image_frame.py


# ---------- Màu ----------

def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _luminance(rgb) -> float:
    def ch(c):
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(c) for c in rgb[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def text_on(rgb) -> tuple[int, int, int]:
    """Chữ trắng hay chữ đen trên nền này thì dễ đọc hơn."""
    lum = _luminance(rgb)
    return WHITE if (1.05 / (lum + 0.05)) >= ((lum + 0.05) / 0.05) else DARK


def _mix(a, b, t: float):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def palette(colors: list[str]) -> tuple[tuple, tuple]:
    primary = hex_rgb(colors[0]) if colors else hex_rgb(DEFAULT_PRIMARY)
    accent = hex_rgb(colors[1]) if len(colors) > 1 else hex_rgb(DEFAULT_ACCENT)
    if abs(_luminance(primary) - _luminance(accent)) < 0.08:  # hai màu gần nhau quá thì nhấn bằng trắng
        accent = WHITE if _luminance(primary) < 0.5 else DARK
    return primary, accent


# ---------- Chữ ----------

@lru_cache(maxsize=64)
def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / f"BeVietnamPro-{weight}.ttf"), size)


def _width(draw: ImageDraw.ImageDraw, text: str, f) -> float:
    return draw.textlength(text, font=f)


def wrap(draw, text: str, f, max_w: float) -> list[str]:
    """Xuống dòng theo từ; từ nào dài hơn cả ô thì cắt theo ký tự."""
    lines: list[str] = []
    for para in text.split("\n"):
        line = ""
        for word in para.split():
            trial = f"{line} {word}".strip()
            if _width(draw, trial, f) <= max_w:
                line = trial
                continue
            if line:
                lines.append(line)
            while _width(draw, word, f) > max_w and len(word) > 1:
                cut = len(word)
                while cut > 1 and _width(draw, word[:cut], f) > max_w:
                    cut -= 1
                lines.append(word[:cut])
                word = word[cut:]
            line = word
        if line:
            lines.append(line)
    return lines


@dataclass
class TextBlock:
    lines: list[str]
    font: ImageFont.FreeTypeFont
    line_h: int

    @property
    def height(self) -> int:
        return self.line_h * len(self.lines)


def fit(draw, text: str, weight: str, max_w: float, max_h: float, max_size: int, min_size: int,
        spacing: float = 1.22) -> TextBlock:
    """Cỡ chữ lớn nhất mà cả đoạn vừa ô. Nhỏ tới mức tối thiểu vẫn không vừa thì bỏ bớt dòng cuối, thêm dấu …"""
    text = unicodedata.normalize("NFC", " ".join(text.split()) if "\n" not in text else text.strip())
    size = max_size
    while True:
        f = font(weight, size)
        line_h = round(size * spacing)
        lines = wrap(draw, text, f, max_w)
        if line_h * len(lines) <= max_h or size <= min_size:
            break
        size = max(min_size, size - 2)
    keep = max(1, int(max_h // line_h))
    if len(lines) > keep:
        lines = lines[:keep]
        last = lines[-1]
        while last and _width(draw, last + "…", f) > max_w:
            last = last[:-1].rstrip()
        lines[-1] = last + "…"
    return TextBlock(lines, f, line_h)


def draw_block(draw, block: TextBlock, x: float, y: float, fill, align: str = "left", box_w: float = 0) -> float:
    for line in block.lines:
        lx = x
        if align == "center":
            lx = x + (box_w - _width(draw, line, block.font)) / 2
        draw.text((lx, y), line, font=block.font, fill=fill)
        y += block.line_h
    return y


def pill(draw, text: str, x: float, y: float, size: int, bg, fg=None, weight: str = "Bold",
         align_right: bool = False) -> tuple[float, float]:
    """Nhãn bo tròn (Trước/Sau, Gọi ..., Mẹo hay). Trả về (rộng, cao)."""
    f = font(weight, size)
    pad_x, pad_y = round(size * 0.7), round(size * 0.38)
    w = _width(draw, text, f) + pad_x * 2
    h = round(size * 1.25) + pad_y * 2
    if align_right:
        x -= w
    draw.rounded_rectangle((x, y, x + w, y + h), radius=h / 2, fill=bg)
    draw.text((x + pad_x, y + pad_y + size * 0.05), text, font=f, fill=fg or text_on(bg))
    return w, h


# ---------- Ảnh ----------

def cover(img: Image.Image, w: int, h: int) -> Image.Image:
    return ImageOps.fit(img.convert("RGB"), (int(w), int(h)), Image.LANCZOS)


def contain(img: Image.Image, w: int, h: int, bg=WHITE) -> Image.Image:
    out = Image.new("RGB", (int(w), int(h)), bg)
    im = img.convert("RGBA")
    im.thumbnail((int(w), int(h)), Image.LANCZOS)
    out.paste(im, ((out.width - im.width) // 2, (out.height - im.height) // 2), im)
    return out


def _logo(canvas: Image.Image, draw, d: Design, x: float, y: float, max_h: float, max_w: float) -> tuple[float, float]:
    """Logo trên nền trắng bo góc để nổi trên mọi màu nền. Chưa có logo thì ghi tên thương hiệu."""
    pad = round(max_h * 0.18)
    if d.logo is not None:
        lg = d.logo.convert("RGBA")
        lg.thumbnail((int(max_w - pad * 2), int(max_h - pad * 2)), Image.LANCZOS)
        w, h = lg.width + pad * 2, lg.height + pad * 2
        draw.rounded_rectangle((x, y, x + w, y + h), radius=round(h * 0.22), fill=WHITE)
        canvas.paste(lg, (int(x + pad), int(y + pad)), lg)
        return w, h
    if d.brand_name:
        size = max(14, round(max_h * 0.36))
        return pill(draw, d.brand_name, x, y, size, WHITE, DARK, "ExtraBold")
    return 0, 0


def _gradient(w: int, h: int, color, start: float, end_alpha: int) -> Image.Image:
    """Lớp tối dần từ trên xuống để chữ trắng đọc được trên ảnh."""
    mask = Image.new("L", (1, h))
    for yy in range(h):
        t = max(0.0, (yy / h - start) / (1 - start))
        mask.putpixel((0, yy), round(end_alpha * min(1.0, t) ** 0.9))
    layer = Image.new("RGBA", (w, h), color + (0,))
    layer.putalpha(mask.resize((w, h)))
    return layer


def _phone_text(d: Design) -> str:
    return f"Gọi {d.phone}" if d.phone else ""


# ---------- Các mẫu ----------

def _product(canvas: Image.Image, d: Design, x: float, y: float, w: float, h: float, align: str = "center") -> None:
    """Sản phẩm vào khung: bản tách nền (có bóng mềm) nếu có, không thì ảnh nguyên trên nền trắng."""
    from .cutout import place
    if w < 4 or h < 4:
        return
    if d.cutout is not None:
        place(canvas, d.cutout, (round(x), round(y), round(x + w), round(y + h)), align)
    elif d.photo1 is not None:
        canvas.paste(contain(d.photo1, w, h), (round(x), round(y)))


def _san_pham(d: Design, canvas: Image.Image, draw, primary, accent):
    """Sản phẩm: ảnh sản phẩm trên nền trắng, dải màu chính có tên sản phẩm và hotline."""
    W, H, s = d.width, d.height, min(d.width, d.height) / 1080
    pad = round(56 * s)
    wide = W / H > 1.3
    if wide:
        panel_x = round(W * 0.56)
        _product(canvas, d, pad, pad, panel_x - pad * 2, H - pad * 2)
        draw.rectangle((panel_x, 0, W, H), fill=primary)
        fg = text_on(primary)
        lw, lh = _logo(canvas, draw, d, panel_x + pad, pad, 96 * s, W - panel_x - pad * 2)
        tx, tw = panel_x + pad, W - panel_x - pad * 2
        y = pad + lh + round(36 * s)
        foot = round(120 * s) if d.phone else 0
        if d.tag:
            _, th = pill(draw, d.tag, tx, y, round(30 * s), accent)
            y += th + round(24 * s)
        sub_h = round(150 * s) if d.subline else 0
        head = fit(draw, d.headline, "ExtraBold", tw, H - y - foot - sub_h - pad, round(76 * s), round(34 * s))
        y = draw_block(draw, head, tx, y, fg)
        if d.subline:
            sub = fit(draw, d.subline, "Regular", tw, sub_h - round(16 * s), round(38 * s), round(24 * s))
            draw_block(draw, sub, tx, y + round(16 * s), fg)
        if d.phone:
            pill(draw, _phone_text(d), tx, H - pad - round(80 * s), round(40 * s), accent)
        return
    band_h = round(H * (0.36 if H > W else 0.40))
    lw, lh = _logo(canvas, draw, d, pad, pad, 104 * s, W * 0.45)
    top = pad + lh + round(24 * s)
    if d.tag:
        pill(draw, d.tag, W - pad, pad + (lh - round(30 * s) * 1.25 - 24 * s) / 2, round(30 * s), accent,
             align_right=True)
    _product(canvas, d, pad, top, W - pad * 2, H - band_h - top - pad, "bottom")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, H - band_h, W, H), fill=primary)
    fg = text_on(primary)
    y0 = H - band_h + round(40 * s)
    foot = round(100 * s) if d.phone else 0
    sub_h = round(96 * s) if d.subline else 0
    head = fit(draw, d.headline, "ExtraBold", W - pad * 2, band_h - foot - sub_h - round(60 * s), round(76 * s),
               round(34 * s))
    y = draw_block(draw, head, pad, y0, fg)
    if d.subline:
        sub = fit(draw, d.subline, "Regular", W - pad * 2, sub_h - round(10 * s), round(38 * s), round(24 * s))
        draw_block(draw, sub, pad, y + round(6 * s), fg)
    if d.phone:
        pill(draw, _phone_text(d), pad, H - pad - round(64 * s), round(36 * s), accent)


def _truoc_sau(d: Design, canvas: Image.Image, draw, primary, accent):
    """Trước và sau: hai ảnh thợ chụp đặt cạnh nhau, tên lỗi ở trên, hotline ở dưới."""
    W, H, s = d.width, d.height, min(d.width, d.height) / 1080
    pad = round(48 * s)
    wide = W / H > 1.3
    canvas.paste(primary + (255,), (0, 0, W, H))
    fg = text_on(primary)
    lw, lh = _logo(canvas, draw, d, pad, pad, (80 if wide else 96) * s, W * 0.4)
    if d.phone:
        pill(draw, _phone_text(d), W - pad, pad + (lh - round(34 * s) * 1.25 - 26 * s) / 2, round(34 * s), accent,
             align_right=True)
    y = pad + lh + round(28 * s)
    head_h = round(H * (0.17 if wide else 0.16))
    head = fit(draw, d.headline, "ExtraBold", W - pad * 2, head_h, round(68 * s), round(30 * s))
    y = draw_block(draw, head, pad, y, fg) + round(18 * s)
    sub_h = round(64 * s) if d.subline else 0
    gap = round(20 * s)
    ph = H - y - pad - sub_h
    pw = (W - pad * 2 - gap) / 2
    labels = (("TRƯỚC", (55, 65, 81)), ("SAU", accent))
    for i, photo in enumerate((d.photo1, d.photo2)):
        x = round(pad + i * (pw + gap))
        box = cover(photo, pw, ph) if photo is not None else Image.new("RGB", (round(pw), round(ph)), _mix(primary, WHITE, 0.3))
        mask = Image.new("L", box.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, box.width - 1, box.height - 1), radius=round(22 * s), fill=255)
        canvas.paste(box, (x, round(y)), mask)
        pill(draw, labels[i][0], x + round(18 * s), y + round(18 * s), round(32 * s), labels[i][1], weight="ExtraBold")
    if d.subline:
        sub = fit(draw, d.subline, "Regular", W - pad * 2, sub_h - round(8 * s), round(34 * s), round(22 * s))
        draw_block(draw, sub, pad, H - pad - sub.height, fg)


def _meo(d: Design, canvas: Image.Image, draw, primary, accent):
    """Mẹo / bài viết: ảnh minh họa phủ kín, lớp tối phía dưới, tiêu đề chữ trắng lớn."""
    W, H, s = d.width, d.height, min(d.width, d.height) / 1080
    pad = round(56 * s)
    if d.photo1 is not None:
        canvas.paste(cover(d.photo1, W, H), (0, 0))
        shade = (0, 0, 0)
    else:
        canvas.paste(primary + (255,), (0, 0, W, H))
        draw.ellipse((W * 0.55, -H * 0.25, W * 1.35, H * 0.55), fill=_mix(primary, WHITE, 0.12))
        shade = primary
    canvas.alpha_composite(_gradient(W, H, shade, 0.25, 235))
    draw = ImageDraw.Draw(canvas)
    _logo(canvas, draw, d, pad, pad, 104 * s, W * 0.42)
    wide = W / H > 1.3
    max_w = (W * 0.72 if wide else W - pad * 2)
    foot = round(100 * s) if d.phone else 0
    sub_h = round(120 * s) if d.subline else 0
    head = fit(draw, d.headline, "ExtraBold", max_w, H * (0.42 if wide else 0.36), round(88 * s), round(38 * s))
    sub = fit(draw, d.subline, "Regular", max_w, sub_h, round(38 * s), round(24 * s)) if d.subline else None
    tag_h = round(30 * s * 1.25 + 30 * s * 0.76) + round(22 * s) if d.tag else 0
    total = tag_h + head.height + (sub.height + round(14 * s) if sub else 0)
    y = H - pad - foot - total
    if d.tag:
        pill(draw, d.tag, pad, y, round(30 * s), accent)
        y += tag_h
    y = draw_block(draw, head, pad, y, WHITE)
    if sub:
        draw_block(draw, sub, pad, y + round(14 * s), (229, 231, 235))
    if d.phone:
        pill(draw, _phone_text(d), pad, H - pad - round(64 * s), round(36 * s), accent)


def _uu_dai(d: Design, canvas: Image.Image, draw, primary, accent):
    """Ưu đãi / thông báo: nền màu chính, chữ lớn giữa ảnh, hotline nổi bật. Không ghi giá nếu khách cấm."""
    W, H, s = d.width, d.height, min(d.width, d.height) / 1080
    pad = round(60 * s)
    wide = W / H > 1.3
    canvas.paste(primary + (255,), (0, 0, W, H))
    soft = _mix(primary, WHITE, 0.1)
    draw.ellipse((-W * 0.3, H * 0.62, W * 0.45, H * 1.4), fill=soft)
    draw.ellipse((W * 0.7, -H * 0.2, W * 1.2, H * 0.3), fill=soft)
    fg = text_on(primary)
    tx, tw, top, bottom = pad, W - pad * 2, pad, H - pad
    if d.photo1 is not None:
        if wide:
            px = round(W * 0.55)
            canvas.paste(cover(d.photo1, W - px, H), (px, 0))
            tw = px - pad * 2
        else:
            ph = round(H * 0.42)
            canvas.paste(cover(d.photo1, W, ph), (0, 0))
            top = ph + round(30 * s)
    lw, lh = _logo(canvas, draw, d, pad, pad, 104 * s, W * 0.42)
    if d.photo1 is None or wide:
        top = pad + lh + round(30 * s)
    foot = round(130 * s) if d.phone else 0
    tag_h = round(34 * s * 1.25 + 34 * s * 0.76) + round(26 * s) if d.tag else 0
    sub_h = round(150 * s) if d.subline else 0
    avail = bottom - top - foot - tag_h - sub_h
    head = fit(draw, d.headline, "ExtraBold", tw, avail, round(112 * s), round(40 * s), spacing=1.15)
    sub = fit(draw, d.subline, "Regular", tw, sub_h - round(18 * s), round(42 * s), round(24 * s)) if d.subline else None
    total = tag_h + head.height + (sub.height + round(18 * s) if sub else 0)
    centered = d.photo1 is None and not wide
    y = top + max(0, (avail + tag_h + sub_h - total) / 2) if centered else top
    if d.tag:
        if centered:
            f = font("Bold", round(34 * s))
            pw = _width(draw, d.tag, f) + round(34 * s * 0.7) * 2
            pill(draw, d.tag, tx + (tw - pw) / 2, y, round(34 * s), accent)
        else:
            pill(draw, d.tag, tx, y, round(34 * s), accent)
        y += tag_h
    y = draw_block(draw, head, tx, y, fg, "center" if centered else "left", tw)
    if sub:
        draw_block(draw, sub, tx, y + round(18 * s), fg, "center" if centered else "left", tw)
    if d.phone:
        size = round(44 * s)
        f = font("ExtraBold", size)
        pw = _width(draw, _phone_text(d), f) + round(size * 0.7) * 2
        px = tx + (tw - pw) / 2 if centered else tx
        pill(draw, _phone_text(d), px, bottom - round(size * 1.25 + size * 0.76), size, accent, weight="ExtraBold")


def _chi_logo(d: Design, canvas: Image.Image, draw, primary, accent):
    """Ảnh cho web (ảnh đại diện, album, ảnh trong bài): ảnh gốc giữa nền trắng, logo nhỏ ở góc, không có chữ."""
    if d.frame:  # anh đã chỉnh tay ở khung Sửa nhanh: ảnh và logo đúng chỗ anh đặt
        from .image_frame import place
        return place(canvas, d.photo1, d.logo, d.frame)
    W, H, s = d.width, d.height, min(d.width, d.height) / 1080
    pad = round(40 * s)
    lh = round(min(W, H) * 0.11)
    if d.cutout is not None:  # sản phẩm đã tách nền: căn giữa, cắt sát, chừa góc logo
        _product(canvas, d, pad + lh * 0.3, pad, W - pad * 2 - lh * 0.6, H - pad * 2 - lh * 0.4)
        draw = ImageDraw.Draw(canvas)
    elif d.photo1 is not None:
        canvas.paste(contain(d.photo1, W - pad * 2, H - pad * 2), (pad, pad))
    _logo(canvas, draw, d, pad, H - pad - lh, lh, W * 0.32)


def _giu_nguyen(d: Design, canvas: Image.Image, draw, primary, accent):
    """Ảnh gốc đặt vừa khung trên nền trắng, không thêm gì: thay / thêm ảnh trên web bằng ảnh có sẵn hoặc AI vẽ."""
    if d.frame:  # anh đã chỉnh tay ở khung Sửa nhanh (có thể đóng logo)
        from .image_frame import place
        return place(canvas, d.photo1, d.logo, d.frame)
    if d.photo1 is not None:
        canvas.paste(contain(d.photo1, d.width, d.height), (0, 0))


def _anh_sp(d: Design, canvas: Image.Image, draw, primary, accent):
    """Ảnh 01 của bộ ảnh sản phẩm: ảnh thật cắt lề trắng thừa, đặt giữa khung trắng, máy chiếm ~86% cạnh dài."""
    if d.photo1 is None:
        return
    from .image_specs import _trim_white
    im = _trim_white(d.photo1.convert("RGB"))
    box = round(min(d.width, d.height) * 0.86)
    k = min(box / im.width, box / im.height)
    im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    canvas.paste(im, ((d.width - im.width) // 2, (d.height - im.height) // 2))


def _sp_nen(d: Design, canvas: Image.Image, draw, primary, accent):
    """Sản phẩm thật (tách nền) đặt lên nền AI vẽ: banner, bìa, bài mạng xã hội. AI không vẽ sản phẩm.

    Ngang: chữ bên trái trên lớp màu chính mờ dần, sản phẩm bên phải. Vuông / dọc: chữ trên, sản phẩm dưới.
    """
    W, H, s = d.width, d.height, min(d.width, d.height) / 1080
    pad = round(56 * s)
    wide = W / H > 1.3
    if d.background is not None:
        canvas.paste(cover(d.background, W, H), (0, 0))
    else:
        canvas.paste(_mix(primary, WHITE, 0.15) + (255,), (0, 0, W, H))
        draw.ellipse((W * 0.45, -H * 0.3, W * 1.4, H * 1.1), fill=_mix(primary, WHITE, 0.3))
    if wide:
        text_w = W * (0.5 if W / H < 2.4 else 0.42)
        shade = Image.new("L", (W, 1))
        for xx in range(W):
            shade.putpixel((xx, 0), round(235 * max(0.0, 1 - xx / (text_w * 1.25)) ** 0.8))
        layer = Image.new("RGBA", (W, H), primary + (0,))
        layer.putalpha(shade.resize((W, H)))
        canvas.alpha_composite(layer)
        _product(canvas, d, text_w + pad * 0.5, H * 0.16, W - text_w - pad * 1.5, H * 0.76, "bottom")
        draw = ImageDraw.Draw(canvas)
        fg = text_on(primary)
        lw, lh = _logo(canvas, draw, d, pad, pad, 96 * s, text_w * 0.6)
        y = pad + lh + round(24 * s)
        foot = round(100 * s) if d.phone else 0
        if d.tag:
            _, th = pill(draw, d.tag, pad, y, round(30 * s), accent)
            y += th + round(18 * s)
        sub_h = round(110 * s) if d.subline else 0
        head = fit(draw, d.headline, "ExtraBold", text_w - pad * 1.5, H - y - foot - sub_h - pad, round(84 * s),
                   round(32 * s), spacing=1.15)
        y = draw_block(draw, head, pad, y, fg)
        if d.subline:
            sub = fit(draw, d.subline, "Regular", text_w - pad * 1.5, sub_h - round(12 * s), round(38 * s), round(22 * s))
            draw_block(draw, sub, pad, y + round(12 * s), fg)
        if d.phone:
            pill(draw, _phone_text(d), pad, H - pad - round(64 * s), round(36 * s), accent)
        return
    top_h = round(H * (0.34 if H > W * 1.2 else 0.38))
    canvas.alpha_composite(_top_shade(W, round(top_h * 1.25), primary))
    draw = ImageDraw.Draw(canvas)
    fg = text_on(primary)
    lw, lh = _logo(canvas, draw, d, pad, pad, 96 * s, W * 0.4)
    if d.tag:
        pill(draw, d.tag, W - pad, pad + (lh - round(30 * s) * 1.25 - 24 * s) / 2, round(30 * s), accent,
             align_right=True)
    y = pad + lh + round(20 * s)
    head = fit(draw, d.headline, "ExtraBold", W - pad * 2, top_h - y + pad * 0.2 - (round(70 * s) if d.subline else 0),
               round(84 * s), round(34 * s), spacing=1.15)
    y = draw_block(draw, head, pad, y, fg)
    if d.subline:
        sub = fit(draw, d.subline, "Regular", W - pad * 2, round(64 * s), round(36 * s), round(22 * s))
        y = draw_block(draw, sub, pad, y + round(8 * s), fg)
    foot = round(100 * s) if d.phone else 0
    _product(canvas, d, pad, max(y, top_h) + round(20 * s), W - pad * 2, H - max(y, top_h) - pad - foot - round(20 * s),
             "bottom")
    draw = ImageDraw.Draw(canvas)
    if d.phone:
        pill(draw, _phone_text(d), pad, H - pad - round(64 * s), round(36 * s), accent)


def _top_shade(w: int, h: int, color) -> Image.Image:
    """Lớp màu đậm ở trên, nhạt dần xuống: chữ trắng đọc được trên nền ảnh."""
    mask = Image.new("L", (1, h))
    for yy in range(h):
        mask.putpixel((0, yy), round(235 * (1 - yy / h) ** 1.1))
    layer = Image.new("RGBA", (w, h), color + (0,))
    layer.putalpha(mask.resize((w, h)))
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.alpha_composite(layer)
    return out


LAYOUTS = {"ANH_SP": _anh_sp, "CHI_LOGO": _chi_logo, "GIU_NGUYEN": _giu_nguyen, "SAN_PHAM": _san_pham, "TRUOC_SAU": _truoc_sau, "MEO": _meo, "UU_DAI": _uu_dai,
           "SP_NEN": _sp_nen}


def render(d: Design) -> Image.Image:
    primary, accent = palette(d.colors)
    canvas = Image.new("RGBA", (d.width, d.height), WHITE + (255,))
    draw = ImageDraw.Draw(canvas)
    if d.template in ("THONG_SO", "KHUNG_SP"):  # KHUNG_SP: cùng khung, không ô thông số
        from .image_specs import render_thong_so
        render_thong_so(d, canvas, draw, primary, accent)
    elif d.template in ("KET_NOI", "CHON_MUA", "MUC"):
        from .image_set import render_set
        render_set(d, canvas, draw, primary, accent)
    else:
        LAYOUTS[d.template](d, canvas, draw, primary, accent)
    return canvas.convert("RGB")
