"""Gemini vẽ ảnh nền cho ảnh đại diện bài web và ảnh bài Facebook (anh Tuấn chốt 29/11/2026).

Từ 10/12/2026: việc có ảnh chụp thật làm gốc (ImageJob.base_asset_id) thì Gemini CHỈNH từ ảnh thật (gửi kèm ảnh),
không vẽ mới; Gemini không làm được thì app dùng thẳng ảnh thật (image_jobs.use_real_photo), không nhờ Codex.

Chạy trong máy gọi API trên Z2 (`python -m app.api_worker`, dịch vụ `ai-api`), bằng khóa API Gemini của công ty
(SEO_GEMINI_API_KEY). Chỉ nhận việc của khách Nội bộ, chỉ ảnh mẫu của bài (không ảnh giữa bài, không sơ đồ, không phiếu
Xưởng ảnh): những việc đó Codex vẽ như cũ.

Quay về Codex (miễn phí, gói ChatGPT) khi:
- chưa có khóa, hoặc tiền Gemini tháng này đã chạm trần SEO_GEMINI_MONTH_VND;
- Gemini đã thử việc này một lần (lỗi, từ chối): không thử lại, Codex vẽ;
- việc nằm chờ quá WAIT_MINUTES mà Gemini không nhận (máy API không chạy).

Ảnh Gemini vẽ đi đúng đường cũ: app tự ghép chữ, logo, hotline (không để AI vẽ chữ), rồi duyệt như mọi ảnh.
Tiền mỗi ảnh là ước tính (SEO_GEMINI_IMAGE_VND), ghi vào ai_runs.cost_vnd để đếm trần và hiện ở trang Chi phí AI.
Khóa không bao giờ ghi log. Bản thử (SEO_ENV=staging) không gọi Gemini.
"""
from __future__ import annotations

import base64
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ai_runs, image_jobs
from .config import get_settings
from .content import EDITABLE, _event
from .models import AiRun, ContentItem, ImageJob

log = logging.getLogger("gemini_images")
WRITER = "gemini"
ACTOR = "Gemini (API)"
KIND = "VE_ANH"
CHANNELS = ("WEB", "FACEBOOK")
WAIT_MINUTES = 15
BASE = "https://generativelanguage.googleapis.com/v1beta"
VN = ZoneInfo("Asia/Ho_Chi_Minh")


class GeminiError(Exception):
    pass


def enabled() -> bool:
    s = get_settings()
    return bool(s.gemini_api_key.strip()) and s.gemini_month_vnd > 0 and not s.is_staging


def month_start(now: datetime | None = None) -> datetime:
    now = (now or datetime.now(timezone.utc)).astimezone(VN)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_spent(session: Session, now: datetime | None = None) -> int:
    return int(session.scalar(select(func.coalesce(func.sum(AiRun.cost_vnd), 0)).where(
        AiRun.kind == KIND, AiRun.writer == WRITER, AiRun.created_at >= month_start(now))) or 0)


def has_room(session: Session) -> bool:
    s = get_settings()
    return month_spent(session) + s.gemini_image_vnd <= s.gemini_month_vnd


def tried(session: Session, job_id: int) -> bool:
    return bool(session.scalar(select(func.count()).select_from(AiRun).where(
        AiRun.kind == KIND, AiRun.ref_id == job_id, AiRun.writer == WRITER)))


def eligible(session: Session, job: ImageJob, item: ContentItem | None) -> bool:
    """Ảnh mẫu (đại diện) của bài web / bài Facebook, khách Nội bộ, Gemini chưa thử việc này."""
    return (item is not None and job.content_id is not None and not job.slot and item.channel in CHANNELS
            and item.client is not None and item.client.package == "NOI_BO" and not tried(session, job.id))


def can_edit(session: Session, item: ContentItem) -> bool:
    """Gemini nhận chỉnh ảnh thật cho bài này lúc này (đang bật, còn tiền tháng, khách Nội bộ, đúng kênh)."""
    return (enabled() and has_room(session) and item.channel in CHANNELS and item.client is not None
            and item.client.package == "NOI_BO")


def reserved(session: Session, job: ImageJob, item: ContentItem | None) -> bool:
    """Codex hỏi việc: việc này đang để Gemini vẽ thì Codex bỏ qua (chờ quá WAIT_MINUTES thì Codex nhận)."""
    if not enabled() or not eligible(session, job, item):
        return False
    waited = job.changed_at and job.changed_at < datetime.now(timezone.utc) - timedelta(minutes=WAIT_MINUTES)
    return not waited and has_room(session)


def aspect(size: str) -> str:
    from .images import size_dims
    w, h = size_dims(size) or (1080, 1080)
    r = w / h
    if 0.9 <= r <= 1.1:
        return "1:1"
    if r > 1.1:
        return "16:9"
    return "9:16" if r < 0.65 else "4:5"


def edit_prompt(item: ContentItem, job: ImageJob) -> str:
    """Chỉnh từ ảnh chụp thật (10/12/2026): giữ nguyên thiết bị, chỉ làm ảnh gọn và hợp khung, vẫn là ảnh thật."""
    from .images import NO_TEXT
    ratio = image_jobs.ratio_text(job.sizes[0] if job.sizes else "VUONG")
    c = item.client
    parts = [
        f"Ảnh đính kèm là ảnh chụp thật bằng điện thoại của {c.name}. Hãy chỉnh ảnh này thành 1 ảnh {ratio} làm ảnh "
        "đại diện cho bài dưới đây, kết quả vẫn phải là ảnh chụp thật.",
        f"Chủ đề bài: {item.title}",
        "GIỮ NGUYÊN mọi thiết bị, sản phẩm, linh kiện, người và chữ / nhãn có sẵn trên thiết bị như ảnh gốc: cùng"
        " hình dáng, màu sắc, số lượng, vị trí. Không thêm, không bớt, không đổi sang máy khác hay hãng khác.",
        "Chỉ được: cắt lại khung và căn chủ thể, kéo thẳng ảnh, cân sáng và cân màu cho tự nhiên, bớt nhiễu nhẹ,"
        " dọn bớt vật thừa lộn xộn ở hậu cảnh (rác, dây rối), mở rộng nền cùng kiểu nếu thiếu chỗ cho đủ khung.",
        "Giữ chất ảnh chụp điện thoại: không làm mịn kiểu AI, không ánh sáng studio, không xóa phông, không màu rực.",
        "Che mờ số điện thoại, biển số xe, giấy tờ có tên hoặc địa chỉ người khác nếu lọt vào ảnh.",
        "Không thêm chữ, số, logo hay watermark mới vào ảnh.",
        "Không làm máy trông cũ đi: giữ vỏ máy sạch, màu đúng như ảnh gốc, không ngả vàng.",
    ]
    if job.template not in NO_TEXT:
        parts.append("Nếu được, để nửa dưới ảnh là mặt bàn / nền ít chi tiết để đặt chữ lên.")
    if job.note:
        parts.append(f"Yêu cầu thêm: {job.note}")
    return "\n".join(parts)


def base_photo(session: Session, job: ImageJob) -> tuple[bytes, str] | None:
    """(dữ liệu, kiểu ảnh) của ảnh thật làm gốc; None nếu việc không có ảnh gốc hoặc ảnh không còn."""
    from .images import path_of
    from .models import MediaAsset
    a = session.get(MediaAsset, job.base_asset_id) if job.base_asset_id else None
    if a is None or a.status != "READY" or not a.file:
        return None
    try:
        data = path_of(a.file).read_bytes()
    except OSError:
        return None
    return data, "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"


def build_prompt(item: ContentItem, job: ImageJob) -> str:
    """Dùng lại đúng lời dặn ảnh của Codex, bỏ các dòng chỉ dành cho Codex (công cụ image_gen, lưu file, file lỗi)."""
    out = []
    for line in image_jobs.build_prompt(item, job).split("\n"):
        if line.startswith("Lưu ảnh vào") or line == image_jobs.STOP_ON_REFUSAL:
            continue
        out.append(line.replace("Dùng công cụ tạo ảnh image_gen vẽ", "Vẽ"))
    return "\n".join(out)


def draw(prompt: str, ratio: str, http: httpx.Client | None = None,
         photo: tuple[bytes, str] | None = None) -> tuple[bytes, int, int]:
    """Gọi Gemini, trả (ảnh, token vào, token ra). `photo`: ảnh thật làm gốc để Gemini chỉnh (không vẽ mới).
    Lỗi: GeminiError với lý do dễ hiểu (không chứa khóa)."""
    s = get_settings()
    parts = [{"text": prompt}]
    if photo is not None:
        parts.insert(0, {"inlineData": {"mimeType": photo[1], "data": base64.b64encode(photo[0]).decode()}})
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {"aspectRatio": ratio}}}
    own = http is None
    http = http or httpx.Client(timeout=180)
    try:
        r = http.post(f"{BASE}/models/{s.gemini_image_model}:generateContent", json=body,
                      headers={"x-goog-api-key": s.gemini_api_key.strip()})
    except httpx.HTTPError as e:
        raise GeminiError(f"Không gọi được Gemini ({type(e).__name__}).") from None
    finally:
        if own:
            http.close()
    if r.status_code in (401, 403):
        raise GeminiError("Khóa Gemini sai, bị tắt hoặc chưa bật thanh toán.")
    if r.status_code == 429:
        raise GeminiError("Gemini báo hết hạn mức (quota).")
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", {}).get("message", "")
        except ValueError:
            msg = ""
        raise GeminiError(f"Gemini báo lỗi {r.status_code}: {msg[:200]}")
    data = r.json()
    usage = data.get("usageMetadata") or {}
    for cand in data.get("candidates") or []:
        for part in (cand.get("content") or {}).get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                return (base64.b64decode(inline["data"]), int(usage.get("promptTokenCount") or 0),
                        int(usage.get("candidatesTokenCount") or 0))
    reason = ((data.get("candidates") or [{}])[0].get("finishReason") or
              (data.get("promptFeedback") or {}).get("blockReason") or "")
    raise GeminiError("Gemini từ chối vẽ cảnh này" + (f" ({reason})" if reason else "") + ".")


def take(session: Session, limit: int = 2) -> list[dict]:
    if not enabled():
        return []
    jobs = session.scalars(select(ImageJob).where(ImageJob.status == "QUEUED", ImageJob.content_id.is_not(None),
                                                  ImageJob.slot == "")
                           .order_by(ImageJob.changed_at, ImageJob.id).limit(limit * 5)
                           .with_for_update(skip_locked=True)).all()
    out = []
    for job in jobs:
        if len(out) >= limit or not has_room(session):
            break
        item = session.get(ContentItem, job.content_id)
        if item.status not in EDITABLE or not eligible(session, job, item):
            continue
        job.status, job.changed_at = "RUNNING", func.now()
        task = {"id": job.id, "ten": f"{item.client.code} · {item.title}", "lenh": build_prompt(item, job),
                "khung": aspect(job.sizes[0] if job.sizes else "VUONG")}
        if job.base_asset_id:
            task["lenh"], task["anh_goc"] = edit_prompt(item, job), job.base_asset_id
        out.append(task)
    session.commit()
    return ai_runs.taken(session, KIND, out, WRITER, provider="GEMINI") if out else []


def to_codex(session: Session, job_id: int, reason: str) -> None:
    """Gemini không vẽ được: đưa việc lại hàng chờ cho Codex vẽ (không thử Gemini lần nữa).
    Việc có ảnh thật làm gốc thì dùng thẳng ảnh thật, không nhờ Codex vẽ."""
    job = session.get(ImageJob, job_id)
    if job is None or job.status != "RUNNING":
        return
    if job.base_asset_id:
        from .errors import BusinessError
        job.status = "QUEUED"
        session.commit()
        try:
            image_jobs.use_real_photo(session, job_id, reason)
        except BusinessError:
            session.rollback()
        return
    job.status, job.error, job.changed_at = "QUEUED", "", func.now()
    item = session.get(ContentItem, job.content_id)
    _event(item, ACTOR, "Gemini không vẽ được, chuyển cho Codex vẽ", reason[:300])
    session.commit()


def run_once(session: Session, http: httpx.Client | None = None) -> int:
    done = 0
    for task in take(session):
        job_id, claim = int(task["id"]), task.get("claim", "")
        if not claim:  # không ghi được lượt chạy: không gọi API khi không đếm được tiền
            to_codex(session, job_id, "Không ghi được lượt chạy Gemini")
            continue
        try:
            photo = None
            if task.get("anh_goc"):
                photo = base_photo(session, session.get(ImageJob, job_id))
                if photo is None:
                    raise GeminiError("Ảnh chụp thật làm gốc không còn trong Thư viện.")
            png, t_in, t_out = draw(task["lenh"], task["khung"], http, photo)
        except GeminiError as e:
            log.warning("Gemini việc %s: %s", job_id, e)
            ai_runs.failed(session, KIND, job_id, lambda: to_codex(session, job_id, str(e)), str(e), claim=claim)
            continue
        run = session.scalar(select(AiRun).where(AiRun.claim_token == claim))
        if run is not None:
            run.tokens_in, run.tokens_out, run.cost_vnd = t_in, t_out, get_settings().gemini_image_vnd
            session.commit()
        b64 = base64.b64encode(png).decode()
        try:
            ai_runs.submitted(session, KIND, job_id, lambda: image_jobs.submit(session, job_id, b64, by=ACTOR),
                              b64, claim=claim)
            done += 1
        except Exception as e:  # noqa: BLE001 - ảnh hỏng / bài đã khóa: image_jobs.submit đã ghi việc là lỗi
            log.warning("Gemini việc %s: app không nhận ảnh (%s)", job_id, getattr(e, "message", e))
            session.rollback()
            job = session.get(ImageJob, job_id)
            if job is not None and job.status == "FAILED" and getattr(e, "code", "") != "LOCKED":
                job.status = "RUNNING"  # ảnh Gemini hỏng: để Codex vẽ lại thay vì báo lỗi
                to_codex(session, job_id, f"Ảnh Gemini gửi về không dùng được: {getattr(e, 'message', e)}")
    return done
