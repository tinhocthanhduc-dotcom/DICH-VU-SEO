"""Cổng cho máy AI trên Z2 nhận việc gắn thẻ ảnh / video chụp thật trong Thư viện (kèm ảnh) và gửi kết quả về."""
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import ai_runs, media_tagging, short_video, video_codex
from .ai_api import claim_of, worker_key
from .db import get_session
from .errors import BusinessError

router = APIRouter(prefix="/ai/tu-lieu", tags=["Gắn thẻ tư liệu"], dependencies=[Depends(worker_key)])
KIND = media_tagging.KIND


class Answer(BaseModel):
    tra_loi: str


class Failure(BaseModel):
    ly_do: str = ""


@router.get("/viec")
def take(may: str = "claude", session: Session = Depends(get_session)):
    return ai_runs.taken(session, KIND, media_tagging.take(session, may), may)


@router.post("/viec/{row_id}/tra-loi")
def submit(row_id: int, body: Answer, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    return ai_runs.submitted(session, KIND, row_id, lambda: media_tagging.submit(session, row_id, body.tra_loi), body.tra_loi,
                             claim=claim)


@router.post("/viec/{row_id}/loi")
def fail(row_id: int, body: Failure, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    ai_runs.failed(session, KIND, row_id, lambda: media_tagging.fail(session, row_id, body.ly_do), body.ly_do, claim=claim)
    return {"ok": True}


video_router = APIRouter(prefix="/ai/video-ngan", tags=["Chữ video ngắn"], dependencies=[Depends(worker_key)])


@video_router.get("/viec")
def video_take(may: str = "claude", session: Session = Depends(get_session)):
    return ai_runs.taken(session, short_video.KIND, short_video.take(session, may), may)


@video_router.post("/viec/{row_id}/tra-loi")
def video_submit(row_id: int, body: Answer, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    return ai_runs.submitted(session, short_video.KIND, row_id,
                             lambda: short_video.submit(session, row_id, body.tra_loi), body.tra_loi, claim=claim)


@video_router.post("/viec/{row_id}/loi")
def video_fail(row_id: int, body: Failure, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    ai_runs.failed(session, short_video.KIND, row_id, lambda: short_video.fail(session, row_id, body.ly_do), body.ly_do,
                   claim=claim)
    return {"ok": True}


# ---------- Xưởng dựng video bằng Codex trên Z2 (19/12/2026, app/video_codex.py) ----------
dung_router = APIRouter(prefix="/ai/video-dung", tags=["Dựng video bằng Codex"], dependencies=[Depends(worker_key)])
MAX_BODY = video_codex.MAX_OUT


@dung_router.get("/viec")
def dung_take(may: str = "codex", session: Session = Depends(get_session)):
    return ai_runs.taken(session, video_codex.KIND, video_codex.take(session, may), may)


@dung_router.get("/viec/{row_id}/file/{name}")
def dung_file(row_id: int, name: str, session: Session = Depends(get_session)):
    return FileResponse(video_codex.file_path(session, row_id, name))


@dung_router.post("/viec/{row_id}/video")
async def dung_video(row_id: int, request: Request, session: Session = Depends(get_session),
                     claim: str = Depends(claim_of), ghi_chu: str = ""):
    """Máy gửi MP4 đã dựng (thân yêu cầu là file thô, Content-Type video/mp4). ghi_chu: ghi-chú.txt của Codex."""
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > MAX_BODY:
            raise BusinessError("BAD_VIDEO", "File Codex gửi về quá lớn.", status=413)
    return ai_runs.submitted(session, video_codex.KIND, row_id,
                             lambda: video_codex.submit(session, row_id, bytes(data), ghi_chu), ghi_chu, claim=claim)


@dung_router.post("/viec/{row_id}/loi")
def dung_fail(row_id: int, body: Failure, session: Session = Depends(get_session), claim: str = Depends(claim_of)):
    ai_runs.failed(session, video_codex.KIND, row_id, lambda: video_codex.fail(session, row_id, body.ly_do), body.ly_do,
                   claim=claim)
    return {"ok": True}
