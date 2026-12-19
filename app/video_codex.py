"""Xưởng dựng video bằng Codex trên Z2 (anh Tuấn chốt 19/12/2026, Đợt 1).

Thêm vào video thành phẩm (kind THANH), không thay luồng cũ: người tải lên "bộ kịch bản" (file JSON kịch bản như skill
video-thanh-duc / ChatGPT xuất ra + ảnh, clip từng cảnh, nhạc) → bấm "Gửi Codex dựng" → máy Codex trên Z2
(scripts/dung_video_z2.py, gọi từ may_ai.py) tải bộ file về thư mục riêng, Codex viết lệnh ffmpeg / Python dựng ra MP4
→ gửi file về đây → app đưa vào đúng đường "tải video thành phẩm": Z2 kiểm 9:16 / 16:9, tối đa ~3 phút, nén, ảnh bìa →
Chờ duyệt → máy AI soạn caption → duyệt → tự đăng các kênh như cũ.

Codex KHÔNG tạo nhân vật / cảnh bằng AI (Sora đã đóng 9/2026): chỉ ghép từ tư liệu có sẵn, logo luôn lấy từ file logo
thật trong hồ sơ thương hiệu, không vẽ lại. Số điện thoại / web ở khung cuối lấy từ hồ sơ khách, không lấy trong JSON.

Trạng thái lưu trong plan["kb"] (không thêm cột, không migration):
    {"files": [{"name", "rel", "bytes"}], "note": ghi chú cho Codex,
     "st": "" | CHO (chờ máy nhận) | DANG (Codex đang dựng) | LOI | XONG, "at": giờ đổi trạng thái (ISO),
     "tries": số lần lỗi, "loi": lý do lỗi gần nhất}
"""
from __future__ import annotations

import re
import shutil
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .field_media import _UPLOAD_ID, _tmp_root, ffmpeg_ok, take_part
from .images import path_of
from .models import Client, ShortVideo, User

KIND = "DUNG_VIDEO"            # loại việc AI (ai_runs)
EXT = {"json", "txt", "md", "jpg", "jpeg", "png", "webp", "mp4", "mov", "m4v", "mp3", "m4a", "wav", "aac"}
SCRIPT_EXT = {"json", "txt", "md"}
MAX_FILE = 300 * 1024 * 1024
MAX_TOTAL = 800 * 1024 * 1024
MAX_FILES = 30
MAX_OUT = 600 * 1024 * 1024    # MP4 Codex gửi về (như video thành phẩm tải tay)
STUCK = timedelta(minutes=45)  # Codex dựng tối đa ~30 phút; quá 45 phút không báo coi như máy chết, giao lại
MAX_TRIES = 2


def _now() -> datetime:
    return datetime.now(timezone.utc)


def kb(v: ShortVideo) -> dict:
    return dict((v.plan or {}).get("kb") or {})


def _set(v: ShortVideo, **kw) -> None:
    v.plan = {**(v.plan or {}), "kb": {**kb(v), **kw}}


def files(v: ShortVideo) -> list[dict]:
    return list(kb(v).get("files") or [])


def state(v: ShortVideo) -> str:
    return kb(v).get("st", "")


def busy(v: ShortVideo) -> bool:
    return state(v) in ("CHO", "DANG")


def safe_name(name: str) -> str:
    """Tên file gọn, không dấu, không đường dẫn (Codex và ffmpeg đọc dễ)."""
    base = Path(str(name or "")).name
    base = unicodedata.normalize("NFKD", base.replace("đ", "d").replace("Đ", "D")).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")[:80]
    return base


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def _get(session: Session, user: User, video_id: int) -> ShortVideo:
    from .video_thanh_pham import _get as get_finished
    return get_finished(session, user, video_id)


def _need_open(v: ShortVideo) -> None:
    from .video_thanh_pham import EDITABLE
    if v.status not in EDITABLE:
        raise BusinessError("LOCKED", "Video đã đăng hoặc đã bỏ, không dựng lại được nữa.")
    if busy(v):
        raise BusinessError("BUSY", "Codex đang dựng video này, đợi xong (hoặc báo lỗi) rồi sửa bộ kịch bản.")


# ---------- Tải bộ kịch bản lên (từng phần, như video thành phẩm) ----------

def receive_chunk(session: Session, user: User, video_id: int, upload_id: str, index: int, total: int, size: int,
                  name: str, data: bytes) -> dict:
    from .video_thanh_pham import CHUNK
    v = _get(session, user, video_id)
    _need_open(v)
    if not _UPLOAD_ID.match(upload_id or ""):
        raise BusinessError("BAD_UPLOAD", "Mã tải lên không hợp lệ, tải lại trang rồi thử lại.")
    clean = safe_name(name)
    if _ext(clean) not in EXT or not clean:
        raise BusinessError("BAD_TYPE", "Chỉ nhận kịch bản (JSON, TXT, MD), ảnh (JPG, PNG, WEBP), clip (MP4, MOV) "
                                        "và nhạc (MP3, M4A, WAV).")
    if size <= 0 or size > MAX_FILE:
        raise BusinessError("TOO_BIG", f"File quá lớn (tối đa {MAX_FILE // 1048576} MB)." if size > 0 else "File rỗng.")
    have = [f for f in files(v) if f["name"] != clean]
    if len(have) >= MAX_FILES:
        raise BusinessError("TOO_MANY", f"Bộ kịch bản tối đa {MAX_FILES} file.")
    if sum(f["bytes"] for f in have) + size > MAX_TOTAL:
        raise BusinessError("TOO_BIG", f"Cả bộ kịch bản tối đa {MAX_TOTAL // 1048576} MB.")
    if total != max(1, -(-size // CHUNK)) or not 0 <= index < total or len(data) > CHUNK:
        raise BusinessError("BAD_CHUNK", "Phần file gửi lên không khớp, thử tải lại file này.")
    folder = _tmp_root() / f"kb{v.id}-{upload_id}"
    got = take_part(folder, index, total, size, clean, data)
    if isinstance(got, dict):
        return got
    try:
        rel = f"kh{v.client_id}/video-ngan/kb-{v.id}/{clean}"
        dest = path_of(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(got), dest)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    _set(v, files=[*have, {"name": clean, "rel": rel, "bytes": size}],
         st="" if state(v) in ("LOI", "XONG") else state(v))
    v.version += 1
    audit.log(session, user.id, "video.kb_upload", v.client_id, video_id=v.id, nbytes=size)
    session.commit()
    return {"done": True, "video_id": v.id, "name": clean}


def remove_file(session: Session, user: User, video_id: int, name: str) -> ShortVideo:
    v = _get(session, user, video_id)
    _need_open(v)
    keep = [f for f in files(v) if f["name"] != name]
    gone = next((f for f in files(v) if f["name"] == name), None)
    if gone is None:
        raise BusinessError("NOT_FOUND", "Không thấy file này trong bộ kịch bản.")
    try:
        path_of(gone["rel"]).unlink(missing_ok=True)
    except (OSError, BusinessError):
        pass
    _set(v, files=keep)
    v.version += 1
    audit.log(session, user.id, "video.kb_remove", v.client_id, video_id=v.id)
    session.commit()
    return v


def queue(session: Session, user: User, video_id: int, note: str) -> ShortVideo:
    """Gửi bộ kịch bản cho Codex trên Z2 dựng. Cần ít nhất một file kịch bản (JSON / TXT / MD)."""
    v = _get(session, user, video_id)
    _need_open(v)
    if not any(_ext(f["name"]) in SCRIPT_EXT for f in files(v)):
        raise BusinessError("NO_SCRIPT", "Tải lên file kịch bản (JSON, TXT hoặc MD) trước khi gửi Codex dựng.")
    if v.client.package != "NOI_BO":
        raise BusinessError("NOT_ALLOWED", "Xưởng dựng Codex chỉ dùng cho khách nội bộ (gói đăng nhập trên Z2).")
    _set(v, st="CHO", at=_now().isoformat(), tries=0, loi="", note=str(note or "").strip()[:2000])
    v.version += 1
    audit.log(session, user.id, "video.kb_queue", v.client_id, video_id=v.id)
    session.commit()
    return v


def cancel(session: Session, user: User, video_id: int) -> ShortVideo:
    v = _get(session, user, video_id)
    if not busy(v):
        raise BusinessError("NOT_RUNNING", "Video này không chờ Codex dựng.")
    _set(v, st="", loi="Người dùng hủy.")
    v.version += 1
    audit.log(session, user.id, "video.kb_cancel", v.client_id, video_id=v.id)
    session.commit()
    return v


# ---------- Máy Codex trên Z2 ----------

def _pending(session: Session) -> list[ShortVideo]:
    from .video_thanh_pham import EDITABLE
    st = ShortVideo.plan["kb"]["st"].astext
    return list(session.scalars(select(ShortVideo).join(Client, Client.id == ShortVideo.client_id)
                                .where(ShortVideo.kind == "THANH", ShortVideo.status.in_(EDITABLE),
                                       Client.status == "ACTIVE", st.in_(["CHO", "DANG"]))
                                .order_by(ShortVideo.id).with_for_update(of=ShortVideo, skip_locked=True)).all())


def _stale(v: ShortVideo, now: datetime) -> bool:
    try:
        return datetime.fromisoformat(kb(v).get("at", "")) < now - STUCK
    except ValueError:
        return True


def contact(client: Client) -> dict:
    from .video_thanh_pham import contact as c
    return c(client)


def prompt(v: ShortVideo) -> str:
    """Lệnh cho Codex: dựng MP4 từ bộ kịch bản trong vao/, lưu ra/video.mp4."""
    c = contact(v.client)
    p = v.plan or {}
    note = kb(v).get("note", "")
    names = "\n".join(f"- vao/{f['name']} ({max(1, f['bytes'] // 1024)} KB)" for f in files(v))
    logo = f"- vao/{logo_name(v.client)}: logo THẬT của cửa hàng.\n" if logo_name(v.client) else ""
    gia = ("Video được nói giá đúng như kịch bản ghi." if p.get("co_gia")
           else "KHÔNG đưa giá, số tiền, % giảm giá lên hình (kể cả khi kịch bản có).")
    return (
        f"Bạn là thợ dựng video ngắn cho {c['ten']} (cửa hàng máy in, mực in, sửa chữa, nạp mực tại TP.HCM).\n"
        f"Video: \"{v.title}\" (mã VID-{v.id}).\n"
        "Thư mục làm việc hiện tại có:\n"
        f"{names}\n{logo}"
        "- fonts/: font Be Vietnam Pro (chữ tiếng Việt có dấu).\n"
        + (f"Ghi chú của người giao việc: {note}\n" if note else "")
        + "\nViệc của bạn: đọc file kịch bản, dựng MỘT video hoàn chỉnh từ ảnh/clip/nhạc có sẵn, lưu ra ra/video.mp4.\n"
        "Cách làm: dùng ffmpeg / ffprobe và python3 (Pillow; OpenCV nếu máy có). Tự viết script trong thư mục này rồi chạy.\n"
        "Yêu cầu file ra:\n"
        "- Dọc 1080x1920 (9:16), trừ khi kịch bản ghi rõ ngang 16:9 (1920x1080). H.264 yuv420p + AAC, 30 khung/giây, "
        "+faststart. Dài 10–90 giây (theo kịch bản), tối đa 180 giây.\n"
        "- Ghép các cảnh đúng thứ tự kịch bản. Cảnh có clip thì cắt clip; cảnh chỉ có ảnh thì làm chuyển động nhẹ "
        "(zoom/pan chậm). Chuyển cảnh mờ chéo ngắn (~0,3 giây) nếu hợp.\n"
        "- Chữ trên hình (tiêu đề, ý chính, phụ đề lời thoại nếu kịch bản có) bằng font trong fonts/, chữ to dễ đọc trên "
        "điện thoại, có nền/viền cho nổi; tránh đáy ~350px và cột phải ~150px (nút của TikTok/Reels).\n"
        "- Giữ tiếng gốc của clip (lời thoại). Có file nhạc thì làm nhạc nền nhỏ dưới lời thoại.\n"
        "- Logo: CHỈ dùng file vao/_logo.* (đặt góc trên hoặc ghép lên áo/biển như kịch bản yêu cầu, bám theo chuyển "
        "động nếu làm được). TUYỆT ĐỐI không vẽ lại, không tự tạo logo hay chữ thương hiệu khác.\n"
        f"- Khung cuối 2–3 giây: tên \"{c['ten']}\""
        + (f", số điện thoại/Zalo \"{c['sdt']}\"" if c["sdt"] else "")
        + (f", web \"{c['web']}\"" if c["web"] else "")
        + ", câu kêu gọi trong kịch bản. Số điện thoại / web PHẢI đúng như vừa ghi, bỏ số khác nếu kịch bản ghi khác.\n"
        f"- {gia}\n"
        "Luật:\n"
        "- Không tải gì từ Internet, không cài thêm gói, không tạo người / cảnh / giọng nói bằng AI. Thiếu tư liệu cho "
        "cảnh nào thì dùng ảnh gần nhất hoặc khung chữ, ghi rõ vào ra/ghi-chu.txt.\n"
        "- Chỉ ghi file trong thư mục này. Xóa file tạm lớn khi xong.\n"
        "- Kiểm lại bằng ffprobe: đúng cỡ khung, có hình, độ dài hợp lý; xem vài khung hình (trích ảnh) xem chữ có bị "
        "cắt hoặc sai dấu không, sai thì sửa rồi dựng lại.\n"
        "- Xong: ra/video.mp4 + ra/ghi-chu.txt (3–6 dòng: đã dựng gì, cảnh nào thiếu tư liệu). "
        "Không làm được thì ghi lý do ngắn (tiếng Việt) vào loi.txt và dừng."
    )


def _logo_rel(client: Client) -> str:
    return (client.brand.logo_file if client.brand else "") or ""


def logo_name(client: Client) -> str:
    """Tên file logo đưa cho Codex (giữ đuôi thật: png / webp / jpg). Trống: hồ sơ thương hiệu chưa có logo."""
    rel = _logo_rel(client)
    return f"_logo.{_ext(rel) or 'png'}" if rel else ""


def take(session: Session, may: str, limit: int = 1) -> list[dict]:
    """Máy Codex trên Z2 hỏi việc dựng video. Chỉ máy codex (cần quyền chạy lệnh trong thư mục riêng)."""
    if may != "codex":
        return []
    now = _now()
    out = []
    for v in _pending(session):
        if state(v) == "DANG" and not _stale(v, now):
            continue
        if v.client.package != "NOI_BO":
            _set(v, st="LOI", loi="Khách không phải nội bộ.")
            continue
        names = [f["name"] for f in files(v)] + ([logo_name(v.client)] if logo_name(v.client) else [])
        out.append({"id": v.id, "loai": KIND, "ten": f"{v.client.code} · dựng video #{v.id}", "lenh": prompt(v),
                    "files": names})
        _set(v, st="DANG", at=now.isoformat())
        if len(out) >= limit:
            break
    session.commit()
    return out


def _running(session: Session, video_id: int) -> ShortVideo:
    v = session.get(ShortVideo, video_id)
    if v is None or v.kind != "THANH" or state(v) != "DANG":
        raise BusinessError("NOT_RUNNING", "Video này không còn chờ Codex dựng.", status=409)
    return v


def file_path(session: Session, video_id: int, name: str) -> Path:
    """File trong bộ kịch bản cho máy tải về (chỉ khi việc đang chạy)."""
    v = _running(session, video_id)
    if name and name == logo_name(v.client):
        return path_of(_logo_rel(v.client))
    for f in files(v):
        if f["name"] == name:
            p = path_of(f["rel"])
            if p.is_file():
                return p
    raise BusinessError("NOT_FOUND", "Không thấy file này.", status=404)


def submit(session: Session, video_id: int, data: bytes, note: str = "") -> dict:
    """Codex gửi MP4 đã dựng: lưu như file thành phẩm vừa tải, để luồng kiểm + nén cũ xử lý (lỗi khung/độ dài thì báo
    ở trang video như tải tay)."""
    import uuid
    v = _running(session, video_id)
    if not data or len(data) > MAX_OUT:
        raise BusinessError("BAD_VIDEO", "File Codex gửi về rỗng hoặc quá lớn.")
    if not ffmpeg_ok():
        raise BusinessError("NO_FFMPEG", "Máy chủ chưa cài ffmpeg nên chưa nhận video.")
    rel = f"kh{v.client_id}/video-ngan/{v.id}-goc-{uuid.uuid4().hex[:8]}.mp4"
    dest = path_of(rel)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    old = (v.plan or {}).get("_goc")
    if old and old != rel:
        try:
            path_of(old).unlink(missing_ok=True)
        except (OSError, BusinessError):
            pass
    _set(v, st="XONG", at=_now().isoformat(), loi="", ghi_chu=str(note or "").strip()[:1500])
    v.plan = {**v.plan, "_goc": rel, "ten_file": f"codex-dung-{v.id}.mp4"}
    v.render, v.render_note, v.dirty = "CHO", "", True
    if v.status == "DA_DUYET":
        v.status, v.approved_by, v.approved_at = "CHO_DUYET", "", None
    v.version += 1
    session.commit()
    from .short_video import kick
    kick()
    return {"ok": True}


def fail(session: Session, video_id: int, reason: str) -> None:
    v = _running(session, video_id)
    tries = int(kb(v).get("tries") or 0) + 1
    _set(v, st="LOI" if tries >= MAX_TRIES else "CHO", tries=tries, loi=(reason or "Codex báo lỗi")[:300],
         at=_now().isoformat())
    session.commit()
