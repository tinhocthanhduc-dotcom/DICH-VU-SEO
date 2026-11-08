"""Cổng cho máy AI trên Z2 nhận việc viết alt ảnh (kèm ảnh) và gửi alt về; app ghi thẳng lên web khách."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import alt_seo
from .ai_api import worker_key
from .db import get_session

router = APIRouter(prefix="/ai/alt", tags=["Alt ảnh"], dependencies=[Depends(worker_key)])


class Answer(BaseModel):
    tra_loi: str


class Failure(BaseModel):
    ly_do: str = ""


@router.get("/viec")
def take(may: str = "claude", session: Session = Depends(get_session)):
    return alt_seo.take(session, may)


@router.post("/viec/{row_id}/tra-loi")
def submit(row_id: int, body: Answer, session: Session = Depends(get_session)):
    return alt_seo.submit(session, row_id, body.tra_loi)


@router.post("/viec/{row_id}/loi")
def fail(row_id: int, body: Failure, session: Session = Depends(get_session)):
    alt_seo.fail(session, row_id, body.ly_do)
    return {"ok": True}
