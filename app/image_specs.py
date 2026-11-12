"""Mẫu "Thông số sản phẩm": ảnh sản phẩm thật + các ô thông số có icon, khẩu hiệu dải màu chính, chân trang có web,
hotline và nút liên hệ. Làm theo ảnh mẫu HP Laser 108w anh Tuấn gửi (09/11/2026).

Thông số lưu dạng danh sách [giá trị, nhãn], ví dụ ["20 trang/phút", "Tốc độ in A4"]. Anh gõ mỗi dòng
"20 trang/phút | Tốc độ in A4"; lấy từ web thì máy đọc thuộc tính sản phẩm WooCommerce và các dòng "Nhãn: giá trị"
trong mô tả. Icon máy tự chọn theo chữ trong nhãn (bộ icon Tabler, giấy phép MIT, vẽ sẵn thành PNG trong app/icons).
"""
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from .image_render import WHITE, Design, _mix, _width, contain, cover, draw_block, fit, font, text_on

ICON_DIR = Path(__file__).parent / "icons"
MAX_SPECS = 8
NAVY = (16, 42, 76)           # dùng khi khách chưa có màu 2 đủ đậm cho chân trang
INK = (23, 32, 51)            # chữ đậm #172033
MUTED = (102, 112, 133)       # chữ phụ #667085

# Hãng hay gặp: nhận ra từ tên sản phẩm để in huy hiệu hãng cạnh tên máy.
MAKERS = ["HP", "Canon", "Brother", "Epson", "Ricoh", "Fujifilm", "Fuji Xerox", "Xerox", "Samsung", "Kyocera",
          "Pantum", "Konica Minolta", "Sharp", "Toshiba", "Lexmark", "OKI", "Dell", "Lenovo", "Asus", "Acer",
          "Logitech", "TP-Link", "Panasonic", "Sindoh", "Develop"]

# (từ khóa trong nhãn/giá trị, đã bỏ dấu, chữ thường) → icon. Dòng trên ưu tiên hơn dòng dưới.
ICON_RULES = [
    (("toc do", "trang/phut", "ppm", "trang phut"), "gauge"),
    (("phan giai", "dpi"), "grid-dots"),
    (("bo nho", "ram", "chip", "cpu", "vi xu ly", "mb", "gb"), "cpu"),
    (("ket noi", "wifi", "wi-fi", "wireless", "khong day", "lan", "ethernet", "mang"), "wifi"),
    (("usb",), "usb"),
    (("hai mat", "2 mat", "duplex", "dao mat"), "copy"),
    (("khay", "to vao", "to ra", "giay vao"), "stack-2"),
    (("khoi luong", "cong suat", "trang/thang", "chu ky"), "files"),
    (("kich thuoc", "dai x", "mm", "cm"), "box"),
    (("trong luong", "can nang", "kg"), "weight"),
    (("muc", "hop muc", "toner", "drum", "trong"), "droplet"),
    (("scan", "quet"), "scan"),
    (("photo", "sao chep", "copy"), "files"),
    (("trang dau", "khoi dong", "giay/trang", "giay dau"), "stopwatch"),
    (("dien", "nguon", "watt", "cong suat dien"), "bolt"),
    (("bao hanh",), "shield-check"),
    (("mau", "color"), "palette"),
    (("man hinh", "may tinh"), "device-desktop"),
    (("in", "may in", "loai may", "model", "ma may", "dong may"), "printer"),
]


def plain(text: str) -> str:
    text = unicodedata.normalize("NFD", (text or "").lower()).replace("đ", "d")
    return "".join(c for c in text if unicodedata.category(c) != "Mn")


def pick_icon(value: str, label: str) -> str:
    """Icon cho một ô thông số. Xét nhãn trước (chắc hơn), rồi mới tới giá trị."""
    for text in (plain(label), plain(value)):
        for words, name in ICON_RULES:
            if any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text) for w in words):
                return name
    return "settings"


def maker_of(name: str) -> str:
    """Hãng trong tên sản phẩm ("Máy in HP Laser 108w" → "HP"); không nhận ra thì trống."""
    low = plain(name)
    best = ""
    for m in MAKERS:
        if re.search(rf"(?<![a-z0-9]){re.escape(plain(m))}(?![a-z0-9])", low) and len(m) > len(best):
            best = m
    return best


def parse_specs(text: str) -> list[list[str]]:
    """Ô "Thông số" anh gõ: mỗi dòng "giá trị | nhãn" (thiếu nhãn cũng được). Tối đa 8 dòng."""
    out: list[list[str]] = []
    for line in (text or "").replace("\r", "").split("\n"):
        line = " ".join(line.split()).strip(" -•\t")
        if not line:
            continue
        value, _, label = line.partition("|")
        value, label = value.strip()[:60], label.strip()[:60]
        if value:
            out.append([value, label])
    return out[:MAX_SPECS]


_CODE = re.compile(r"\b([A-Z]{1,4})(\d{3,6})([a-z]{0,4})\b", re.I)
MODEL_LABELS = {"model", "ma may", "ma san pham", "ma", "mau may", "dong may"}


def tidy_specs(specs: list, headline: str = "", maker: str = "") -> list[list[str]]:
    """Làm gọn thông số trước khi vẽ: mã máy khớp tiêu đề, bỏ chữ thừa, nhãn đúng nghĩa.

    - Ô Model: bỏ "Máy in", tên hãng và mã kho trong ngoặc; mã máy cùng số với tiêu đề thì lấy theo tiêu đề
      (web ghi M42625n mà tiêu đề M42625dn thì in M42625dn).
    - Giá trị g/m² mà nhãn là khay/ADF thì nhãn thành "Định lượng giấy (ADF)".
    - Nhãn "Khay giấy" với giá trị số tờ thì thành "Sức chứa giấy"; nhiều khay xuống dòng mỗi khay."""
    title_codes = {m.group(2): m.group(0) for m in _CODE.finditer(headline or "")}
    out = []
    for value, label in specs or []:
        v, lb = str(value).strip(), str(label).strip()
        pl, pv = plain(lb), plain(v)
        if pl in MODEL_LABELS:
            v = re.sub(r"\s*\([^)]*\)\s*", " ", v)
            v = re.sub(r"^(may in|máy in|máy photocopy|máy)\s+", "", v, flags=re.I)
            if maker and v.lower().startswith(maker.lower() + " "):
                v = v[len(maker):]
            v = _CODE.sub(lambda m: title_codes.get(m.group(2), m.group(0)), v)
            v = " ".join(v.split()) or str(value).strip()
        elif "g/m" in pv and "dinh luong" not in pl and ("khay" in pl or "adf" in pl or not pl):
            lb = "Định lượng giấy ADF" if "adf" in pl else "Định lượng giấy"
        elif pl == "khay giay" and " to" in f" {pv}":
            lb = "Sức chứa giấy"
        v = re.sub(r"(\d)\s*(?:đến|tới|~)\s*(\d)", r"\1–\2", v)  # 60 đến 128 g/m² thành 60–128 g/m²
        if pv.count("khay") >= 2 and "," in v:
            v = "\n".join(p.strip() for p in v.split(","))
        out.append([v, lb])
    return out


def specs_text(specs: list) -> str:
    return "\n".join(f"{v} | {lb}" if lb else v for v, lb in (specs or []))


_LINE = re.compile(r"^\s*[-•*]?\s*([^:\n]{2,40}?)\s*:\s*(.{1,60}?)\s*$")


def specs_from_product(attributes: list, text: str = "") -> list[list[str]]:
    """Thông số từ sản phẩm trên web: thuộc tính WooCommerce trước, thiếu thì đọc dòng "Nhãn: giá trị" trong mô tả."""
    out: list[list[str]] = []
    seen: set[str] = set()

    def add(label: str, value: str) -> None:
        label, value = " ".join(str(label).split())[:60], " ".join(str(value).split())[:60]
        if label and value and plain(label) not in seen and len(out) < MAX_SPECS:
            seen.add(plain(label))
            out.append([value, label])

    for a in attributes or []:
        if not isinstance(a, dict):
            continue
        vals = a.get("options") or [t.get("name", "") for t in a.get("terms") or [] if isinstance(t, dict)]
        add(a.get("name", ""), ", ".join(str(v) for v in vals if v))
    for line in (text or "").splitlines():
        m = _LINE.match(line)
        if m and not m.group(1).lower().startswith(("http", "www")):
            add(m.group(1), m.group(2))
    return out


_BREAK = re.compile(r"<\s*(br|/p|/li|/tr|/h\d|/div)\b[^>]*>", re.I)
_CELL = re.compile(r"<\s*/t[dh]\s*>", re.I)


def html_lines(raw: str) -> str:
    """Mô tả HTML → chữ, giữ xuống dòng (bảng 2 cột "Nhãn | Giá trị" thành "Nhãn: Giá trị")."""
    import html as _html
    text = _CELL.sub(": ", _BREAK.sub("\n", raw or ""))
    text = _html.unescape(re.sub(r"<[^>]+>", " ", text))
    lines = [" ".join(ln.split()).rstrip(": ").strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def footer_note_of(services: str) -> str:
    """Dòng nhỏ dưới tên web: 3 dịch vụ ngắn đầu tiên trong hồ sơ thương hiệu, viết hoa, cách nhau bằng •."""
    items = [ln.strip(" -•\t") for ln in (services or "").splitlines() if ln.strip(" -•\t")]
    short = [x for x in items if len(x) <= 22][:3]
    return " • ".join(x.upper() for x in short)


def website_of(url: str) -> str:
    """https://www.thanhduc.vn/ → thanhduc.vn"""
    host = re.sub(r"^https?://", "", (url or "").strip(), flags=re.I).split("/")[0]
    return re.sub(r"^www\.", "", host, flags=re.I).lower()


# ---------- Vẽ ----------

@lru_cache(maxsize=128)
def _icon_mask(name: str) -> Image.Image:
    path = ICON_DIR / f"{name}.png"
    if not path.exists():
        path = ICON_DIR / "settings.png"
    return Image.open(path).convert("RGBA").getchannel("A")


def icon(name: str, size: int, color) -> Image.Image:
    mask = _icon_mask(name).resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), tuple(color[:3]) + (0,))
    out.putalpha(mask)
    return out


def _shadow_card(canvas: Image.Image, box, radius: int, s: float) -> None:
    """Ô trắng bo góc, viền xám nhạt, bóng mềm phía dưới."""
    x0, y0, x1, y1 = (round(v) for v in box)
    blur = max(3, round(8 * s))
    sh = Image.new("RGBA", (x1 - x0 + blur * 4, y1 - y0 + blur * 4), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((blur * 2, blur * 2 + round(3 * s), sh.width - blur * 2, sh.height - blur * 2),
                                         radius=radius, fill=(16, 24, 40, 22))
    sh = sh.filter(ImageFilter.GaussianBlur(blur))
    _paste(canvas, sh, x0 - blur * 2, y0 - blur * 2)
    ImageDraw.Draw(canvas).rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=WHITE, outline=(234, 237, 242),
                                             width=max(1, round(1.5 * s)))


def _paste(canvas: Image.Image, im: Image.Image, x: int, y: int) -> None:
    sx, sy = max(0, -x), max(0, -y)
    if sx >= im.width or sy >= im.height or x >= canvas.width or y >= canvas.height:
        return
    canvas.alpha_composite(im, (max(0, x), max(0, y)), (sx, sy))


def spec_card(canvas: Image.Image, box, value: str, label: str, primary, s: float, fs: tuple = ()) -> None:
    """Một ô thông số: icon xanh đậm | giá trị màu chính (đậm, tối đa 2 dòng) / nhãn chữ thường.

    fs = (cỡ chữ giá trị, cỡ chữ nhãn) tối đa, dùng chung cho mọi ô trong ảnh để các ô đều nhau."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    _shadow_card(canvas, box, round(min(20 * s, h * 0.2)), s)
    draw = ImageDraw.Draw(canvas)
    isz = round(min(h * 0.56, w * 0.2, 66 * s))
    pad = round(min(22 * s, w * 0.06))
    ix = x0 + pad
    canvas.alpha_composite(icon(pick_icon(value, label), isz, INK), (round(ix), round(y0 + (h - isz) / 2)))
    lx = ix + isz + pad
    draw.line((lx, y0 + h * 0.2, lx, y1 - h * 0.2), fill=INK, width=max(2, round(2.5 * s)))
    tx = lx + pad
    tw = x1 - tx - pad * 0.8
    inner = h - pad * 1.2
    vmax, lmax = fs or (round(min(40 * s, h * 0.36)), round(min(26 * s, h * 0.24)))
    lab_h = round(lmax * 1.25) if label else 0
    val = fit(draw, value, "ExtraBold", tw, inner - lab_h, vmax, round(min(15 * s, vmax)), 1.05)
    lab = fit(draw, label, "Regular", tw, lab_h, lmax, round(min(13 * s, lmax))) if label else None
    total = val.height + (lab.height if lab else 0)
    y = y0 + (h - total) / 2 - h * 0.02
    y = draw_block(draw, val, tx, y, primary)
    if lab:
        draw_block(draw, lab, tx, y, INK)


def _slogan(canvas: Image.Image, text: str, box, primary, s: float) -> None:
    """Khẩu hiệu trên dải màu chính xiên hai đầu, chữ trắng đậm."""
    x0, y0, x1, y1 = (round(v) for v in box)
    h = y1 - y0
    skew = round(h * 0.45)
    draw = ImageDraw.Draw(canvas)
    draw.polygon([(x0 + skew, y0), (x1, y0), (x1 - skew, y1), (x0, y1)], fill=primary)
    fg = text_on(primary)
    tw = x1 - x0 - skew * 2.4
    block = fit(draw, text, "ExtraBold", tw, h * 0.8, round(h * 0.5), round(16 * s), 1.1)
    y = y0 + (h - block.height) / 2 - h * 0.03
    draw_block(draw, block, x0 + skew * 1.2, y, fg, "center", tw)


def _maker_badge(canvas: Image.Image, name: str, x: float, y: float, size: float, color) -> float:
    """Huy hiệu hãng: hình tròn màu nhấn, tên hãng chữ trắng. Trả về bề rộng đã dùng."""
    draw = ImageDraw.Draw(canvas)
    draw.ellipse((x, y, x + size, y + size), fill=color)
    block = fit(draw, name, "ExtraBold", size * 0.78, size * 0.6, round(size * 0.42), round(size * 0.14), 1.0)
    draw_block(draw, block, x + size * 0.11, y + (size - block.height) / 2 - size * 0.04, text_on(color), "center",
               size * 0.78)
    return size


def _ink_box(im: Image.Image):
    """Khung bao phần có nét (bỏ nền trong suốt / trắng quanh logo)."""
    rgba = im.convert("RGBA")
    a = rgba.getchannel("A").point(lambda v: 255 if v > 30 else 0)
    dark = rgba.convert("L").point(lambda v: 255 if v < 235 else 0)
    from PIL import ImageChops
    return ImageChops.multiply(a, dark)


def _gap(profile: list, start: int) -> int | None:
    """Vị trí đầu tiên từ start có 2 hàng/cột liền nhau trống (khe giữa biểu tượng và chữ)."""
    for i in range(start, len(profile) - 1):
        if profile[i] == 0 and profile[i + 1] == 0:
            return i
    return None


def logo_icon(logo: Image.Image) -> Image.Image | None:
    """Lấy riêng biểu tượng của logo (bỏ phần chữ) để máy in lại tên cho to, nét như mẫu:
    logo đứng thì biểu tượng ở trên, logo ngang thì biểu tượng ở bên trái. Không tách được thì None."""
    rgba = logo.convert("RGBA")
    ink = _ink_box(rgba)
    box = ink.getbbox()
    if not box:
        return None
    rgba, ink = rgba.crop(box), ink.crop(box)
    w, h = rgba.size
    if w / h >= 1.3:
        line = ink.resize((w, 1), Image.BOX)
        cols = [line.getpixel((i, 0)) for i in range(w)]
        cut = _gap(cols, int(w * 0.2))
        part = rgba.crop((0, 0, cut, h)) if cut else None
    else:
        line = ink.resize((1, h), Image.BOX)
        rows = [line.getpixel((0, i)) for i in range(h)]
        cut = _gap(rows, int(h * 0.45))
        part = rgba.crop((0, 0, w, cut)) if cut else None
    if part is None:
        return None
    ib = _ink_box(part).getbbox()
    return part.crop(ib) if ib else None


def _slashes(draw, x: float, y: float, h: float, color, n: int = 4) -> float:
    """Dấu //// trang trí hai bên khẩu hiệu dưới logo. Trả về bề rộng."""
    step, bw = h * 0.42, h * 0.22
    for i in range(n):
        sx = x + i * step
        draw.polygon([(sx + h * 0.35, y), (sx + h * 0.35 + bw, y), (sx + bw, y + h), (sx, y + h)], fill=color)
    return n * step + h * 0.2


GENERIC_PREFIX = ("công ty", "cty", "tnhh", "cổ phần", "thương mại", "dịch vụ", "tm", "dv", "tin học", "cửa hàng",
                  "shop", "tiệm")


def short_brand(name: str) -> str:
    """Tên thương hiệu bỏ phần chung chung đầu tên: "Tin Học Thành Đức" thành "Thành Đức"."""
    rest = (name or "").strip()
    changed = True
    while changed:
        changed = False
        for p in GENERIC_PREFIX:
            if rest.lower().startswith(p + " ") and len(rest[len(p):].split()) >= 2:  # còn ít nhất 2 chữ
                rest, changed = rest[len(p):].strip(), True
    return rest


def _brand_logo(canvas: Image.Image, d: Design, x: float, y: float, max_w: float, max_h: float,
                primary=(227, 27, 35), navy=NAVY) -> float:
    """Khối logo kiểu ngang như mẫu: biểu tượng | TÊN NGẮN (màu chính, chữ lớn) / //// khẩu hiệu ////.

    Logo ngang sẵn (rộng gấp 1,6 lần cao trở lên) thì in nguyên logo. Trả về bề rộng đã dùng."""
    draw = ImageDraw.Draw(canvas)
    wide = d.logo is not None and d.logo.width >= d.logo.height * 1.6
    # Logo đứng luôn đổi sang kiểu ngang (biểu tượng + tên in to); logo ngang sẵn thì giữ, trừ khi có ghi tên ngắn.
    icon = logo_icon(d.logo) if d.logo is not None and (d.short_name or not wide) else None
    name = (d.short_name or short_brand(d.brand_name)).upper()
    if d.logo is not None and (icon is None or not name):  # logo ngang sẵn hoặc không tách được: in nguyên logo
        lg = d.logo.convert("RGBA")
        lb = _ink_box(lg).getbbox()
        lg = lg.crop(lb) if lb else lg
        lg.thumbnail((int(max_w), int(max_h)), Image.LANCZOS)
        canvas.alpha_composite(lg, (round(x), round(y + (max_h - lg.height) / 2)))
        return lg.width
    used = 0.0
    if icon is not None:
        ic = icon.copy()
        k = max_h / ic.height
        ic = ic.resize((max(1, round(ic.width * k)), max(1, round(ic.height * k))), Image.LANCZOS)
        if ic.width > max_w * 0.4:
            ic.thumbnail((int(max_w * 0.4), int(max_h)), Image.LANCZOS)
        canvas.alpha_composite(ic, (round(x), round(y + (max_h - ic.height) / 2)))
        used = ic.width + max_h * 0.08
    tw = max_w - used
    tag = d.tagline.upper() if d.tagline else ""
    tag_h = max_h * 0.2 if tag else 0
    block = fit(draw, name, "ExtraBold", tw, max_h * 0.62 - tag_h * 0.3, round(max_h * 0.4), 12, 1.0)
    name_w = max((_width(draw, ln, block.font) for ln in block.lines), default=0)
    total = block.height + (tag_h + max_h * 0.05 if tag else 0)
    ty = y + (max_h - total) / 2
    ty = draw_block(draw, block, x + used, ty, primary)
    width = name_w
    if tag:
        f_h = tag_h
        slash_w = 4 * f_h * 0.42 + f_h * 0.2
        room = max(20, max(name_w, tw * 0.9) - slash_w * 2)
        size = round(f_h * 0.85)
        while size > 6 and _width(draw, tag, font("Bold", size)) > room:  # khẩu hiệu luôn một dòng
            size -= 1
        tb = fit(draw, tag, "Bold", room, f_h * 2, size, size, 1.0)
        t_w = max((_width(draw, ln, tb.font) for ln in tb.lines), default=0)
        row_w = t_w + slash_w * 2
        sx = x + used + max(0, (name_w - row_w) / 2)
        sy = ty + max_h * 0.05
        _slashes(draw, sx, sy + f_h * 0.15, f_h * 0.7, primary)
        draw_block(draw, tb, sx + slash_w, sy, navy)
        _slashes(draw, sx + slash_w + t_w + f_h * 0.2, sy + f_h * 0.15, f_h * 0.7, primary)
        width = max(name_w, row_w)
    return used + width


def _background(canvas: Image.Image, d: Design, box, primary) -> None:
    x0, y0, x1, y1 = (round(v) for v in box)
    w, h = x1 - x0, y1 - y0
    if d.background is not None:
        bg = cover(d.background, w, h).convert("RGBA")
        veil = Image.new("RGBA", (w, h), (255, 255, 255, 120))  # làm nhạt nền AI để ô thông số và sản phẩm nổi
        bg.alpha_composite(veil)
        canvas.alpha_composite(bg, (x0, y0))
        return
    top, bottom = (250, 251, 253), _mix((236, 240, 245), primary, 0.03)
    grad = Image.new("RGB", (1, h))
    for yy in range(h):
        grad.putpixel((0, yy), _mix(top, bottom, yy / max(1, h - 1)))
    canvas.paste(grad.resize((w, h)), (x0, y0))
    ImageDraw.Draw(canvas).ellipse((x0 - w * 0.25, y0 + h * 0.15, x0 + w * 0.7, y1 + h * 0.4),
                                   fill=_mix((241, 244, 248), WHITE, 0.4))


def _punchy(product: Image.Image) -> Image.Image:
    """Máy trắng trên nền sáng dễ bị lóa: tăng tương phản, hạ sáng nhẹ để thân máy có khối."""
    from PIL import ImageEnhance
    a = product.getchannel("A")
    rgb = ImageEnhance.Contrast(product.convert("RGB")).enhance(1.12)
    rgb = ImageEnhance.Brightness(rgb).enhance(0.96)
    rgb.putalpha(a)
    return rgb


def _stage(canvas: Image.Image, box) -> None:
    """Quầng nền xám xanh sau sản phẩm (đậm ở giữa, nhạt dần ra ngoài) để máy màu trắng nổi khối."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    pad_w, pad_h = round(w * 0.12), round(h * 0.12)
    sw, sh = w + pad_w * 2, h + pad_h * 2
    layer = Image.new("RGBA", (sw, sh), (196, 206, 220, 0))
    m = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(m).ellipse((pad_w, pad_h + h * 0.1, sw - pad_w, sh - pad_h * 0.6), fill=150)
    layer.putalpha(m.filter(ImageFilter.GaussianBlur(min(w, h) * 0.12)))
    _paste(canvas, layer, x0 - pad_w, y0 - pad_h)


def _product(canvas: Image.Image, d: Design, box) -> None:
    from .cutout import place
    x0, y0, x1, y1 = (round(v) for v in box)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return
    if d.cutout is not None:
        _stage(canvas, (x0, y0, x1, y1))
        place(canvas, _punchy(d.cutout), (x0, y0, x1, y1), "center")
    elif d.photo1 is not None:  # ảnh gốc giữ nguyên (nền trắng): đặt giữa thẻ trắng bo góc phủ cả khung, nét như ảnh gốc
        s = min(canvas.size) / 1080
        src = _trim_white(d.photo1.convert("RGB"))
        _shadow_card(canvas, (x0, y0, x1, y1), round(min(x1 - x0, y1 - y0) * 0.035), s)
        inner = round(min(x1 - x0, y1 - y0) * 0.05)
        cw, chh = x1 - x0 - inner * 2, y1 - y0 - inner * 2
        k = min(cw / src.width, chh / src.height)
        w, h = max(1, round(src.width * k)), max(1, round(src.height * k))
        bx, by = x0 + (x1 - x0 - w) // 2, y0 + (y1 - y0 - h) // 2
        im = src.resize((w, h), Image.LANCZOS)
        if k > 1.05:
            im = im.filter(ImageFilter.UnsharpMask(radius=max(1.0, k), percent=70, threshold=2))
        mask = Image.new("L", im.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=round(min(w, h) * 0.03), fill=255)
        canvas.paste(im, (bx, by), mask)


def _trim_white(im: Image.Image) -> Image.Image:
    """Cắt bỏ lề trắng và viền xám mảnh quanh ảnh chụp nền trắng, chỉ giữ phần máy (chừa lề nhỏ)."""
    from PIL import ImageOps
    w, h = im.size
    edge = max(2, round(min(w, h) * 0.012))  # bỏ đường viền khung mảnh ở mép ảnh gốc
    core = im.crop((edge, edge, w - edge, h - edge)) if w > edge * 4 and h > edge * 4 else im
    dark = ImageOps.invert(core.convert("L")).point(lambda v: 255 if v > 22 else 0)
    box = dark.getbbox()
    if not box:
        return core
    m = round(max(box[2] - box[0], box[3] - box[1]) * 0.03)
    box = (max(0, box[0] - m), max(0, box[1] - m), min(core.width, box[2] + m), min(core.height, box[3] + m))
    out = Image.new("RGB", core.size, (255, 255, 255))
    out.paste(core.crop(box), box[:2])  # ngoài phần máy là trắng tinh (hết viền, hết vệt xám)
    return out.crop(box)


def _footer(canvas: Image.Image, d: Design, box, primary, navy, s: float) -> None:
    """Chân trang màu nhấn đậm: tên web + dòng dịch vụ | hotline | nút "Liên hệ tư vấn"."""
    x0, y0, x1, y1 = (round(v) for v in box)
    W, h = x1 - x0, y1 - y0
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((x0, y0, x1, y1), fill=navy)
    fg = text_on(navy)
    soft = _mix(fg, navy, 0.25)
    pad = round(min(40 * s, W * 0.035))
    sections = [0.32, 0.36, 0.32] if d.phone else [0.55, 0.45]
    xs = [x0 + pad]
    for frac in sections[:-1]:
        xs.append(xs[-1] + (W - pad * 2) * frac)
    # Web + dòng dịch vụ
    cw = (W - pad * 2) * sections[0] - pad
    site = (d.website or d.brand_name).upper()
    big = fit(draw, site, "ExtraBold", cw, h * 0.38, round(min(52 * s, h * 0.32)), round(16 * s), 1.05)
    bar = max(3, round(h * 0.035))
    note = fit(draw, d.footer_note, "Regular", cw, h * 0.22, round(min(22 * s, h * 0.16)), round(11 * s)) \
        if d.footer_note else None
    total = big.height + bar + h * 0.04 + (note.height + h * 0.04 if note else 0)
    y = y0 + (h - total) / 2
    y = draw_block(draw, big, xs[0], y, fg)
    site_w = max((_width(draw, ln, big.font) for ln in big.lines), default=0)
    y += h * 0.03
    draw.rectangle((xs[0], y, xs[0] + site_w, y + bar), fill=primary)  # gạch chân đỏ dưới tên web
    y += bar
    if note:
        draw_block(draw, note, xs[0], y + h * 0.04, soft)
    for sx in xs[1:]:
        draw.line((sx - pad * 0.5, y0 + h * 0.18, sx - pad * 0.5, y1 - h * 0.18), fill=_mix(navy, fg, 0.35),
                  width=max(1, round(2 * s)))
    # Hotline
    if d.phone:
        hx = xs[1] + pad * 0.3
        cs = round(min(h * 0.46, 78 * s))
        cy = y0 + (h - cs) / 2
        draw.ellipse((hx, cy, hx + cs, cy + cs), outline=fg, width=max(2, round(4 * s)))
        isz = round(cs * 0.56)
        canvas.alpha_composite(icon("phone", isz, fg), (round(hx + (cs - isz) / 2), round(cy + (cs - isz) / 2)))
        draw = ImageDraw.Draw(canvas)
        tx = hx + cs + pad * 0.5
        tw = xs[2] - tx - pad
        cap = fit(draw, "Hotline tư vấn", "Bold", tw, h * 0.24, round(min(28 * s, h * 0.19)), round(12 * s))
        num = fit(draw, d.phone, "ExtraBold", tw, h * 0.34, round(min(52 * s, h * 0.32)), round(16 * s), 1.0)
        y = y0 + (h - cap.height - num.height) / 2
        y = draw_block(draw, cap, tx, y, fg)
        draw_block(draw, num, tx, y, fg)
    # Nút liên hệ
    bx0 = xs[2] if d.phone else xs[1]
    bx1 = x1 - pad
    bw = bx1 - bx0
    bh = round(min(h * 0.44, 76 * s))
    note_h = round(min(h * 0.2, 30 * s))
    by = y0 + (h - bh - note_h - h * 0.04) / 2
    draw.rounded_rectangle((bx0, by, bx1, by + bh), radius=bh / 2, fill=primary)
    lab = fit(draw, d.cta or "Liên hệ tư vấn", "ExtraBold", bw - bh * 1.3, bh * 0.7, round(bh * 0.46), round(12 * s), 1.0)
    lw = max(_width(draw, ln, lab.font) for ln in lab.lines)
    chev = round(bh * 0.44)
    gx = bx0 + (bw - lw - chev * 0.9) / 2
    draw_block(draw, lab, gx, by + (bh - lab.height) / 2 - bh * 0.04, text_on(primary))
    canvas.alpha_composite(icon("chevron-right", chev, text_on(primary)),
                           (round(gx + lw + chev * 0.1), round(by + (bh - chev) / 2)))
    draw = ImageDraw.Draw(canvas)
    sub_text = "Gọi hoặc nhắn Zalo" if d.cta and "báo giá" in d.cta.lower() else "Tư vấn sản phẩm • Yêu cầu báo giá"
    sub = fit(draw, sub_text, "Regular", bw, note_h, round(note_h * 0.8), round(10 * s))
    draw_block(draw, sub, bx0, by + bh + h * 0.04, soft, "center", bw)


def _header(canvas: Image.Image, d: Design, box, navy, s: float, primary=(227, 27, 35)) -> None:
    """Logo khách | huy hiệu hãng + tên máy (chữ lớn) / dòng mô tả."""
    x0, y0, x1, y1 = box
    h = y1 - y0
    W = x1 - x0
    draw = ImageDraw.Draw(canvas)
    lw = _brand_logo(canvas, d, x0, y0 + h * 0.08, W * 0.4, h * 0.84, primary, navy)
    dx = x0 + lw + W * 0.03
    draw.line((dx, y0 + h * 0.12, dx, y1 - h * 0.12), fill=(200, 205, 214), width=max(2, round(3 * s)))
    tx = dx + W * 0.03
    if d.maker_logo is not None:  # logo hãng thật anh tải lên ở hồ sơ thương hiệu
        ml = d.maker_logo.convert("RGBA")
        mb = _ink_box(ml).getbbox()
        ml = ml.crop(mb) if mb else ml
        ml.thumbnail((int(h * 1.5), int(h * 0.8)), Image.LANCZOS)
        canvas.alpha_composite(ml, (round(tx), round(y0 + (h - ml.height) / 2)))
        tx += ml.width + W * 0.025
        draw = ImageDraw.Draw(canvas)
    elif d.maker:
        bs = h * 0.78
        tx += _maker_badge(canvas, d.maker, tx, y0 + (h - bs) / 2, bs, navy) + W * 0.02
        draw = ImageDraw.Draw(canvas)
    tw = x1 - tx
    sub_h = h * 0.32 if d.subline else 0
    head = fit(draw, d.headline, "ExtraBold", tw, h - sub_h, round(min(80 * s, h * 0.5)), round(22 * s), 1.05)
    sub = fit(draw, d.subline, "Bold", tw, sub_h, round(min(32 * s, h * 0.24)), round(13 * s), 1.1) if d.subline \
        else None
    total = head.height + (sub.height if sub else 0)
    y = y0 + (h - total) / 2
    y = draw_block(draw, head, tx, y, navy)
    if sub:
        draw_block(draw, sub, tx, y, INK)


def card_fonts(ch: float, s: float) -> tuple[int, int]:
    return round(min(40 * s, ch * 0.36)), round(min(26 * s, ch * 0.24))


def _cards_column(canvas, specs, box, primary, s, rows_max, fs=()) -> list:
    """Xếp ô thông số thành một cột trong box. Trả về các dòng chưa xếp được."""
    x0, y0, x1, y1 = box
    n = min(len(specs), rows_max)
    if n == 0:
        return list(specs)
    gap = round(16 * s)
    ch = min(round(96 * s), (y1 - y0 - gap * (n - 1)) / n)
    for i in range(n):
        y = y0 + i * (ch + gap)
        spec_card(canvas, (x0, y, x1, y + ch), specs[i][0], specs[i][1], primary, s, fs or card_fonts(ch, s))
    return list(specs[n:])


def _cards_grid(canvas, specs, box, primary, s, cols, fs=()) -> None:
    x0, y0, x1, y1 = box
    if not specs:
        return
    gap = round(16 * s)
    rows = -(-len(specs) // cols)
    cw = (x1 - x0 - gap * (cols - 1)) / cols
    ch = min(round(130 * s), (y1 - y0 - gap * (rows - 1)) / rows)
    for i, (value, label) in enumerate(specs):
        r, c = divmod(i, cols)
        x = x0 + c * (cw + gap)
        y = y0 + r * (ch + gap)
        spec_card(canvas, (x, y, x + cw, y + ch), value, label, primary, s, fs or card_fonts(ch, s))


def render_thong_so(d: Design, canvas: Image.Image, draw, primary, accent):
    W, H = d.width, d.height
    s = min(W, H) / 1080
    navy = accent if sum(accent) < 330 else NAVY  # màu nhấn sáng quá thì chân trang dùng xanh đậm mặc định
    specs = tidy_specs([list(x) for x in (d.specs or [])][:MAX_SPECS], d.headline, d.maker)
    ratio = W / H
    _background(canvas, d, (0, 0, W, H), primary)
    pad = round(36 * s)
    if ratio <= 1.25:  # vuông, dọc, story
        tall = H / W
        head_h = round(H * (0.135 if tall < 1.1 else 0.12 if tall < 1.5 else 0.085))
        foot_h = round(H * (0.14 if tall < 1.1 else 0.125 if tall < 1.5 else 0.08))
        _header(canvas, d, (pad, pad * 0.6, W - pad, pad * 0.6 + head_h), navy, s, primary)
        y = pad * 0.6 + head_h + round(14 * s)
        if d.tag:
            band_h = round(min(80 * s, H * 0.07))
            _slogan(canvas, d.tag, (W * 0.2, y, W * 0.9, y + band_h), primary, s)
            y += band_h + round(20 * s)
        body = (pad, y, W - pad, H - foot_h - round(22 * s))
        bx0, by0, bx1, by1 = body
        gap = round(18 * s)
        if not specs:
            _product(canvas, d, body)
        elif tall >= 1.4:  # story: sản phẩm trên, lưới 2 cột ô thông số dưới
            rows = -(-len(specs) // 2)
            grid_h = min((by1 - by0) * 0.45, rows * round(110 * s) + (rows - 1) * gap)
            _product(canvas, d, (bx0, by0, bx1, by1 - grid_h - gap))
            _cards_grid(canvas, specs, (bx0, by1 - grid_h, bx1, by1), primary, s, 2 if len(specs) > 1 else 1)
        else:  # vuông, dọc: cột ô gọn bên phải, phần dư xếp một hàng dưới (tối đa 3)
            col_w = (bx1 - bx0) * (0.37 if tall < 1.1 else 0.4)
            per_col = 5
            more = len(specs) > per_col
            row_h = round(min(100 * s, (by1 - by0) * 0.17)) if more else 0
            col_box = (bx1 - col_w, by0, bx1, by1 - (row_h + gap if more else 0))
            n_col = min(len(specs), per_col)
            ch = min(round(96 * s), (col_box[3] - by0 - round(16 * s) * (n_col - 1)) / n_col)
            fs = (round(min(30 * s, ch * 0.32)), round(min(19 * s, ch * 0.21)))
            rest = _cards_column(canvas, specs, col_box, primary, s, per_col, fs)
            _product(canvas, d, (bx0 - pad * 0.3, by0, bx1 - col_w - gap, col_box[3]))
            if rest:
                _cards_grid(canvas, rest[:3], (bx0, col_box[3] + gap, bx1, by1), primary, s, 3, fs)
        _footer(canvas, d, (0, H - foot_h, W, H), primary, navy, s)
        return
    # Ngang: banner, ảnh đại diện bài web, bìa Facebook, YouTube
    head_h = round(H * 0.19)
    foot_h = round(H * 0.17)
    _header(canvas, d, (pad, pad * 0.5, W * (0.62 if d.tag else 1) - pad, pad * 0.5 + head_h), navy, s, primary)
    if d.tag:
        _slogan(canvas, d.tag, (W * 0.62, pad * 0.5 + head_h * 0.22, W - pad, pad * 0.5 + head_h * 0.82), primary, s)
    y = pad * 0.5 + head_h + round(16 * s)
    by1 = H - foot_h - round(18 * s)
    if not specs:
        _product(canvas, d, (pad, y, W - pad, by1))
    else:
        split = W * (0.42 if ratio < 2.2 else 0.32)
        _product(canvas, d, (pad, y, split - round(18 * s), by1))
        cols = 1 if len(specs) <= 3 else 2 if ratio < 2.2 or len(specs) <= 6 else 3
        rows_fit = max(1, int((by1 - y + round(16 * s)) // round(84 * s)))
        keep = specs[:rows_fit * cols]
        _cards_grid(canvas, keep, (split, y, W - pad, by1), primary, s, cols)
    _footer(canvas, d, (0, H - foot_h, W, H), primary, navy, s)
