"""Đăng bài Google Business qua API (15/12/2026, Google đã duyệt Business Profile API; anh chọn bài Google duyệt ở app).

Thay bước chép tay: trên thẻ "Bài Google Maps" anh bấm "Duyệt & đăng lên Google" → app duyệt bài (nếu còn nháp), đăng
đúng bộ đã duyệt bằng localPosts (bài "Thông tin cập nhật", nút Gọi ngay hoặc Tìm hiểu thêm khi bài có link) rồi ghi
Đã đăng (level 1 = app đăng qua API). Chống bấm hai lần theo bộ đã duyệt (bundles). Chưa kết nối Google thì vẫn dùng
"Đã đăng lên Google" (chép tay) như cũ. Máy chỉ tự duyệt khi anh bật ô "Bài Google" ở trang Tự động (approve_by_policy).

Duyệt trước, tự đăng đúng ngày (24/12/2026, anh Tuấn: Zalo OA và Google mỗi ngày phải có bài): bài có ngày đăng chưa tới
thì anh bấm "Duyệt, tự đăng đúng ngày" (hoặc "Duyệt ngay trên ONE"); app ghi dấu người duyệt cho đúng bộ xuất bản
("google:duyet:<bộ>"), lượt mỗi giờ (run_due) đăng khi tới ngày và giờ đăng của khách. Không có dấu này thì không bao giờ
tự đăng. Lỗi rõ ràng tự thử lại tối đa 3 lần; không rõ Google đã nhận chưa thì dừng, chờ anh xem.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import audit, autopublish_switch, bundles, content, facebook, permissions, publications, safety_rules, zalo_article
from . import google_business as gbp
from .errors import BusinessError
from .models import Action, ContentItem, User

log = logging.getLogger(__name__)
OK_KIND = "GOOGLE_DUYET"
AUTO_TRIES = 3
PER_RUN = 3
BY = "Tự đăng (app)"

MAX_SUMMARY = 1500
PLACEHOLDER = "[điền giá]"
# Lần gọi Google không rõ kết quả (mất mạng, hết giờ chờ, Google 5xx): Google có thể đã tạo bài. localPosts.create
# không chống trùng nên KHÔNG cho bấm đăng qua API lại; anh kiểm tra Google rồi bấm "Đã đăng lên Google".
UNSURE = "CHUA_RO:"
UNSURE_MSG = ("Chưa rõ Google đã nhận bài chưa ({why}). Không đăng lại tự động để tránh bài trùng: mở Google Maps xem "
              "hồ sơ. Có bài rồi thì bấm \"Đã đăng lên Google\"; chưa có thì chép tay lên Google rồi bấm nút đó.")


def ok_key(b) -> str:
    return f"google:duyet:{b.id}"


def post_key(b) -> str:
    return f"publish:bundle:{b.id}:GOOGLE:api"


def human_ok(session: Session, item: ContentItem) -> bool:
    """Người duyệt đã bấm "Duyệt, tự đăng đúng ngày" cho đúng bộ xuất bản đang có hiệu lực."""
    b = bundles.current(session, item)
    return b is not None and session.scalar(select(Action.id).where(Action.business_key == ok_key(b),
                                                                    Action.status == "XONG")) is not None


def schedulable(item: ContentItem, now: datetime | None = None) -> datetime | None:
    """Giờ bài sẽ tự lên Google nếu duyệt bây giờ; None khi không có ngày hoặc đã tới giờ (thì đăng ngay)."""
    return zalo_article.when(item, now)


def too_long(item: ContentItem) -> bool:
    return len((item.body or "").strip()) > MAX_SUMMARY


def _mark(session: Session, item: ContentItem, b, result: dict) -> None:
    """Ghi dấu duyệt; người bấm lại bài máy đã duyệt thì thành bài người duyệt."""
    session.execute(insert(Action).values(client_id=item.client_id, business_key=ok_key(b), kind=OK_KIND, status="XONG",
                                          result=result, done_at=datetime.now(timezone.utc))
                    .on_conflict_do_update(index_elements=["business_key"], set_={"result": result}))


def approve_by_policy(session: Session, owner: User, item: ContentItem) -> None:
    """Đội AI duyệt thay anh khi anh đã bật ô "Bài Google cũng tự lên Google" (24/12/2026) và phiếu qua hết rào của
    team.autopublish (chờ đủ giờ, Zalo đã báo, không Hoãn). Đường DUY NHẤT máy được ghi dấu duyệt; run_due đăng."""
    item = _ready_item(session, owner, item, by_machine=True)
    _mark(session, item, bundles.require_unchanged(session, item, "Đội AI"), {"by": "Đội AI", "auto": True})
    audit.log(session, owner.id, "gbp.schedule", item.client_id, content_id=item.id, auto=True)
    session.commit()


def approve(session: Session, user: User, item_id: int, now: datetime | None = None) -> str:
    """Duyệt trước bài Google: chưa tới ngày thì hẹn tự đăng, tới ngày rồi thì đăng luôn."""
    item = content.get_item(session, user, item_id)
    if item.channel != "GOOGLE":
        raise BusinessError("NOT_FOUND", "Không phải bài Google Business.", status=404)
    if schedulable(item, now) is None:
        return post(session, user, item_id)
    item = _ready_item(session, user, item)
    b = bundles.require_unchanged(session, item, user.full_name)
    _mark(session, item, b, {"by": user.full_name[:120]})
    at = schedulable(item, now)
    text = f"{at.astimezone(facebook.VN):%H:%M ngày %d/%m}" if at else "ở lượt kế tiếp"
    content._event(item, user.full_name, "Duyệt, hẹn tự đăng lên Google", text)
    audit.log(session, user.id, "gbp.schedule", item.client_id, content_id=item.id)
    session.commit()
    return f"Đã duyệt \"{item.title}\", tự lên Google lúc {text}."


def state(session: Session, item: ContentItem, now: datetime | None = None) -> dict:
    """Cho trang bài và thẻ Điều hành: giờ sẽ tự đăng nếu duyệt bây giờ (`hen`), đã duyệt hẹn chưa (`da_hen`), lỗi lần
    trước, quá ngày."""
    at = schedulable(item, now)
    b = bundles.current(session, item) if item.status == "APPROVED" else None
    a = session.scalar(select(Action).where(Action.business_key == post_key(b))) if b is not None else None
    return {"hen": f"{at.astimezone(facebook.VN):%H:%M ngày %d/%m}" if at else "",
            "da_hen": item.status == "APPROVED" and human_ok(session, item) and not zalo_article.too_late(item, now)
            and not bundles.changed(session, item, b) and not autopublish_switch.held(session, item, ok_key(b)),
            "loi": a.error if a is not None and a.status == "LOI" else "",
            "het_thu": a is not None and a.status == "LOI" and (a.tries >= AUTO_TRIES or a.error.startswith(UNSURE))}


def waiting(session: Session, item: ContentItem, now: datetime | None = None) -> bool:
    """Bài đã duyệt hẹn ngày và app còn tự lo được: không phải việc chờ người. Mất kết nối Google thì hiện lại cho người."""
    st = state(session, item, now)
    return st["da_hen"] and not st["het_thu"] and gbp.ready(session, item.client_id) is not None


def run_due(session: Session, http: httpx.Client | None = None, now: datetime | None = None) -> dict:
    """Lượt mỗi giờ: bài Google người đã duyệt hẹn, tới ngày giờ đăng (trễ tối đa zalo_article.LATE_DAYS ngày) thì đăng."""
    from .config import get_settings
    now = now or datetime.now(timezone.utc)
    done = {"dang": 0, "loi": 0}
    owner = facebook._owner_user(session)
    if owner is None or get_settings().is_staging:
        return done
    today = now.astimezone(facebook.VN).date()
    ids = session.scalars(select(ContentItem.id).where(
        ContentItem.channel == "GOOGLE", ContentItem.status == "APPROVED",
        ContentItem.planned_date.between(today - timedelta(days=zalo_article.LATE_DAYS), today))
        .order_by(ContentItem.planned_date, ContentItem.id)).all()
    for cid in ids:
        if done["dang"] + done["loi"] >= PER_RUN:
            break
        item = session.get(ContentItem, cid)
        if schedulable(item, now) is not None or not waiting(session, item, now):
            continue
        b = bundles.current(session, item)
        by_machine = autopublish_switch.machine_ok(session, ok_key(b))
        key = post_key(b)
        prev = session.scalar(select(Action).where(Action.business_key == key))
        tries = prev.tries if prev is not None else 0
        if prev is not None and prev.status in ("XONG", "DANG_LAM"):
            continue  # đang đăng, hoặc máy chết giữa lúc gửi (không rõ Google đã nhận chưa): không tự đăng lại
        try:
            post(session, owner, cid, http=http, actor=BY)
            done["dang"] += 1
            if by_machine:
                autopublish_switch.record_ok(session)
                session.commit()
        except Exception as e:  # noqa: BLE001  một bài lỗi không chặn cả lượt
            session.rollback()
            if isinstance(e, BusinessError) and e.code in ("IN_PROGRESS", "ALREADY_DONE"):
                continue  # người vừa bấm đăng cùng lúc
            done["loi"] += 1
            message = e.message if isinstance(e, BusinessError) else f"Lỗi lạ khi đăng ({type(e).__name__})."
            log.warning("google_posts: chưa đăng được bài %s: %s", cid, type(e).__name__)
            _count_fail(session, cid, key, tries, message)
            if by_machine and state(session, session.get(ContentItem, cid), now)["het_thu"]:  # hết lượt thử: một lần lỗi
                autopublish_switch.record_fail(session, message)
    return done


def _count_fail(session: Session, content_id: int, key: str, tries: int, message: str) -> None:
    """Ghi lỗi vào hành động đăng để đếm số lần thử, kể cả lỗi xảy ra trước khi giành quyền đăng (thiếu ảnh...):
    khi đó `tries` (số lần trước lượt này) chưa tăng."""
    item = session.get(ContentItem, content_id)
    a = session.scalar(select(Action).where(Action.business_key == key))
    if a is None:
        session.add(Action(client_id=item.client_id, business_key=key, kind="GBP_POST", status="LOI", error=message[:2000]))
    elif a.status == "LOI" and a.tries == tries:
        a.error, a.tries = message[:2000], tries + 1
    elif a.status == "DANG_LAM":  # lỗi lạ giữa chừng: có thể Google đã nhận bài
        a.status, a.error = "LOI", f"{UNSURE} {message}"[:2000]
    content._event(item, BY, "Chưa tự đăng được lên Google", message)
    session.commit()


def _ready_item(session: Session, user: User, item: ContentItem, by_machine: bool = False) -> ContentItem:
    """Kiểm quyền, kết nối, nội dung, ảnh; bài nháp thì duyệt. Trả bài ở bước Đã duyệt."""
    permissions.require_approve(session, user, f"content:{item.id}")
    if gbp.ready(session, item.client_id) is None:
        raise BusinessError("GBP_NOT_READY", "Chưa kết nối Google Business (trang Kết nối Google Business chưa \"Sẵn "
                                             "sàng\"). Chép tay rồi bấm \"Đã đăng lên Google\".", status=409)
    body = (item.body or "").strip()
    if not body or too_long(item):
        raise BusinessError("GBP_LENGTH", f"Bài Google phải có nội dung và dưới {MAX_SUMMARY} ký tự: mở bài sửa.")
    if safety_rules.PRICE_GAP.search(body):   # bộ luật an toàn dùng chung: bắt cả "[ điền giá ]", "[Điền giá]"
        raise BusinessError("GBP_PRICE", "Bài còn chỗ trống \"[điền giá]\": mở bài điền giá (hoặc bỏ dòng giá) rồi đăng.")
    # Anh Tuấn 15/12/2026: mọi bài đăng phải có ảnh sát nội dung (ảnh anh chọn → ảnh đăng kèm → ảnh máy tự tìm khớp
    # nội dung); không có thì app nhờ vẽ, vẽ xong tự đăng tiếp (post_image.after_draw).
    from .post_image import require as require_image
    require_image(session, item, "Đội AI" if by_machine else user.full_name)
    if item.status in ("DRAFT", "TEAM_OK"):
        if item.client.package != "NOI_BO":
            raise BusinessError("NOT_INTERNAL", "Bài của khách ngoài: duyệt ở trang bài (Nhóm duyệt rồi khách duyệt).")
        content.approve_and_publish(session, user, item.id, post_social=False, manual=not by_machine)
        item = content.get_item(session, user, item.id)
    if item.status != "APPROVED":
        raise BusinessError("BAD_STATUS", "Bài chưa ở trạng thái đã duyệt.", status=409)
    return item


def post(session: Session, user: User, item_id: int, http: httpx.Client | None = None, actor: str = "") -> str:
    item = content.get_item(session, user, item_id)
    if item.channel != "GOOGLE":
        raise BusinessError("NOT_FOUND", "Không phải bài Google Business.", status=404)
    item = _ready_item(session, user, item)
    conn = gbp.ready(session, item.client_id)
    by = actor or user.full_name
    body = item.body.strip()
    b = bundles.require_unchanged(session, item, user.full_name)
    key = post_key(b)
    prev = session.scalar(select(Action).where(Action.business_key == key))
    if prev is not None and prev.status == "LOI" and prev.error.startswith(UNSURE):
        raise BusinessError("GBP_UNSURE", UNSURE_MSG.format(why=prev.error[len(UNSURE):].strip()[:200]), status=409)
    if bundles.start(session, item.client_id, key, "GBP_POST") is None:
        raise BusinessError("ALREADY_DONE", "Bài này đã đăng lên Google theo đúng bản đã duyệt rồi.")
    api = gbp.Api(http)
    try:
        photo_note = zalo_article.make_cover(session, item, http)  # ảnh ≤1 MB ở link công khai có chữ ký
        token = gbp.access_token(conn, api)  # lỗi ở bước này: chưa gửi bài, cho bấm lại
    except BusinessError as e:  # GoogleError (đổi mã) hoặc lỗi lấy ảnh: chưa gửi bài, cho bấm lại
        bundles.fail(session, key, e.message)
        session.commit()
        if isinstance(e, gbp.GoogleError):
            raise BusinessError("GBP_POST", f"Google chưa nhận bài: {e.message}", status=409) from None
        raise
    try:
        res = gbp.create_post(api, token, gbp.location_path(conn), body, item.target_url or "",
                              zalo_article.cover_url(item))
    except gbp.GoogleError as e:
        if e.unsure:
            bundles.fail(session, key, f"{UNSURE} {e.message}")
            audit.log(session, user.id, "gbp.post_unsure", item.client_id, content_id=item.id)
            session.commit()
            raise BusinessError("GBP_UNSURE", UNSURE_MSG.format(why=e.message[:200]), status=409) from None
        bundles.fail(session, key, e.message)
        session.commit()
        raise BusinessError("GBP_POST", f"Google chưa nhận bài: {e.message}", status=409) from None
    item = content.get_item(session, user, item_id)
    item.status = "PUBLISHED"
    name = str(res.get("name") or "")[:60]
    link = str(res.get("searchUrl") or "")
    content._event(item, by, "Đăng lên Google Business qua API", f"{name} · ảnh: {photo_note}")
    publications.for_content(session, item, "DA_DANG", by, link if link.startswith("https://") else "",
                             level=1, ext_id=name, bundle_hash=b.hash)
    bundles.finish(session, key, {"by": by, "post": name})
    audit.log(session, user.id, "gbp.post", item.client_id, content_id=item.id, post=name)
    session.commit()
    return f"Đã đăng \"{item.title}\" lên Google Business."
