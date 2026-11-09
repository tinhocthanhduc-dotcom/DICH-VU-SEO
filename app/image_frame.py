"""Sửa nhanh ảnh web ngay trên phiếu (như màn Sửa ảnh của app Thành Đức): đặt ảnh gốc vào khung, phóng to / thu nhỏ,
xoay chỉnh góc, xoay 90°, lật ngang, dời ảnh, căn giữa tự động, và đóng logo ở chỗ anh kéo tới, to nhỏ tùy ý.

Không tách nền, không đổi màu. Màn phiếu xem trước bằng CSS theo đúng công thức ở đây (app/web/static/sua-nhanh.js).
Số đo tính theo tỷ lệ khung nên một lần chỉnh dùng được cho mọi cỡ của phiếu.
"""
from __future__ import annotations

from PIL import Image, ImageChops, ImageFilter, ImageOps

FRAME_TEMPLATES = ("GIU_NGUYEN", "CHI_LOGO")
LOGO_DEFAULT = {"on": True, "x": 0.8, "y": 0.84, "w": 0.16}  # góc phải dưới, rộng 16% khung


def clean_frame(b: dict | None) -> dict:
    """Thông số chỉnh trên màn: z phóng (1 = vừa khít khung), r độ xoay, x, y dời tâm ảnh theo tỷ lệ khung,
    q số lần xoay 90°, f lật ngang, tu = máy tự căn giữa; logo {on, x, y góc trên trái, w rộng} theo tỷ lệ khung."""
    b = b if isinstance(b, dict) else {}

    def num(src, k, default, lo, hi):
        try:
            v = float(src.get(k, default))
        except (TypeError, ValueError):
            return default
        return default if v != v else max(lo, min(hi, v))

    lg = b.get("logo") if isinstance(b.get("logo"), dict) else {}
    return {"z": num(b, "z", 1.0, 0.2, 5.0), "r": num(b, "r", 0.0, -45.0, 45.0), "x": num(b, "x", 0.0, -1.5, 1.5),
            "y": num(b, "y", 0.0, -1.5, 1.5), "q": int(num(b, "q", 0, 0, 3)), "f": bool(b.get("f")),
            "tu": bool(b.get("tu")),
            "logo": {"on": bool(lg.get("on", LOGO_DEFAULT["on"])), "x": num(lg, "x", LOGO_DEFAULT["x"], -0.5, 1.0),
                     "y": num(lg, "y", LOGO_DEFAULT["y"], -0.5, 1.0), "w": num(lg, "w", LOGO_DEFAULT["w"], 0.04, 0.8)}}


def background_of(im: Image.Image) -> tuple[int, int, int]:
    """Màu viền ảnh (trung vị điểm sát mép) để tô phần khung trống; gần trắng thì trắng hẳn."""
    small = im.convert("RGB")
    small.thumbnail((200, 200))
    w, h = small.size
    d = max(1, int(min(w, h) * 0.03))
    px = [small.getpixel((x, y)) for y in range(h) for x in range(w) if x < d or y < d or x >= w - d or y >= h - d]
    color = tuple(sorted(p[k] for p in px)[len(px) // 2] for k in range(3))
    return (255, 255, 255) if min(color) >= 235 else color  # type: ignore[return-value]


def product_box(im: Image.Image, bg, threshold: int = 32) -> tuple[int, int, int, int] | None:
    """Khung bao phần khác màu nền (sản phẩm). Bỏ đốm lẻ và đường viền mảnh sát mép ảnh gốc."""
    small = im.convert("RGB")
    small.thumbnail((400, 400))
    k = im.width / small.width
    diff = ImageChops.difference(small, Image.new("RGB", small.size, bg)).convert("L")
    diff = diff.point(lambda v: 255 if v > threshold else 0).filter(ImageFilter.MedianFilter(5))
    e = max(2, round(min(small.size) * 0.02))  # viền khung xám mảnh ở mép ảnh web không tính là sản phẩm
    inner = Image.new("L", small.size, 0)
    inner.paste(diff.crop((e, e, small.width - e, small.height - e)), (e, e))
    box = inner.getbbox()
    if not box or (box[2] - box[0]) * (box[3] - box[1]) < 0.01 * small.width * small.height:
        return None
    return tuple(int(round(v * k)) for v in box)  # type: ignore[return-value]


def auto_center(iw: int, ih: int, box, W: int, H: int, fill: float = 0.9) -> dict:
    """z, x, y để sản phẩm nằm giữa và chiếm `fill` khung (cùng công thức nút Căn giữa tự động trên màn)."""
    if not box:
        return {"z": 1.0, "x": 0.0, "y": 0.0}
    s0 = min(W / iw, H / ih)
    bw, bh = max(1, box[2] - box[0]), max(1, box[3] - box[1])
    s = fill * min(W / bw, H / bh)
    cx, cy = (box[0] + box[2]) / 2 - iw / 2, (box[1] + box[3]) / 2 - ih / 2
    return {"z": max(0.2, min(5.0, s / s0)), "x": -cx * s / W, "y": -cy * s / H}


def place(canvas: Image.Image, photo: Image.Image | None, logo: Image.Image | None, frame: dict) -> None:
    """Vẽ ảnh gốc vào khung theo thông số, rồi đóng logo (nếu bật) đúng chỗ, đúng cỡ anh kéo."""
    b = clean_frame(frame)
    W, H = canvas.size
    if photo is not None:
        im = ImageOps.exif_transpose(photo)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            flat = Image.new("RGB", im.size, (255, 255, 255))
            flat.paste(im, mask=im.getchannel("A"))
            im = flat
        im = im.convert("RGB")
        if b["q"]:
            im = im.rotate(-90 * b["q"], expand=True)
        if b["f"]:
            im = ImageOps.mirror(im)
        bg = background_of(im)
        if b["tu"]:
            b.update(auto_center(im.width, im.height, product_box(im, bg), W, H), r=0.0)
        s = min(W / im.width, H / im.height) * b["z"]
        nw, nh = max(1, round(im.width * s)), max(1, round(im.height * s))
        layer = im.resize((nw, nh), Image.LANCZOS).convert("RGBA")
        if s > 1.05:  # ảnh nhỏ phóng to: làm nét nhẹ
            layer = layer.filter(ImageFilter.UnsharpMask(radius=max(1.0, s * 0.8), percent=60, threshold=2))
        if b["r"]:
            layer = layer.rotate(-b["r"], resample=Image.BICUBIC, expand=True, fillcolor=(0, 0, 0, 0))
        canvas.paste(bg + (255,), (0, 0, W, H))
        cx, cy = W / 2 + b["x"] * W, H / 2 + b["y"] * H
        _paste_clip(canvas, layer, round(cx - layer.width / 2), round(cy - layer.height / 2))
    lg = b["logo"]
    if logo is not None and lg["on"]:
        mark = logo.convert("RGBA")
        box = mark.getchannel("A").getbbox()
        mark = mark.crop(box) if box else mark
        w = max(8, round(W * lg["w"]))
        h = max(1, round(mark.height * w / mark.width))
        mark = mark.resize((w, h), Image.LANCZOS)
        _paste_clip(canvas, mark, round(W * lg["x"]), round(H * lg["y"]))


def _paste_clip(canvas: Image.Image, im: Image.Image, x: int, y: int) -> None:
    """Dán ảnh RGBA cả khi lòi ra ngoài khung (dời ảnh / logo sát mép)."""
    sx, sy = max(0, -x), max(0, -y)
    if sx >= im.width or sy >= im.height or x >= canvas.width or y >= canvas.height:
        return
    canvas.alpha_composite(im, (max(0, x), max(0, y)), (sx, sy))
