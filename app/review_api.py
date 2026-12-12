"""Cổng cho máy AI trên Z2 nhận việc soạn câu trả lời đánh giá Google và gửi bản nháp về (người duyệt sau)."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import ai_runs, review_replies
from .ai_api import claim_of, worker_key
from .db import get_session

router = APIRouter(prefix="/ai/danh-gia", tags=["Đánh giá"], dependencies=[Depends(worker_key)])


class Answer(BaseModel):
    tra_loi: str


class Failure(BaseModel):
    ly_do: str = ""


fb_router = APIRouter(prefix="/ai/facebook", tags=["Facebook"], dependencies=[Depends(worker_key)])


@fb_router.get("/viec")
def fb_take(may: str = "codex", session: Session = Depends(get_session)):
    from . import facebook_comments
    return ai_runs.taken(session, "TRA_LOI_FB", facebook_comments.take(session, may), may)


@fb_router.post("/viec/{comment_id}/tra-loi")
def fb_submit(comment_id: int, body: Answer, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    from . import facebook_comments
    return ai_runs.submitted(session, "TRA_LOI_FB", comment_id,
                             lambda: facebook_comments.submit(session, comment_id, body.tra_loi), body.tra_loi, claim=claim)


@fb_router.post("/viec/{comment_id}/loi")
def fb_fail(comment_id: int, body: Failure, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    from . import facebook_comments
    ai_runs.failed(session, "TRA_LOI_FB", comment_id, lambda: facebook_comments.fail(session, comment_id, body.ly_do),
                   body.ly_do, claim=claim)
    return {"ok": True}


@fb_router.get("/tin-nhan/viec")
def msg_take(may: str = "codex", session: Session = Depends(get_session)):
    from . import facebook_messages
    return ai_runs.taken(session, "TRA_LOI_TIN", facebook_messages.take(session, may), may)


@fb_router.post("/tin-nhan/viec/{message_id}/tra-loi")
def msg_submit(message_id: int, body: Answer, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    from . import facebook_messages
    return ai_runs.submitted(session, "TRA_LOI_TIN", message_id,
                             lambda: facebook_messages.submit(session, message_id, body.tra_loi), body.tra_loi,
                             claim=claim)


@fb_router.post("/tin-nhan/viec/{message_id}/loi")
def msg_fail(message_id: int, body: Failure, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    from . import facebook_messages
    ai_runs.failed(session, "TRA_LOI_TIN", message_id,
                   lambda: facebook_messages.fail(session, message_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}


@router.get("/viec")
def take(may: str = "codex", session: Session = Depends(get_session)):
    return ai_runs.taken(session, "TRA_LOI_DANH_GIA", review_replies.take(session, may), may)


@router.post("/viec/{reply_id}/tra-loi")
def submit(reply_id: int, body: Answer, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    return ai_runs.submitted(session, "TRA_LOI_DANH_GIA", reply_id,
                             lambda: review_replies.submit(session, reply_id, body.tra_loi), body.tra_loi, claim=claim)


@router.post("/viec/{reply_id}/loi")
def fail(reply_id: int, body: Failure, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    ai_runs.failed(session, "TRA_LOI_DANH_GIA", reply_id, lambda: review_replies.fail(session, reply_id, body.ly_do),
                   body.ly_do, claim=claim)
    return {"ok": True}
