"""Ba mẫu ảnh thiết kế của bộ ảnh sản phẩm (đợt 2), cùng khung với mẫu Thông số: đầu logo + tên máy, chân trang
web + hotline + nút liên hệ. Nội dung lấy từ Design.layout (do app/product_sets.py chép từ hồ sơ sản phẩm):

- KET_NOI: ảnh chụp thật mặt sau máy + điểm đánh số {"points": [{"x": %, "y": %, "label": ...}]}.
- CHON_MUA: {"fit": [...], "features": [...], "notes": [...]} ba khối Phù hợp / Đặc điểm khi dùng / Lưu ý.
- MUC: ảnh hộp mực thật + bảng {"oem": tên, "compat": tên, "rows": [[nhãn, chính hãng, tương thích]], "note": ...}.

Máy chỉ vẽ chữ người nhập; ô trống thì in "—", không tự điền.
"""
from PIL import Image, ImageDraw

from .image_render import WHITE, Design, _mix, draw_block, fit, font, text_on
from .image_specs import INK, MUTED, NAVY, _background, _footer, _header, _shadow_card, icon

SET_TEMPLATES = ("KET_NOI", "CHON_MUA", "MUC")
SECTION = {"KET_NOI": "Mặt sau và cổng kết nối", "CHON_MUA": "Tư vấn chọn mua", "MUC": "Mực tương thích"}
MAX_POINTS = 6
MAX_LINES = 4


def _frame(d: Design, canvas: Image.Image, primary, accent):
    """Nền, đầu, chân giống mẫu Thông số. Trả về (khung thân ảnh, màu xanh đậm, tỉ lệ cỡ)."""
    W, H = d.width, d.height
    s = min(W, H) / 1080
    navy = accent if sum(accent) < 330 else NAVY
    _background(canvas, d, (0, 0, W, H), primary)
    pad = round(36 * s)
    tall = H / W
    head_h = round(H * (0.135 if tall < 1.1 else 0.12 if tall < 1.5 else 0.085))
    foot_h = round(H * (0.14 if tall < 1.1 else 0.125 if tall < 1.5 else 0.08))
    _header(canvas, d, (pad, pad * 0.6, W - pad, pad * 0.6 + head_h), navy, s, primary)
    _footer(canvas, d, (0, H - foot_h, W, H), primary, navy, s)
    y0 = pad * 0.6 + head_h + round(16 * s)
    return (pad, y0, W - pad, H - foot_h - round(22 * s)), navy, s


def _section_title(canvas, text: str, x: float, y: float, w: float, color, s: float) -> float:
    """Dải tiêu đề nhỏ: vạch màu + chữ đậm. Trả về y bên dưới."""
    draw = ImageDraw.Draw(canvas)
    size = round(34 * s)
    draw.rounded_rectangle((x, y + size * 0.15, x + round(8 * s), y + size * 1.15), radius=round(4 * s), fill=color)
    block = fit(draw, text, "ExtraBold", w - round(22 * s), size * 1.3, size, round(20 * s), 1.1)
    draw_block(draw, block, x + round(22 * s), y, INK)
    return y + max(block.height, size * 1.3) + round(10 * s)


def _number(draw, n: int, cx: float, cy: float, r: float, fill) -> None:
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill, outline=WHITE, width=max(2, round(r * 0.18)))
    f = font("ExtraBold", max(10, round(r * 1.15)))
    draw.text((cx, cy + r * 0.04), str(n), font=f, fill=text_on(fill), anchor="mm")


def _photo_card(canvas, photo: Image.Image, box, s: float) -> tuple[float, float, float]:
    """Ảnh gốc giữ nguyên tỉ lệ trong thẻ trắng. Trả về (x, y, hệ số phóng) để đặt điểm theo % ảnh gốc."""
    x0, y0, x1, y1 = (round(v) for v in box)
    _shadow_card(canvas, (x0, y0, x1, y1), round(min(x1 - x0, y1 - y0) * 0.035), s)
    inner = round(min(x1 - x0, y1 - y0) * 0.04)
    cw, ch = x1 - x0 - inner * 2, y1 - y0 - inner * 2
    src = photo.convert("RGB")
    k = min(cw / src.width, ch / src.height)
    w, h = max(1, round(src.width * k)), max(1, round(src.height * k))
    px, py = x0 + (x1 - x0 - w) // 2, y0 + (y1 - y0 - h) // 2
    canvas.paste(src.resize((w, h), Image.LANCZOS), (px, py))
    return px, py, k


def _ket_noi(d: Design, canvas, primary, accent):
    (bx0, by0, bx1, by1), navy, s = _frame(d, canvas, primary, accent)
    points = [p for p in (d.layout or {}).get("points", []) if str(p.get("label", "")).strip()][:MAX_POINTS]
    rows = -(-len(points) // 2) if points else 0
    row_h = round(62 * s)
    legend_h = rows * row_h + (round(14 * s) if rows else 0)
    photo_box = (bx0, by0, bx1, by1 - legend_h)
    if d.photo1 is None:
        return
    px, py, k = _photo_card(canvas, d.photo1, photo_box, s)
    draw = ImageDraw.Draw(canvas)
    r = round(26 * s)
    for i, p in enumerate(points, 1):
        cx = px + d.photo1.width * k * min(100.0, max(0.0, float(p.get("x", 50)))) / 100
        cy = py + d.photo1.height * k * min(100.0, max(0.0, float(p.get("y", 50)))) / 100
        draw.ellipse((cx - r * 1.55, cy - r * 1.55, cx + r * 1.55, cy + r * 1.55), outline=primary,
                     width=max(2, round(4 * s)))
        _number(draw, i, cx, cy, r, primary)
    y = by1 - legend_h + round(14 * s)
    col_w = (bx1 - bx0) / 2
    for i, p in enumerate(points, 1):
        row, col = divmod(i - 1, 2)
        x = bx0 + col * col_w
        yy = y + row * row_h
        _number(draw, i, x + r, yy + row_h / 2, r, navy)
        block = fit(draw, str(p["label"]).strip(), "Bold", col_w - r * 2 - round(28 * s), row_h * 0.95,
                    round(30 * s), round(18 * s), 1.05)
        draw_block(draw, block, x + r * 2 + round(14 * s), yy + (row_h - block.height) / 2, INK)


def _lines(layout: dict, key: str) -> list[str]:
    return [" ".join(str(x).split()) for x in (layout.get(key) or []) if str(x).strip()][:MAX_LINES]


def _chon_mua(d: Design, canvas, primary, accent):
    (bx0, by0, bx1, by1), navy, s = _frame(d, canvas, primary, accent)
    layout = d.layout or {}
    blocks = [("Phù hợp với", "printer", navy, _lines(layout, "fit")),
              ("Đặc điểm khi dùng", "settings", navy, _lines(layout, "features")),
              ("Lưu ý trước khi mua", "", primary, _lines(layout, "notes"))]
    blocks = [b for b in blocks if b[3]]
    if not blocks:
        return
    gap = round(18 * s)
    weights = [len(b[3]) + 1.3 for b in blocks]
    avail = by1 - by0 - gap * (len(blocks) - 1)
    line_size = round(min(32 * s, avail / sum(weights) * 0.62))
    y = by0
    for (title, ic, color, lines), wgt in zip(blocks, weights):
        h = avail * wgt / sum(weights)
        _shadow_card(canvas, (bx0, y, bx1, y + h), round(18 * s), s)
        if not ic:  # Lưu ý: viền trái màu chính cho nổi
            ImageDraw.Draw(canvas).rounded_rectangle((bx0, y, bx0 + round(10 * s), y + h), radius=round(5 * s),
                                                     fill=primary)
        draw = ImageDraw.Draw(canvas)
        isz = round(44 * s)
        ix, iy = bx0 + round(26 * s), y + round(20 * s)
        if ic:
            canvas.alpha_composite(icon(ic, isz, color), (round(ix), round(iy)))
        else:
            draw.ellipse((ix, iy, ix + isz, iy + isz), fill=primary)
            draw.text((ix + isz / 2, iy + isz / 2), "!", font=font("ExtraBold", round(isz * 0.7)),
                      fill=WHITE, anchor="mm")
        draw = ImageDraw.Draw(canvas)
        head = fit(draw, title, "ExtraBold", bx1 - ix - isz - round(40 * s), isz, round(34 * s), round(20 * s), 1.0)
        draw_block(draw, head, ix + isz + round(16 * s), iy + (isz - head.height) / 2, color)
        ty = iy + isz + round(12 * s)
        tx = ix + round(8 * s)
        tw = bx1 - tx - round(30 * s)
        per = (y + h - round(14 * s) - ty) / max(1, len(lines))
        for ln in lines:
            block = fit(draw, ln, "Regular", tw - round(30 * s), per, line_size, round(16 * s), 1.12)
            draw.ellipse((tx, ty + block.line_h * 0.36, tx + round(11 * s), ty + block.line_h * 0.36 + round(11 * s)),
                         fill=color)
            draw_block(draw, block, tx + round(30 * s), ty, INK)
            ty += min(per, block.height + round(8 * s))
        y += h + gap


def _muc(d: Design, canvas, primary, accent):
    (bx0, by0, bx1, by1), navy, s = _frame(d, canvas, primary, accent)
    layout = d.layout or {}
    rows = [r for r in layout.get("rows") or [] if str(r[0]).strip()][:5]
    gap = round(18 * s)
    top_h = (by1 - by0) * (0.5 if rows else 1.0)
    split = bx0 + (bx1 - bx0) * 0.46
    if d.photo1 is not None:
        _photo_card(canvas, d.photo1, (bx0, by0, split - gap / 2, by0 + top_h), s)
    draw = ImageDraw.Draw(canvas)
    # Bên phải ảnh: tên vật tư chính hãng và thay thế, có nhãn phân biệt rõ
    rx, rw = split + gap / 2, bx1 - split - gap / 2
    y = by0 + round(6 * s)
    for tag, name, color in (("CHÍNH HÃNG", layout.get("oem", ""), navy),
                             ("TƯƠNG THÍCH", layout.get("compat", ""), primary)):
        name = " ".join(str(name or "").split())
        if not name:
            continue
        f = font("ExtraBold", round(22 * s))
        tw = draw.textlength(tag, font=f) + round(28 * s)
        draw.rounded_rectangle((rx, y, rx + tw, y + round(40 * s)), radius=round(20 * s), fill=color)
        draw.text((rx + tw / 2, y + round(20 * s)), tag, font=f, fill=text_on(color), anchor="mm")
        y += round(50 * s)
        block = fit(draw, name, "ExtraBold", rw, top_h * 0.3, round(40 * s), round(20 * s), 1.08)
        y = draw_block(draw, block, rx, y, INK) + round(22 * s)
    note = " ".join(str(layout.get("note") or "").split())
    if note and y < by0 + top_h - round(40 * s):
        block = fit(draw, note, "Regular", rw, by0 + top_h - y, round(24 * s), round(15 * s), 1.15)
        draw_block(draw, block, rx, y, MUTED)
    if not rows:
        return
    # Bảng so sánh: nhãn | chính hãng | tương thích; ô trống in "—"
    ty0 = by0 + top_h + gap
    _shadow_card(canvas, (bx0, ty0, bx1, by1), round(18 * s), s)
    draw = ImageDraw.Draw(canvas)
    cols = [bx0, bx0 + (bx1 - bx0) * 0.3, bx0 + (bx1 - bx0) * 0.65, bx1]
    head_h = round(58 * s)
    draw.rounded_rectangle((bx0, ty0, bx1, ty0 + head_h), radius=round(18 * s), fill=_mix(navy, WHITE, 0.92))
    draw.rectangle((bx0, ty0 + head_h - round(18 * s), bx1, ty0 + head_h), fill=_mix(navy, WHITE, 0.92))
    for i, (title, color) in enumerate((("Chính hãng", navy), ("Tương thích", primary)), 1):
        block = fit(draw, title, "ExtraBold", cols[i + 1] - cols[i] - round(24 * s), head_h, round(28 * s),
                    round(16 * s), 1.0)
        draw_block(draw, block, cols[i] + round(16 * s), ty0 + (head_h - block.height) / 2, color)
    row_h = (by1 - ty0 - head_h) / len(rows)
    for j, r in enumerate(rows):
        yy = ty0 + head_h + j * row_h
        if j:
            draw.line((bx0 + round(16 * s), yy, bx1 - round(16 * s), yy), fill=(228, 231, 236),
                      width=max(1, round(2 * s)))
        cells = [str(r[0]).strip(), str(r[1] if len(r) > 1 else "").strip() or "—",
                 str(r[2] if len(r) > 2 else "").strip() or "—"]
        for i, text in enumerate(cells):
            block = fit(draw, text, "Bold" if i else "Regular", cols[i + 1] - cols[i] - round(28 * s), row_h * 0.9,
                        round(28 * s), round(15 * s), 1.08)
            draw_block(draw, block, cols[i] + round(16 * s), yy + (row_h - block.height) / 2,
                       MUTED if i == 0 else INK)


RENDERERS = {"KET_NOI": _ket_noi, "CHON_MUA": _chon_mua, "MUC": _muc}


def render_set(d: Design, canvas: Image.Image, draw, primary, accent) -> None:
    RENDERERS[d.template](d, canvas, primary, accent)
