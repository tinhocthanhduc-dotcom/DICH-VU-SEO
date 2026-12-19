"""Growth OS Đợt 2 (D2-7): nhật ký lượt chạy AI. Đợt 4 (D4-1): giữ chỗ (lease) + phân loại lỗi.

Mỗi lần máy AI trên Z2 nhận một việc (viết bài, soát chéo, alt ảnh, vẽ ảnh, soạn chữ ảnh, trả lời đánh giá) ghi một dòng:
loại việc, máy (codex/claude), thời gian, xong hay lỗi. Không lưu nội dung lệnh, chỉ mã băm + độ dài, nên không có số
điện thoại hay dữ liệu khách trong bảng này. Chưa giữ chỗ ngân sách, chưa tính token (gói đăng nhập CLI không trả số này).

Giữ chỗ (SAD 7.2): mỗi việc máy nhận có một `claim` (claim_token) và hạn giữ chỗ `lease_until`. Máy báo sống
(`heartbeat`) để gia hạn trong lúc chạy lâu; trả kết quả kèm claim. Claim không còn khớp lượt đang chạy (máy chết rồi
việc đã giao lại máy khác, hoặc hết hạn giữ chỗ) thì kết quả bị từ chối 409 và bỏ, không ghi đè kết quả của lượt mới.
Máy cũ không gửi claim vẫn được nhận như trước.

Phân loại lỗi (SAD 7.5): mỗi lượt lỗi có `error_class`; lỗi cần người (đăng nhập hết hạn, hết lượt gói, lỗi code) ghi
một tin vào hộp thư ra (app/outbox.py) cùng giao dịch, mỗi loại mỗi máy tối đa một tin một ngày.

Ghi nhật ký không bao giờ được làm hỏng việc chính: mọi lỗi ở đây chỉ bỏ qua (trừ từ chối claim, cố ý).
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from . import ai_gate
from .errors import BusinessError
from .models import AiRun, ContentItem, ImageAlt, ImageJob, MediaProject, ReviewReply

log = logging.getLogger(__name__)

KINDS = {"VIET_BAI": "Viết bài", "SOAT_CHEO": "Soát chéo", "ALT": "Alt ảnh", "VE_ANH": "Vẽ ảnh nền",
         "CHU_ANH": "Soạn chữ ảnh", "TRA_LOI_DANH_GIA": "Trả lời đánh giá", "KE_HOACH_CD": "Soạn kế hoạch chiến dịch",
         "LANDING_CD": "Soạn landing page", "NHAN_XET_TUAN": "Nhận xét tuần", "NHAN_XET_CD": "Nhận xét cuối kỳ",
         "TRA_LOI_FB": "Trả lời bình luận Facebook", "TRA_LOI_TIN": "Trả lời tin nhắn Messenger", "PHAN_LOAI_TRUNG": "Xem cặp bài trùng",
         "GAN_THE": "Gắn thẻ ảnh/video chụp thật", "VIDEO_NGAN": "Soạn chữ video ngắn",
         "DUNG_VIDEO": "Dựng video theo kịch bản (Codex)"}
PROMPT_VERSION = "v1"  # lệnh đang viết trong code; đổi lệnh thì tăng để so sánh lượt trước/sau
SCHEMA_VERSION = "v1"  # mẫu kết quả máy phải trả; đổi mẫu thì tăng
LEASE_MINUTES = 10  # máy báo sống mỗi phút; quá 10 phút không báo coi như máy chết

ERROR_CLASSES = {
    "TAM_THOI": "Lỗi tạm thời (mạng, quá giờ, máy bận)",
    "HET_LUOT": "Hết lượt gói / bị giới hạn",
    "CAN_NGUOI": "Cần người (đăng nhập hết hạn, sai quyền)",
    "KET_QUA_SAI": "Kết quả bị app từ chối",
    "MAT_GIU_CHO": "Mất giữ chỗ (máy không báo sống)",
    "NHAN_LAI": "Việc đã giao lại cho lượt khác",
    "LOI_CODE": "Lỗi code (ngoài dự kiến)",
    "MAY_LOI": "Máy báo lỗi khác",
}
RETRYABLE = {"TAM_THOI", "MAT_GIU_CHO", "NHAN_LAI"}
ALERT = {"HET_LUOT", "CAN_NGUOI", "LOI_CODE"}  # báo Zalo qua hộp thư ra
_RULES = (
    ("HET_LUOT", ("usage limit", "rate limit", "rate_limit", "429", "quota", "hết lượt", "limit reached",
                  "too many requests", "out of credits", "credit balance")),
    ("CAN_NGUOI", ("401", "403", "unauthorized", "forbidden", "not logged in", "log in", "login", "đăng nhập",
                   "authentication", "invalid api key", "không thấy lệnh")),
    ("TAM_THOI", ("timeout", "timed out", "chạy quá", "connection", "kết nối", "network", "mạng", "500", "502", "503",
                  "504", "overloaded", "temporarily", "try again", "bận")),
)


def classify(reason: str) -> str:
    """Xếp lời báo lỗi của máy vào một loại (SAD 7.5). Không khớp quy tắc nào thì MAY_LOI."""
    text = (reason or "").lower()
    for cls, keys in _RULES:
        if any(k in text for k in keys):
            return cls
    return "MAY_LOI"


def _client_of(session: Session, kind: str, ref_id: int) -> int | None:
    if kind in ("VIET_BAI", "SOAT_CHEO"):
        return session.scalar(select(ContentItem.client_id).where(ContentItem.id == ref_id))
    if kind == "ALT":
        return session.scalar(select(ImageAlt.client_id).where(ImageAlt.id == ref_id))
    if kind == "CHU_ANH":
        return session.scalar(select(MediaProject.client_id).where(MediaProject.id == ref_id))
    if kind == "TRA_LOI_DANH_GIA":
        return session.scalar(select(ReviewReply.client_id).where(ReviewReply.id == ref_id))
    if kind == "NHAN_XET_TUAN":
        return ref_id
    if kind == "GAN_THE":
        from .models import MediaAsset
        return session.scalar(select(MediaAsset.client_id).where(MediaAsset.id == ref_id))
    if kind in ("VIDEO_NGAN", "DUNG_VIDEO"):
        from .models import ShortVideo
        return session.scalar(select(ShortVideo.client_id).where(ShortVideo.id == ref_id))
    if kind == "PHAN_LOAI_TRUNG":
        from .models import DupFix
        return session.scalar(select(DupFix.client_id).where(DupFix.id == ref_id))
    if kind == "TRA_LOI_TIN":
        from .models import FacebookMessage
        return session.scalar(select(FacebookMessage.client_id).where(FacebookMessage.id == ref_id))
    if kind == "TRA_LOI_FB":
        from .models import FacebookComment
        return session.scalar(select(FacebookComment.client_id).where(FacebookComment.id == ref_id))
    if kind in ("KE_HOACH_CD", "LANDING_CD", "NHAN_XET_CD"):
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


def taken(session: Session, kind: str, jobs: list[dict], writer: str = "", provider: str = "CLI",
          credential_of=None) -> list[dict]:
    """Gọi ngay sau khi máy nhận việc: ghi lượt chạy, cấp claim cho từng việc (thêm khóa "claim" vào việc trả máy).

    Máy gọi API (BYOK) truyền provider="API" và `credential_of(client_id) -> (credential_id, model)`: lượt ghi khóa nào,
    model nào (mã khóa, không phải khóa)."""
    try:
        now = datetime.now(timezone.utc)
        expire(session, now)
        for job in jobs or []:
            ref = int(job["id"])
            # Lượt trước của cùng việc còn treo (máy chết, nhận lại): ghi là lỗi để không đếm hai lượt chạy song song;
            # claim cũ hết hiệu lực nên kết quả trễ của máy kia sẽ bị từ chối.
            gone = session.scalars(update(AiRun).where(AiRun.kind == kind, AiRun.ref_id == ref, AiRun.status == "RUNNING")
                                   .values(status="FAILED", error="Máy nhận lại việc (lượt trước không trả kết quả)",
                                           error_class="NHAN_LAI", finished_at=now).returning(AiRun.id)).all()
            ai_gate.release(session, list(gone))
            before = session.scalar(select(func.count()).select_from(AiRun)
                                    .where(AiRun.kind == kind, AiRun.ref_id == ref)) or 0
            text = json.dumps({k: v for k, v in job.items() if k not in ("id", "ten", "claim")}, ensure_ascii=False,
                              sort_keys=True, default=str)
            token = secrets.token_hex(16)
            client_id = _client_of(session, kind, ref)
            input_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
            cred_id, model = credential_of(client_id) if credential_of else (None, writer)
            run = AiRun(client_id=client_id, kind=kind, ref_id=ref, writer=(writer or "")[:20], provider=provider,
                        credential_id=cred_id,
                        prompt_version=PROMPT_VERSION, input_hash=input_hash, input_chars=len(text),
                        cache_key=cache_key(client_id, kind, provider, model, input_hash),
                        claim_token=token, lease_until=now + timedelta(minutes=LEASE_MINUTES), heartbeat_at=now,
                        attempt=before + 1)
            session.add(run)
            session.flush()
            ai_gate.link(session, kind, ref, run.id, client_id)
            job["claim"] = token
        session.commit()
    except Exception:  # noqa: BLE001 - nhật ký không được làm hỏng việc chính
        log.exception("ai_runs.taken")
        session.rollback()
        for job in jobs or []:
            job.pop("claim", None)
    return jobs


def cache_key(client_id: int | None, kind: str, provider: str, model: str, input_hash: str) -> str:
    """Khóa cache đầy đủ (SAD 6.5): khách, loại việc, phiên bản lệnh + mẫu kết quả, nhà cung cấp + model, đầu vào.

    Hồ sơ thương hiệu, hồ sơ sản phẩm, dữ liệu sản phẩm đều nằm trong nội dung lệnh nên đổi bất kỳ cái nào là đổi
    `input_hash`. Hiện chỉ ghi lại (gói CLI không tốn tiền theo lượt); dùng cache khi có máy gọi API."""
    raw = "|".join([str(client_id or 0), kind, PROMPT_VERSION, SCHEMA_VERSION, provider, model or "", input_hash])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def expire(session: Session, now: datetime | None = None) -> int:
    """Lượt quá hạn giữ chỗ mà máy không báo sống: ghi lỗi MAT_GIU_CHO (không commit). Việc gốc tự về hàng chờ theo
    hạn treo của từng loại việc; kết quả trễ của lượt này sẽ bị từ chối."""
    now = now or datetime.now(timezone.utc)
    gone = session.scalars(update(AiRun).where(AiRun.status == "RUNNING", AiRun.lease_until.isnot(None),
                                               AiRun.lease_until < now)
                           .values(status="FAILED", error_class="MAT_GIU_CHO", finished_at=now,
                                   error="Hết hạn giữ chỗ: máy không báo sống").returning(AiRun.id)).all()
    ai_gate.release(session, list(gone))
    ai_gate.sweep(session, now)
    return len(gone)


def _lost(message: str) -> BusinessError:
    return BusinessError("LEASE_LOST", message, status=409)


def check_claim(session: Session, kind: str, ref_id: int, claim: str) -> AiRun | None:
    """Kiểm claim trước khi nhận kết quả. Không có claim (máy bản cũ): cho qua. Sai/hết hạn: 409, kết quả bỏ."""
    if not claim:
        return None
    run = session.scalar(select(AiRun).where(AiRun.claim_token == claim))
    if run is None or run.kind != kind or run.ref_id != ref_id:
        raise _lost("Mã giữ chỗ không đúng việc này.")
    if run.status != "RUNNING":
        raise _lost("Việc đã giao cho lượt khác hoặc đã hết hạn giữ chỗ; kết quả này bị bỏ.")
    now = datetime.now(timezone.utc)
    if run.lease_until is not None and run.lease_until < now:
        expire(session, now)
        session.commit()
        raise _lost("Hết hạn giữ chỗ (máy không báo sống); kết quả này bị bỏ.")
    return run


def heartbeat(session: Session, claim: str) -> datetime:
    """Máy báo còn đang làm: gia hạn giữ chỗ. Claim không còn hiệu lực thì 409 để máy bỏ việc."""
    run = session.scalar(select(AiRun).where(AiRun.claim_token == claim)) if claim else None
    if run is None:
        raise _lost("Không có lượt nào giữ mã này.")
    check_claim(session, run.kind, run.ref_id, claim)
    now = datetime.now(timezone.utc)
    run.heartbeat_at, run.lease_until = now, now + timedelta(minutes=LEASE_MINUTES)
    session.commit()
    return run.lease_until


def finished(session: Session, kind: str, ref_id: int, ok: bool, output: str = "", error: str = "",
             claim: str = "", error_class: str = "") -> None:
    """Gọi khi máy trả kết quả (ok) hoặc báo lỗi / kết quả bị từ chối (not ok)."""
    try:
        q = select(AiRun).where(AiRun.kind == kind, AiRun.ref_id == ref_id, AiRun.status == "RUNNING")
        if claim:
            q = q.where(AiRun.claim_token == claim)
        run = session.scalar(q.order_by(AiRun.id.desc()).limit(1))
        if run is None:
            return
        now = datetime.now(timezone.utc)
        run.status = "DONE" if ok else "FAILED"
        run.finished_at = now
        run.ms = int((now - run.created_at).total_seconds() * 1000)
        run.output_chars = len(output or "")
        run.error = (error or "")[:2000]
        ai_gate.settle(session, run.id, run.cost_vnd or 0)  # máy đã chạy (xong hay lỗi): tính lượt, trả phần giữ dư
        if not ok:
            run.error_class = error_class or classify(error)
            if run.error_class in ALERT:
                from . import outbox
                outbox.add(session, "AI_LOI", {"may": run.writer, "viec": KINDS.get(kind, kind),
                                               "loai": ERROR_CLASSES[run.error_class], "loi": run.error[:200]},
                           client_id=run.client_id,
                           dedupe_key=f"ai_loi:{run.error_class}:{run.writer}:{now:%Y-%m-%d}")
        session.commit()  # lượt chạy và tin báo lưu cùng một giao dịch
    except Exception:  # noqa: BLE001
        log.exception("ai_runs.finished")
        session.rollback()


def summary(session: Session, days: int = 30, now: datetime | None = None) -> list[dict]:
    """Theo loại việc: số lượt, lỗi, thời gian trung vị (cho biên bản hiện trạng / báo cáo chi phí AI)."""
    now = now or datetime.now(timezone.utc)
    rows = session.execute(select(AiRun.kind, AiRun.writer, AiRun.status, AiRun.ms, AiRun.error_class)
                           .where(AiRun.created_at >= now - timedelta(days=days))).all()
    out: dict[tuple[str, str], dict] = {}
    for kind, writer, status, ms, error_class in rows:
        d = out.setdefault((kind, writer), {"kind": kind, "label": KINDS.get(kind, kind), "writer": writer,
                                            "runs": 0, "failed": 0, "running": 0, "ms": [], "classes": {}})
        d["runs"] += 1
        d["failed"] += status == "FAILED"
        if status == "FAILED":
            cls = error_class or "MAY_LOI"
            d["classes"][cls] = d["classes"].get(cls, 0) + 1
        d["running"] += status == "RUNNING"
        if status == "DONE" and ms is not None:
            d["ms"].append(ms)
    for d in out.values():
        ms = sorted(d.pop("ms"))
        d["median_min"] = round(ms[len(ms) // 2] / 60000, 1) if ms else None
    return sorted(out.values(), key=lambda d: (d["kind"], d["writer"]))


def count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(AiRun)) or 0


def submitted(session: Session, kind: str, ref_id: int, call, output: str = "", claim: str = ""):
    """Chạy việc nhận kết quả của máy, ghi lượt XONG; kết quả bị từ chối (lỗi) thì bỏ thay đổi dở, ghi LỖI, báo tiếp.

    Có claim: kiểm giữ chỗ trước, mất giữ chỗ thì 409 và không đụng tới việc gốc."""
    check_claim(session, kind, ref_id, claim)
    try:
        result = call()
    except BusinessError as e:
        session.rollback()
        finished(session, kind, ref_id, False, error=e.message, claim=claim, error_class="KET_QUA_SAI")
        raise
    except Exception as e:
        session.rollback()
        finished(session, kind, ref_id, False, error=str(e) or type(e).__name__, claim=claim, error_class="LOI_CODE")
        raise
    finished(session, kind, ref_id, True, output=output, claim=claim)
    return result


def failed(session: Session, kind: str, ref_id: int, call, reason: str = "", claim: str = "", error_class: str = ""):
    check_claim(session, kind, ref_id, claim)
    result = call()
    finished(session, kind, ref_id, False, error=reason or "Máy báo lỗi", claim=claim, error_class=error_class)
    return result
