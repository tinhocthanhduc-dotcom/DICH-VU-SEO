"""Cổng cho máy AI trên Z2 nhận việc xem cặp bài trùng chủ đề (Gộp / Tách hướng / Bỏ qua) và gửi kết quả về."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import ai_runs, dup_fix
from .ai_api import claim_of, worker_key
from .db import get_session

router = APIRouter(prefix="/ai/bai-trung", tags=["Bài trùng"], dependencies=[Depends(worker_key)])
KIND = dup_fix.KIND


class Answer(BaseModel):
    tra_loi: str


class Failure(BaseModel):
    ly_do: str = ""


@router.get("/viec")
def take(may: str = "claude", session: Session = Depends(get_session)):
    return ai_runs.taken(session, KIND, dup_fix.take(session, may), may)


@router.post("/viec/{row_id}/tra-loi")
def submit(row_id: int, body: Answer, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    return ai_runs.submitted(session, KIND, row_id, lambda: dup_fix.submit(session, row_id, body.tra_loi), body.tra_loi,
                             claim=claim)


@router.post("/viec/{row_id}/loi")
def fail(row_id: int, body: Failure, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    ai_runs.failed(session, KIND, row_id, lambda: dup_fix.fail(session, row_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}
