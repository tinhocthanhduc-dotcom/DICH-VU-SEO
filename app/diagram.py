"""Ảnh sơ đồ / biểu đồ / bản vẽ giữa bài: không nhờ image_gen (hay từ chối, vẽ chữ sai), mà để Codex viết một file SVG
đơn giản, app tự vẽ ra PNG bằng Pillow với phông chữ tiếng Việt và màu thương hiệu.

Chỉ đọc một phần nhỏ của SVG (hình chữ nhật, tròn, elip, đường thẳng, đường gấp khúc, đa giác, chữ, nhóm g có dịch
chuyển translate). Không tải gì từ ngoài, không chạy script. Thiếu thứ gì thì bỏ qua thứ đó, không làm hỏng cả ảnh.
"""
import io
import re
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageColor, ImageDraw, ImageFont

from .errors import BusinessError

# Chỗ [ẢNH: ...] có các chữ này là ảnh dạng sơ đồ: vẽ bằng SVG, không gọi image_gen.
_KEYWORDS = re.compile(r"sơ\s*đồ|biểu\s*đồ|đồ\s*thị|bản\s*vẽ|mặt\s*bằng|lưu\s*đồ|infographic|bảng\s*so\s*sánh"
                       r"|diagram|chart|floor\s*plan", re.I)
# Dấu trong ghi chú việc vẽ: image_gen đã từ chối ảnh chụp này, lần sau vẽ dự phòng bằng SVG.
FALLBACK_NOTE = "[Vẽ dự phòng bằng sơ đồ]"
FILE_NAME = "so-do.svg"
MAX_BYTES = 300_000
MAX_SHAPES = 600
SCALE = 2  # vẽ to gấp đôi rồi thu nhỏ cho mịn cạnh

FONTS = Path(__file__).parent / "fonts"
_REFUSED = re.compile(r"từ chối|refus|declin|not able to|can't help|cannot help|unable to|policy|safety|"
                      r"không thể (?:tạo|vẽ)|không hỗ trợ|vi phạm", re.I)


def is_diagram(text: str) -> bool:
    return bool(_KEYWORDS.search(text or ""))


def refused(reason: str) -> bool:
    """Lý do lỗi cho thấy image_gen từ chối vẽ (không phải hết lượt, quá giờ hay mất mạng)."""
    return bool(_REFUSED.search(reason or ""))


def _color(value: str | None, default=None):
    v = (value or "").strip()
    if not v:
        return default
    if v == "none" or v == "transparent":
        return None
    try:
        return ImageColor.getrgb(v)[:3]
    except ValueError:
        return default


def _num(value, default: float = 0.0) -> float:
    m = re.match(r"\s*(-?\d+(?:\.\d+)?)", str(value or ""))
    return float(m.group(1)) if m else default


def _style(el: ET.Element, parent: dict) -> dict:
    """Thuộc tính vẽ, kế thừa từ nhóm cha. Hỗ trợ cả style="fill:..;stroke:.."."""
    st = dict(parent)
    attrs = dict(el.attrib)
    for part in (attrs.pop("style", "") or "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            attrs[k.strip()] = v.strip()
    for k in ("fill", "stroke", "stroke-width", "opacity", "fill-opacity", "stroke-opacity", "font-size",
              "font-weight", "text-anchor", "stroke-dasharray"):
        if k in attrs:
            st[k] = attrs[k]
    return st


def _points(raw: str) -> list[tuple[float, float]]:
    nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", raw or "")]
    return list(zip(nums[0::2], nums[1::2]))


def _translate(el: ET.Element) -> tuple[float, float]:
    m = re.search(r"translate\(\s*(-?\d+(?:\.\d+)?)[\s,]*(-?\d+(?:\.\d+)?)?\s*\)", el.get("transform", ""))
    return (float(m.group(1)), float(m.group(2) or 0)) if m else (0.0, 0.0)


def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1]


def _font(size: float, weight: str):
    bold = str(weight).strip() in ("bold", "bolder", "600", "700", "800", "900")
    name = "BeVietnamPro-Bold.ttf" if bold else "BeVietnamPro-Regular.ttf"
    return ImageFont.truetype(str(FONTS / name), max(6, int(size)))


class _Painter:
    def __init__(self, w: int, h: int, sx: float, sy: float, ox: float, oy: float):
        self.img = Image.new("RGBA", (w, h), (255, 255, 255, 255))
        self.sx, self.sy, self.ox, self.oy = sx, sy, ox, oy
        self.count = 0

    def pt(self, x: float, y: float, dx: float, dy: float) -> tuple[float, float]:
        return (self.ox + (x + dx) * self.sx, self.oy + (y + dy) * self.sy)

    def layer(self, alpha: float):
        """Vẽ lên lớp trong suốt rồi phủ lên ảnh, để màu mờ (fill-opacity) ra đúng."""
        return _Layer(self, alpha)


class _Layer:
    def __init__(self, painter: _Painter, alpha: float):
        self.p, self.alpha = painter, max(0.0, min(1.0, alpha))

    def __enter__(self):
        self.ov = Image.new("RGBA", self.p.img.size, (0, 0, 0, 0))
        return ImageDraw.Draw(self.ov)

    def __exit__(self, *exc):
        if self.alpha < 1:
            a = self.ov.getchannel("A").point(lambda v: int(v * self.alpha))
            self.ov.putalpha(a)
        self.p.img.alpha_composite(self.ov)
        return False


def _dashes(d: ImageDraw.ImageDraw, pts, color, width, dash: float):
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        if not length:
            continue
        n = int(length // dash)
        for i in range(0, n + 1, 2):
            a, b = i * dash / length, min(1.0, (i + 1) * dash / length)
            d.line([(x1 + (x2 - x1) * a, y1 + (y2 - y1) * a), (x1 + (x2 - x1) * b, y1 + (y2 - y1) * b)],
                   fill=color, width=width)


def _draw(p: _Painter, el: ET.Element, inherited: dict, dx: float, dy: float):
    tag = _tag(el)
    if tag in ("script", "style", "image", "foreignObject", "use", "defs", "title", "desc", "metadata"):
        return
    st = _style(el, inherited)
    if tag in ("svg", "g", "a"):
        tx, ty = _translate(el)
        for child in el:
            _draw(p, child, st, dx + tx, dy + ty)
        return
    p.count += 1
    if p.count > MAX_SHAPES:
        return
    tx, ty = _translate(el)
    dx, dy = dx + tx, dy + ty
    op = _num(st.get("opacity", 1), 1)
    fill = _color(st.get("fill"), (0, 0, 0))
    stroke = _color(st.get("stroke"), None)
    sw = max(1, round(_num(st.get("stroke-width", 1), 1) * p.sx)) if stroke else 0
    fop = op * _num(st.get("fill-opacity", 1), 1)
    sop = op * _num(st.get("stroke-opacity", 1), 1)
    dash = _num((st.get("stroke-dasharray") or "").split(",")[0].split(" ")[0], 0) * p.sx

    if tag == "text":
        text = " ".join("".join(el.itertext()).split())
        if not text or fill is None:
            return
        x, y = p.pt(_num(el.get("x")), _num(el.get("y")), dx, dy)
        font = _font(_num(st.get("font-size", 16), 16) * p.sy, st.get("font-weight", ""))
        anchor = {"middle": "ms", "end": "rs"}.get(str(st.get("text-anchor", "")).strip(), "ls")
        with p.layer(fop) as d:
            d.text((x, y), text, font=font, fill=fill, anchor=anchor)
        return

    shape = None
    if tag == "rect":
        x, y = p.pt(_num(el.get("x")), _num(el.get("y")), dx, dy)
        w, h = _num(el.get("width")) * p.sx, _num(el.get("height")) * p.sy
        if w <= 0 or h <= 0:
            return
        r = _num(el.get("rx", el.get("ry", 0))) * p.sx
        shape = ("rect", [x, y, x + w, y + h], r)
    elif tag in ("circle", "ellipse"):
        cx, cy = p.pt(_num(el.get("cx")), _num(el.get("cy")), dx, dy)
        rx = _num(el.get("r", el.get("rx"))) * p.sx
        ry = _num(el.get("r", el.get("ry"))) * p.sy
        if rx <= 0 or ry <= 0:
            return
        shape = ("ellipse", [cx - rx, cy - ry, cx + rx, cy + ry], 0)
    elif tag == "line":
        pts = [p.pt(_num(el.get("x1")), _num(el.get("y1")), dx, dy), p.pt(_num(el.get("x2")), _num(el.get("y2")), dx, dy)]
        shape = ("line", pts, 0)
        fill = None
    elif tag in ("polyline", "polygon"):
        pts = [p.pt(x, y, dx, dy) for x, y in _points(el.get("points", ""))]
        if len(pts) < 2:
            return
        shape = ("polygon" if tag == "polygon" else "line", pts, 0)
        if tag == "polyline":
            fill = None
    if shape is None:
        return
    kind, geo, r = shape
    if fill is not None and kind != "line":
        with p.layer(fop) as d:
            if kind == "rect":
                d.rounded_rectangle(geo, radius=r, fill=fill) if r else d.rectangle(geo, fill=fill)
            elif kind == "ellipse":
                d.ellipse(geo, fill=fill)
            else:
                d.polygon(geo, fill=fill)
    if stroke is not None and sw:
        with p.layer(sop) as d:
            if kind in ("line", "polygon"):
                pts = list(geo) + ([geo[0]] if kind == "polygon" else [])
                if dash > 0:
                    _dashes(d, pts, stroke, sw, dash)
                else:
                    d.line(pts, fill=stroke, width=sw, joint="curve")
            elif kind == "rect":
                d.rounded_rectangle(geo, radius=r, outline=stroke, width=sw) if r else d.rectangle(geo, outline=stroke, width=sw)
            else:
                d.ellipse(geo, outline=stroke, width=sw)


def render(svg: str, width: int, height: int) -> bytes:
    """SVG (phần nhỏ đã nói ở trên) → PNG đúng cỡ width×height, nền trắng. SVG sai dạng thì BusinessError."""
    raw = (svg or "").strip()
    if not raw:
        raise BusinessError("BAD_SVG", "Codex không gửi về sơ đồ nào.")
    if len(raw.encode()) > MAX_BYTES:
        raise BusinessError("BAD_SVG", "sơ đồ Codex gửi về quá lớn.")
    if re.search(r"<!(?:DOCTYPE|ENTITY)", raw, re.I):
        raise BusinessError("BAD_SVG", "sơ đồ có phần khai báo lạ, không vẽ.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as e:
        raise BusinessError("BAD_SVG", f"sơ đồ Codex gửi về sai cú pháp ({e}).")
    if _tag(root) != "svg":
        raise BusinessError("BAD_SVG", "file Codex gửi về không phải sơ đồ SVG.")
    vb = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", root.get("viewBox", ""))]
    if len(vb) == 4 and vb[2] > 0 and vb[3] > 0:
        vx, vy, vw, vh = vb
    else:
        vx, vy, vw, vh = 0.0, 0.0, _num(root.get("width"), width) or width, _num(root.get("height"), height) or height
    W, H = width * SCALE, height * SCALE
    s = min(W / vw, H / vh)  # giữ tỉ lệ, phần thừa để nền trắng
    p = _Painter(W, H, s, s, (W - vw * s) / 2 - vx * s, (H - vh * s) / 2 - vy * s)
    _draw(p, root, {}, 0.0, 0.0)
    if p.count == 0:
        raise BusinessError("BAD_SVG", "sơ đồ Codex gửi về trống, không có hình nào.")
    out = io.BytesIO()
    p.img.convert("RGB").resize((width, height), Image.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()
