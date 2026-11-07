"""Nhờ Codex trên Z2 vẽ ảnh nền (gói ChatGPT, công cụ image_gen, không tốn API), vẽ xong app tự ghép vào mẫu.

Chỉ Codex vẽ được ảnh (Claude trên Z2 không có công cụ vẽ), nên việc ảnh luôn giao cho Codex dù bài viết bằng máy nào.
Vòng đời việc: Chờ (QUEUED) → Đang vẽ (RUNNING) → xong thì xóa việc và tạo ảnh của bài; lỗi thì Lỗi (FAILED).
Ảnh làm xong vẫn phải duyệt cùng bài như mọi ảnh khác.
"""
import base64
import binascii
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session, object_session

from . import markdown
from .content import EDITABLE, _event, get_item
from .errors import BusinessError
from .images import TEMPLATES, _back_to_draft, _make, _validate, save_photo
from .models import BrandProfile, ContentItem, ImageJob, User, WorkerHeartbeat

WORKER = "codex-anh-z2"
STUCK_MINUTES = 30  # đang vẽ quá lâu (Codex chết giữa chừng) thì đưa lại vào hàng chờ
# Mẫu dùng được ảnh nền vẽ: ảnh Sản phẩm và Trước/Sau phải là ảnh chụp thật, không để AI vẽ.
DRAWABLE = ("MEO", "UU_DAI")
_RATIO = {"VUONG": "khổ vuông 1:1", "DOC": "khổ dọc 4:5", "NGANG": "khổ ngang 16:9"}


def _outline(body: str, limit: int = 1200) -> str:
    """Các tiêu đề phụ và đoạn đầu của bài, để ảnh vẽ sát nội dung, không chung chung."""
    lines = [f"- {m.group(1).strip()}" for m in re.finditer(r"^#{2,3}\s+(.+)$", body or "", flags=re.M)]
    first = next((p.strip() for p in markdown.to_text(body or "").split("\n") if len(p.strip()) > 40), "")
    if first:
        lines.append(f"Mở bài: {first[:300]}")
    return "\n".join(lines)[:limit]


def build_prompt(item: ContentItem, job: ImageJob) -> str:
    client = item.client
    brand = client.brand or BrandProfile()
    ratio = _RATIO[job.sizes[0]] if job.sizes else _RATIO["VUONG"]
    parts = [
        f"Dùng công cụ tạo ảnh image_gen vẽ đúng 1 ảnh, {ratio}, làm ảnh nền cho bài đăng của doanh nghiệp dưới đây.",
        f"Doanh nghiệp: {client.name}" + (f" ({client.industry})" if client.industry else "")
        + (f", khu vực {', '.join(brand.areas)}" if brand.areas else "") + ".",
        f"Chủ đề bài: {item.title}",
        f"Dòng chữ sẽ đặt lên ảnh: {job.headline}",
    ]
    outline = _outline(item.body)
    if outline:
        parts.append("Nội dung bài (để vẽ đúng tình huống, đúng loại thiết bị):\n" + outline)
    if brand.colors:
        parts.append(f"Tông màu hài hòa với màu thương hiệu: {', '.join(brand.colors)}.")
    if job.note:
        parts.append(f"Yêu cầu thêm (ưu tiên hơn các ý trên): {job.note}")
    parts += [
        "Phong cách ảnh chụp thật, ánh sáng tự nhiên, bối cảnh ở Việt Nam (văn phòng, cửa hàng, nhà ở TP.HCM), "
        "người trong ảnh là người Việt Nam.",
        "Chủ thể nằm ở nửa trên ảnh; nửa dưới đơn giản, ít chi tiết, để đặt chữ trắng lên.",
        "Thiết bị, máy móc vẽ đúng hình dáng thực tế, không bịa chi tiết lạ.",
        "TUYỆT ĐỐI không có chữ, số, logo, tên hãng hay watermark trong ảnh (chữ sẽ được ghép sau).",
        "Lưu ảnh vào thư mục hiện tại với tên anh-1.png. Không tạo hay sửa file nào khác, không chạy lệnh nào khác.",
    ]
    return "\n".join(parts)


def queue(session: Session, user: User, item_id: int, template: str, sizes: list[str], headline: str,
          subline: str = "", tag: str = "", show_phone: bool = True, note: str = "") -> ImageJob:
    item = get_item(session, user, item_id)
    if template not in DRAWABLE:
        raise BusinessError("NOT_DRAWABLE", f"Mẫu \"{TEMPLATES.get(template, ('?',))[0]}\" cần ảnh chụp thật. "
                                            "Nhờ Codex vẽ chỉ dùng cho mẫu Mẹo / bài viết và Ưu đãi.")
    sizes, headline, subline, tag = _validate(item, template, sizes, headline, subline, tag)
    if any(j.status in ("QUEUED", "RUNNING") for j in item.image_jobs):
        raise BusinessError("ALREADY_QUEUED", "Bài này đang chờ Codex vẽ một ảnh rồi, đợi xong hoặc hủy trước.")
    job = ImageJob(template=template, sizes=sizes, headline=headline, subline=subline, tag=tag,
                   show_phone=show_phone, note=" ".join((note or "").split())[:300], status="QUEUED",
                   changed_at=func.now(), created_by=user.full_name)
    item.image_jobs.append(job)
    _event(item, user.full_name, "Nhờ Codex vẽ ảnh nền")
    session.commit()
    return job


def _get(session: Session, user: User, job_id: int) -> tuple[ImageJob, ContentItem]:
    job = session.get(ImageJob, job_id)
    if job is None:
        raise BusinessError("NOT_FOUND", "Không tìm thấy việc vẽ ảnh.", status=404)
    return job, get_item(session, user, job.content_id)


def cancel(session: Session, user: User, job_id: int) -> ContentItem:
    """Hủy việc đang chờ/đang vẽ, hoặc bỏ thông báo lỗi."""
    job, item = _get(session, user, job_id)
    item.image_jobs.remove(job)
    session.delete(job)
    _event(item, user.full_name, "Hủy việc nhờ Codex vẽ ảnh" if job.status != "FAILED" else "Bỏ việc vẽ ảnh bị lỗi")
    session.commit()
    return item


def worker_seen(session: Session) -> datetime | None:
    hb = session.get(WorkerHeartbeat, WORKER)
    return hb.seen_at if hb else None


def worker_note(item: ContentItem) -> str:
    """Nhắc khi bài có việc đang chờ vẽ mà Codex trên Z2 lâu rồi không hỏi việc (cron chưa chạy)."""
    if not any(j.status in ("QUEUED", "RUNNING") for j in item.image_jobs):
        return ""
    session = object_session(item)
    seen = worker_seen(session) if session else None
    if seen is None:
        return "Codex trên Z2 chưa hỏi việc vẽ ảnh lần nào. Kiểm tra cron máy AI trên Z2 (docs/LAM-ANH.md)."
    minutes = int((datetime.now(timezone.utc) - seen).total_seconds() // 60)
    return f"Codex trên Z2 không hỏi việc vẽ ảnh đã {minutes} phút. Kiểm tra cron máy AI trên Z2." if minutes > 10 else ""


def take_jobs(session: Session, limit: int = 2) -> list[dict]:
    """Codex hỏi việc vẽ: ghi nhận còn chạy, nhận tối đa `limit` việc đang chờ (chuyển sang Đang vẽ)."""
    hb = session.get(WorkerHeartbeat, WORKER) or WorkerHeartbeat(name=WORKER)
    hb.seen_at = func.now()
    session.add(hb)
    stuck = datetime.now(timezone.utc) - timedelta(minutes=STUCK_MINUTES)
    session.execute(update(ImageJob).where(ImageJob.status == "RUNNING", ImageJob.changed_at < stuck)
                    .values(status="QUEUED"))
    jobs = session.scalars(select(ImageJob).where(ImageJob.status == "QUEUED")
                           .order_by(ImageJob.changed_at, ImageJob.id).limit(limit)
                           .with_for_update(skip_locked=True)).all()
    out = []
    for job in jobs:
        item = session.get(ContentItem, job.content_id)
        if item.status not in EDITABLE:  # bài đã gửi khách/duyệt trong lúc chờ: không vẽ nữa
            job.status, job.error = "FAILED", "Bài đã gửi duyệt nên không ghép ảnh nữa. Đưa về nháp rồi nhờ vẽ lại."
            continue
        job.status, job.changed_at = "RUNNING", func.now()
        out.append({"id": job.id, "ten": f"{item.client.code} · {item.title}", "lenh": build_prompt(item, job),
                    "so_anh": 1})
    session.commit()
    return out


def _running(session: Session, job_id: int) -> tuple[ImageJob, ContentItem]:
    job = session.get(ImageJob, job_id)
    if job is None or job.status != "RUNNING":
        raise BusinessError("NOT_RUNNING", "Việc vẽ này không còn chờ Codex (đã hủy hoặc đã xong).", status=409)
    return job, session.get(ContentItem, job.content_id)


def submit(session: Session, job_id: int, image_b64: str) -> ContentItem:
    """Codex gửi ảnh nền về: lưu làm ảnh 1 rồi ghép theo mẫu và các cỡ đã chọn, việc xong thì xóa."""
    job, item = _running(session, job_id)
    if item.status not in EDITABLE:
        job.status, job.error = "FAILED", "Bài đã gửi duyệt trong lúc Codex vẽ. Đưa về nháp rồi nhờ vẽ lại."
        session.commit()
        raise BusinessError("LOCKED", job.error, status=409)
    try:
        try:
            data = base64.b64decode(image_b64 or "", validate=True)
        except (binascii.Error, ValueError):
            raise BusinessError("BAD_IMAGE", "ảnh gửi về không đúng dạng base64.")
        photo = save_photo(item.client_id, data, "ảnh Codex vẽ")
    except BusinessError as e:
        job.status, job.error = "FAILED", f"Ảnh Codex gửi về không dùng được: {e.message}"
        session.commit()
        raise BusinessError(e.code, e.message, status=422)
    made = _make(item, "Codex (Z2)", job.template, job.sizes, job.headline, job.subline, job.tag, job.show_phone,
                 photo, "")
    _back_to_draft(item, "Codex (Z2)", f"Vẽ ảnh nền xong, tạo {len(made)} ảnh mẫu {TEMPLATES[job.template][0]}")
    item.image_jobs.remove(job)
    session.delete(job)
    session.commit()
    return item


def fail(session: Session, job_id: int, reason: str) -> None:
    job, item = _running(session, job_id)
    job.status, job.error = "FAILED", (reason or "Codex không vẽ được.")[:500]
    _event(item, "Codex (Z2)", "Không vẽ được ảnh", job.error)
    session.commit()
