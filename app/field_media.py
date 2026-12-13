"""Tư liệu chụp thật hằng ngày: tải nhiều ảnh, video từ điện thoại vào Thư viện (18/11/2026).

- Tải từng file, mỗi lần một phần 8 MB (Cloudflare chặn yêu cầu trên 100 MB, 4G yếu thì chỉ gửi lại phần hỏng).
- Ảnh (JPG, PNG, WebP, HEIC của iPhone): lưu như ảnh gốc Thư viện (xoay đúng chiều, thu 2400px).
- Video (MP4, MOV, ...): lưu file gốc rồi Z2 nén bằng ffmpeg ở nền: H.264, cạnh dài tối đa 1920, kèm ảnh bìa.
- Thẻ nhanh (loại cảnh, dịch vụ, quận, sản phẩm) và mô tả để AI tìm đúng ảnh khi chèn vào bài.
Tất cả chỉ nằm trên Z2 (anh Tuấn chốt 18/11: tư liệu gốc không sao lưu lên Drive).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .errors import BusinessError
from .images import MAX_UPLOAD, media_root, path_of, save_photo
from .models import MediaAsset, Product, User, WebItem

log = logging.getLogger(__name__)

CHUNK = 8 * 1024 * 1024
VIDEO_MAX = 600 * 1024 * 1024        # file gốc từ điện thoại (khoảng 5 phút 4K, 10 phút 1080p)
VIDEO_MAX_SECONDS = 15 * 60
VIDEO_SIDE = 1920
PHOTO_EXT = {"jpg", "jpeg", "png", "webp", "heic", "heif"}
VIDEO_EXT = {"mp4", "mov", "m4v", "3gp", "webm", "mkv"}
STALE = timedelta(minutes=40)        # đang nén quá lâu (máy khởi động lại giữa chừng) thì nén lại

SCENES = ["Sản phẩm", "Thợ đang làm", "Trước khi sửa", "Sau khi sửa", "Cửa hàng", "Giao hàng, lắp đặt",
          "Tại văn phòng khách", "Kho hàng", "Linh kiện", "Khách hàng"]
SERVICES = ["Sửa máy in", "Nạp mực", "Bán máy in", "Thay linh kiện", "Bảo trì định kỳ", "Mực in", "Máy photocopy",
            "Cho thuê máy in"]
DISTRICTS = ["Bình Tân", "Tân Phú", "Bình Chánh", "Quận 6", "Quận 8", "Tân Bình", "Quận 11", "Quận 5", "Quận 10",
             "Quận 1", "Quận 3", "Quận 4", "Quận 7", "Quận 12", "Gò Vấp", "Phú Nhuận", "Bình Thạnh", "Thủ Đức",
             "Hóc Môn", "Củ Chi", "Nhà Bè"]

_UPLOAD_ID = re.compile(r"^[0-9a-f]{32}$")


def ffmpeg_ok() -> bool:
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def product_names(session: Session, client_id: int, limit: int = 3000) -> list[dict]:
    """Gợi ý cho ô "Sản phẩm, model máy" khi tải lên: mã hàng đang bán (mã TD + tên), rồi tên sản phẩm trên web chưa
    ghép mã. Trang tải tự lọc theo chữ gõ (không dấu) và hiện danh sách ngay dưới ô (25/11/2026: gợi ý trên bàn phím
    iPhone bị cắt chữ, khó tìm mã)."""
    out, seen = [], set()
    for code, name, model in session.execute(
            select(Product.ext_code, Product.name, Product.model)
            .where(Product.client_id == client_id, Product.active.is_(True), Product.ext_code != "")
            .order_by(Product.ext_code).limit(limit)).all():
        out.append({"c": code, "n": (name or "").strip()[:160], "m": (model or "").strip()[:60]})
        seen.add((name or "").strip().lower())
    rows = session.scalars(select(WebItem.title).where(WebItem.client_id == client_id, WebItem.kind == "product")
                           .order_by(WebItem.title).limit(limit)).all()
    for t in dict.fromkeys(t.strip() for t in rows if t and t.strip()):
        if t.lower() not in seen:
            out.append({"c": "", "n": t[:160], "m": ""})
    return out


def clean_tags(raw: str) -> list[str]:
    return [t[:80] for t in dict.fromkeys(x.strip() for x in re.split(r"[,\n]", raw or "")) if t][:20]


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in (name or "") else ""


def kind_of(name: str, mime: str = "") -> str:
    """ANH / VID theo đuôi file (điện thoại đôi khi gửi loại rỗng), không rõ thì theo loại MIME."""
    ext = _ext(name)
    if ext in PHOTO_EXT:
        return "ANH"
    if ext in VIDEO_EXT:
        return "VID"
    if (mime or "").startswith("image/"):
        return "ANH"
    if (mime or "").startswith("video/"):
        return "VID"
    raise BusinessError("BAD_TYPE", f"File \"{name}\" không phải ảnh hay video (JPG, PNG, HEIC, MP4, MOV…).")


# ---------- Nhận từng phần ----------

def _tmp_root() -> Path:
    return media_root() / "_tam"


def _sweep_tmp() -> None:
    """Bỏ các lần tải dở quá 1 ngày (mất mạng giữa chừng, đóng trình duyệt)."""
    root = _tmp_root()
    if not root.exists():
        return
    cutoff = time.time() - 86400
    for d in root.iterdir():
        try:
            if d.stat().st_mtime < cutoff:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def take_part(folder: Path, index: int, total: int, size: int, name: str, data: bytes) -> dict | Path:
    """Ghi phần `index` vào folder/file.part (đã kiểm tổng số phần, cỡ phần ở nơi gọi). Chưa đủ thì trả
    {"done": False, "next": phần cần gửi tiếp}; đủ thì trả đường dẫn file đã ghép (nơi gọi xóa folder sau khi lưu)."""
    if index == 0:
        _sweep_tmp()
        folder.mkdir(parents=True, exist_ok=True)
    part = folder / "file.part"
    meta = folder / "meta.json"
    if index == 0:
        if part.exists() and meta.exists() and json.loads(meta.read_text()).get("next", 0) > 0:
            return {"done": False, "next": json.loads(meta.read_text())["next"]}  # phần 0 gửi lại
        part.write_bytes(b"")
        meta.write_text(json.dumps({"next": 0, "size": size, "name": name}))
    if not meta.exists():
        raise BusinessError("BAD_CHUNK", "Lần tải này đã hết hạn, chọn lại file rồi tải lên.")
    state = json.loads(meta.read_text())
    if state.get("size") != size:
        raise BusinessError("BAD_CHUNK", "Phần file gửi lên không khớp, thử tải lại file này.")
    if index < state["next"]:
        return {"done": False, "next": state["next"]}
    if index > state["next"]:
        raise BusinessError("BAD_CHUNK", "Thiếu một phần file ở giữa, thử tải lại file này.")
    with open(part, "ab") as f:
        f.write(data)
    state["next"] = index + 1
    meta.write_text(json.dumps(state))
    if index + 1 < total:
        return {"done": False, "next": index + 1}
    if part.stat().st_size != size:
        shutil.rmtree(folder, ignore_errors=True)
        raise BusinessError("BAD_CHUNK", "File nhận được thiếu dữ liệu, thử tải lại file này.")
    return part


def receive_chunk(session: Session, user: User, client_id: int, upload_id: str, index: int, total: int,
                  size: int, name: str, mime: str, data: bytes, title: str = "", description: str = "",
                  tags: str = "", intake: str = "", model_text: str = "") -> dict:
    """Ghi một phần của file. Phần cuối thì lưu vào Thư viện. Gửi lại đúng phần đã nhận (mạng chập chờn) thì bỏ qua.

    `intake`: mã đợt khi anh tick "Tạo trang sản phẩm trên web" (app/product_intake.py), ảnh gắn vào phiếu của đợt.
    Trả {"done": False, "next": index + 1} hoặc {"done": True, "asset_id", "kind", "proc"}."""
    client = get_client(session, user, client_id)
    if not _UPLOAD_ID.match(upload_id or ""):
        raise BusinessError("BAD_UPLOAD", "Mã tải lên không hợp lệ, tải lại trang rồi thử lại.")
    kind = kind_of(name, mime)
    if intake:
        from .product_intake import BATCH
        if not BATCH.match(intake):
            raise BusinessError("BAD_UPLOAD", "Mã đợt tải không hợp lệ, tải lại trang rồi thử lại.")
    limit = VIDEO_MAX if kind == "VID" else MAX_UPLOAD
    if size <= 0 or size > limit:
        raise BusinessError("TOO_BIG", f"\"{name}\" quá lớn (tối đa {limit // (1024 * 1024)} MB)."
                            if size > 0 else "File rỗng.")
    need = max(1, -(-size // CHUNK))
    if total != need or not 0 <= index < total or len(data) > CHUNK:
        raise BusinessError("BAD_CHUNK", "Phần file gửi lên không khớp, thử tải lại file này.")
    folder = _tmp_root() / f"{client.id}-{upload_id}"
    got = take_part(folder, index, total, size, name, data)
    if isinstance(got, dict):
        return got
    part = got
    try:
        a = _store(session, user, client.id, kind, part, name, title, description, tags, intake, model_text)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    return {"done": True, "asset_id": a.id, "kind": a.kind, "proc": a.proc}


def _store(session: Session, user: User, client_id: int, kind: str, part: Path, name: str, title: str,
           description: str, tags: str, intake: str = "", model_text: str = "") -> MediaAsset:
    title = " ".join((title or "").split())[:200]
    desc = " ".join((description or "").split())[:500] or title
    tag_list = clean_tags(tags)
    if kind == "ANH":
        rel = save_photo(client_id, part.read_bytes(), f"ảnh \"{name}\"")
        a = MediaAsset(client_id=client_id, kind="GOC", file=rel, headline=title, description=desc or "Ảnh chụp thật",
                       tags=tag_list, status="READY", created_by=user.full_name,
                       nbytes=path_of(rel).stat().st_size, ai_tag="CHO")
    else:
        if not ffmpeg_ok():
            raise BusinessError("NO_FFMPEG", "Máy chủ chưa cài ffmpeg nên chưa nhận video. Cập nhật Z2 bản mới rồi thử lại.")
        stem = f"kh{client_id}/video/{uuid.uuid4().hex}"
        src = path_of(f"{stem}.goc.{_ext(name) or 'mp4'}")
        src.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(part), src)
        a = MediaAsset(client_id=client_id, kind="VID", file=f"{stem}.mp4", headline=title,
                       description=desc or "Video chụp thật", tags=tag_list, status="DRAFT", created_by=user.full_name,
                       nbytes=src.stat().st_size, proc="CHO", proc_note=src.name)
    session.add(a)
    session.flush()
    audit.log(session, user.id, "media.field_upload", client_id, asset_id=a.id, loai=a.kind, ten=name[:120])
    if intake:
        from . import product_intake
        product_intake.attach(session, client_id, intake, a, model_text, title, user.full_name)
    session.commit()
    if a.kind == "VID":
        kick()
    return a


# ---------- Dung lượng trên Z2 ----------

LOW_FREE = 0.10   # ổ còn dưới 10% thì cảnh báo


def disk(session: Session, client_id: int) -> dict:
    """Ổ chứa ảnh trên Z2: tổng, còn trống, video + ảnh tải nhanh của khách chiếm bao nhiêu (byte)."""
    from sqlalchemy import func
    try:
        u = shutil.disk_usage(media_root())
        total, free = u.total, u.free
    except OSError:
        total = free = 0
    used = session.execute(select(MediaAsset.kind, func.coalesce(func.sum(MediaAsset.nbytes), 0))
                           .where(MediaAsset.client_id == client_id, MediaAsset.kind.in_(["GOC", "VID"]))
                           .group_by(MediaAsset.kind)).all()
    by = {k: int(v) for k, v in used}
    return {"total": total, "free": free, "video": by.get("VID", 0), "photo": by.get("GOC", 0),
            "low": bool(total) and free < total * LOW_FREE}


def gb(n: int) -> str:
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f} MB"


# ---------- Gợi ý nên chụp gì ----------

def shot_list(session: Session, client_id: int, limit: int = 8) -> list[dict]:
    """Chỗ [ẢNH: ...] trong bài đang soạn mà Thư viện chưa có ảnh khớp: gợi ý lần tới nên chụp gì.

    Mỗi dòng {"about": mô tả chỗ cần ảnh, "item_id", "title"}. Bài mới nhất trước, không lặp mô tả."""
    from .content import EDITABLE
    from .inline_images import _slots
    from .models import ContentItem
    rows = session.scalars(select(ContentItem).where(ContentItem.client_id == client_id, ContentItem.channel == "WEB",
                                                     ContentItem.status.in_(sorted(EDITABLE)),
                                                     ContentItem.body.contains("[ẢNH:"))
                           .order_by(ContentItem.id.desc()).limit(40)).all()
    out, seen = [], set()
    for item in rows:
        for _, about in _slots((item.body or "").split("\n")):
            key = " ".join(about.lower().split())
            if not key or key in seen:
                continue
            seen.add(key)
            out.append({"about": about[:200], "item_id": item.id, "title": item.title})
            if len(out) >= limit:
                return out
    return out


# ---------- Nén video trên Z2 ----------

def poster_of(rel: str) -> str:
    return rel.rsplit(".", 1)[0] + "-bia.jpg"


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def probe(path: Path) -> dict:
    r = _run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
    if r.returncode != 0:
        raise BusinessError("BAD_VIDEO", "File không phải video đọc được.")
    info = json.loads(r.stdout or "{}")
    streams = info.get("streams") or []
    if not any(s.get("codec_type") == "video" for s in streams):
        raise BusinessError("BAD_VIDEO", "File không có hình (chỉ có tiếng hoặc hỏng).")
    return {"duration": float((info.get("format") or {}).get("duration") or 0),
            "audio": any(s.get("codec_type") == "audio" for s in streams)}


def transcode(src: Path, out: Path, poster: Path) -> int:
    """Nén về MP4 H.264 (xem được trên mọi điện thoại, đăng Facebook/Zalo), cạnh dài tối đa 1920, chạy ở mức ưu tiên
    thấp để web không chậm. Trả thời lượng (giây)."""
    info = probe(src)
    if info["duration"] > VIDEO_MAX_SECONDS:
        raise BusinessError("TOO_LONG", f"Video dài quá {VIDEO_MAX_SECONDS // 60} phút, cắt ngắn rồi tải lại.")
    scale = (f"scale='if(gte(iw,ih),min({VIDEO_SIDE},iw),-2)':'if(gte(iw,ih),-2,min({VIDEO_SIDE},ih))',"
             "format=yuv420p")
    tmp = out.with_suffix(".dang-nen.mp4")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-map", "0:v:0", "-vf", scale, "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "26", "-threads", "2", "-movflags", "+faststart"]
    cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "96k", "-ac", "2"] if info["audio"] else ["-an"]
    if shutil.which("nice"):
        cmd = ["nice", "-n", "15", *cmd]
    r = _run([*cmd, str(tmp)], 60 * 60)
    if r.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        log.warning("ffmpeg lỗi: %s", (r.stderr or "")[-500:])
        raise BusinessError("BAD_VIDEO", "Không nén được video này (định dạng lạ hoặc file hỏng).")
    tmp.replace(out)
    at = "1" if info["duration"] >= 2 else "0"
    _run(["ffmpeg", "-y", "-v", "error", "-ss", at, "-i", str(out), "-frames:v", "1", "-vf",
          "scale='min(1280,iw)':-2", "-q:v", "3", str(poster)], 120)
    return max(1, round(info["duration"]))


def _claim(session: Session) -> int | None:
    """Giữ một video chờ nén (an toàn khi web chạy 2 tiến trình): chờ nén, hoặc đang nén quá lâu."""
    row = session.execute(text(
        "UPDATE media_assets SET proc = 'NEN', proc_at = now() WHERE id = ("
        " SELECT id FROM media_assets WHERE kind = 'VID' AND (proc = 'CHO' OR (proc = 'NEN' AND proc_at < :old))"
        " ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id"),
        {"old": datetime.now(timezone.utc) - STALE}).first()
    session.commit()
    return row[0] if row else None


def process(session: Session, asset_id: int) -> MediaAsset | None:
    a = session.get(MediaAsset, asset_id)
    if a is None or a.kind != "VID":
        return None
    out = path_of(a.file)
    src = out.parent / (a.proc_note or "")
    try:
        if not a.proc_note or not src.is_file():
            raise BusinessError("NO_FILE", "File video gốc không còn trên máy chủ, tải lại video này.")
        a.duration = transcode(src, out, path_of(poster_of(a.file)))
        a.nbytes = out.stat().st_size
        a.status, a.proc, a.proc_note = "READY", "", ""
        a.ai_tag = "CHO"  # máy AI xem 3 khung hình rồi viết mô tả, gắn thẻ
        src.unlink(missing_ok=True)
    except BusinessError as e:
        a.proc, a.proc_note = "LOI", e.message[:300]
        src.unlink(missing_ok=True)
    except (OSError, subprocess.SubprocessError) as e:
        log.exception("nén video %s lỗi", asset_id)
        a.proc, a.proc_note = "LOI", f"Lỗi máy chủ khi nén: {type(e).__name__}"[:300]
    session.commit()
    return a


def run_pending(limit: int = 50) -> int:
    """Nén lần lượt các video đang chờ. Trả số video đã xử lý."""
    from .db import new_session
    n = 0
    session = new_session()
    try:
        while n < limit:
            aid = _claim(session)
            if aid is None:
                break
            process(session, aid)
            n += 1
    finally:
        session.close()
    return n


_lock = threading.Lock()
_running = False


def kick() -> None:
    """Chạy nén video ở luồng nền của tiến trình web (mỗi tiến trình tối đa một luồng)."""
    global _running
    if os.environ.get("SEO_VIDEO_INLINE") == "1":  # test: nén ngay, không chạy luồng
        run_pending()
        return
    with _lock:
        if _running:
            return
        _running = True

    def _work():
        global _running
        try:
            run_pending()
        except Exception:  # noqa: BLE001 - luồng nền không được làm sập web
            log.exception("luồng nén video lỗi")
        finally:
            with _lock:
                _running = False

    threading.Thread(target=_work, name="nen-video", daemon=True).start()


def has_pending(session: Session) -> bool:
    return bool(session.scalar(select(MediaAsset.id).where(
        MediaAsset.kind == "VID", MediaAsset.proc.in_(["CHO", "NEN"])).limit(1)))


def remove_files(rel: str) -> None:
    """Xóa video và ảnh bìa (kèm ảnh bìa thu nhỏ) khi xóa hẳn khỏi Thư viện."""
    base = rel.rsplit(".", 1)[0]
    for r in (rel, f"{base}-bia.jpg", f"{base}-bia-nho.jpg"):
        try:
            path_of(r).unlink(missing_ok=True)
        except (OSError, BusinessError):
            continue
