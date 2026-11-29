"""Gemini vẽ ảnh nền cho ảnh đại diện bài web và ảnh bài Facebook (anh Tuấn chốt 29/11/2026).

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


def build_prompt(item: ContentItem, job: ImageJob) -> str:
    """Dùng lại đúng lời dặn ảnh của Codex, bỏ các dòng chỉ dành cho Codex (công cụ image_gen, lưu file, file lỗi)."""
    out = []
    for line in image_jobs.build_prompt(item, job).split("\n"):
        if line.startswith("Lưu ảnh vào") or line == image_jobs.STOP_ON_REFUSAL:
            continue
        out.append(line.replace("Dùng công cụ tạo ảnh image_gen vẽ", "Vẽ"))
    return "\n".join(out)


def draw(prompt: str, ratio: str, http: httpx.Client | None = None) -> tuple[bytes, int, int]:
    """Gọi Gemini, trả (ảnh, token vào, token ra). Lỗi: GeminiError với lý do dễ hiểu (không chứa khóa)."""
    s = get_settings()
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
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
        out.append({"id": job.id, "ten": f"{item.client.code} · {item.title}", "lenh": build_prompt(item, job),
                    "khung": aspect(job.sizes[0] if job.sizes else "VUONG")})
    session.commit()
    return ai_runs.taken(session, KIND, out, WRITER, provider="GEMINI") if out else []


def to_codex(session: Session, job_id: int, reason: str) -> None:
    """Gemini không vẽ được: đưa việc lại hàng chờ cho Codex vẽ (không thử Gemini lần nữa)."""
    job = session.get(ImageJob, job_id)
    if job is None or job.status != "RUNNING":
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
            png, t_in, t_out = draw(task["lenh"], task["khung"], http)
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
