"""Tách nền ảnh sản phẩm thật ngay trên Z2 (Đợt B, khóa sản phẩm): AI không vẽ lại sản phẩm, chỉ ảnh chụp thật được dùng.

- Có rembg (mô hình isnet-general-use, chạy CPU, miễn phí): tách nền mọi ảnh. Mô hình tải một lần (~180 MB) vào
  SEO_CUTOUT_HOME (mặc định <thư mục ảnh>/.mo-hinh).
- Không có rembg hoặc tắt (SEO_CUTOUT=off): ảnh chụp trên nền trắng (ảnh sản phẩm web thường vậy) vẫn tách được bằng
  cách lấy phần khác trắng; ảnh nền lộn xộn thì trả None và mẫu dùng nguyên ảnh như cũ.
Kết quả lưu cạnh ảnh gốc (<tên>-tach.png) để lần ghép sau dùng lại, không tách lại.
Thuật toán giữ mảng chính / làm trắng nền chép từ THANHDUC-APP (dang_web/anh.py).
"""
import logging
import os
from collections import deque
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps

log = logging.getLogger(__name__)
MODEL = "isnet-general-use"
MIN_AREA = 0.03       # vật tách được phải chiếm ít nhất 3% ảnh, nhỏ hơn coi như tách hỏng
_session = None


def enabled() -> bool:
    return os.environ.get("SEO_CUTOUT", "on").lower() not in ("off", "0", "false", "tat")


def _rembg(im: Image.Image) -> Image.Image | None:
    """Tách nền bằng rembg; thiếu thư viện hoặc lỗi thì None (dùng cách nền trắng)."""
    global _session
    if not enabled():
        return None
    try:
        import rembg
    except Exception:  # Docker cũ chưa cài rembg, hoặc máy test
        return None
    try:
        if _session is None:
            from .images import media_root
            home = os.environ.get("SEO_CUTOUT_HOME") or str(media_root() / ".mo-hinh")
            os.environ.setdefault("U2NET_HOME", home)
            Path(home).mkdir(parents=True, exist_ok=True)
            _session = rembg.new_session(os.environ.get("SEO_CUTOUT_MODEL") or MODEL)
        return rembg.remove(im.convert("RGB"), session=_session, post_process_mask=True).convert("RGBA")
    except Exception as e:  # hết RAM, tải mô hình lỗi…: không làm hỏng việc ghép
        log.warning("Tách nền lỗi: %s", e)
        return None


def main_region(mask: Image.Image, side: int = 200, keep: float = 0.04) -> Image.Image:
    """Giữ các mảng lớn của mặt nạ (sản phẩm), bỏ mảng nhỏ rời rạc (vết bẩn, góc bàn sót lại)."""
    w, h = mask.size
    k = min(1.0, side / max(w, h))
    nw, nh = max(1, round(w * k)), max(1, round(h * k))
    small = mask.resize((nw, nh), Image.Resampling.BOX).point(lambda v: 255 if v >= 64 else 0)
    px = small.load()
    label = [[0] * nw for _ in range(nh)]
    blobs: list[list[tuple[int, int]]] = []
    for y in range(nh):
        for x in range(nw):
            if px[x, y] and not label[y][x]:
                label[y][x] = len(blobs) + 1
                q, blob = deque([(x, y)]), []
                while q:
                    cx, cy = q.popleft()
                    blob.append((cx, cy))
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                        ax, ay = cx + dx, cy + dy
                        if 0 <= ax < nw and 0 <= ay < nh and px[ax, ay] and not label[ay][ax]:
                            label[ay][ax] = len(blobs) + 1
                            q.append((ax, ay))
                blobs.append(blob)
    if len(blobs) <= 1:
        return mask
    big = max(len(b) for b in blobs)
    out = Image.new("L", (nw, nh), 0)
    op = out.load()
    for b in blobs:
        if len(b) >= keep * big:
            for x, y in b:
                op[x, y] = 255
    out = out.filter(ImageFilter.MaxFilter(3)).resize((w, h), Image.Resampling.NEAREST)
    return ImageChops.multiply(mask, out)


def fill_holes(alpha: Image.Image, side: int = 400) -> Image.Image:
    """Lấp lỗ bên trong sản phẩm: máy in trắng chụp nền trắng thì mặt máy trắng bị coi là nền, thủng lỗ, nhìn bị
    lóa. Phần nào không thông ra mép ảnh thì là thân sản phẩm."""
    w, h = alpha.size
    k = min(1.0, side / max(w, h))
    nw, nh = max(1, round(w * k)), max(1, round(h * k))
    small = alpha.resize((nw, nh), Image.Resampling.BOX).point(lambda v: 255 if v >= 24 else 0)
    pad = Image.new("L", (nw + 2, nh + 2), 0)
    pad.paste(small, (1, 1))
    ImageDraw.floodfill(pad, (0, 0), 128)
    inside = pad.crop((1, 1, nw + 1, nh + 1)).point(lambda v: 0 if v == 128 else 255)
    inside = inside.filter(ImageFilter.MinFilter(3)).resize((w, h), Image.Resampling.BILINEAR)
    return ImageChops.lighter(alpha, inside)


def white_border(im: Image.Image, level: int = 242, share: float = 0.85) -> bool:
    """Viền ảnh phần lớn là trắng (ảnh chụp trên nền trắng / đã tách nền)."""
    small = im.convert("L").resize((64, 64))
    px = small.load()
    edge = [px[x, y] for x in range(64) for y in (0, 63)] + [px[x, y] for y in range(1, 63) for x in (0, 63)]
    return sum(v >= level for v in edge) >= share * len(edge)


def _not_white(im: Image.Image, level: int = 28) -> Image.Image:
    white = Image.new("RGB", im.size, (255, 255, 255))
    m = ImageChops.difference(im.convert("RGB"), white).convert("L").point(lambda v: 255 if v > level else 0)
    return m.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))


def _on_white(im: Image.Image) -> Image.Image | None:
    """Ảnh chụp trên nền trắng: mặt nạ = phần khác trắng (viền mềm), không cần mô hình."""
    rgb = im.convert("RGB")
    if not white_border(rgb):
        return None
    mask = fill_holes(main_region(_not_white(rgb))).filter(ImageFilter.GaussianBlur(0.8))
    out = rgb.convert("RGBA")
    out.putalpha(mask)
    return out


def cut(im: Image.Image) -> Image.Image | None:
    """Ảnh sản phẩm → RGBA đã tách nền, cắt sát, tăng nét và tương phản nhẹ. Không tách được thì None."""
    im = ImageOps.exif_transpose(im)
    rgba = _rembg(im)
    if rgba is not None:
        alpha = main_region(rgba.getchannel("A").point(lambda v: 0 if v < 24 else v))
        if white_border(im.convert("RGB")):  # nền trắng: lấp lỗ trên thân máy trắng (mô hình hay khoét nhầm)
            alpha = fill_holes(alpha)
        rgba.putalpha(alpha)
    else:
        rgba = _on_white(im)
    if rgba is None:
        return None
    box = rgba.getchannel("A").point(lambda v: 255 if v >= 24 else 0).getbbox()
    if not box or (box[2] - box[0]) * (box[3] - box[1]) < MIN_AREA * im.width * im.height:
        return None
    rgba = rgba.crop(box)
    rgb = ImageEnhance.Contrast(rgba.convert("RGB")).enhance(1.05)
    rgb = ImageEnhance.Brightness(rgb).enhance(1.02).filter(ImageFilter.UnsharpMask(radius=1.6, percent=50, threshold=3))
    rgb.putalpha(rgba.getchannel("A"))
    return rgb


_pool = None


CUT_VERSION = 2  # tăng khi đổi cách tách để ảnh đã tách theo cách cũ được tách lại (2: lấp lỗ thân máy trắng)


def _paths(rel: str):
    from .images import path_of
    try:
        src = path_of(rel)
    except Exception:
        return None
    tag = f"-tach{CUT_VERSION}"
    return src, src.with_name(src.stem + tag + ".png"), src.with_name(src.stem + tag + ".none"), \
        src.with_name(src.stem + tag + ".lam")


def state(rel: str) -> str:
    """done (đã tách) | none (không tách được) | pending (đang tách nền ở nền sau) | new (chưa tách) | missing."""
    paths = _paths(rel) if rel else None
    if not paths or not paths[0].exists():
        return "missing"
    _, done, fail, busy = paths
    if done.exists():
        return "done"
    if fail.exists():
        return "none"
    if busy.exists():
        return "pending"
    return "new"


def slow() -> bool:
    """Tách bằng mô hình (vài giây mỗi ảnh) thì chạy nền sau; chỉ cách nền trắng thì làm ngay."""
    if not enabled():
        return False
    try:
        import rembg  # noqa: F401
        return True
    except Exception:
        return False


def make(rel: str) -> Image.Image | None:
    """Tách nền ngay (chặn đến khi xong) và lưu kết quả cạnh ảnh gốc."""
    paths = _paths(rel)
    if not paths or not paths[0].exists():
        return None
    src, done, fail, busy = paths
    try:
        with Image.open(src) as im:
            im.load()
            out = cut(im)
        if out is None:
            fail.write_text("")
            return None
        out.save(done, "PNG", optimize=True)
        return out
    finally:
        busy.unlink(missing_ok=True)


def warm(rel: str, then=None) -> None:
    """Tách nền ở nền sau (một ảnh một lúc để đỡ RAM), xong gọi then() để ghép lại phiếu."""
    global _pool
    paths = _paths(rel)
    if not paths:
        return
    paths[3].write_text("")
    if _pool is None:
        from concurrent.futures import ThreadPoolExecutor
        _pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tach-nen")

    def job():
        try:
            make(rel)
            if then is not None:
                then()
        except Exception as e:  # pragma: no cover - chỉ ghi lại, không làm sập máy chủ
            log.warning("Tách nền nền sau lỗi: %s", e)
    _pool.submit(job)


def cutout_for(rel: str, wait: bool = True) -> Image.Image | None:
    """Bản tách nền của ảnh: có thì dùng lại; chưa có thì tách ngay (wait) hoặc trả None (đang tách nền sau)."""
    st = state(rel)
    if st == "done":
        return Image.open(_paths(rel)[1]).convert("RGBA")
    if st in ("none", "missing", "pending") or not wait:
        return None
    return make(rel)


def shadow(product: Image.Image, blur: int, opacity: int = 70) -> Image.Image:
    """Bóng mềm dưới sản phẩm (cùng cỡ ảnh sản phẩm + lề blur*2) để sản phẩm "đứng" trên nền, không lơ lửng."""
    pad = blur * 2
    a = product.getchannel("A")
    canvas = Image.new("L", (product.width + pad * 2, product.height + pad * 2), 0)
    flat = a.resize((a.width, max(1, a.height // 6)))
    canvas.paste(flat, (pad, pad + product.height - flat.height // 2))
    canvas = canvas.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: v * opacity // 255)
    out = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    out.putalpha(canvas)
    return out


def place(canvas: Image.Image, product: Image.Image, box: tuple[int, int, int, int], align: str = "center") -> None:
    """Đặt sản phẩm đã tách nền vừa khung box (x0, y0, x1, y1), đáy chạm đáy khung khi align='bottom', có bóng mềm."""
    x0, y0, x1, y1 = box
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    sp = ImageOps.contain(product, (w, h), Image.Resampling.LANCZOS)
    if sp.width > product.width * 1.05:  # ảnh gốc nhỏ phải phóng to: làm nét lại cho đỡ mờ
        a = sp.getchannel("A")
        sp = sp.convert("RGB").filter(ImageFilter.UnsharpMask(radius=max(1.0, sp.width / product.width), percent=80,
                                                               threshold=2))
        sp.putalpha(a)
    x = x0 + (w - sp.width) // 2
    y = y1 - sp.height if align == "bottom" else y0 + (h - sp.height) // 2
    blur = max(6, sp.height // 18)
    paste(canvas, shadow(sp, blur), x - blur * 2, y - blur * 2 + max(2, sp.height // 40))
    paste(canvas, sp, x, y)


def paste(canvas: Image.Image, im: Image.Image, x: int, y: int) -> None:
    """alpha_composite cho phép lệch ra ngoài khung (phần thừa bị cắt)."""
    sx, sy = max(0, -x), max(0, -y)
    if sx >= im.width or sy >= im.height or x >= canvas.width or y >= canvas.height:
        return
    canvas.alpha_composite(im, (max(0, x), max(0, y)), (sx, sy))
