"""Cổng cho máy AI trên Z2 nhận việc viết alt ảnh (kèm ảnh) và gửi alt về; app ghi thẳng lên web khách."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import ai_runs, alt_seo
from .ai_api import claim_of, worker_key
from .db import get_session

router = APIRouter(prefix="/ai/alt", tags=["Alt ảnh"], dependencies=[Depends(worker_key)])


class Answer(BaseModel):
    tra_loi: str


class Failure(BaseModel):
    ly_do: str = ""


@router.get("/viec")
def take(may: str = "claude", session: Session = Depends(get_session)):
    return ai_runs.taken(session, "ALT", alt_seo.take(session, may), may)


@router.post("/viec/{row_id}/tra-loi")
def submit(row_id: int, body: Answer, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    return ai_runs.submitted(session, "ALT", row_id, lambda: alt_seo.submit(session, row_id, body.tra_loi), body.tra_loi, claim=claim)


@router.post("/viec/{row_id}/loi")
def fail(row_id: int, body: Failure, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    ai_runs.failed(session, "ALT", row_id, lambda: alt_seo.fail(session, row_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}
