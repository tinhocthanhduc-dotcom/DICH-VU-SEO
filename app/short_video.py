"""Video ngắn dọc 9:16 cho Reels, TikTok, Shorts từ clip quay thật trong Thư viện (T4 lộ trình kênh, làm sớm 11/12/2026).

Luồng: chọn 1–6 clip (Thư viện › Video chụp thật) → máy AI trên Z2 xem khung hình, soạn tiêu đề 3 giây đầu, chữ trên từng
clip, câu kêu gọi cuối, caption + hashtag → Z2 dựng bằng ffmpeg (cắt, nền mờ khi quay ngang, chữ tiếng Việt, logo, khung
cuối màu thương hiệu, nhạc nền tùy chọn) → người duyệt → tải về đăng tay lên TikTok / Reels / Shorts → bấm "Đã đăng" dán
link, ghi lượt xem để đo. Chưa nối API đăng (đăng tay trước).

- Chữ vẽ bằng Pillow (font Be Vietnam Pro có dấu, tự xuống dòng) thành ảnh trong suốt rồi ffmpeg đè lên: không phụ thuộc
  drawtext, không lo ký tự đặc biệt.
- Vùng an toàn: TikTok / Reels che đáy ~350px và cột phải ~150px, nên chữ nằm trong 60..940 ngang, trên 1500 dọc.
- Giá: không tự đoán. Máy chỉ được ghi giá khi "Ý chính" của người tạo có giá; video có giá thì chỉ Chủ duyệt.
- Mọi file chỉ trên Z2 (thư mục media/kh*/video-ngan), không sao lưu Drive như video chụp thật.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select, text, update
from sqlalchemy.orm import Session

from . import audit, permissions
from .clients import get_client
from .errors import BusinessError
from .field_media import ffmpeg_ok, poster_of
from .images import media_root, path_of
from .models import SHORT_VIDEO_CHANNELS, Client, MediaAsset, ShortVideo, User

log = logging.getLogger(__name__)

KIND = "VIDEO_NGAN"            # loại việc AI (ai_runs)
W, H, FPS = 1080, 1920, 30
MAX_CLIPS = 6
CLIP_DEFAULT = 5.0             # giây lấy mỗi clip khi mới chọn
CLIP_MAX = 15.0
TOTAL_MIN, TOTAL_MAX = 5.0, 60.0
END_CARD = 2.5                 # khung cuối: logo + câu kêu gọi + số điện thoại
HOOK_SECONDS = 3.0
AI_MAX_TRIES = 3
AI_STUCK = timedelta(minutes=20)
RENDER_STUCK = timedelta(minutes=40)
MUSIC_DIR = "_nhac"
MUSIC_EXT = {"mp3", "m4a", "aac", "wav", "ogg"}
MUSIC_MAX = 20 * 1024 * 1024
FONTS = Path(__file__).parent / "fonts"
RED, NAVY = "#E31B23", "#102A4C"
PRICE = re.compile(r"\d[\d.,]*\s*(k|đ|đồng|vnđ|vnd|nghìn|ngàn|triệu|tr)(?![a-zà-ỹ])", re.I)
EDITABLE = ("NHAP", "CHO_DUYET", "DA_DUYET")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n].strip()


# ---------- Đọc ----------

def get_video(session: Session, user: User, video_id: int) -> ShortVideo:
    v = session.get(ShortVideo, video_id)
    if v is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy video ngắn này.", status=404)
    get_client(session, user, v.client_id)  # chặn khách không được giao
    return v


def list_videos(session: Session, user: User, client_id: int) -> list[ShortVideo]:
    client = get_client(session, user, client_id)
    return session.scalars(select(ShortVideo).where(ShortVideo.client_id == client.id)
                           .order_by(ShortVideo.id.desc()).limit(300)).all()


def clip_choices(session: Session, client_id: int, limit: int = 120) -> list[MediaAsset]:
    """Video chụp thật đã nén xong, chọn được làm clip."""
    return session.scalars(select(MediaAsset).where(MediaAsset.client_id == client_id, MediaAsset.kind == "VID",
                                                    MediaAsset.status == "READY", MediaAsset.proc == "")
                           .order_by(MediaAsset.id.desc()).limit(limit)).all()


def assets_of(session: Session, v: ShortVideo) -> dict[int, MediaAsset]:
    ids = [int(c["asset"]) for c in v.clips or []]
    if not ids:
        return {}
    return {a.id: a for a in session.scalars(select(MediaAsset).where(MediaAsset.id.in_(ids),
                                                                      MediaAsset.client_id == v.client_id))}


def total_seconds(v: ShortVideo) -> float:
    if v.kind == "THANH":
        return float(v.duration or 0)
    return round(sum(float(c.get("len") or 0) for c in v.clips or []) + END_CARD, 1)


def has_price(v: ShortVideo) -> bool:
    if (v.plan or {}).get("co_gia"):  # video thành phẩm: người tải lên tick "Trong video có nói / ghi giá"
        return True
    texts = [v.hook, v.cta, v.caption, *[c.get("text", "") for c in v.clips or []],
             *((v.plan or {}).get("kenh_caption") or {}).values()]
    return any(PRICE.search(t or "") for t in texts)


def can_download(v: ShortVideo) -> bool:
    return v.status in ("DA_DUYET", "DA_DANG") and bool(v.file) and not v.dirty and not v.render


def download_name(v: ShortVideo) -> str:
    return f"{v.client.code}-video-ngan-{v.id}.mp4"


def views_total(v: ShortVideo) -> int:
    return sum(int(p.get("views") or 0) for p in v.posts or [])


# ---------- Tạo, sửa ----------

def _fit(a: MediaAsset, start: float, length: float) -> tuple[float, float]:
    dur = float(a.duration or 0) or CLIP_DEFAULT
    start = min(max(0.0, start), max(0.0, dur - 1))
    length = min(max(1.0, length), CLIP_MAX, max(1.0, dur - start))
    return round(start, 1), round(length, 1)


def _check_total(clips: list[dict]) -> None:
    total = sum(c["len"] for c in clips)
    if total + END_CARD > TOTAL_MAX:
        raise BusinessError("TOO_LONG", f"Video dài {total + END_CARD:.0f} giây, tối đa {TOTAL_MAX:.0f} giây. "
                                        "Rút ngắn bớt clip (Reels, TikTok hay nhất 15–30 giây).")
    if total < 3:
        raise BusinessError("TOO_SHORT", "Video quá ngắn, chọn thêm clip hoặc lấy dài hơn.")


def create(session: Session, user: User, client_id: int, asset_ids: list[int], title: str = "",
           brief: str = "") -> ShortVideo:
    client = get_client(session, user, client_id)
    if not ffmpeg_ok():
        raise BusinessError("NO_FFMPEG", "Máy chủ chưa cài ffmpeg nên chưa dựng được video. Cập nhật Z2 bản mới.")
    ids = list(dict.fromkeys(i for i in asset_ids if i))
    if not ids:
        raise BusinessError("NO_CLIP", "Chọn ít nhất 1 clip quay thật trong danh sách.")
    if len(ids) > MAX_CLIPS:
        raise BusinessError("TOO_MANY", f"Tối đa {MAX_CLIPS} clip mỗi video.")
    found = {a.id: a for a in clip_choices(session, client.id, 1000) if a.id in ids}
    missing = [i for i in ids if i not in found]
    if missing:
        raise BusinessError("NO_CLIP", f"Clip #{missing[0]} không còn trong Thư viện hoặc chưa nén xong.")
    each = min(CLIP_DEFAULT, max(2.0, 28.0 / len(ids)))  # mặc định cả video ~30 giây
    clips = []
    for i in ids:
        start, length = _fit(found[i], 0, each)
        clips.append({"asset": i, "start": start, "len": length, "text": ""})
    _check_total(clips)
    v = ShortVideo(client_id=client.id, title=_clean(title, 200) or (found[ids[0]].headline or "Video ngắn")[:200],
                   brief=(brief or "").strip()[:2000], clips=clips, created_by=user.full_name,
                   cta=_default_cta(client), ai="CHO", status="NHAP", dirty=True)
    session.add(v)
    session.flush()
    audit.log(session, user.id, "short_video.create", client.id, video_id=v.id, clips=ids)
    session.commit()
    return v


def _default_cta(client: Client) -> str:
    return "Gọi / Zalo để được tư vấn"  # số điện thoại in to riêng ở khung cuối


def _need_clips(v: ShortVideo) -> None:
    if v.kind == "THANH":
        raise BusinessError("WRONG_KIND", "Video thành phẩm không dựng lại trên Z2. Sửa trong CapCut rồi tải file mới lên.")


def _need_editable(v: ShortVideo) -> None:
    _need_clips(v)
    if v.status not in EDITABLE:
        raise BusinessError("LOCKED", "Video đã đăng hoặc đã bỏ, không sửa được nữa. Tạo video mới nếu cần.")


def _check_version(v: ShortVideo, form: dict) -> None:
    raw = str(form.get("version", "")).strip()
    if raw and raw.isdigit() and int(raw) != v.version:
        raise BusinessError("VERSION_CONFLICT", "Video vừa được người khác (hoặc máy AI) sửa. Tải lại trang rồi sửa lại.")


def save(session: Session, user: User, video_id: int, form: dict, channels: list | None = None) -> ShortVideo:
    """Lưu chữ, đoạn cắt, thứ tự clip, nhạc. Đổi thứ nằm trong video thì phải dựng lại và duyệt lại."""
    v = get_video(session, user, video_id)
    _need_editable(v)
    _check_version(v, form)
    assets = assets_of(session, v)
    rows = []
    for n, c in enumerate(v.clips or []):
        if form.get(f"bo_{n}"):
            continue
        a = assets.get(int(c["asset"]))
        try:
            start = float(str(form.get(f"start_{n}", c["start"])).replace(",", "."))
            length = float(str(form.get(f"len_{n}", c["len"])).replace(",", "."))
            order = float(str(form.get(f"thu_tu_{n}", n + 1)).replace(",", "."))
        except ValueError:
            raise BusinessError("BAD_NUMBER", f"Clip {n + 1}: giây bắt đầu / độ dài phải là số.")
        if a is not None:
            start, length = _fit(a, start, length)
        rows.append((order, n, {"asset": int(c["asset"]), "start": start, "len": length,
                                "text": _clean(form.get(f"text_{n}", c.get("text", "")), 120)}))
    clips = [r[2] for r in sorted(rows, key=lambda r: (r[0], r[1]))]
    if not clips:
        raise BusinessError("NO_CLIP", "Video phải còn ít nhất 1 clip.")
    _check_total(clips)
    music = str(form.get("music", v.music) or "")
    if music and music not in music_files():
        raise BusinessError("BAD_MUSIC", "Không thấy bản nhạc này trên Z2, chọn lại.")
    new = {"title": _clean(form.get("title", v.title), 200) or v.title, "hook": _clean(form.get("hook", v.hook), 120),
           "cta": _clean(form.get("cta", v.cta), 120), "music": music,
           "keep_sound": bool(form.get("keep_sound")) if "has_sound" in form else v.keep_sound,
           "clips": clips}
    post = {"caption": (form.get("caption", v.caption) or "").strip()[:2200],
            "hashtags": _clean(form.get("hashtags", v.hashtags), 500),
            "brief": (form.get("brief", v.brief) or "").strip()[:2000]}
    if "planned_on" in form:
        from .video_thanh_pham import _day
        v.planned_on = _day(form.get("planned_on"))
    if channels is not None:  # kênh đăng (tick Facebook Reels / Facebook (video) thì app tự đăng lên Page)
        from .video_thanh_pham import channel_codes
        v.channels = channel_codes(channels)
    video_changed = any(getattr(v, k) != val for k, val in new.items() if k != "title")
    text_changed = any(getattr(v, k) != val for k, val in post.items())
    for k, val in {**new, **post}.items():
        setattr(v, k, val)
    if video_changed:
        v.dirty = True
        _unapprove(v, "NHAP")
    elif text_changed and v.status == "DA_DUYET":
        _unapprove(v, "CHO_DUYET")
    v.version += 1
    audit.log(session, user.id, "short_video.save", v.client_id, video_id=v.id, video_changed=video_changed)
    session.commit()
    return v


def _unapprove(v: ShortVideo, status: str) -> None:
    v.status, v.approved_by, v.approved_at = status, "", None


def add_clips(session: Session, user: User, video_id: int, asset_ids: list[int]) -> ShortVideo:
    v = get_video(session, user, video_id)
    _need_editable(v)
    have = {int(c["asset"]) for c in v.clips or []}
    ids = [i for i in dict.fromkeys(asset_ids) if i and i not in have]
    if not ids:
        raise BusinessError("NO_CLIP", "Chọn clip chưa có trong video.")
    if len(v.clips or []) + len(ids) > MAX_CLIPS:
        raise BusinessError("TOO_MANY", f"Tối đa {MAX_CLIPS} clip mỗi video.")
    found = {a.id: a for a in clip_choices(session, v.client_id, 1000) if a.id in ids}
    clips = list(v.clips or [])
    for i in ids:
        if i not in found:
            raise BusinessError("NO_CLIP", f"Clip #{i} không còn trong Thư viện hoặc chưa nén xong.")
        start, length = _fit(found[i], 0, 3)
        clips.append({"asset": i, "start": start, "len": length, "text": ""})
    _check_total(clips)
    v.clips, v.dirty = clips, True
    _unapprove(v, "NHAP")
    v.version += 1
    session.commit()
    return v


# ---------- Duyệt, đăng ----------

def queue_render(session: Session, user: User, video_id: int) -> ShortVideo:
    v = get_video(session, user, video_id)
    _need_editable(v)
    if v.render in ("CHO", "DANG"):
        raise BusinessError("BUSY", "Z2 đang dựng video này, đợi một lát rồi tải lại trang.")
    if not ffmpeg_ok():
        raise BusinessError("NO_FFMPEG", "Máy chủ chưa cài ffmpeg nên chưa dựng được video.")
    v.render, v.render_note, v.dirty = "CHO", "", True
    _unapprove(v, "NHAP")
    session.commit()
    kick()
    return v


def ask_ai(session: Session, user: User, video_id: int, redo: bool = True) -> ShortVideo:
    """Nhờ máy AI soạn lại toàn bộ chữ (xóa chữ cũ, giữ Ý chính và đoạn cắt). Video thành phẩm: chỉ soạn lại caption."""
    v = get_video(session, user, video_id)
    if v.kind == "THANH":
        from .video_thanh_pham import EDITABLE as FIN
        if v.status not in FIN or not v.file:
            raise BusinessError("NOT_READY", "Tải video thành phẩm lên trước, máy AI xem video rồi mới soạn caption.")
        v.caption, v.hashtags, v.hook = "", "", ""
        v.plan = {k: val for k, val in (v.plan or {}).items() if k not in ("kenh_caption", "caption_ai")}
        if v.status == "DA_DUYET":
            _unapprove(v, "CHO_DUYET")
        v.ai, v.ai_tries, v.ai_error = "CHO", 0, ""
        v.version += 1
        session.commit()
        return v
    _need_editable(v)
    if redo:
        v.hook, v.caption, v.hashtags = "", "", ""
        v.clips = [{**c, "text": ""} for c in v.clips or []]
        v.cta = _default_cta(v.client)
        v.dirty = True
        _unapprove(v, "NHAP")
    v.ai, v.ai_tries, v.ai_error = "CHO", 0, ""
    v.version += 1
    session.commit()
    return v


def approve(session: Session, user: User, video_id: int) -> ShortVideo:
    v = get_video(session, user, video_id)
    permissions.require_approve(session, user, "")
    if v.status != "CHO_DUYET" or v.dirty or v.render or not v.file:
        raise BusinessError("NOT_READY", "Video chưa dựng xong bản mới nhất, chưa duyệt được.")
    if not v.caption.strip():
        raise BusinessError("NO_CAPTION", "Viết caption (chữ đăng kèm video) trước khi duyệt.")
    if has_price(v) and not user.is_owner:
        raise BusinessError(permissions.NEED_OWNER, "Video có ghi giá nên cần Chủ duyệt.", status=403)
    v.status, v.approved_by, v.approved_at, v.note = "DA_DUYET", user.full_name, _now(), ""
    v.version += 1
    audit.log(session, user.id, "short_video.approve", v.client_id, video_id=v.id)
    session.commit()
    return v


def send_back(session: Session, user: User, video_id: int, note: str) -> ShortVideo:
    """Trả về để sửa. Video thành phẩm về Nháp: sửa caption rồi Lưu, hoặc tải file mới, là thành Chờ duyệt lại."""
    v = get_video(session, user, video_id)
    if v.kind != "THANH":
        _need_editable(v)
    elif v.status not in ("CHO_DUYET", "DA_DUYET"):
        raise BusinessError("LOCKED", "Video này không ở bước duyệt.")
    permissions.require_approve(session, user, "")
    v.note = (note or "").strip()[:1000] or "Cần sửa lại."
    _unapprove(v, "NHAP")
    v.version += 1
    audit.log(session, user.id, "short_video.send_back", v.client_id, video_id=v.id)
    session.commit()
    return v


def drop(session: Session, user: User, video_id: int) -> ShortVideo:
    v = get_video(session, user, video_id)
    if v.status == "DA_DANG":
        raise BusinessError("LOCKED", "Video đã đăng, giữ lại để đo lượt xem.")
    if v.status != "BO":
        v.plan = {**(v.plan or {}), "_truoc_bo": v.status}  # để Khôi phục về đúng bước cũ
    v.status = "BO"
    v.version += 1
    audit.log(session, user.id, "short_video.drop", v.client_id, video_id=v.id)
    session.commit()
    return v


def restore(session: Session, user: User, video_id: int) -> ShortVideo:
    """Hoàn tác "Bỏ video": về bước trước khi bỏ. Đã duyệt thì phải duyệt lại (không tự giữ duyệt cũ)."""
    v = get_video(session, user, video_id)
    if v.status != "BO":
        raise BusinessError("NOT_DROPPED", "Video này chưa bị bỏ.")
    plan = dict(v.plan or {})
    before = plan.pop("_truoc_bo", "")
    if v.kind == "THANH":
        ok = ("CHO_KB", "CHO_LAM", "NHAP", "CHO_DUYET")
        status = before if before in ok else ("CHO_DUYET" if v.file else "CHO_LAM")
    else:
        status = before if before in ("NHAP", "CHO_DUYET") else ("CHO_DUYET" if v.file else "NHAP")
    v.plan = plan
    v.status, v.approved_by, v.approved_at = status, "", None
    v.version += 1
    audit.log(session, user.id, "short_video.restore", v.client_id, video_id=v.id, status=status)
    session.commit()
    return v


def _url(raw: str) -> str:
    url = (raw or "").strip()
    if not re.match(r"^https://[^\s/]+\.[^\s]+$", url):
        raise BusinessError("BAD_URL", "Dán đúng link bài đã đăng (bắt đầu bằng https://).")
    return url[:500]


def _views(raw) -> int | None:
    s = re.sub(r"[.,\s]", "", str(raw or ""))
    if not s:
        return None
    if not s.isdigit():
        raise BusinessError("BAD_NUMBER", "Lượt xem phải là số.")
    return int(s)


def mark_posted(session: Session, user: User, video_id: int, channel: str, url: str, views="") -> ShortVideo:
    """Đã đăng tay lên một kênh: ghi link (và lượt xem nếu có). Nhân viên cũng ghi được."""
    v = get_video(session, user, video_id)
    if v.status not in ("DA_DUYET", "DA_DANG"):
        raise BusinessError("NOT_APPROVED", "Video chưa được duyệt, chưa đăng được.")
    if channel not in SHORT_VIDEO_CHANNELS:
        raise BusinessError("BAD_CHANNEL", "Chọn kênh đã đăng.")
    link = _url(url)
    posts = [p for p in v.posts or [] if p.get("url") != link]
    posts.append({"kenh": channel, "url": link, "at": _now().isoformat(), "by": user.full_name,
                  "views": _views(views) or 0, "views_at": _now().isoformat() if _views(views) else ""})
    v.posts, v.status = posts, "DA_DANG"
    v.version += 1
    audit.log(session, user.id, "short_video.posted", v.client_id, video_id=v.id, kenh=channel)
    session.commit()
    return v


def set_views(session: Session, user: User, video_id: int, index: int, views) -> ShortVideo:
    v = get_video(session, user, video_id)
    posts = [dict(p) for p in v.posts or []]
    if not 0 <= index < len(posts):
        raise BusinessError("NOT_FOUND", "Không thấy link đã đăng này, tải lại trang.")
    n = _views(views)
    posts[index]["views"], posts[index]["views_at"] = n or 0, _now().isoformat()
    posts[index]["tu_dong"] = False  # dán tay
    v.posts = posts
    v.version += 1
    session.commit()
    return v


# ---------- Nhạc nền ----------

def music_dir() -> Path:
    return media_root() / MUSIC_DIR


def music_files() -> list[str]:
    d = music_dir()
    if not d.is_dir():
        return []
    return sorted(p.name for p in d.iterdir() if p.is_file() and p.suffix.lower().lstrip(".") in MUSIC_EXT)


def save_music(user: User, name: str, data: bytes) -> str:
    """Chủ tải một bản nhạc miễn phí bản quyền (YouTube Audio Library, Pixabay Music…) lên Z2 để chọn làm nhạc nền."""
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ Chủ thêm nhạc nền.", status=403)
    ext = (name or "").rsplit(".", 1)[-1].lower() if "." in (name or "") else ""
    if ext not in MUSIC_EXT:
        raise BusinessError("BAD_TYPE", "Chọn file nhạc MP3, M4A, AAC, WAV hoặc OGG.")
    if not data or len(data) > MUSIC_MAX:
        raise BusinessError("TOO_BIG", f"File nhạc rỗng hoặc quá {MUSIC_MAX // 1048576} MB.")
    stem = re.sub(r"[^a-z0-9-]+", "-", _ascii(name.rsplit(".", 1)[0]).lower()).strip("-")[:60] or "nhac"
    d = music_dir()
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"{stem}.{ext}"
    n = 2
    while out.exists():
        out = d / f"{stem}-{n}.{ext}"
        n += 1
    out.write_bytes(data)
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type",
                        "-of", "csv=p=0", str(out)], capture_output=True, text=True, timeout=60, check=False)
    if "audio" not in (r.stdout or ""):
        out.unlink(missing_ok=True)
        raise BusinessError("BAD_MUSIC", "File này không đọc được tiếng, chọn file nhạc khác.")
    return out.name


def _ascii(s: str) -> str:
    import unicodedata
    s = (s or "").replace("đ", "d").replace("Đ", "D")
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


# ---------- Máy AI soạn chữ ----------

def _frame(src: Path, at: float, height: int = 420) -> Image.Image | None:
    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{at:.2f}", "-i", str(src), "-frames:v", "1", "-vf",
                        f"scale=-2:{height}", "-f", "image2", "-c:v", "mjpeg", "-"],
                       capture_output=True, timeout=120, check=False)
    if r.returncode != 0 or not r.stdout:
        return None
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def picture(session: Session, v: ShortVideo) -> str:
    """Mỗi clip một khung hình (giữa đoạn đã cắt), ghép ngang, đánh số 1..n cho máy xem. Video thành phẩm: 3 khung hình
    đầu, giữa, cuối của chính file đã tải lên."""
    assets = assets_of(session, v)
    shots = []
    if v.kind == "THANH":
        from .video_thanh_pham import frame_times
        src = path_of(v.file) if v.file else None
        for n, at in enumerate(frame_times(v) if src and src.is_file() else []):
            im = _frame(src, at)
            if im is not None:
                d = ImageDraw.Draw(im)
                d.rectangle([0, 0, 64, 64], fill=RED)
                d.text((20, 8), str(n + 1), font=_font("ExtraBold", 44), fill="white")
                shots.append(im)
    for n, c in enumerate(v.clips or []):
        a = assets.get(int(c["asset"]))
        im = _frame(path_of(a.file), float(c["start"]) + float(c["len"]) / 2) if a else None
        if im is None:
            continue
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, 64, 64], fill=RED)
        d.text((20, 8), str(n + 1), font=_font("ExtraBold", 44), fill="white")
        shots.append(im)
    if not shots:
        raise BusinessError("BAD_VIDEO", "Không lấy được khung hình của clip.")
    sheet = Image.new("RGB", (sum(s.width for s in shots) + 8 * (len(shots) - 1), max(s.height for s in shots)),
                      (255, 255, 255))
    x = 0
    for s in shots:
        sheet.paste(s, (x, 0))
        x += s.width + 8
    sheet.thumbnail((1800, 600))
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=85)
    return base64.b64encode(buf.getvalue()).decode()


def prompt(session: Session, v: ShortVideo, file_name: str) -> str:
    client = v.client
    brand = client.brand
    assets = assets_of(session, v)
    lines = []
    for n, c in enumerate(v.clips or []):
        a = assets.get(int(c["asset"]))
        about = "; ".join(x for x in [a.headline if a else "", a.description if a else "",
                                      ", ".join(t for t in (a.tags if a else []) if not t.startswith("Không đăng"))] if x)
        lines.append(f"Clip {n + 1} ({c['len']:.0f} giây): {about or 'không có mô tả'}")
    voice = f"Giọng văn của thương hiệu: {brand.voice}\n" if brand and brand.voice else ""
    forbidden = f"Điều không được nói: {brand.forbidden}\n" if brand and brand.forbidden else ""
    points = f"Điểm mạnh nên nhắc: {brand.selling_points}\n" if brand and brand.selling_points else ""
    brief = f"Ý chính người tạo muốn nói: {v.brief}\n" if v.brief.strip() else ""
    price_rule = ("- Chỉ được ghi giá đúng như Ý chính đã ghi, không thêm giá khác.\n" if PRICE.search(v.brief or "")
                  else "- KHÔNG ghi giá, không ghi số tiền, không ghi % giảm giá (người tạo chưa đưa giá).\n")
    return (
        f"Xem file {file_name}: ảnh ghép khung hình của {len(v.clips)} clip quay thật (số đỏ góc trái là số thứ tự clip) "
        f"của {client.name} (cửa hàng máy in, mực in, sửa chữa máy in tại TP.HCM). Các clip sẽ được ghép thành một video "
        "dọc 15–60 giây đăng TikTok, Facebook Reels, YouTube Shorts.\n"
        + "\n".join(lines) + "\n" + brief + voice + points + forbidden
        + "\nViệc của bạn: soạn chữ tiếng Việt có dấu, giọng tự nhiên, gần gũi như người bán hàng thật nói chuyện.\n"
        "- tieu_de: câu mở đầu hiện to trong 3 giây đầu, tối đa 8 chữ, gây tò mò hoặc nêu đúng vấn đề khách gặp.\n"
        f"- chu: đúng {len(v.clips)} dòng, mỗi dòng cho một clip theo thứ tự, tối đa 12 chữ, tả đúng việc thấy trong clip đó.\n"
        "- ket: câu kêu gọi ở khung cuối, tối đa 8 chữ (ví dụ: nhắn Zalo để được tư vấn). Không ghi số điện thoại.\n"
        "- caption: 2–4 câu đăng kèm video, câu đầu móc người xem, câu cuối mời nhắn tin / gọi.\n"
        "- hashtag: 5–10 hashtag tiếng Việt không dấu hoặc tiếng Anh phổ biến, có #mayin và khu vực nếu biết.\n"
        "Luật:\n" + price_rule
        + "- Không hứa bảo hành, không cam kết thời gian, không so sánh đối thủ, không dùng chữ \"rẻ nhất\", \"số 1\".\n"
        "- Không bịa model / hãng nếu không thấy rõ trong hình hoặc mô tả.\n"
        "Chỉ trả về đúng một JSON, không giải thích:\n"
        '{"tieu_de": "...", "chu": ["..."], "ket": "...", "caption": "...", "hashtag": ["#..."]}'
    )


def _prompt(session: Session, v: ShortVideo, name: str) -> str:
    if v.kind == "THANH":
        from . import video_thanh_pham
        return video_thanh_pham.prompt(v, name)
    return prompt(session, v, name)


def _writer(client: Client) -> str:
    return (client.ai_writer or "CODEX").lower()


def take(session: Session, may: str, limit: int = 2) -> list[dict]:
    """Máy trên Z2 hỏi việc soạn chữ video ngắn."""
    from . import ai_gate
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    session.execute(update(ShortVideo).where(ShortVideo.ai == "DANG", ShortVideo.ai_at < _now() - AI_STUCK)
                    .values(ai="CHO"))
    blocked = ai_gate.blocked_client_ids(session)
    rows = session.scalars(select(ShortVideo).join(Client, Client.id == ShortVideo.client_id)
                           .where(ShortVideo.ai == "CHO", ShortVideo.status.in_(EDITABLE), Client.status == "ACTIVE")
                           .order_by(ShortVideo.id).with_for_update(of=ShortVideo, skip_locked=True).limit(20)).all()
    out = []
    for v in rows:
        if _writer(v.client) != may or v.client_id in blocked:
            continue
        try:
            pic = picture(session, v)
        except (BusinessError, OSError, subprocess.SubprocessError) as e:
            _give_up(v, getattr(e, "message", "") or "Không mở được clip")
            continue
        if not ai_gate.admit(session, v.client, KIND, v.id):
            blocked.add(v.client_id)
            continue
        name = f"video-ngan-{v.id}.jpg"
        out.append({"id": v.id, "loai": KIND, "ten": f"{v.client.code} · chữ video ngắn #{v.id}",
                    "anh_base64": pic, "ten_file": name, "lenh": _prompt(session, v, name)})
        v.ai, v.ai_at = "DANG", _now()
        if len(out) >= limit:
            break
    session.commit()
    return out


def _give_up(v: ShortVideo, reason: str) -> None:
    v.ai_tries = (v.ai_tries or 0) + 1
    v.ai = "LOI" if v.ai_tries >= AI_MAX_TRIES else "CHO"
    v.ai_error, v.ai_at = reason[:300], _now()


def _running(session: Session, video_id: int) -> ShortVideo:
    v = session.get(ShortVideo, video_id)
    if v is None or v.ai != "DANG":
        raise BusinessError("NOT_RUNNING", "Video này không còn chờ máy soạn chữ.", status=409)
    return v


def parse(answer: str, n_clips: int) -> dict:
    m = re.search(r"\{.*\}", answer or "", flags=re.S)
    if not m:
        raise BusinessError("BAD_ANSWER", "Máy không trả JSON.")
    try:
        data = json.loads(m.group(0))
    except ValueError:
        raise BusinessError("BAD_ANSWER", "JSON của máy hỏng.")
    if not isinstance(data, dict):
        raise BusinessError("BAD_ANSWER", "JSON của máy sai mẫu.")
    lines = data.get("chu") if isinstance(data.get("chu"), list) else []
    lines = [_clean(x, 120) for x in lines][:n_clips]
    lines += [""] * (n_clips - len(lines))
    tags = data.get("hashtag") if isinstance(data.get("hashtag"), list) else str(data.get("hashtag") or "").split()
    tags = [t if t.startswith("#") else f"#{t}" for t in (re.sub(r"[\s,]+", "", str(x)) for x in tags) if t.strip("#")]
    out = {"hook": _clean(data.get("tieu_de"), 120), "lines": lines, "cta": _clean(data.get("ket"), 120),
           "caption": str(data.get("caption") or "").strip()[:2200], "hashtags": " ".join(dict.fromkeys(tags))[:500]}
    if not out["hook"] or not out["caption"]:
        raise BusinessError("BAD_ANSWER", "Thiếu tiêu đề hoặc caption.")
    return out


def submit(session: Session, video_id: int, answer: str) -> dict:
    """Ghi chữ máy soạn vào ô còn trống (chữ người đã gõ thì giữ), rồi tự xếp dựng video."""
    v = _running(session, video_id)
    try:
        got = parse(answer, len(v.clips or []))
        if (v.plan or {}).get("co_gia") is not True and not PRICE.search(v.brief or ""):
            texts = [got["hook"], got["cta"], got["caption"], *got["lines"]]
            if v.kind == "THANH":
                from .video_thanh_pham import ai_texts
                texts += ai_texts(answer)
            if any(PRICE.search(t) for t in texts):
                raise BusinessError("BAD_ANSWER", "Máy tự ghi giá trong khi Ý chính không có giá.")
    except BusinessError as e:
        _give_up(v, e.message)
        session.commit()
        return {"ok": False, "ly_do": e.message}
    if v.kind == "THANH":  # video đã làm xong: chỉ ghi caption + hashtag, không dựng, không đổi trạng thái
        from .video_thanh_pham import fill_from_ai
        fill_from_ai(v, got, answer)  # bản chính + bản riêng từng kênh, kèm thông tin Thành Đức
        v.ai, v.ai_at, v.ai_error = "XONG", _now(), ""
        v.version += 1
        session.commit()
        return {"ok": True}
    v.hook = v.hook or got["hook"]
    if got["cta"] and (not v.cta or v.cta == _default_cta(v.client)):
        v.cta = got["cta"]
    v.caption = v.caption or got["caption"]
    v.hashtags = v.hashtags or got["hashtags"]
    v.clips = [{**c, "text": c.get("text") or got["lines"][i]} for i, c in enumerate(v.clips or [])]
    v.ai, v.ai_at, v.ai_error = "XONG", _now(), ""
    v.dirty = True
    if v.status in EDITABLE and v.render not in ("CHO", "DANG"):
        v.render, v.render_note = "CHO", ""
        _unapprove(v, "NHAP")
    v.version += 1
    session.commit()
    kick()
    return {"ok": True}


def fail(session: Session, video_id: int, reason: str) -> None:
    v = _running(session, video_id)
    _give_up(v, reason or "máy báo lỗi")
    session.commit()


# ---------- Vẽ chữ, logo, khung cuối (Pillow) ----------

def _font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / f"BeVietnamPro-{weight}.ttf"), size)


def _wrap(draw: ImageDraw.ImageDraw, s: str, font, width: int, max_lines: int = 3) -> list[str]:
    words, lines, cur = (s or "").split(), [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= width or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1].rstrip(" .,") + "…"
    return lines


def _hex(c: str, alpha: int = 255) -> tuple[int, int, int, int]:
    c = (c or "").lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", c):
        c = "000000"
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha


def brand_colors(client: Client) -> tuple[str, str]:
    cols = [c for c in (client.brand.colors if client.brand else []) or [] if re.fullmatch(r"#[0-9a-fA-F]{6}", c or "")]
    return (cols[0] if cols else RED), (cols[1] if len(cols) > 1 else NAVY)


def _logo(client: Client) -> Image.Image | None:
    rel = client.brand.logo_file if client.brand else ""
    if not rel:
        return None
    try:
        with Image.open(path_of(rel)) as im:
            return im.convert("RGBA")
    except (OSError, BusinessError):
        return None


def _box_text(img: Image.Image, lines: list[str], font, y: int, fill, text_fill="white", pad=(28, 18),
              radius=22, gap=10) -> int:
    """Chữ căn giữa trên nền hộp bo góc; trả y dưới cùng."""
    d = ImageDraw.Draw(img)
    if not lines:
        return y
    asc, desc = font.getmetrics()
    lh = asc + desc
    widths = [d.textlength(s, font=font) for s in lines]
    bw = int(max(widths)) + pad[0] * 2
    bh = lh * len(lines) + gap * (len(lines) - 1) + pad[1] * 2
    x0 = (W - bw) // 2 - 30  # lệch trái một chút: cột nút bên phải của TikTok / Reels
    x0 = max(40, x0)
    d.rounded_rectangle([x0, y, x0 + bw, y + bh], radius=radius, fill=fill)
    ty = y + pad[1]
    for s, w in zip(lines, widths):
        d.text((x0 + (bw - w) / 2, ty), s, font=font, fill=text_fill)
        ty += lh + gap
    return y + bh


def _logo_badge(img: Image.Image, logo: Image.Image | None, x: int, y: int, max_w: int, max_h: int) -> None:
    if logo is None:
        return
    lg = logo.copy()
    lg.thumbnail((max_w, max_h))
    pad = 14
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([x, y, x + lg.width + pad * 2, y + lg.height + pad * 2], radius=18, fill=(255, 255, 255, 235))
    img.alpha_composite(lg, (x + pad, y + pad))


def overlay_png(client: Client, text_line: str, hook: str, out: Path) -> Path:
    """Lớp chữ trong suốt 1080×1920 cho một clip: logo góc trái trên, tiêu đề (nếu có), chữ clip ở phần dưới."""
    red, _ = brand_colors(client)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _logo_badge(img, _logo(client), 48, 96, 320, 150)
    d = ImageDraw.Draw(img)
    if hook:
        f = _font("ExtraBold", 78)
        _box_text(img, _wrap(d, hook, f, 860, 3), f, 300, _hex(red, 240))
    if text_line:
        f = _font("Bold", 56)
        lines = _wrap(d, text_line, f, 820, 3)
        lh = sum(f.getmetrics())
        bh = lh * len(lines) + 10 * (len(lines) - 1) + 36
        _box_text(img, lines, f, 1480 - bh, (0, 0, 0, 165))
    img.save(out, "PNG")
    return out


def end_card_png(client: Client, cta: str, out: Path) -> Path:
    red, navy = brand_colors(client)
    img = Image.new("RGBA", (W, H), _hex(navy))
    d = ImageDraw.Draw(img)
    logo = _logo(client)
    y = 420
    if logo is not None:
        lg = logo.copy()
        lg.thumbnail((640, 300))
        pad = 30
        bx = (W - lg.width) // 2 - pad
        d.rounded_rectangle([bx, y, bx + lg.width + pad * 2, y + lg.height + pad * 2], radius=32, fill="white")
        img.alpha_composite(lg, (bx + pad, y + pad))
        y += lg.height + pad * 2 + 70
    name = (client.brand.short_name if client.brand and client.brand.short_name else client.name)
    f = _font("ExtraBold", 64)
    for s in _wrap(d, name.upper(), f, 940, 2):
        w = d.textlength(s, font=f)
        d.text(((W - w) / 2, y), s, font=f, fill="white")
        y += 84
    y += 50
    if cta:
        f = _font("Bold", 60)
        y = _box_text(img, _wrap(d, cta, f, 860, 3), f, y, _hex(red))
        y += 50
    if client.phone:
        f = _font("ExtraBold", 92)
        w = d.textlength(client.phone, font=f)
        d.text(((W - w) / 2, y), client.phone, font=f, fill="white")
        y += 140
    site = re.sub(r"^https?://(www\.)?", "", client.website or "").rstrip("/")
    if site:
        f = _font("Regular", 46)
        w = d.textlength(site, font=f)
        d.text(((W - w) / 2, y), site, font=f, fill=(255, 255, 255, 220))
    img.save(out, "PNG")
    return out


# ---------- Dựng bằng ffmpeg trên Z2 ----------

def _run(cmd: list[str], timeout: int = 900) -> None:
    if shutil.which("nice"):
        cmd = ["nice", "-n", "15", *cmd]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    if r.returncode != 0:
        log.warning("ffmpeg dựng video ngắn lỗi: %s", (r.stderr or "")[-800:])
        raise BusinessError("RENDER_FAIL", "ffmpeg không dựng được (clip hỏng hoặc định dạng lạ).")


def _has_audio(path: Path) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True, timeout=60, check=False)
    return "audio" in (r.stdout or "")


ENC = ["-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
       "-threads", "2", "-c:a", "aac", "-ar", "44100", "-ac", "2", "-b:a", "128k"]
SILENCE = ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]


def _segment(src: Path, start: float, length: float, overlays: list[Path], hook_png: Path | None, sound: bool,
             out: Path) -> None:
    """Một clip → đoạn 1080×1920: nền là chính clip phóng to làm mờ (quay ngang vẫn đầy khung), clip đặt giữa, đè chữ."""
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", str(src)]
    for p in overlays:
        cmd += ["-loop", "1", "-t", f"{length:.2f}", "-i", str(p)]
    if hook_png:
        cmd += ["-loop", "1", "-t", f"{length:.2f}", "-i", str(hook_png)]
    cmd += SILENCE
    silent = 1 + len(overlays) + (1 if hook_png else 0)
    fc = (f"[0:v]fps={FPS},split[a][b];"
          f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=28:2[bg];"
          f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
          "[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v0]")
    last = "v0"
    if hook_png:  # 3 giây đầu: lớp có tiêu đề; sau đó lớp thường
        k = len(overlays) + 1
        fc += f";[{last}][{k}:v]overlay=0:0:enable='lt(t,{HOOK_SECONDS})'[vh];[vh][1:v]overlay=0:0:enable='gte(t,{HOOK_SECONDS})'[v1]"
        last = "v1"
    else:
        for i in range(len(overlays)):
            fc += f";[{last}][{i + 1}:v]overlay=0:0[o{i}]"
            last = f"o{i}"
    fc += f";[{last}]format=yuv420p[v]"
    audio = "[0:a]" if sound and _has_audio(src) else f"[{silent}:a]"
    fc += f";{audio}aresample=44100,aformat=channel_layouts=stereo,atrim=0:{length:.2f},asetpts=PTS-STARTPTS[aout]"
    cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[aout]", "-t", f"{length:.2f}", *ENC, str(out)]
    _run(cmd)


def _end_segment(png: Path, out: Path) -> None:
    _run(["ffmpeg", "-y", "-v", "error", "-loop", "1", "-t", f"{END_CARD}", "-i", str(png), *SILENCE,
          "-filter_complex", f"[0:v]format=yuv420p,setsar=1[v];[1:a]atrim=0:{END_CARD}[aout]",
          "-map", "[v]", "-map", "[aout]", "-t", f"{END_CARD}", *ENC, str(out)])


def build(session: Session, v: ShortVideo, work: Path) -> tuple[Path, float]:
    """Dựng cả video vào thư mục tạm `work`; trả (file mp4, thời lượng)."""
    client = v.client
    assets = assets_of(session, v)
    parts = []
    for n, c in enumerate(v.clips or []):
        a = assets.get(int(c["asset"]))
        if a is None or a.proc or not path_of(a.file).is_file():
            raise BusinessError("NO_CLIP", f"Clip {n + 1} (#{c['asset']}) không còn trong Thư viện, bỏ clip này rồi dựng lại.")
        base = overlay_png(client, c.get("text", ""), "", work / f"chu-{n}.png")
        hook = overlay_png(client, c.get("text", ""), v.hook, work / f"tieu-de-{n}.png") if n == 0 and v.hook else None
        seg = work / f"doan-{n}.mp4"
        _segment(path_of(a.file), float(c["start"]), float(c["len"]), [base], hook, v.keep_sound, seg)
        parts.append(seg)
    end = work / "cuoi.mp4"
    _end_segment(end_card_png(client, v.cta, work / "cuoi.png"), end)
    parts.append(end)
    lst = work / "ds.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
    joined = work / "ghep.mp4"
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])
    total = sum(float(c["len"]) for c in v.clips) + END_CARD
    out = work / "xong.mp4"
    music = music_dir() / v.music if v.music else None
    if music is not None and music.is_file():
        vol = "0.22" if v.keep_sound else "0.8"
        fade = max(0.0, total - 1.5)
        _run(["ffmpeg", "-y", "-v", "error", "-i", str(joined), "-stream_loop", "-1", "-i", str(music),
              "-filter_complex", f"[1:a]volume={vol},afade=t=out:st={fade:.2f}:d=1.5[m];"
                                 "[0:a][m]amix=inputs=2:duration=first:dropout_transition=0,volume=2[aout]",
              "-map", "0:v", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-t", f"{total:.2f}",
              "-movflags", "+faststart", str(out)])
    else:
        _run(["ffmpeg", "-y", "-v", "error", "-i", str(joined), "-c", "copy", "-movflags", "+faststart", str(out)])
    return out, total


def _claim(session: Session) -> int | None:
    row = session.execute(text(
        "UPDATE short_videos SET render = 'DANG', render_at = now() WHERE id = ("
        " SELECT id FROM short_videos WHERE render = 'CHO' OR (render = 'DANG' AND render_at < :old)"
        " ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id"),
        {"old": _now() - RENDER_STUCK}).first()
    session.commit()
    return row[0] if row else None


def process(session: Session, video_id: int) -> ShortVideo | None:
    v = session.get(ShortVideo, video_id)
    if v is None:
        return None
    if v.kind == "THANH":
        return _process_finished(session, video_id)
    seen_version = v.version
    old = v.file
    try:
        with tempfile.TemporaryDirectory(prefix="video-ngan-", dir=str(media_root())) as tmp:
            out, total = build(session, v, Path(tmp))
            rel = f"kh{v.client_id}/video-ngan/{v.id}-{uuid.uuid4().hex[:8]}.mp4"
            dest = path_of(rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(out), dest)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(dest), "-frames:v", "1", "-vf",
                        "scale=540:-2", "-q:v", "4", str(path_of(poster_of(rel)))],
                       capture_output=True, timeout=120, check=False)
        session.refresh(v)
        v.file, v.duration, v.nbytes = rel, max(1, round(total)), dest.stat().st_size
        v.render, v.render_note = "", ""
        v.dirty = v.version != seen_version  # bị sửa trong lúc dựng thì vẫn phải dựng lại
        if not v.dirty and v.status == "NHAP":
            v.status = "CHO_DUYET"  # không tăng version: người đang mở trang sửa vẫn lưu được
        if old and old != rel:
            remove_files(old)
    except BusinessError as e:
        session.rollback()
        v = session.get(ShortVideo, video_id)
        v.render, v.render_note = "LOI", e.message[:300]
    except (OSError, subprocess.SubprocessError) as e:
        log.exception("dựng video ngắn %s lỗi", video_id)
        session.rollback()
        v = session.get(ShortVideo, video_id)
        v.render, v.render_note = "LOI", f"Lỗi máy chủ khi dựng: {type(e).__name__}"[:300]
    session.commit()
    return v


def _process_finished(session: Session, video_id: int) -> ShortVideo:
    """Video thành phẩm vừa tải: kiểm + nén (app/video_thanh_pham.py). Lỗi thì bỏ file vừa tải, giữ file cũ (nếu có)."""
    from . import video_thanh_pham
    v = session.get(ShortVideo, video_id)
    try:
        video_thanh_pham.process(session, v)
    except (BusinessError, OSError, subprocess.SubprocessError) as e:
        if not isinstance(e, BusinessError):
            log.exception("nén video thành phẩm %s lỗi", video_id)
        note = e.message if isinstance(e, BusinessError) else f"Lỗi máy chủ khi nén: {type(e).__name__}"
        session.rollback()
        v = session.get(ShortVideo, video_id)
        src = (v.plan or {}).get("_goc")
        if src:
            remove_files(src)
        v.plan = {k: val for k, val in (v.plan or {}).items() if k != "_goc"}
        v.render, v.render_note, v.dirty = "LOI", note[:300], not v.file
    session.commit()
    return v


def remove_files(rel: str) -> None:
    for r in (rel, poster_of(rel)):
        try:
            path_of(r).unlink(missing_ok=True)
        except (OSError, BusinessError):
            continue


def run_pending(limit: int = 20) -> int:
    from .db import new_session
    n = 0
    session = new_session()
    try:
        while n < limit:
            vid = _claim(session)
            if vid is None:
                break
            process(session, vid)
            n += 1
    finally:
        session.close()
    return n


_lock = threading.Lock()
_running_thread = False


def kick() -> None:
    """Dựng ở luồng nền của tiến trình web (mỗi tiến trình tối đa một luồng), như nén video chụp thật."""
    global _running_thread
    if os.environ.get("SEO_VIDEO_INLINE") == "1":  # test: dựng ngay
        run_pending()
        return
    if os.environ.get("SEO_VIDEO_INLINE") == "0":  # test: không dựng
        return
    with _lock:
        if _running_thread:
            return
        _running_thread = True

    def _work():
        global _running_thread
        try:
            run_pending()
        except Exception:  # noqa: BLE001 - luồng nền không được làm sập web
            log.exception("luồng dựng video ngắn lỗi")
        finally:
            with _lock:
                _running_thread = False

    threading.Thread(target=_work, name="dung-video-ngan", daemon=True).start()


def has_pending(session: Session) -> bool:
    return bool(session.scalar(select(ShortVideo.id).where(ShortVideo.render.in_(["CHO", "DANG"])).limit(1)))


def channel_label(code: str) -> str:
    return SHORT_VIDEO_CHANNELS.get(code, code)
