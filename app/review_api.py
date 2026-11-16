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
