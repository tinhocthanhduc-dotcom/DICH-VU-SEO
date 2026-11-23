"""Cổng cho Codex trên Z2 nhận việc vẽ ảnh nền và gửi ảnh về. Dùng chung khóa máy AI (SEO_AI_WORKER_KEY)."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import ai_runs, image_jobs, studio_auto
from .ai_api import claim_of, worker_key
from .db import get_session

router = APIRouter(prefix="/ai/anh", tags=["Codex vẽ ảnh"], dependencies=[Depends(worker_key)])


class Picture(BaseModel):
    anh_base64: str = ""
    svg: str = ""  # việc kiểu "svg" (sơ đồ): Codex gửi chữ SVG, app tự vẽ ra PNG


class Failure(BaseModel):
    ly_do: str = ""


@router.get("/viec")
def take(session: Session = Depends(get_session)):
    return ai_runs.taken(session, "VE_ANH", image_jobs.take_jobs(session), "codex")


@router.post("/viec/{job_id}/anh")
def submit(job_id: int, body: Picture, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    n = ai_runs.submitted(session, "VE_ANH", job_id, lambda: image_jobs.submit(session, job_id, body.anh_base64, body.svg),
                          body.svg or body.anh_base64, claim=claim)
    return {"ok": True, "so_anh": n}


@router.post("/viec/{job_id}/loi")
def fail(job_id: int, body: Failure, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    ai_runs.failed(session, "VE_ANH", job_id, lambda: image_jobs.fail(session, job_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}


# ---------- Việc chữ của Xưởng ảnh: AI soạn chữ / chọn ảnh, AI soát ảnh đã ghép ----------

class Answer(BaseModel):
    tra_loi: str


@router.get("/chu")
def take_text(may: str = "claude", session: Session = Depends(get_session)):
    """may=claude hoặc codex: chỉ nhận việc của khách dùng đúng máy đó. Việc soát ảnh kèm ảnh (base64)."""
    return ai_runs.taken(session, "CHU_ANH", studio_auto.take(session, may), may)


@router.post("/chu/{project_id}/tra-loi")
def submit_text(project_id: int, body: Answer, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    return ai_runs.submitted(session, "CHU_ANH", project_id, lambda: studio_auto.submit(session, project_id, body.tra_loi),
                             body.tra_loi, claim=claim)


@router.post("/chu/{project_id}/loi")
def fail_text(project_id: int, body: Failure, session: Session = Depends(get_session),
    claim: str = Depends(claim_of)):
    ai_runs.failed(session, "CHU_ANH", project_id, lambda: studio_auto.fail(session, project_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}
