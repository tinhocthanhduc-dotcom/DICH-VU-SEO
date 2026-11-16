"""Growth OS Đợt 2 (D2-7): nhật ký lượt chạy AI.

Mỗi lần máy AI trên Z2 nhận một việc (viết bài, soát chéo, alt ảnh, vẽ ảnh, soạn chữ ảnh, trả lời đánh giá) ghi một dòng:
loại việc, máy (codex/claude), thời gian, xong hay lỗi. Không lưu nội dung lệnh, chỉ mã băm + độ dài, nên không có số
điện thoại hay dữ liệu khách trong bảng này. Chưa giữ chỗ ngân sách, chưa tính token (gói đăng nhập CLI không trả số này).

Ghi nhật ký không bao giờ được làm hỏng việc chính: mọi lỗi ở đây chỉ bỏ qua.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from .models import AiRun, ContentItem, ImageAlt, ImageJob, MediaProject, ReviewReply

log = logging.getLogger(__name__)

KINDS = {"VIET_BAI": "Viết bài", "SOAT_CHEO": "Soát chéo", "ALT": "Alt ảnh", "VE_ANH": "Vẽ ảnh nền",
         "CHU_ANH": "Soạn chữ ảnh", "TRA_LOI_DANH_GIA": "Trả lời đánh giá", "KE_HOACH_CD": "Soạn kế hoạch chiến dịch"}
PROMPT_VERSION = "v1"  # lệnh đang viết trong code; đổi lệnh thì tăng để so sánh lượt trước/sau


def _client_of(session: Session, kind: str, ref_id: int) -> int | None:
    if kind in ("VIET_BAI", "SOAT_CHEO"):
        return session.scalar(select(ContentItem.client_id).where(ContentItem.id == ref_id))
    if kind == "ALT":
        return session.scalar(select(ImageAlt.client_id).where(ImageAlt.id == ref_id))
    if kind == "CHU_ANH":
        return session.scalar(select(MediaProject.client_id).where(MediaProject.id == ref_id))
    if kind == "TRA_LOI_DANH_GIA":
        return session.scalar(select(ReviewReply.client_id).where(ReviewReply.id == ref_id))
    if kind == "KE_HOACH_CD":
        from .models import Campaign
        return session.scalar(select(Campaign.client_id).where(Campaign.id == ref_id))
    if kind == "VE_ANH":
        job = session.get(ImageJob, ref_id)
        if job is None:
            return None
        if job.content_id:
            return session.scalar(select(ContentItem.client_id).where(ContentItem.id == job.content_id))
        return session.scalar(select(MediaProject.client_id).where(MediaProject.id == job.project_id))
    return None


def taken(session: Session, kind: str, jobs: list[dict], writer: str = "") -> list[dict]:
    """Gọi ngay sau khi máy nhận việc. Trả lại đúng danh sách việc (để viết gọn ở cổng API)."""
    try:
        now = datetime.now(timezone.utc)
        for job in jobs or []:
            ref = int(job["id"])
            # Lượt trước của cùng việc còn treo (máy chết, nhận lại): ghi là lỗi để không đếm hai lượt chạy song song.
            session.execute(update(AiRun).where(AiRun.kind == kind, AiRun.ref_id == ref, AiRun.status == "RUNNING")
                            .values(status="FAILED", error="Máy nhận lại việc (lượt trước không trả kết quả)",
                                    finished_at=now))
            text = json.dumps({k: v for k, v in job.items() if k not in ("id", "ten")}, ensure_ascii=False,
                              sort_keys=True, default=str)
            session.add(AiRun(client_id=_client_of(session, kind, ref), kind=kind, ref_id=ref,
                              writer=(writer or "")[:20], prompt_version=PROMPT_VERSION,
                              input_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(), input_chars=len(text)))
        session.commit()
    except Exception:  # noqa: BLE001 - nhật ký không được làm hỏng việc chính
        log.exception("ai_runs.taken")
        session.rollback()
    return jobs


def finished(session: Session, kind: str, ref_id: int, ok: bool, output: str = "", error: str = "") -> None:
    """Gọi khi máy trả kết quả (ok) hoặc báo lỗi / kết quả bị từ chối (not ok)."""
    try:
        run = session.scalar(select(AiRun).where(AiRun.kind == kind, AiRun.ref_id == ref_id, AiRun.status == "RUNNING")
                             .order_by(AiRun.id.desc()).limit(1))
        if run is None:
            return
        now = datetime.now(timezone.utc)
        run.status = "DONE" if ok else "FAILED"
        run.finished_at = now
        run.ms = int((now - run.created_at).total_seconds() * 1000)
        run.output_chars = len(output or "")
        run.error = (error or "")[:2000]
        session.commit()
    except Exception:  # noqa: BLE001
        log.exception("ai_runs.finished")
        session.rollback()


def summary(session: Session, days: int = 30, now: datetime | None = None) -> list[dict]:
    """Theo loại việc: số lượt, lỗi, thời gian trung vị (cho biên bản hiện trạng / báo cáo chi phí AI)."""
    now = now or datetime.now(timezone.utc)
    rows = session.execute(select(AiRun.kind, AiRun.writer, AiRun.status, AiRun.ms)
                           .where(AiRun.created_at >= now - timedelta(days=days))).all()
    out: dict[tuple[str, str], dict] = {}
    for kind, writer, status, ms in rows:
        d = out.setdefault((kind, writer), {"kind": kind, "label": KINDS.get(kind, kind), "writer": writer,
                                            "runs": 0, "failed": 0, "running": 0, "ms": []})
        d["runs"] += 1
        d["failed"] += status == "FAILED"
        d["running"] += status == "RUNNING"
        if status == "DONE" and ms is not None:
            d["ms"].append(ms)
    for d in out.values():
        ms = sorted(d.pop("ms"))
        d["median_min"] = round(ms[len(ms) // 2] / 60000, 1) if ms else None
    return sorted(out.values(), key=lambda d: (d["kind"], d["writer"]))


def count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(AiRun)) or 0


def submitted(session: Session, kind: str, ref_id: int, call, output: str = ""):
    """Chạy việc nhận kết quả của máy, ghi lượt XONG; kết quả bị từ chối (lỗi) thì bỏ thay đổi dở, ghi LỖI, báo tiếp."""
    try:
        result = call()
    except Exception as e:
        session.rollback()
        finished(session, kind, ref_id, False, error=getattr(e, "message", "") or str(e))
        raise
    finished(session, kind, ref_id, True, output=output)
    return result


def failed(session: Session, kind: str, ref_id: int, call, reason: str = ""):
    result = call()
    finished(session, kind, ref_id, False, error=reason or "Máy báo lỗi")
    return result
