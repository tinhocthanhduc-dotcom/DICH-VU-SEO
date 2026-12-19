from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import web
from .db import get_session
from .config import get_settings
from .errors import BusinessError

app = FastAPI(title="Marketing", version="0.1.0", docs_url=None, redoc_url=None)
app.include_router(web.router)
from .web import content_views  # noqa: E402
app.include_router(content_views.router)
from .web import image_views  # noqa: E402
app.include_router(image_views.router)
from .web import inline_views  # noqa: E402
app.include_router(inline_views.router)
from .web import set_views, studio_views  # noqa: E402
app.include_router(set_views.router)  # trước studio_views: /xuong-anh/bo không bị hiểu là /xuong-anh/{project_id}
app.include_router(studio_views.router)
from .web import product_views  # noqa: E402
app.include_router(product_views.router)
from .web import catalog_views  # noqa: E402
app.include_router(catalog_views.router)
from .web import campaign_views  # noqa: E402
app.include_router(campaign_views.router)
from .web import lead_views  # noqa: E402
app.include_router(lead_views.router)
from .web import google_business_views  # noqa: E402
app.include_router(google_business_views.router)
from .web import youtube_views  # noqa: E402
app.include_router(youtube_views.router)
from .web import tiktok_views  # noqa: E402
app.include_router(tiktok_views.router)
from .web import zalo_oa_views  # noqa: E402
app.include_router(zalo_oa_views.router)
from .web import email_views  # noqa: E402
app.include_router(email_views.router)
from .web import order_views  # noqa: E402
app.include_router(order_views.router)
from .web import marketplace_views  # noqa: E402
app.include_router(marketplace_views.router)
from .web import sales_opp_views  # noqa: E402
app.include_router(sales_opp_views.router)
from .web import analyst_views  # noqa: E402
app.include_router(analyst_views.router)
from .web import editor_views  # noqa: E402
app.include_router(editor_views.router)
from .web import report_views  # noqa: E402
app.include_router(report_views.router)
from .web import review_views  # noqa: E402
app.include_router(review_views.router)
from .web import team_views  # noqa: E402
app.include_router(team_views.router)
from .web import automation_views  # noqa: E402
app.include_router(automation_views.router)
from .web import nav_views  # noqa: E402
app.include_router(nav_views.router)
from .web import ai_cost_views  # noqa: E402

app.include_router(ai_cost_views.router)
from .web import ai_key_views  # noqa: E402

app.include_router(ai_key_views.router)
from .web import facebook_views  # noqa: E402

app.include_router(facebook_views.router)
from .web import ops_views  # noqa: E402

app.include_router(ops_views.router)
from .web import lan_upload_views  # noqa: E402

app.include_router(lan_upload_views.router)
from .web import short_video_views  # noqa: E402
app.include_router(short_video_views.router)
from . import image_ai_api  # noqa: E402
app.include_router(image_ai_api.router)
from . import alt_api  # noqa: E402
app.include_router(alt_api.router)
from . import dup_api  # noqa: E402
app.include_router(dup_api.router)
from . import tag_api  # noqa: E402
app.include_router(tag_api.router)
app.include_router(tag_api.video_router)
app.include_router(tag_api.dung_router)
from . import review_api  # noqa: E402
app.include_router(review_api.router)
app.include_router(review_api.fb_router)
from . import ai_api  # noqa: E402
app.include_router(ai_api.router)
from . import n8n_api  # noqa: E402
app.include_router(n8n_api.router)
app.mount("/static", web.static, name="static")
app.add_exception_handler(web.LoginRequired, web.login_required_handler)


@app.middleware("http")
async def renew_session_cookie(request: Request, call_next):
    """Phiên tự gia hạn (TUẤN 18/11/2026): web_user để phiếu mới ở request.state, ở đây gắn cookie vào trả lời.
    Trả lời đã tự đặt hoặc xóa cookie đăng nhập (đăng nhập, đăng xuất, đổi mật khẩu) thì để nguyên."""
    response = await call_next(request)
    token = getattr(request.state, "renew_session", None)
    if token and not any(v.decode("latin-1").startswith(web.COOKIE + "=")
                         for k, v in response.raw_headers if k.lower() == b"set-cookie"):
        web.set_session_cookie(response, token)
    return response

app.include_router(zalo_oa_views.verify_router)  # cuối cùng: "/{tên}.html" tệp xác thực Zalo


@app.exception_handler(BusinessError)
async def business_error(request: Request, exc: BusinessError):
    if getattr(request.state, "web", False):
        return await web.web_error_page(request, exc)
    return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status)


@app.get("/health")
def health(session: Session = Depends(get_session)):
    session.execute(text("select 1"))
    s = get_settings()
    return {"ok": True, "commit": s.git_commit, "env": "staging" if s.is_staging else "production"}
