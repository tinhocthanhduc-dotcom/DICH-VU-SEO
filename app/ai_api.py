"""Cổng cho máy viết trên Z2 (scripts/may_ai.py, Codex hoặc Claude) hỏi việc viết bài và gửi bài về. Xác thực bằng khóa riêng."""
import hmac

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import ai_runs, content
from .config import get_settings
from .db import get_session
from .errors import BusinessError

router = APIRouter(prefix="/ai", tags=["Codex viết bài"])


def worker_key(authorization: str = Header(default="")) -> None:
    key = get_settings().ai_worker_key
    if not key:
        raise BusinessError("DISABLED", "Chưa bật máy viết bài (thiếu SEO_AI_WORKER_KEY).", status=404)
    given = authorization.removeprefix("Bearer ").strip()
    if not hmac.compare_digest(given.encode(), key.encode()):
        raise BusinessError("UNAUTHENTICATED", "Sai khóa máy viết bài.", status=401)


def claim_of(x_claim: str = Header(default="")) -> str:
    """Mã giữ chỗ máy nhận lúc lấy việc (khóa "claim"), gửi lại ở đầu X-Claim khi trả kết quả / báo lỗi / báo sống."""
    return x_claim.strip()[:64]


class Answer(BaseModel):
    tra_loi: str


class Failure(BaseModel):
    ly_do: str = ""


@router.post("/giu-cho", dependencies=[Depends(worker_key)])
def keep_alive(claim: str = Depends(claim_of), session: Session = Depends(get_session)):
    """Máy báo còn đang làm việc giữ mã claim (mỗi phút): gia hạn giữ chỗ. 409 nghĩa là việc đã mất, máy nên bỏ."""
    until = ai_runs.heartbeat(session, claim)
    return {"ok": True, "den": until.isoformat()}


@router.get("/viec", dependencies=[Depends(worker_key)])
def take_jobs(may: str = "codex", session: Session = Depends(get_session)):
    """may=codex hoặc claude: mỗi máy chỉ nhận bài được giao cho nó."""
    return ai_runs.taken(session, "VIET_BAI", content.ai_take_jobs(session, may), may)


@router.post("/viec/{item_id}/tra-loi", dependencies=[Depends(worker_key)])
def submit(item_id: int, body: Answer, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    item = ai_runs.submitted(session, "VIET_BAI", item_id, lambda: content.ai_submit(session, item_id, body.tra_loi),
                             body.tra_loi, claim=claim)
    return {"ok": True, "status": item.status}


@router.post("/viec/{item_id}/loi", dependencies=[Depends(worker_key)])
def fail(item_id: int, body: Failure, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    ai_runs.failed(session, "VIET_BAI", item_id, lambda: content.ai_fail(session, item_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}


# ---------- Soát chéo bài web (Đội AI đợt 2) ----------

@router.get("/soat/viec", dependencies=[Depends(worker_key)])
def take_checks(may: str = "codex", session: Session = Depends(get_session)):
    from . import cross_check
    return ai_runs.taken(session, "SOAT_CHEO", cross_check.take(session, may), may)


@router.post("/soat/viec/{item_id}/tra-loi", dependencies=[Depends(worker_key)])
def submit_check(item_id: int, body: Answer, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    from . import cross_check
    return ai_runs.submitted(session, "SOAT_CHEO", item_id, lambda: cross_check.submit(session, item_id, body.tra_loi),
                             body.tra_loi, claim=claim)


@router.post("/soat/viec/{item_id}/loi", dependencies=[Depends(worker_key)])
def fail_check(item_id: int, body: Failure, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    from . import cross_check
    ai_runs.failed(session, "SOAT_CHEO", item_id, lambda: cross_check.fail(session, item_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}


# ---------- Giám đốc AI soạn kế hoạch chiến dịch (Growth OS Đợt 3) ----------

@router.get("/chien-dich/viec", dependencies=[Depends(worker_key)])
def take_plans(may: str = "codex", session: Session = Depends(get_session)):
    from . import campaign_ai
    return ai_runs.taken(session, "KE_HOACH_CD", campaign_ai.take(session, may), may)


@router.post("/chien-dich/viec/{campaign_id}/tra-loi", dependencies=[Depends(worker_key)])
def submit_plan(campaign_id: int, body: Answer, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    from . import campaign_ai
    return ai_runs.submitted(session, "KE_HOACH_CD", campaign_id,
                             lambda: campaign_ai.submit(session, campaign_id, body.tra_loi), body.tra_loi, claim=claim)


@router.post("/chien-dich/viec/{campaign_id}/loi", dependencies=[Depends(worker_key)])
def fail_plan(campaign_id: int, body: Failure, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    from . import campaign_ai
    ai_runs.failed(session, "KE_HOACH_CD", campaign_id, lambda: campaign_ai.fail(session, campaign_id, body.ly_do),
                   body.ly_do, claim=claim)
    return {"ok": True}


# ---------- Soạn landing page chiến dịch ----------

@router.get("/landing/viec", dependencies=[Depends(worker_key)])
def take_landings(may: str = "codex", session: Session = Depends(get_session)):
    from . import campaign_landing
    return ai_runs.taken(session, "LANDING_CD", campaign_landing.take(session, may), may)


@router.post("/landing/viec/{campaign_id}/tra-loi", dependencies=[Depends(worker_key)])
def submit_landing(campaign_id: int, body: Answer, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    from . import campaign_landing
    return ai_runs.submitted(session, "LANDING_CD", campaign_id,
                             lambda: campaign_landing.submit(session, campaign_id, body.tra_loi), body.tra_loi, claim=claim)


@router.post("/landing/viec/{campaign_id}/loi", dependencies=[Depends(worker_key)])
def fail_landing(campaign_id: int, body: Failure, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    from . import campaign_landing
    ai_runs.failed(session, "LANDING_CD", campaign_id,
                   lambda: campaign_landing.fail(session, campaign_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}


# ---------- Trợ lý phân tích: lời nhận xét tuần / cuối kỳ chiến dịch ----------

def _nx(kind: str):
    from . import analyst_ai
    return {"NHAN_XET_TUAN": (analyst_ai.take_week, analyst_ai.submit_week, analyst_ai.fail_week),
            "NHAN_XET_CD": (analyst_ai.take_campaign, analyst_ai.submit_campaign, analyst_ai.fail_campaign)}[kind]


_NX_PATHS = {"tuan": "NHAN_XET_TUAN", "chien-dich": "NHAN_XET_CD"}


@router.get("/nhan-xet/{loai}/viec", dependencies=[Depends(worker_key)])
def take_comments(loai: str, may: str = "codex", session: Session = Depends(get_session)):
    kind = _NX_PATHS.get(loai)
    if kind is None:
        raise BusinessError("NOT_FOUND", "Không có loại nhận xét này.", status=404)
    return ai_runs.taken(session, kind, _nx(kind)[0](session, may), may)


@router.post("/nhan-xet/{loai}/viec/{ref_id}/tra-loi", dependencies=[Depends(worker_key)])
def submit_comment(loai: str, ref_id: int, body: Answer, session: Session = Depends(get_session),
                   claim: str = Depends(claim_of)):
    kind = _NX_PATHS.get(loai)
    if kind is None:
        raise BusinessError("NOT_FOUND", "Không có loại nhận xét này.", status=404)
    return ai_runs.submitted(session, kind, ref_id, lambda: _nx(kind)[1](session, ref_id, body.tra_loi), body.tra_loi,
                             claim=claim)


@router.post("/nhan-xet/{loai}/viec/{ref_id}/loi", dependencies=[Depends(worker_key)])
def fail_comment(loai: str, ref_id: int, body: Failure, session: Session = Depends(get_session),
                 claim: str = Depends(claim_of)):
    kind = _NX_PATHS.get(loai)
    if kind is None:
        raise BusinessError("NOT_FOUND", "Không có loại nhận xét này.", status=404)
    ai_runs.failed(session, kind, ref_id, lambda: _nx(kind)[2](session, ref_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}
