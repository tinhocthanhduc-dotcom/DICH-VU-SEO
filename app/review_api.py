"""Cổng cho máy AI trên Z2 nhận việc soạn câu trả lời đánh giá Google và gửi bản nháp về (người duyệt sau)."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import review_replies
from .ai_api import worker_key
from .db import get_session

router = APIRouter(prefix="/ai/danh-gia", tags=["Đánh giá"], dependencies=[Depends(worker_key)])


class Answer(BaseModel):
    tra_loi: str


class Failure(BaseModel):
    ly_do: str = ""


@router.get("/viec")
def take(may: str = "codex", session: Session = Depends(get_session)):
    return review_replies.take(session, may)


@router.post("/viec/{reply_id}/tra-loi")
def submit(reply_id: int, body: Answer, session: Session = Depends(get_session)):
    return review_replies.submit(session, reply_id, body.tra_loi)


@router.post("/viec/{reply_id}/loi")
def fail(reply_id: int, body: Failure, session: Session = Depends(get_session)):
    review_replies.fail(session, reply_id, body.ly_do)
    return {"ok": True}
