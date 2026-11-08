"""Cổng cho Codex trên Z2 nhận việc vẽ ảnh nền và gửi ảnh về. Dùng chung khóa máy AI (SEO_AI_WORKER_KEY)."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import image_jobs, studio_auto
from .ai_api import worker_key
from .db import get_session

router = APIRouter(prefix="/ai/anh", tags=["Codex vẽ ảnh"], dependencies=[Depends(worker_key)])


class Picture(BaseModel):
    anh_base64: str


class Failure(BaseModel):
    ly_do: str = ""


@router.get("/viec")
def take(session: Session = Depends(get_session)):
    return image_jobs.take_jobs(session)


@router.post("/viec/{job_id}/anh")
def submit(job_id: int, body: Picture, session: Session = Depends(get_session)):
    return {"ok": True, "so_anh": image_jobs.submit(session, job_id, body.anh_base64)}


@router.post("/viec/{job_id}/loi")
def fail(job_id: int, body: Failure, session: Session = Depends(get_session)):
    image_jobs.fail(session, job_id, body.ly_do)
    return {"ok": True}


# ---------- Việc chữ của Xưởng ảnh: AI soạn chữ / chọn ảnh, AI soát ảnh đã ghép ----------

class Answer(BaseModel):
    tra_loi: str


@router.get("/chu")
def take_text(may: str = "claude", session: Session = Depends(get_session)):
    """may=claude hoặc codex: chỉ nhận việc của khách dùng đúng máy đó. Việc soát ảnh kèm ảnh (base64)."""
    return studio_auto.take(session, may)


@router.post("/chu/{project_id}/tra-loi")
def submit_text(project_id: int, body: Answer, session: Session = Depends(get_session)):
    return studio_auto.submit(session, project_id, body.tra_loi)


@router.post("/chu/{project_id}/loi")
def fail_text(project_id: int, body: Failure, session: Session = Depends(get_session)):
    studio_auto.fail(session, project_id, body.ly_do)
    return {"ok": True}
