"""Trang từ khóa, lịch nội dung, bài viết, kết nối web, và trang duyệt bài cho khách (không cần đăng nhập)."""
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import clients as client_svc
from .. import content as content_svc
from .. import keywords as keyword_svc
from .. import bundles, facebook, inline_images, publications, internal_links, markdown
from .. import content_plan, link_suggest, one_work, opportunities, overview, planner, seo_score, update_guard, web_index
from ..db import get_session
from ..errors import BusinessError
from ..web_publish import today_vn
from ..models import CHANNELS, CONTENT_STATUSES, WRITERS, KEYWORD_SOURCES, KEYWORD_STATUSES, WEB_KINDS, ContentItem, User, WebConnection, WebItem
from . import Page, checked_form, form_data, render, templates, web_user

router = APIRouter(include_in_schema=False)
templates.env.globals.update(WEB_KINDS=WEB_KINDS, WRITERS=WRITERS, CHANNELS=CHANNELS, CONTENT_STATUSES=CONTENT_STATUSES, KEYWORD_STATUSES=KEYWORD_STATUSES,
                             KEYWORD_SOURCES=KEYWORD_SOURCES, search_link=keyword_svc.search_link)


def _md(body: str, img_base: str = "/media/", slots: bool = True) -> str:
    """Xem trước bài trong app: ảnh trong bài lấy từ Thư viện, chỗ máy gợi ý chèn ảnh hiện thành ô gạch."""
    return markdown.to_html(body, img_src=lambda i: f"{img_base}{i}", slots=slots)


templates.env.filters["md"] = _md
templates.env.filters["plain_text"] = markdown.to_text


def _back(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# ---------- Từ khóa ----------

def _keyword_page(request, session, user, client_id, status="", area="", **extra):
    client = client_svc.get_client(session, user, client_id)
    rows = keyword_svc.list_keywords(session, user, client_id, status, area)
    areas = sorted({k.area for k in keyword_svc.list_keywords(session, user, client_id) if k.area})
    page = Page(request, rows)
    cov = content_plan.Coverage(session, client)
    covers = {k.id: cov.match(k.keyword) for k in page}  # chỉ dòng đang xem: từ khóa đã có bài trên web chưa
    return render(request, "keywords.jinja", user, client=client, rows=page, status=status, area=area, areas=areas,
                  covers=covers, intent_of=content_plan.intent, **extra)


@router.get("/khach-hang/{client_id}/tu-khoa", response_class=HTMLResponse)
def keyword_list(request: Request, client_id: int, status: str = "", area: str = "", them: int | None = None,
                 user: User = Depends(web_user), session: Session = Depends(get_session)):
    msg = None if them is None else f"Đã thêm {them} từ khóa mới."
    return _keyword_page(request, session, user, client_id, status, area, message=msg)


@router.post("/khach-hang/{client_id}/tu-khoa/goi-y")
async def keyword_suggest(request: Request, client_id: int, user: User = Depends(web_user),
                          session: Session = Depends(get_session)):
    form = await form_data(request)
    try:
        n = keyword_svc.suggest(session, user, client_id, form.get("seeds", ""), form.get("with_areas") == "1")
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _keyword_page(request, session, user, client_id, error=e.message, seeds=form.get("seeds", ""))
    return _back(f"/khach-hang/{client_id}/tu-khoa?them={n}")


@router.post("/khach-hang/{client_id}/tu-khoa/them")
async def keyword_add(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    form = await form_data(request)
    n = keyword_svc.add_manual(session, user, client_id, form.get("keywords", ""))
    return _back(f"/khach-hang/{client_id}/tu-khoa?them={n}")


@router.post("/khach-hang/{client_id}/tu-khoa/xu-ly")
async def keyword_bulk(request: Request, client_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    """Chọn nhiều từ khóa một lúc: đánh dấu chọn/bỏ qua, hoặc đưa thành bài trong lịch."""
    form = await checked_form(request)
    ids = [int(x) for x in form.getlist("ids") if str(x).isdigit()]
    if not ids:
        raise BusinessError("NONE_SELECTED", "Chưa tick từ khóa nào.")
    action = form.get("action", "")
    if action in KEYWORD_STATUSES:
        keyword_svc.set_status(session, user, client_id, ids, action)
        return _back(f"/khach-hang/{client_id}/tu-khoa")
    if action == "len-lich":
        channel = str(form.get("channel", "WEB"))
        client = client_svc.get_client(session, user, client_id)
        cov = content_plan.Coverage(session, client) if channel == "WEB" else None
        has_conn = session.get(WebConnection, client.id) is not None
        for kid in ids:
            kw = keyword_svc.get_keyword(session, user, client_id, kid)
            c = cov.match(kw.keyword) if cov else None
            if c and c.where == "WEB" and c.web.kind in content_plan.UPDATABLE and has_conn:
                # Web đã có bài cho từ khóa này: sửa bài cũ thay vì viết bài mới tranh từ khóa với nó.
                content_plan.create_update_from_web(session, user, client, c.web, kw.id,
                                                    f"Từ khóa “{kw.keyword}” đã có bài này ({c.how.lower()})")
            else:
                content_svc.create_item(session, user, client_id, kw.keyword[:1].upper() + kw.keyword[1:], channel,
                                        "", keyword_id=kw.id)
            kw.status = "CHOSEN"
        session.commit()
        return _back(f"/khach-hang/{client_id}/lich")
    raise BusinessError("BAD_ACTION", "Chọn việc cần làm.")


# ---------- Lịch nội dung ----------

@router.post("/khach-hang/{client_id}/lap-lich-tuan")
async def plan_next_week(request: Request, client_id: int, user: User = Depends(web_user),
                         session: Session = Depends(get_session)):
    await checked_form(request)
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới lập lịch tự động.", status=403)
    week = planner.next_monday(today_vn())
    planner.plan_week(session, user, client_id, week)
    return _back(f"/khach-hang/{client_id}/lich?thang={week:%Y-%m}")


NGUON = {"app": "App tự làm", "one": "ONE giao"}
CAL_SORTS = {"moi": "Mới nhất trước", "cu": "Cũ nhất trước"}


@router.get("/khach-hang/{client_id}/lich", response_class=HTMLResponse)
def calendar(request: Request, client_id: int, thang: str = "", loi: str = "", trang_thai: str = "", kenh: str = "",
             sap: str = "moi", q: str = "", nguon: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    first, planned, unplanned = content_svc.month_items(session, user, client_id, thang)
    prev_m = (first - timedelta(days=1)).strftime("%Y-%m")
    next_m = (first + timedelta(days=32)).replace(day=1).strftime("%Y-%m")
    trang_thai = trang_thai if trang_thai in CONTENT_STATUSES else ""
    kenh = kenh if kenh in CHANNELS else ""
    sap = sap if sap in CAL_SORTS else "moi"
    nguon = nguon if nguon in NGUON else ""
    q = " ".join(q.split())[:100]
    found = content_svc.search_items(session, user, client_id, q) if q else None
    # Nhãn đếm theo tháng, hoặc theo kết quả tìm, tính trước khi lọc để anh bấm lọc; đếm trạng thái theo kênh đang chọn và ngược lại.
    counts, ch_counts = {}, {}
    pool = found if found is not None else planned
    has_one = bool(nguon) or any(it.one_plan_id for it in pool)
    for it in pool:
        if nguon and bool(it.one_plan_id) != (nguon == "one"):
            continue
        if not kenh or it.channel == kenh:
            counts[it.status] = counts.get(it.status, 0) + 1
        if (it.status == trang_thai) if trang_thai else (it.status != "DROPPED"):
            ch_counts[it.channel] = ch_counts.get(it.channel, 0) + 1

    def keep(items):
        # Bài đã bỏ chỉ hiện khi lọc "Đã bỏ"
        return [it for it in items if (it.status == trang_thai if trang_thai else it.status != "DROPPED")
                and (not kenh or it.channel == kenh) and (not nguon or bool(it.one_plan_id) == (nguon == "one"))]

    newest = sap == "moi"
    if found is not None:
        found = keep(found)
        if not newest:
            found.reverse()
        planned, unplanned = found, []
    else:
        planned = sorted(keep(planned), key=lambda it: (it.planned_date, it.id), reverse=newest)
        unplanned = sorted(keep(unplanned), key=lambda it: it.id, reverse=newest)
    today = today_vn()
    sent = overview.sent_dates(session, list(planned) + list(unplanned))
    steps = {i.id: overview.next_step(i, today, sent.get(i.id)) for i in list(planned) + list(unplanned)}
    state = {"thang": first.strftime("%Y-%m"), "trang_thai": trang_thai, "kenh": kenh, "sap": sap, "q": q, "nguon": nguon}

    def link(**change):
        """Địa chỉ Lịch giữ các bộ lọc đang chọn, đổi những ô trong change (bấm lại nhãn đang chọn thì bỏ lọc)."""
        params = {**state, **change}
        if params["sap"] == "moi":
            params["sap"] = ""
        return "?" + urlencode({k: v for k, v in params.items() if v})

    return render(request, "calendar.jinja", user, client=client, first=first, planned=Page(request, planned),
                  unplanned=Page(request, unplanned, param="trang_cx"),
                  prev_m=prev_m, next_m=next_m, counts=counts, ch_counts=ch_counts, today=today, steps=steps,
                  link=link, thang=state["thang"], trang_thai=trang_thai, kenh=kenh, sap=sap, q=q, CAL_SORTS=CAL_SORTS,
                  nguon=nguon, NGUON=NGUON, has_one=has_one, filtered=bool(trang_thai or kenh or q or nguon),
                  warnings=overview.warnings(session, client),
                  keywords=keyword_svc.choices(session, client.id), error=loi or None)


@router.post("/khach-hang/{client_id}/lich/them")
async def calendar_add(request: Request, client_id: int, user: User = Depends(web_user),
                       session: Session = Depends(get_session)):
    form = await form_data(request)
    item = content_svc.create_item(session, user, client_id, form.get("title", ""), form.get("channel", "WEB"),
                                   form.get("planned_date", ""), keyword_id=form.get("keyword_id") or None,
                                   request_note=form.get("request_note", ""))
    return _back(f"/bai/{item.id}")


@router.post("/khach-hang/{client_id}/nhap-chat")
async def chat_import(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    """Nhập bài từ cuộc chat ChatGPT: link chia sẻ, hoặc dán toàn văn khi link không đọc được."""
    from starlette.datastructures import UploadFile
    from .. import chat_import as chat_svc
    from .. import images as image_svc
    raw = await checked_form(request)
    form = {k: v for k, v in raw.items() if isinstance(v, str)}
    photos = []
    for f in raw.getlist("photos"):
        if isinstance(f, UploadFile) and f.filename:
            data = await f.read(image_svc.MAX_UPLOAD + 1)
            if len(data) > image_svc.MAX_UPLOAD:
                raise BusinessError("TOO_BIG", f"Hình \"{f.filename}\" quá lớn.")
            if data:
                photos.append((f.filename, data))
    item = chat_svc.create(session, user, client_id, form.get("url", ""), form.get("text", ""), form.get("note", ""),
                           photos=photos, force=form.get("van_nhap") == "1")
    return _back(f"/bai/{item.id}")


# ---------- Bài viết ----------

def _old_web(session, item):
    """Bài cũ trên web mà bài cập nhật này sẽ thay (để so điểm trước/sau)."""
    if not item.update_ref:
        return None
    kind, wp_id = item.update_ref.split(":")
    return session.scalar(select(WebItem).where(WebItem.client_id == item.client_id, WebItem.kind == kind,
                                                WebItem.wp_id == int(wp_id)))


def _product_ctx(session, item):
    """Bài giới thiệu sản phẩm: kiểm tra nội dung đã có theo sản phẩm (thay cho quét trùng theo tiêu đề)."""
    if not item.product_ref:
        return None
    from .. import product_post
    w = session.scalar(select(WebItem).where(WebItem.client_id == item.client_id, WebItem.kind == "product",
                                             WebItem.wp_id == int(item.product_ref.split(":")[1])))
    found = product_post.check(session, item.client, w, item.purpose, item.channel, exclude_item_id=item.id) if w else None
    return {"web": w, "found": found, "stale": product_post.stale(session, item), "blockers": product_post.blockers(item),
            "model_warn": product_post.model_blocker(item),
            "specs_text": product_post.specs_form(item)}


def _diff(item):
    if not (item.update_ref or item.purpose == "CAP_NHAT"):
        return []
    from .. import product_post
    return product_post.changes(item)


def _item_page(request, session, user, item_id, **extra):
    item = content_svc.get_item(session, user, item_id)
    base = str(request.base_url).rstrip("/")
    review_url = f"{base}/duyet/{item.review_token}" if item.review_token else ""
    has_web = session.get(WebConnection, item.client_id) is not None
    fb_ready = item.channel == "FACEBOOK" and facebook.ready(facebook.connection(session, item.client_id))
    fb_repost = fb_ready and user.is_owner and facebook.needs_repost(session, item)
    from .. import permissions, zalo_article
    zl = zalo_article.state(session, item) if item.channel == "ZALO" else None
    zl_cover = zalo_article.cover_choice(session, item) if item.channel in ("ZALO", "GOOGLE") else None
    from .. import google_business
    gbp_ready = item.channel == "GOOGLE" and google_business.ready(session, item.client_id) is not None
    from .. import google_posts
    gg_dang = google_posts.state(session, item) if gbp_ready else {}
    ref = f"content:{item.id}"
    return render(request, "content_item.jinja", user, item=item, gg_dang=gg_dang, writer=content_svc.writer_of(item), fb_ready=fb_ready,
                  fb_repost=fb_repost, zl=zl, zl_cover=zl_cover, gbp_ready=gbp_ready,
                  can_ok=permissions.can_approve(session, user, ref),
                  owner_why="" if user.is_owner else permissions.owner_reason(session, ref),
                  checks=content_svc.checks(item), draft_score=seo_score.score_draft(item), old_web=_old_web(session, item),
                  review_url=review_url, has_web=has_web, pubs=publications.of_content(session, item),
                  blockers=content_svc.publish_blockers(session, item),
                  bundle=bundles.current(session, item),
                  bundle_note=bundles.mismatch_note(session, item) if item.status in ("APPROVED", "ON_WEB_DRAFT") else "",
                  update_bad=update_guard.for_item(session, item) if item.status != "PUBLISHED" else "",
                  publish_when=content_svc.publish_when(item, has_web), today=today_vn(),
                  editable=item.status in content_svc.EDITABLE, worker_seen=content_svc.worker_seen(session, content_svc.writer_of(item)),
                  matches=[] if item.product_ref else web_index.similar(session, item.client_id, item.title,
                                                                        exclude_item_id=item.id),
                  product=_product_ctx(session, item), diff=_diff(item),
                  inline=inline_images.panel(session, item),
                  keywords=keyword_svc.choices(session, item.client_id, item.keyword_id),
                  now=datetime.now(timezone.utc), **extra)


@router.get("/bai/{item_id}", response_class=HTMLResponse)
def item_detail(request: Request, item_id: int, user: User = Depends(web_user), session: Session = Depends(get_session)):
    return _item_page(request, session, user, item_id)


def _guard(fn):
    async def handler(request: Request, item_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
        form = await form_data(request)
        try:  # chạy ở luồng riêng: đăng web / Facebook / Zalo OA có gọi mạng và chờ, không làm treo trang người khác
            await run_in_threadpool(fn, session, user, item_id, form)
        except BusinessError as e:
            if e.status != 400:
                raise
            session.rollback()
            return _item_page(request, session, user, item_id, http_status=400, error=e.message, form=form)
        # "Sửa bài" ở Bước tiếp theo: về nháp rồi mở sẵn khung Sửa tay
        return _back(f"/bai/{item_id}" + ("#sua-tay" if form.get("sau") == "sua" else ""))
    return handler


router.post("/bai/{item_id}/ke-hoach")(_guard(lambda s, u, i, f: content_svc.update_plan(
    s, u, i, f.get("title", ""), f.get("channel", "WEB"), f.get("planned_date", ""), f.get("request_note", ""),
    f.get("keyword_id"))))

router.post("/bai/{item_id}/noi-dung")(_guard(lambda s, u, i, f: content_svc.set_body(
    s, u, i, title=f.get("title", ""), meta=f.get("meta_description", ""), body=f.get("body", ""))))
router.post("/bai/{item_id}/nho-may")(_guard(lambda s, u, i, f: content_svc.queue_ai(s, u, i, f.get("writer", ""))))
router.post("/bai/{item_id}/huy-codex")(_guard(lambda s, u, i, f: content_svc.cancel_ai(s, u, i)))
router.post("/bai/{item_id}/nhom-duyet")(_guard(lambda s, u, i, f: content_svc.team_approve(s, u, i, manual=True)))
router.post("/bai/{item_id}/gui-khach")(_guard(lambda s, u, i, f: content_svc.send_to_client(s, u, i)))
router.post("/bai/{item_id}/duyet-thay")(_guard(lambda s, u, i, f: content_svc.approve_on_behalf(s, u, i, f.get("note", ""))))
def _drop(s, u, i, f):
    """Bỏ bài; bài từ kế hoạch ONE thì báo ONE bỏ qua mục (27/12/2026). ONE chưa nhận thì lượt đồng bộ sau báo lại."""
    one_work.tell_skip(content_svc.drop(s, u, i, f.get("reason", "")), True)


def _restore(s, u, i, f):
    """Lấy lại bài; bài từ kế hoạch ONE thì báo ONE đưa mục về kế hoạch, không thì lượt đồng bộ sau sẽ bỏ bài lại."""
    if one_work.tell_skip(content_svc.restore(s, u, i), False) is False:
        raise BusinessError("ONE_UNSKIP", "Đã lấy lại bài, nhưng ONE chưa nhận được. Nếu bên ONE dòng này đang Bỏ qua "
                                          "thì anh đổi lại \"Đã lên kế hoạch\", không thì lượt đồng bộ sau app sẽ bỏ "
                                          "bài lại.")


router.post("/bai/{item_id}/bo-bai")(_guard(_drop))
router.post("/bai/{item_id}/lay-lai")(_guard(_restore))
router.post("/bai/{item_id}/ve-nhap")(_guard(lambda s, u, i, f: content_svc.back_to_draft(s, u, i)))
router.post("/bai/{item_id}/da-dang")(_guard(lambda s, u, i, f: content_svc.mark_published(s, u, i, f.get("note", ""))))
router.post("/bai/{item_id}/duyet-dang")(_guard(lambda s, u, i, f: content_svc.approve_and_publish(s, u, i, manual=True)))
router.post("/bai/{item_id}/len-web")(_guard(lambda s, u, i, f: content_svc.push_to_web(s, u, i)))
router.post("/bai/{item_id}/len-facebook")(_guard(lambda s, u, i, f: facebook.publish(s, u, i)))


def _zalo_now(s, u, i, f):
    from .. import zalo_article
    return zalo_article.publish_now(s, u, i)


router.post("/bai/{item_id}/len-zalo")(_guard(_zalo_now))


def _google_now(s, u, i, f):
    """Trang bài Google (24/12/2026): anh bấm duyệt/đăng ngay tại trang bài, không phải sang thẻ Điều hành.
    google_posts báo lỗi 409 (chưa nối, Google chưa nhận...) thì hiện ngay trên trang bài như lỗi thường."""
    from .. import google_posts
    try:
        return google_posts.post(s, u, i)
    except BusinessError as e:
        if e.status == 409:
            raise BusinessError(e.code, e.message) from None
        raise


def _google_schedule(s, u, i, f):
    from .. import google_posts
    try:
        return google_posts.approve(s, u, i)
    except BusinessError as e:
        if e.status == 409:
            raise BusinessError(e.code, e.message) from None
        raise


router.post("/bai/{item_id}/len-google")(_guard(_google_now))
router.post("/bai/{item_id}/duyet-google")(_guard(_google_schedule))
router.post("/bai/{item_id}/facebook-dang-lai")(_guard(lambda s, u, i, f: facebook.repost_with_photo(
    s, u, i, draw=f.get("draw") == "1")))
router.post("/bai/{item_id}/doi-bai-cu")(_guard(lambda s, u, i, f: content_svc.retarget(s, u, i, str(f.get("url", "")))))
router.post("/bai/{item_id}/thanh-bai-moi")(_guard(lambda s, u, i, f: content_svc.to_new_post(s, u, i)))
router.post("/bai/{item_id}/hoan-tac")(_guard(lambda s, u, i, f: content_svc.undo_update(s, u, i)))


# ---------- Kết nối web ----------

@router.get("/khach-hang/{client_id}/ket-noi", response_class=HTMLResponse)
def connection_page(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
                    session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    return render(request, "connection.jinja", user, client=client, conn=session.get(WebConnection, client.id),
                  message=ok or None)


@router.post("/khach-hang/{client_id}/ket-noi")
async def connection_save(request: Request, client_id: int, user: User = Depends(web_user),
                          session: Session = Depends(get_session)):
    form = await form_data(request)
    client = client_svc.get_client(session, user, client_id)
    try:
        content_svc.save_connection(session, user, client_id, form.get("wp_url", ""), form.get("wp_user", ""),
                                    form.get("wp_password", ""))
        name = content_svc.wordpress_for(session, client_id).whoami()
        if client.web_sync_error:  # đăng nhập web được rồi: bỏ cảnh báo lỗi cũ của lần lấy bài
            client.web_sync_error = ""
            session.commit()
    except BusinessError as e:
        if e.status != 400:
            raise
        return render(request, "connection.jinja", user, http_status=400, client=client,
                      conn=session.get(WebConnection, client.id), error=e.message, error_field=e.field, form=form)
    return _back(f"/khach-hang/{client_id}/ket-noi?ok=Đã lưu và đăng nhập web được với tài khoản {name}.")


# ---------- Bài, sản phẩm có sẵn trên web khách ----------

# Trang (giỏ hàng, liên hệ, chính sách...) không cần xem ở danh sách; quét trùng vẫn dùng.
LIST_KINDS = {k: v for k, v in WEB_KINDS.items() if k != "page"}


def _listed(rows):
    rows = [r for r in rows if r.kind in LIST_KINDS]
    return rows, {k: sum(1 for r in rows if r.kind == k) for k in LIST_KINDS}


@router.get("/khach-hang/{client_id}/tren-web", response_class=HTMLResponse)
def web_items_page(request: Request, client_id: int, loai: str = "", q: str = "", ok: str = "", loi: str = "",
                   thieu: str = "", tim: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    client, rows = web_index.items(session, user, client_id)
    rows, counts = _listed(rows)
    if loai in LIST_KINDS:
        rows = [r for r in rows if r.kind == loai]
    if tim.strip():  # lọc theo tên: mọi chữ gõ vào đều phải có trong tiêu đề hoặc đường dẫn (bỏ dấu, không phân biệt hoa)
        from ..clients import plain
        need = plain(tim).split()
        rows = [r for r in rows if all(w in plain(f"{r.title} {r.slug.replace('-', ' ')}") for w in need)]
    missing = sum(1 for r in rows if not r.featured_image)
    if thieu == "1":
        rows = [r for r in rows if not r.featured_image]
    matches = web_index.similar(session, client.id, q, min_score=0.15, limit=10) if q.strip() else None
    return render(request, "web_items.jinja", user, client=client, rows=Page(request, rows), counts=counts, loai=loai, q=q,
                  matches=matches, has_conn=session.get(WebConnection, client.id) is not None, message=ok or None,
                  error=loi or None, thieu=thieu == "1", missing=missing, tim=tim)


@router.post("/khach-hang/{client_id}/tren-web/lay-ve")
async def web_items_sync(request: Request, client_id: int, user: User = Depends(web_user),
                         session: Session = Depends(get_session)):
    await form_data(request)
    try:
        counts = web_index.sync_client(session, user, client_id)
    except BusinessError as e:
        if e.status != 400:
            raise
        client, rows = web_index.items(session, user, client_id)
        rows, counts = _listed(rows)
        return render(request, "web_items.jinja", user, http_status=400, client=client, rows=Page(request, rows),
                      counts=counts, loai="", q="",
                      matches=None, has_conn=session.get(WebConnection, client.id) is not None, error=e.message)
    text = ", ".join(f"{n} {WEB_KINDS[k].lower()}" for k, n in counts.items())
    return _back(f"/khach-hang/{client_id}/tren-web?ok=Đã lấy về {text}.")


@router.get("/khach-hang/{client_id}/lien-ket", response_class=HTMLResponse)
def internal_links_page(request: Request, client_id: int, loc: str = "", ok: str = "", loi: str = "", user: User = Depends(web_user),
                        session: Session = Depends(get_session)):
    client, host, rows = internal_links.overview(session, user, client_id)
    total = len(rows)
    no_out = sum(1 for r in rows if r.out == 0 and r.item.kind != "product")
    orphans = sum(1 for r in rows if r.orphan)
    if loc == "mo-coi":
        rows = [r for r in rows if r.orphan]
    elif loc == "chua-link":
        rows = [r for r in rows if r.out == 0 and r.item.kind != "product"]
    return render(request, "internal_links.jinja", user, client=client, host=host, rows=Page(request, rows), loc=loc, total=total,
                  no_out=no_out, orphans=orphans, pending=link_suggest.pending(session, client.id),
                  batches=link_suggest.batches(session, client.id), message=ok or None, error=loi or None,
                  has_conn=session.get(WebConnection, client.id) is not None, APPLY_MAX=link_suggest.APPLY_MAX,
                  highlight=link_suggest.highlight)


@router.post("/khach-hang/{client_id}/lien-ket/de-xuat")
async def link_suggestions_act(request: Request, client_id: int, user: User = Depends(web_user),
                               session: Session = Depends(get_session)):
    """Tìm đề xuất mới / chèn các dòng đã tick lên web / bỏ qua các dòng đã tick."""
    form = await checked_form(request)
    client = client_svc.get_client(session, user, client_id)
    ids = [int(x) for x in form.getlist("ids") if str(x).isdigit()]
    do = form.get("do", "")
    base = f"/khach-hang/{client_id}/lien-ket"
    try:
        if do == "tim":
            n = link_suggest.refresh(session, client)
            session.commit()
            return _back(f"{base}?ok=Có {n} đề xuất chèn link đang chờ duyệt.")
        if do == "bo-qua":
            return _back(f"{base}?ok=Đã bỏ qua {link_suggest.skip(session, user, client_id, ids)} đề xuất.")
        if do == "chen":
            done, missed = link_suggest.apply(session, user, client_id, ids)
            note = f" {missed} link không chèn được vì bài trên web đã đổi chữ." if missed else ""
            return _back(f"{base}?ok=Đã chèn {done} link lên web.{note}")
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _back(f"{base}?loi={e.message}")
    raise BusinessError("BAD_ACTION", "Chọn việc cần làm.")


@router.post("/khach-hang/{client_id}/lien-ket/hoan-tac/{batch_id}")
async def link_batch_undo(request: Request, client_id: int, batch_id: int, user: User = Depends(web_user),
                          session: Session = Depends(get_session)):
    await checked_form(request)
    n = link_suggest.undo(session, user, batch_id)
    return _back(f"/khach-hang/{client_id}/lien-ket?ok=Đã gỡ {n} link app đã chèn.")


# ---------- Điểm SEO bài trên web ----------

SCORE_LEVELS = {"kem": "Cần sửa gấp (dưới 50)", "kha": "Nên sửa (50–79)", "tot": "Tốt (từ 80)"}


@router.get("/khach-hang/{client_id}/diem-seo", response_class=HTMLResponse)
def seo_score_page(request: Request, client_id: int, loai: str = "post", muc: str = "", khu: str = "", tim: str = "",
                   ok: str = "", loi: str = "", user: User = Depends(web_user), session: Session = Depends(get_session)):
    from ..clients import plain
    from .. import dup_fix
    client, rows = web_index.items(session, user, client_id)
    hidden = dup_fix.hidden_keys(session, client.id)  # cặp đã gộp xong / AI thấy không trùng: không hiện lại
    dups = [d for d in seo_score.dup_pairs(rows)
            if dup_fix.pair_key(dup_fix.ref_of(d[1]), dup_fix.ref_of(d[2])) not in hidden]
    ref_by_link = {r.link: dup_fix.ref_of(r) for r in rows}
    areas = list(client.brand.areas or []) if client.brand else []
    scored = [r for r in rows if r.score is not None]
    counts = {k: sum(1 for r in scored if r.kind == k) for k in WEB_KINDS}
    if loai in WEB_KINDS:
        rows = [r for r in rows if r.kind == loai]
    rows = [r for r in rows if r.score is not None]
    area_of = {r.id: keyword_svc._area_of(f"{r.title} {r.slug.replace('-', ' ')}", areas) for r in rows}
    levels = {k: sum(1 for r in rows if seo_score.level(r.score) == k) for k in SCORE_LEVELS}
    avg = round(sum(r.score for r in rows) / len(rows)) if rows else None
    if khu:
        rows = [r for r in rows if area_of[r.id] == khu]
    if muc in SCORE_LEVELS:
        rows = [r for r in rows if seo_score.level(r.score) == muc]
    if tim.strip():
        need = plain(tim).split()
        rows = [r for r in rows if all(w in plain(f"{r.title} {r.slug.replace('-', ' ')}") for w in need)]
    rows.sort(key=lambda r: (r.score, r.id))
    busy = {i.update_ref: i for i in session.scalars(select(ContentItem).where(
        ContentItem.client_id == client.id, ContentItem.update_ref != "", ContentItem.status != "PUBLISHED"))}
    conflicts, seen = [], set()  # mỗi cặp bài tranh nhau chỉ hiện một lần
    for r in rows:
        for c in r.conflicts or []:
            key = (c["query"], frozenset((r.link, c["other"])))
            other = ref_by_link.get(c["other"])
            if other and dup_fix.pair_key(dup_fix.ref_of(r), other) in hidden:
                continue
            if key not in seen:
                seen.add(key)
                conflicts.append((r, c))
    return render(request, "seo_scores.jinja", user, client=client, rows=Page(request, rows), counts=counts, loai=loai,
                  muc=muc, khu=khu, tim=tim, areas=areas, area_of=area_of, levels=levels, avg=avg, conflicts=conflicts,
                  dups=dups, SCORE_LEVELS=SCORE_LEVELS, issues=seo_score.issues, level=seo_score.level,
                  busy=busy, has_conn=session.get(WebConnection, client.id) is not None, FIX_MAX=FIX_MAX,
                  message=ok or None, error=loi or None)


# ---------- Bài trùng chủ đề (Gộp / Tách hướng / Bỏ qua, chuyển hướng 301) ----------

@router.get("/khach-hang/{client_id}/bai-trung", response_class=HTMLResponse)
def dup_page(request: Request, client_id: int, ok: str = "", loi: str = "", user: User = Depends(web_user),
             session: Session = Depends(get_session)):
    from .. import dup_fix
    from ..models import DUP_ACTIONS, DUP_STATUSES
    client = client_svc.get_client(session, user, client_id)
    from .. import team
    team.refresh(session, [client.id])
    rows = dup_fix.rows(session, client.id)
    have = {r.pair_key for r in rows}
    waiting = sum(1 for _, a, b, _ in dup_fix.candidates(session, client)
                  if dup_fix.pair_key(dup_fix.ref_of(a), dup_fix.ref_of(b)) not in have)
    return render(request, "dup_fixes.jinja", user, client=client, rows=Page(request, rows, 30),
                  DUP_ACTIONS=DUP_ACTIONS, DUP_STATUSES=DUP_STATUSES, waiting=waiting,
                  has_conn=session.get(WebConnection, client.id) is not None, message=ok or None, error=loi or None)


async def _dup_act(request: Request, client_id: int, do: str, user: User, session: Session):
    from .. import dup_fix
    form = await checked_form(request)
    base = f"/khach-hang/{client_id}/bai-trung"
    row_id = int(form.get("id") or 0) if str(form.get("id") or "0").isdigit() else 0
    client_svc.get_client(session, user, client_id)  # khách khác: 403/404, không chuyển trang
    try:
        if row_id:
            r = session.get(dup_fix.DupFix, row_id)
            if r is None or r.client_id != client_id:
                raise BusinessError("NOT_FOUND", "Không thấy cặp bài này.", status=404)
        if do == "giao-ai":
            n = len(dup_fix.queue_now(session, user, client_id))
            msg = f"Đã giao {n} cặp cho AI xem." if n else "Không còn cặp nào mới để giao."
        elif do == "duyet-301":
            dup_fix.approve_redirect(session, user, row_id)
            msg = "Đã chuyển hướng 301 và đưa bài yếu về nháp."
        elif do == "hoan-tac":
            dup_fix.undo_redirect(session, user, row_id)
            msg = "Đã bỏ chuyển hướng và đăng lại bài yếu."
        elif do == "chon":
            dup_fix.decide(session, user, row_id, str(form.get("cach") or ""), str(form.get("huong") or ""))
            msg = "Đã ghi cách xử lý."
        elif do == "giao-lai":
            dup_fix.retry(session, user, row_id)
            msg = "Đã giao lại cho AI."
        else:
            raise BusinessError("BAD_ACTION", "Việc không hợp lệ.")
    except BusinessError as e:
        session.rollback()
        return _back(f"{base}?loi={e.message}")
    return _back(f"{base}?ok={msg}")


def _dup_route(do: str):
    async def handler(request: Request, client_id: int, user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
        return await _dup_act(request, client_id, do, user, session)
    handler.__name__ = "dup_" + do.replace("-", "_")
    router.post(f"/khach-hang/{{client_id}}/bai-trung/{do}")(handler)


for _do in ("giao-ai", "duyet-301", "hoan-tac", "chon", "giao-lai"):
    _dup_route(_do)


FIX_MAX = 10  # mỗi lần bấm tối đa 10 bài, để máy viết kịp và người duyệt không bị ngợp


@router.post("/khach-hang/{client_id}/diem-seo/chuan-seo")
async def seo_fix_old_posts(request: Request, client_id: int, user: User = Depends(web_user),
                            session: Session = Depends(get_session)):
    """Nút "Chuẩn SEO bài cũ": mỗi bài đã tick thành một bài cập nhật trong Lịch (chưa có ngày), máy viết lại theo
    đúng các mục bị trừ điểm. Vẫn qua duyệt; duyệt xong mới thay nội dung bài trên web, có nút Hoàn tác."""
    form = await checked_form(request)
    client = client_svc.get_client(session, user, client_id)
    ids = [int(x) for x in form.getlist("ids") if str(x).isdigit()][:FIX_MAX]
    if not ids:
        return _back(f"/khach-hang/{client_id}/diem-seo?loi=Chưa tick bài nào.")
    busy = {i.update_ref for i in session.scalars(select(ContentItem).where(
        ContentItem.client_id == client.id, ContentItem.update_ref != "", ContentItem.status != "PUBLISHED"))}
    made = []
    for wid in ids:
        w = session.get(WebItem, wid)
        if w is None or w.client_id != client.id or f"{w.kind}:{w.wp_id}" in busy:
            continue
        reason = f"Điểm SEO {w.score}/100" if w.score is not None else ""
        made.append(content_plan.create_update_from_web(session, user, client, w, None, reason))
    if len(made) == 1:
        return _back(f"/bai/{made[0].id}")
    return _back(f"/khach-hang/{client_id}/diem-seo?ok=Đã tạo {len(made)} bài chuẩn SEO, nằm ở mục Chưa xếp ngày của Lịch "
                 f"(tự lập lịch sẽ xếp trước). Máy viết xong thì duyệt như bài thường.")


@router.post("/khach-hang/{client_id}/diem-seo/cham-lai")
async def seo_score_rescore(request: Request, client_id: int, user: User = Depends(web_user),
                            session: Session = Depends(get_session)):
    await form_data(request)
    client = client_svc.get_client(session, user, client_id)
    n = seo_score.rescore(session, client)
    session.commit()
    return _back(f"/khach-hang/{client_id}/diem-seo?ok=Đã chấm lại {n} bài từ dữ liệu đã lấy về.")


# ---------- Kế hoạch nội dung ----------

@router.get("/khach-hang/{client_id}/ke-hoach", response_class=HTMLResponse)
def content_plan_page(request: Request, client_id: int, ok: str = "", user: User = Depends(web_user),
                      session: Session = Depends(get_session)):
    client = client_svc.get_client(session, user, client_id)
    plan = content_plan.build(session, client, today_vn())
    services = [n for n, _ in plan.topics.services] + [content_plan.OTHER]
    cols = plan.topics.areas + [""]
    return render(request, "content_plan.jinja", user, client=client, plan=plan, services=services, cols=cols,
                  per_update=content_plan.updates_per_week(client.weekly_posts or 0),
                  has_conn=session.get(WebConnection, client.id) is not None, message=ok or None)


@router.post("/khach-hang/{client_id}/ke-hoach/sua-bai")
async def content_plan_update(request: Request, client_id: int, user: User = Depends(web_user),
                              session: Session = Depends(get_session)):
    """Đưa một bài cũ trên web vào Lịch thành bài cập nhật (chưa có ngày, người xếp sau)."""
    form = await checked_form(request)
    client = client_svc.get_client(session, user, client_id)
    w = session.get(WebItem, int(form.get("web_id", "0") or 0))
    if w is None or w.client_id != client.id:
        raise BusinessError("NOT_FOUND", "Không thấy bài này trên web.", status=404)
    kid = int(form.get("keyword_id") or 0) or None
    item = content_plan.create_update_from_web(session, user, client, w, kid, str(form.get("reason", ""))[:300])
    return _back(f"/bai/{item.id}")


@router.post("/khach-hang/{client_id}/viet-lai-trang")
async def rewrite_page_from_url(request: Request, client_id: int, user: User = Depends(web_user),
                                session: Session = Depends(get_session)):
    """Dán link trang có sẵn trên web: tạo bài cập nhật trỏ vào trang đó, máy viết lại dựa trên nội dung cũ."""
    form = await checked_form(request)
    client = client_svc.get_client(session, user, client_id)
    back = str(form.get("back", "")) or f"/khach-hang/{client_id}/tren-web"
    if not back.startswith(f"/khach-hang/{client_id}/"):
        back = f"/khach-hang/{client_id}/tren-web"
    try:
        item = content_plan.create_update_from_url(session, user, client, str(form.get("url", "")))
    except BusinessError as e:
        if e.status != 400:
            raise
        from urllib.parse import quote
        return _back(f"{back}{'&' if '?' in back else '?'}loi={quote(e.message)}")
    return _back(f"/bai/{item.id}")


# ---------- Khách duyệt bài (không cần đăng nhập) ----------

@router.get("/duyet/{token}", response_class=HTMLResponse)
def review_page(request: Request, token: str, session: Session = Depends(get_session)):
    request.state.web = True
    item = content_svc.item_by_token(session, token)
    return render(request, "review.jinja", None, item=item, token=token)


@router.post("/duyet/{token}")
async def review_submit(request: Request, token: str, session: Session = Depends(get_session)):
    request.state.web = True
    form = await request.form()
    # Link duyệt chính là mã bí mật; không dùng cookie nên không cần mã csrf.
    try:
        item = content_svc.client_decide(session, token, form.get("decision") == "approve", str(form.get("name", "")),
                                         str(form.get("feedback", "")))
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        item = content_svc.item_by_token(session, token)
        return render(request, "review.jinja", None, http_status=400, item=item, token=token, error=e.message,
                      form=form)
    return render(request, "review.jinja", None, item=item, token=token, done=True)


# ---------- Việc tối ưu từ Search Console ----------

def _to_overview(client_id: int, ok: str = "", loi: str = "") -> RedirectResponse:
    from urllib.parse import urlencode
    q = urlencode({k: v for k, v in (("ok", ok), ("loi", loi)) if v})
    return _back(f"/khach-hang/{client_id}{'?' + q if q else ''}#toi-uu")


@router.post("/khach-hang/{client_id}/toi-uu/quet")
async def opportunities_scan(request: Request, client_id: int, user: User = Depends(web_user),
                             session: Session = Depends(get_session)):
    await form_data(request)
    try:
        n = opportunities.scan_now(session, user, client_id)
    except BusinessError as e:
        if e.status != 400:
            raise
        return _to_overview(client_id, loi=e.message)
    return _to_overview(client_id, ok=f"Đã quét số liệu Google 28 ngày, có {n} gợi ý mới.")


@router.post("/toi-uu/{opp_id}/tao")
async def opportunity_create(request: Request, opp_id: int, user: User = Depends(web_user),
                             session: Session = Depends(get_session)):
    await form_data(request)
    from ..models import SeoOpportunity
    o = session.get(SeoOpportunity, opp_id)
    client_id = o.client_id if o else 0
    try:
        item = opportunities.create_update(session, user, opp_id)
    except BusinessError as e:
        if e.status != 400:
            raise
        session.rollback()
        return _to_overview(client_id, loi=e.message)
    return _back(f"/bai/{item.id}")


@router.post("/toi-uu/{opp_id}/bo-qua")
async def opportunity_skip(request: Request, opp_id: int, user: User = Depends(web_user),
                           session: Session = Depends(get_session)):
    await form_data(request)
    o = opportunities.skip(session, user, opp_id)
    return _to_overview(o.client_id)
