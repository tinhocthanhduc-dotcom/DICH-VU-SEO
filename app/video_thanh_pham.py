"""Video thành phẩm + kế hoạch video (anh Tuấn duyệt 13/12/2026, việc #4 trí nhớ chung).

Quy trình: ONE (hoặc người trong app) lập kế hoạch video → mục video "Chờ kịch bản" → nút "Bản giao kịch bản" chép
Markdown dán vào skill video-thanh-duc → anh làm video bằng Google Flow + CapCut ("Chờ quay / làm") → tải MP4/MOV
thành phẩm lên mục đó → Z2 chỉ KIỂM (dọc 9:16 hoặc ngang 16:9, tối đa ~3 phút) + nén nhẹ H.264 + ảnh bìa, KHÔNG dựng
lại → máy AI soạn caption + hashtag (người sửa được) → duyệt (video có giá chỉ Chủ duyệt) → tải về đăng tay → dán link,
ghi lượt xem → số video đã đăng + lượt xem gửi về ONE (one_work.results).

Mục video thành phẩm dùng chung bảng short_videos (kind = "THANH") để Lịch đa kênh, đăng, đo lượt xem đi chung một đường.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy.orm import Session

from . import audit
from .clients import get_client
from .errors import BusinessError
from .field_media import _UPLOAD_ID, _tmp_root, ffmpeg_ok, poster_of, take_part
from .images import path_of
from .models import SHORT_VIDEO_CHANNELS, ShortVideo, User

log = logging.getLogger(__name__)

KIND = "THANH"
EXT = {"mp4", "mov", "m4v"}
MAX_BYTES = 600 * 1024 * 1024
# Mỗi lần gửi 2 MB (không dùng 8 MB như Thư viện): qua Cloudflare đôi khi đứt giữa chừng, phần nhỏ thì gửi lại nhanh
# và ít khi đứt (16/12/2026: file 5,3 MB gửi một lần bị Cloudflare cắt "context canceled" hai lần).
CHUNK = 2 * 1024 * 1024
MAX_SECONDS = 190              # "tối đa ~3 phút": cho dư 10 giây
SIDE = 1920
# Trạng thái còn sửa được: chưa có file (kế hoạch) hoặc chưa đăng.
EDITABLE = ("CHO_KB", "CHO_LAM", "NHAP", "CHO_DUYET", "DA_DUYET")
PLAN_FIELDS = {"topic": 200, "product": 200, "keyword": 120, "audience": 300, "key_message": 1000, "cta": 200,
               "length": 40, "code": 40}
RATIOS = {"9:16": 9 / 16, "16:9": 16 / 9}
# Kênh ONE ghi (platforms[]) → mã kênh trong app.
PLATFORMS = {"tiktok": "TIKTOK", "reels": "REELS", "facebook_reels": "REELS", "fb_reels": "REELS",
             "facebook": "FB", "fb": "FB", "instagram": "IG", "ig": "IG", "instagram_reels": "IG",
             "shorts": "SHORTS", "youtube": "SHORTS", "youtube_shorts": "SHORTS", "zalo": "ZALO",
             "zalo_oa": "ZALO"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _clean(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n].strip()


def _day(raw) -> date | None:
    s = str(raw or "").strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        raise BusinessError("BAD_DATE", "Ngày dự kiến đăng phải dạng năm-tháng-ngày, ví dụ 2027-01-15.") from None


def channel_codes(raw: list) -> list[str]:
    """Mã kênh hợp lệ, giữ thứ tự, bỏ trùng. Nhận cả mã app (TIKTOK) lẫn tên ONE (tiktok, youtube_shorts)."""
    out = []
    for x in raw or []:
        key = str(x or "").strip()
        code = key.upper() if key.upper() in SHORT_VIDEO_CHANNELS else PLATFORMS.get(re.sub(r"[\s-]+", "_", key.lower()))
        if code and code not in out:
            out.append(code)
    return out


def plan_values(form: dict, old: dict | None = None) -> dict:
    plan = dict(old or {})
    for k, n in PLAN_FIELDS.items():
        if k in form:
            plan[k] = (str(form.get(k) or "").strip()[:n] if k == "key_message" else _clean(form.get(k), n))
    return plan


def is_finished(v: ShortVideo) -> bool:
    return v.kind == KIND


def needs_file(v: ShortVideo) -> bool:
    return v.status in ("CHO_KB", "CHO_LAM")


def ratio_of(v: ShortVideo) -> str:
    return (v.plan or {}).get("khung", "")


# ---------- Tạo, sửa ----------

def create(session: Session, user: User, client_id: int, form: dict, channels: list) -> ShortVideo:
    """Thêm một mục video thành phẩm (kế hoạch). Có tick "Cần viết kịch bản" thì bắt đầu ở Chờ kịch bản, không thì Chờ
    quay / làm (đã có kịch bản hoặc video làm sẵn, tải lên ngay)."""
    client = get_client(session, user, client_id)
    plan = plan_values(form)
    title = _clean(form.get("title"), 200) or plan.get("topic", "")[:200]
    if not title:
        raise BusinessError("NO_TITLE", "Ghi chủ đề hoặc tên video.")
    plan["co_gia"] = bool(form.get("co_gia"))
    v = ShortVideo(client_id=client.id, kind=KIND, title=title, brief=plan.get("key_message", "")[:2000],
                   planned_on=_day(form.get("planned_on")), channels=channel_codes(channels), plan=plan,
                   clips=[], created_by=user.full_name, cta=plan.get("cta", "")[:120],
                   status="CHO_KB" if form.get("need_script") else "CHO_LAM", dirty=False, ai="")
    session.add(v)
    session.flush()
    audit.log(session, user.id, "video.plan_create", client.id, video_id=v.id)
    session.commit()
    return v


def _get(session: Session, user: User, video_id: int) -> ShortVideo:
    from .short_video import get_video
    v = get_video(session, user, video_id)
    if not is_finished(v):
        raise BusinessError("WRONG_KIND", "Đây là video dựng từ clip, sửa ở khung dựng video.")
    return v


def _need_editable(v: ShortVideo) -> None:
    if v.status not in EDITABLE:
        raise BusinessError("LOCKED", "Video đã đăng hoặc đã bỏ, không sửa được nữa.")


def save(session: Session, user: User, video_id: int, form: dict, channels: list | None) -> ShortVideo:
    """Lưu kế hoạch, caption, hashtag, kênh, ngày. Đổi chữ đăng kèm của video đã duyệt thì phải duyệt lại."""
    v = _get(session, user, video_id)
    _need_editable(v)
    raw = str(form.get("version", "")).strip()
    if raw.isdigit() and int(raw) != v.version:
        raise BusinessError("VERSION_CONFLICT", "Video vừa được người khác (hoặc máy AI) sửa. Tải lại trang rồi sửa lại.")
    plan = plan_values(form, v.plan)
    if "has_price_box" in form:
        plan["co_gia"] = bool(form.get("co_gia"))
    caption = (form.get("caption", v.caption) or "").strip()[:2200]
    hashtags = _clean(form.get("hashtags", v.hashtags), 500)
    changed = (caption != v.caption or hashtags != v.hashtags
               or bool(plan.get("co_gia")) != bool((v.plan or {}).get("co_gia")))
    v.title = _clean(form.get("title", v.title), 200) or v.title
    v.caption, v.hashtags, v.plan = caption, hashtags, plan
    v.brief = plan.get("key_message", v.brief)[:2000]
    v.cta = plan.get("cta", v.cta)[:120]
    if "planned_on" in form:
        v.planned_on = _day(form.get("planned_on"))
    if channels is not None:
        v.channels = channel_codes(channels)
    if changed and v.status == "DA_DUYET":
        v.status, v.approved_by, v.approved_at = "CHO_DUYET", "", None
    elif v.status == "NHAP" and v.file and not v.dirty and not v.render:
        v.status = "CHO_DUYET"  # đã sửa theo góp ý: gửi duyệt lại
    v.version += 1
    audit.log(session, user.id, "video.plan_save", v.client_id, video_id=v.id)
    session.commit()
    return v


def script_done(session: Session, user: User, video_id: int) -> ShortVideo:
    v = _get(session, user, video_id)
    if v.status != "CHO_KB":
        raise BusinessError("NOT_READY", "Mục này không còn ở bước chờ kịch bản.")
    v.status = "CHO_LAM"
    v.version += 1
    audit.log(session, user.id, "video.script_done", v.client_id, video_id=v.id)
    session.commit()
    return v


# ---------- Bản giao kịch bản (dán vào skill video-thanh-duc) ----------

def default_length(v: ShortVideo) -> str:
    chans = set(v.channels or [])
    if chans and chans <= {"FB"}:
        return "1–3 phút, ngang 16:9 hoặc dọc 9:16"
    return "30–60 giây, dọc 9:16"


def handoff(v: ShortVideo) -> str:
    """Markdown đủ ý để skill video-thanh-duc viết kịch bản. Không có tên / số điện thoại khách."""
    p = v.plan or {}
    brand = v.client.brand if v.client else None
    audience = p.get("audience") or (brand.customers.strip() if brand and brand.customers else "") or \
        "Văn phòng, cửa hàng, hộ gia đình dùng máy in tại TP.HCM"
    chans = ", ".join(SHORT_VIDEO_CHANNELS.get(c, c) for c in v.channels or []) or "TikTok, Facebook Reels, YouTube Shorts"
    rows = [("Chủ đề", p.get("topic") or v.title), ("Sản phẩm / dịch vụ", p.get("product") or "(chưa ghi)"),
            ("Từ khóa", p.get("keyword") or "(không có)"), ("Đối tượng xem", audience),
            ("Ý chính", p.get("key_message") or v.brief or "(chưa ghi)"),
            ("Câu kêu gọi", p.get("cta") or v.cta or "Nhắn Zalo hoặc gọi để được tư vấn"),
            ("Độ dài", p.get("length") or default_length(v)), ("Kênh đăng", chans),
            ("Ngày dự kiến đăng", v.planned_on.strftime("%d/%m/%Y") if v.planned_on else "(chưa hẹn)"),
            ("Mã nội dung", p.get("code") or f"VID-{v.id}")]
    lines = [f"# Bản giao kịch bản video: {p.get('topic') or v.title}", ""]
    lines += [f"- **{k}:** {val}" for k, val in rows]
    lines += ["", "Giá: " + ("video CÓ nói giá, chỉ dùng đúng giá trong Ý chính."
                             if p.get("co_gia") else "KHÔNG nói giá, không ghi số tiền."),
              f"Thương hiệu: {v.client.name}." if v.client else "",
              "Làm xong: xuất MP4 (dọc 9:16 hoặc ngang 16:9, tối đa 3 phút) rồi tải lên đúng mục này trong app Marketing "
              f"(Video ngắn › #{v.id})."]
    return "\n".join(x for x in lines if x is not None).strip() + "\n"


# ---------- Tải file thành phẩm lên (từng phần 8 MB) ----------

def receive_chunk(session: Session, user: User, video_id: int, upload_id: str, index: int, total: int, size: int,
                  name: str, data: bytes) -> dict:
    v = _get(session, user, video_id)
    _need_editable(v)
    if not ffmpeg_ok():
        raise BusinessError("NO_FFMPEG", "Máy chủ chưa cài ffmpeg nên chưa nhận video. Cập nhật Z2 bản mới rồi thử lại.")
    if v.render in ("CHO", "DANG"):
        raise BusinessError("BUSY", "Z2 đang xử lý file trước, đợi xong rồi tải file khác.")
    if not _UPLOAD_ID.match(upload_id or ""):
        raise BusinessError("BAD_UPLOAD", "Mã tải lên không hợp lệ, tải lại trang rồi thử lại.")
    ext = name.rsplit(".", 1)[-1].lower() if "." in (name or "") else ""
    if ext not in EXT:
        raise BusinessError("BAD_TYPE", "Chọn file video MP4 hoặc MOV (xuất từ CapCut, Google Flow).")
    if size <= 0 or size > MAX_BYTES:
        raise BusinessError("TOO_BIG", f"File quá lớn (tối đa {MAX_BYTES // 1048576} MB)." if size > 0 else "File rỗng.")
    if total != max(1, -(-size // CHUNK)) or not 0 <= index < total or len(data) > CHUNK:
        raise BusinessError("BAD_CHUNK", "Phần file gửi lên không khớp, thử tải lại file này.")
    folder = _tmp_root() / f"v{v.id}-{upload_id}"
    got = take_part(folder, index, total, size, name, data)
    if isinstance(got, dict):
        return got
    try:
        rel = f"kh{v.client_id}/video-ngan/{v.id}-goc-{uuid.uuid4().hex[:8]}.{ext}"
        dest = path_of(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(got), dest)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    old = (v.plan or {}).get("_goc")
    if old and old != rel:
        _rm(old)
    v.plan = {**(v.plan or {}), "_goc": rel, "ten_file": _clean(name, 120)}
    v.render, v.render_note, v.dirty = "CHO", "", True
    if v.status == "DA_DUYET":
        v.status, v.approved_by, v.approved_at = "CHO_DUYET", "", None
    v.version += 1
    audit.log(session, user.id, "video.upload", v.client_id, video_id=v.id, nbytes=size)
    session.commit()
    from .short_video import kick
    kick()
    return {"done": True, "video_id": v.id}


def _rm(rel: str) -> None:
    try:
        path_of(rel).unlink(missing_ok=True)
    except (OSError, BusinessError):
        pass


# ---------- Kiểm + nén trên Z2 (luồng dựng video ngắn gọi) ----------

def probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                       capture_output=True, text=True, timeout=120, check=False)
    if r.returncode != 0:
        raise BusinessError("BAD_VIDEO", "File không phải video đọc được.")
    info = json.loads(r.stdout or "{}")
    vs = next((s for s in info.get("streams") or [] if s.get("codec_type") == "video"), None)
    if vs is None:
        raise BusinessError("BAD_VIDEO", "File không có hình (chỉ có tiếng hoặc hỏng).")
    w, h = int(vs.get("width") or 0), int(vs.get("height") or 0)
    rot = 0
    try:
        rot = int(float((vs.get("tags") or {}).get("rotate") or 0))
    except ValueError:
        rot = 0
    for sd in vs.get("side_data_list") or []:
        if "rotation" in sd:
            rot = int(float(sd["rotation"]))
    if rot % 180:
        w, h = h, w
    return {"duration": float((info.get("format") or {}).get("duration") or 0), "w": w, "h": h,
            "audio": any(s.get("codec_type") == "audio" for s in info.get("streams") or [])}


def frame_ratio(w: int, h: int) -> str:
    if not w or not h:
        return ""
    r = w / h
    for name, want in RATIOS.items():
        if abs(r - want) / want <= 0.06:
            return name
    return ""


def check(info: dict) -> str:
    if info["duration"] > MAX_SECONDS:
        raise BusinessError("TOO_LONG", f"Video dài {info['duration'] / 60:.1f} phút, tối đa 3 phút. Cắt ngắn trong "
                                        "CapCut rồi tải lại.")
    if info["duration"] < 3:
        raise BusinessError("TOO_SHORT", "Video quá ngắn (dưới 3 giây).")
    khung = frame_ratio(info["w"], info["h"])
    if not khung:
        raise BusinessError("BAD_RATIO", f"Khung hình {info['w']}×{info['h']} không phải dọc 9:16 hay ngang 16:9. "
                                         "Xuất lại trong CapCut đúng tỉ lệ rồi tải lên.")
    return khung


def transcode(src: Path, out: Path, info: dict) -> None:
    """Nén nhẹ về MP4 H.264 + AAC (cạnh dài tối đa 1920), giữ nguyên nội dung, tiếng, nhạc."""
    scale = (f"scale='if(gte(iw,ih),min({SIDE},iw),-2)':'if(gte(iw,ih),-2,min({SIDE},ih))',format=yuv420p")
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-map", "0:v:0", "-vf", scale, "-c:v", "libx264",
           "-preset", "veryfast", "-crf", "22", "-threads", "2", "-movflags", "+faststart"]
    cmd += ["-map", "0:a:0", "-c:a", "aac", "-b:a", "128k", "-ac", "2"] if info["audio"] else ["-an"]
    if shutil.which("nice"):
        cmd = ["nice", "-n", "15", *cmd]
    r = subprocess.run([*cmd, str(out)], capture_output=True, text=True, timeout=60 * 60, check=False)
    if r.returncode != 0 or not out.exists():
        out.unlink(missing_ok=True)
        log.warning("nén video thành phẩm lỗi: %s", (r.stderr or "")[-500:])
        raise BusinessError("BAD_VIDEO", "Không nén được video này (định dạng lạ hoặc file hỏng).")


def process(session: Session, v: ShortVideo) -> None:
    """Kiểm + nén file vừa tải. Lỗi thì ném BusinessError (nơi gọi ghi render = LOI, giữ file cũ nếu có)."""
    src_rel = (v.plan or {}).get("_goc", "")
    src = path_of(src_rel) if src_rel else None
    if src is None or not src.is_file():
        raise BusinessError("NO_FILE", "File vừa tải không còn trên máy chủ, tải lại video.")
    try:
        info = probe(src)
        khung = check(info)
    except BusinessError:
        _rm(src_rel)
        v.plan = {k: val for k, val in (v.plan or {}).items() if k != "_goc"}
        raise
    rel = f"kh{v.client_id}/video-ngan/{v.id}-{uuid.uuid4().hex[:8]}.mp4"
    dest = path_of(rel)
    transcode(src, dest, info)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(dest), "-frames:v", "1", "-vf",
                    "scale='min(720,iw)':-2", "-q:v", "4", str(path_of(poster_of(rel)))],
                   capture_output=True, timeout=120, check=False)
    _rm(src_rel)
    old = v.file
    v.file, v.duration, v.nbytes = rel, max(1, round(info["duration"])), dest.stat().st_size
    v.plan = {**{k: val for k, val in (v.plan or {}).items() if k != "_goc"}, "khung": khung}
    v.render, v.render_note, v.dirty = "", "", False
    if v.status not in ("DA_DANG", "BO"):
        v.status, v.approved_by, v.approved_at = "CHO_DUYET", "", None
    if not v.caption.strip() and v.ai not in ("CHO", "DANG"):
        v.ai, v.ai_tries, v.ai_error = "CHO", 0, ""  # máy AI xem 3 khung hình rồi soạn caption + hashtag
    if old and old != rel:
        for r in (old, poster_of(old)):
            _rm(r)


# ---------- Máy AI soạn caption ----------

def frame_times(v: ShortVideo) -> list[float]:
    d = float(v.duration or 0) or 6.0
    return [round(d * x, 2) for x in (0.15, 0.5, 0.85)]


def prompt(v: ShortVideo, file_name: str) -> str:
    client = v.client
    brand = client.brand
    p = v.plan or {}
    chans = ", ".join(SHORT_VIDEO_CHANNELS.get(c, c) for c in v.channels or []) or "TikTok, Facebook Reels, YouTube Shorts"
    facts = [f"Chủ đề: {p.get('topic') or v.title}"]
    for k, label in (("product", "Sản phẩm / dịch vụ"), ("keyword", "Từ khóa"), ("key_message", "Ý chính"),
                     ("cta", "Câu kêu gọi")):
        if p.get(k):
            facts.append(f"{label}: {p[k]}")
    voice = f"Giọng văn của thương hiệu: {brand.voice}\n" if brand and brand.voice else ""
    forbidden = f"Điều không được nói: {brand.forbidden}\n" if brand and brand.forbidden else ""
    from .short_video import PRICE
    price_rule = ("- Chỉ được ghi giá đúng như Ý chính đã ghi, không thêm giá khác.\n"
                  if PRICE.search(p.get("key_message") or v.brief or "")
                  else "- KHÔNG ghi giá, không ghi số tiền, không ghi % giảm giá.\n")
    return (
        f"Xem file {file_name}: 3 khung hình (đầu, giữa, cuối) của một video {ratio_of(v) or '9:16'} dài "
        f"{v.duration or '?'} giây đã làm xong của {client.name} (cửa hàng máy in, mực in, sửa chữa máy in tại TP.HCM), "
        f"sẽ đăng lên {chans}.\n" + "\n".join(facts) + "\n" + voice + forbidden
        + "\nViệc của bạn: soạn chữ đăng kèm video, tiếng Việt có dấu, giọng tự nhiên như người bán hàng thật.\n"
        "- tieu_de: tiêu đề ngắn cho video (YouTube Shorts dùng), tối đa 10 chữ.\n"
        "- caption: 2–4 câu đăng kèm video, câu đầu móc người xem, câu cuối mời nhắn tin / gọi.\n"
        "- hashtag: 5–10 hashtag tiếng Việt không dấu hoặc tiếng Anh phổ biến, có #mayin và khu vực nếu biết.\n"
        "Luật:\n" + price_rule
        + "- Không hứa bảo hành, không cam kết thời gian, không so sánh đối thủ, không dùng chữ \"rẻ nhất\", \"số 1\".\n"
        "- Không bịa model / hãng nếu không thấy rõ trong hình hoặc kế hoạch.\n"
        "Chỉ trả về đúng một JSON, không giải thích:\n"
        '{"tieu_de": "...", "caption": "...", "hashtag": ["#..."]}'
    )
