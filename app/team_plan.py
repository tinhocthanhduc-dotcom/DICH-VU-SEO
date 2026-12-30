"""Đội AI: Trưởng nhóm giao việc tuần cho từng vai (nghiên cứu, SEO, thiết kế, mạng xã hội, chiến dịch).

Tách từ team.py 29/12/2026, chỉ dời code. Gọi từ ngoài qua `app.team` như cũ (team.py gom lại mọi tên). Ba tên test
hay thay thế (auto, GOOGLE_POSTS, CAMPAIGN_JOBS) nằm ở team_base; tệp khác gọi qua `base.<tên>`, nên thay thế ở
team_base là có hiệu lực mọi nơi.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from . import audit, content, content_plan, opportunities, planner
from .clients import get_client
from .content import _event
from .printer_only import is_printer
from .update_guard import problem
from .errors import BusinessError
from .models import (OPPORTUNITY_KINDS, TEAM_KINDS, Client, ContentItem, ImageJob, MediaProject, ProductSheet,
                     Publication, SeoOpportunity, TeamTask, User, WebConnection, WebItem)
from .web_publish import today_vn
from . import daily_posts, one_lane, team_base as base  # noqa: F401
from .team_base import (  # noqa: F401
    ACTOR, DESIGN_DAYS, ONE_FLAG, PRODUCT_REPEAT_DAYS, RESCAN_HOURS, REVIEW_DAYS, Run, SHARE_DAYS, _task,
    fb_cap, fb_room, mxh_plan, plan_week_of, quota,
)

# ---------- Nghiên cứu ----------

def _research(session: Session, run: Run, today: date) -> None:
    c = run.client
    if not c.gsc_site:
        run.notes.append("Chưa nối Search Console nên vai Nghiên cứu chưa có số liệu Google.")
        return
    fresh = c.gsc_scanned_at and datetime.now(timezone.utc) - c.gsc_scanned_at < timedelta(hours=RESCAN_HOURS)
    if not fresh:
        opportunities.scan(session, c, today=today)
    n = len(opportunities.listing(session, c.id, limit=100))
    status, note = ("LOI", c.gsc_scan_error) if c.gsc_scan_error else ("XONG", f"Đang có {n} gợi ý tối ưu.")
    t = _task(session, c, run.week, "QUET_GSC", "", "Quét Search Console 28 ngày",
              "Mỗi tuần xem lại từ khóa và trang nào đang lên/xuống để giao việc sửa bài.",
              "Danh sách gợi ý tối ưu mới cho SEO.", today, status, note)
    if t:
        run.made.append(t)


# ---------- SEO ----------

def _gsc_reason(o: SeoOpportunity) -> str:
    what = OPPORTUNITY_KINDS.get(o.kind, o.kind)
    what = what[0] if isinstance(what, tuple) else what
    return (f"Search Console 28 ngày: \"{o.query}\" vị trí {o.position:.0f}, {o.impressions} lượt hiện, "
            f"{o.clicks} lượt bấm ({what}).")


def _gsc_update(session: Session, user: User, run: Run) -> None:
    """Gợi ý Search Console có bài trên web chiếm suất sửa bài cũ của tuần (nếu tuần chưa có bài sửa)."""
    c = run.client
    n = c.weekly_posts or 0
    if content_plan.updates_per_week(n) == 0 or session.get(WebConnection, c.id) is None:
        return
    end = run.week + timedelta(days=planner.WEEK_DAYS)
    week_items = [i for i in session.scalars(select(ContentItem).where(
        ContentItem.client_id == c.id, ContentItem.channel == "WEB",
        ContentItem.planned_date >= run.week, ContentItem.planned_date <= end,
        ContentItem.status != "DROPPED")) if i.purpose != planner.FIX_PURPOSE]
    if len(week_items) >= n or any(i.update_ref for i in week_items):
        return
    busy = {i.update_ref for i in session.scalars(select(ContentItem).where(
        ContentItem.client_id == c.id, ContentItem.update_ref != "", ContentItem.status != "PUBLISHED"))}
    for o in sorted(opportunities.listing(session, c.id, limit=100), key=lambda o: -o.impressions):
        if not o.wp_ref or o.wp_ref in busy:
            continue
        kind, wp_id = o.wp_ref.split(":")
        w = session.scalar(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == kind,
                                                 WebItem.wp_id == int(wp_id)))
        if w is None or w.kind != "post" or problem(w.kind, w.link, w.content):
            continue
        slots = planner._slots(run.week, n, {i.planned_date for i in week_items})
        day = slots[len(slots) // 2]
        item = content_plan.create_update_from_web(session, user, c, w, opportunities._keyword_for(session, c.id, o.query),
                                                   opportunities.advice(o), day)
        o.status, o.content_id = "DONE", item.id
        run.gsc[item.id] = o
        session.commit()
        return


def _content_task(session: Session, run: Run, item: ContentItem) -> None:
    o = run.gsc.get(item.id)
    if item.update_ref:
        kind = "BAI_SUA"
        if o is not None:
            reason = _gsc_reason(o)
            expected = (f"Sau 4 tuần: vị trí tốt hơn {o.position:.0f}, nhiều hơn {o.clicks} lượt bấm/28 ngày "
                        f"cho \"{o.query}\".")
        else:
            reason = " ".join(item.request_note.split())[:300] or "Bài cũ trên web cần chuẩn SEO."
            expected = "Điểm SEO bài tăng; sau 4 tuần xem lượt hiện của trang này trong Search Console."
    else:
        kind = "BAI_MOI"
        kw = item.keyword
        if kw is not None:
            area = f" ({kw.area})" if kw.area else ""
            reason = f"Từ khóa Đã chọn \"{kw.keyword}\"{area}, web chưa có bài cho từ khóa này."
            expected = f"Có trang cho \"{kw.keyword}\"; sau 4–8 tuần xem lượt hiện trong Search Console."
        else:
            reason, expected = "Bài đã có trong app, chưa xếp ngày.", "Đăng đúng lịch tuần."
    t = _task(session, run.client, run.week, kind, f"content:{item.id}", item.title, reason, expected,
              item.planned_date)
    if t:
        _event(item, ACTOR, "Giao việc", f"{TEAM_KINDS[kind][1]}: {reason}")
        run.made.append(t)


def _seo(session: Session, user: User, run: Run) -> None:
    c = run.client
    if not c.weekly_posts:
        run.notes.append("Khách chưa đặt số bài web mỗi tuần nên vai SEO không có việc.")
        return
    _gsc_update(session, user, run)
    planned = planner.plan_week(session, user, c.id, run.week)
    if planned.missing:
        run.notes.append(f"Thiếu {planned.missing} chủ đề: hết từ khóa Đã chọn, anh vào Từ khóa chọn thêm.")
    end = run.week + timedelta(days=planner.WEEK_DAYS)
    for item in session.scalars(select(ContentItem).where(
            ContentItem.client_id == c.id, ContentItem.channel == "WEB",
            ContentItem.planned_date >= run.week, ContentItem.planned_date <= end,
            ContentItem.status != "DROPPED").order_by(ContentItem.planned_date)):
        _content_task(session, run, item)
    session.commit()


def weak_posts(session: Session, client: Client, today: date) -> list[WebItem]:
    """Bài viết trên web điểm SEO dưới 80 sửa được, theo thứ tự nên sửa trước: dưới 50 có lượt hiện Google, dưới 50,
    50–79 nhiều lượt hiện, rồi điểm thấp trước. Bỏ bài đang có bài cập nhật hoặc vừa sửa trong 90 ngày."""
    from . import link_suggest, seo_score
    from .models import DupFix
    busy = content_plan._recently_updated(session, client.id, today)
    # bài đang nằm trong cặp trùng (chờ AI xem, đang gộp/tách, đã gộp) để phần Bài trùng lo, không viết lại riêng
    for a, b in session.execute(select(DupFix.a_ref, DupFix.b_ref).where(
            DupFix.client_id == client.id, DupFix.status.not_in(("BO_QUA", "DA_GO")))):
        busy |= {a, b}
    rows = []
    for w in session.scalars(select(WebItem).where(WebItem.client_id == client.id, WebItem.kind == "post",
                                                   WebItem.score.is_not(None), WebItem.score < seo_score.GOOD)):
        if f"{w.kind}:{w.wp_id}" in busy or problem(w.kind, w.link, w.content):
            continue
        if not link_suggest.topics(w):  # bài chính sách / lạc ngành (tử vi, AI...): không tốn lượt AI viết lại
            continue
        impr = int((w.gsc or {}).get("impr") or 0)
        rows.append(((w.score >= seo_score.FAIR, impr == 0, -impr, w.score, w.id), w))
    return [w for _k, w in sorted(rows, key=lambda r: r[0])]


def _fix_weak(session: Session, user: User, run: Run, n: int, today: date) -> None:
    """Sửa thêm bài điểm SEO thấp: tối đa n bài/tuần (hạn mức "sua"), rải đều Thứ 2–Thứ 7, không chiếm suất bài mới."""
    from . import seo_score
    c = run.client
    if n <= 0 or session.get(WebConnection, c.id) is None:
        return
    have = [t for t in session.scalars(select(TeamTask).where(TeamTask.client_id == c.id, TeamTask.week_start == run.week,
                                                             TeamTask.kind == "BAI_SUA"))
            if (t.data or {}).get("nguon") == "diem_thap"]
    left = n - len(have)
    if left <= 0:
        return
    days = planner.WEEK_DAYS
    for k, w in enumerate(weak_posts(session, c, today)[:left]):
        day = run.week + timedelta(days=((len(have) + k) * days) // n)
        impr = int((w.gsc or {}).get("impr") or 0)
        seen = f", Google cho hiện {impr} lần/28 ngày" if impr else ""
        why = f"Điểm SEO {w.score}/100{seen}"
        try:
            item = content_plan.create_update_from_web(session, user, c, w, None, why, day)
        except BusinessError as e:
            run.notes.append(f"Không tạo được bài sửa cho \"{w.title}\": {e.message}")
            continue
        item.purpose = planner.FIX_PURPOSE
        _event(item, ACTOR, "Giao việc", f"Sửa bài điểm SEO thấp, xếp ngày {day:%d/%m/%Y}")
        target = "dưới 50" if w.score < seo_score.FAIR else "dưới 80"
        t = _task(session, c, run.week, "BAI_SUA", f"content:{item.id}", item.title,
                  why + f" (bài {target} điểm).",
                  f"Điểm SEO từ 80 trở lên; sau 4 tuần xem lượt hiện trang này trong Search Console (hiện {impr}).",
                  day, data={"nguon": "diem_thap"})
        if t:
            run.made.append(t)
        session.commit()


# ---------- Thiết kế ----------

def _featured(session: Session, user: User, run: Run, n: int, today: date) -> None:
    from . import studio
    c = run.client
    if n <= 0:
        return
    picks, total = studio.picks_missing_featured(session, user, c.id, "post")
    if not picks:
        return
    try:
        _batch, made, skipped = studio.create_batch_from_web(session, user, c.id, picks[:n], "AI", "MEO")
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        run.notes.append(f"Ảnh đại diện: {e.message}")
        return
    for p in made:
        t = _task(session, c, run.week, "ANH_DD", f"media:{p.id}", p.source_title,
                  f"Bài trên web chưa có ảnh đại diện (còn {total} bài thiếu).",
                  "Bài có ảnh đại diện đúng khung thương hiệu, hiện đẹp khi chia sẻ và trên Google.",
                  today + timedelta(days=DESIGN_DAYS))
        if t:
            run.made.append(t)
    if skipped:
        run.notes.append("Ảnh đại diện bỏ qua: " + "; ".join(skipped[:3]))
    session.commit()


def product_dict(w: WebItem) -> dict:
    """Sản phẩm trên web (đã lấy về) thành dữ liệu Làm bộ ảnh, không gọi web lại."""
    return {"id": str(w.wp_id), "name": w.title, "text": w.content or w.excerpt, "image": w.featured_image,
            "gallery": "\n".join(w.gallery or []), "url": w.link,
            "specs": "\n".join(f"{v} | {lab}" for v, lab in (w.specs or []) if v)}


def _product_sets(session: Session, user: User, run: Run, n: int, today: date) -> None:
    from . import product_sets
    c = run.client
    if n <= 0 or session.get(WebConnection, c.id) is None:
        return
    have = set(session.scalars(select(ProductSheet.product_ref).where(ProductSheet.client_id == c.id)))
    rows = [w for w in session.scalars(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == "product"))
            if str(w.wp_id) not in have and w.featured_image and is_printer(w)]  # chỉ máy in (anh 29/12/2026)
    rows.sort(key=lambda w: (-int((w.gsc or {}).get("impr") or 0), -(w.modified_at or datetime.min.replace(
        tzinfo=timezone.utc)).timestamp()))
    for w in rows[:n]:
        impr = int((w.gsc or {}).get("impr") or 0)
        reason = (f"Sản phẩm có {impr} lượt hiện Google 28 ngày, chưa có bộ ảnh." if impr
                  else "Sản phẩm mới cập nhật trên web, chưa có bộ ảnh.")
        try:
            sheet = product_sets.create_set(session, user, c.id, product_dict(w))
        except BusinessError as e:
            if e.status == 403:
                raise
            session.rollback()
            run.notes.append(f"Bộ ảnh {w.title[:60]}: {e.message}")
            continue
        note = ""
        if not sheet.rows:  # bản đã lấy về chưa có thông số: hỏi lại trang sản phẩm trên web
            try:
                product_sets.refill_from_web(session, user, sheet.id)
            except BusinessError as e:
                if e.status == 403:
                    raise
                session.rollback()
                note = e.message
        if sheet.rows:
            reason += (f" Đã điền {len(sheet.rows)} dòng thông số từ web; AI trên Z2 tự đối chiếu và tick Đã xác nhận"
                       " (dòng lệch thì sửa theo web hoặc bỏ, có ghi lý do), ảnh xong thì tự duyệt và đưa lên web.")
        t = _task(session, c, run.week, "BO_ANH", f"sheet:{sheet.id}", w.title, reason,
                  "Trang sản phẩm đủ ảnh sản phẩm + thông số đã được AI đối chiếu với web.",
                  today + timedelta(days=DESIGN_DAYS), note=note)
        if t:
            run.made.append(t)
        session.commit()


def _links(session: Session, user: User, run: Run, n: int, today: date) -> None:
    """Đề xuất chèn link nội bộ (cụm chữ có sẵn trong bài cũ → bài liên quan): gom thành một phiếu mỗi tuần."""
    from . import link_suggest
    c = run.client
    if n <= 0 or session.get(WebConnection, c.id) is None:
        return
    link_suggest.refresh(session, c)
    rows = link_suggest.pending(session, c.id)[:n]
    if not rows:
        return
    t = _task(session, c, run.week, "LINK", "links", f"Chèn {len(rows)} link nội bộ vào bài cũ",
              f"{len(rows)} cụm chữ có sẵn trong bài cũ nói đúng chủ đề bài khác mà chưa dẫn link (ưu tiên bài ít "
              "được trỏ tới).", "Bài mồ côi có thêm đường dẫn từ bài khác, Google hiểu nhóm chủ đề tốt hơn.", today,
              "CHO_DUYET")
    if t:
        t.data, t.ready_at = {"ids": [r.id for r in rows]}, datetime.now(timezone.utc)
        run.made.append(t)
    session.commit()


def _dups(session: Session, run: Run, n: int, today: date) -> None:
    """Bài trùng chủ đề / ăn thịt từ khóa: mỗi cặp một phiếu, máy AI chọn Gộp / Tách hướng / Bỏ qua (app/dup_fix.py)."""
    from . import dup_fix
    for r in dup_fix.queue(session, run.client, n, run.week):
        reason = (f"Google cho hiện cả 2 bài cho \"{r.query}\"." if r.query
                  else f"Tiêu đề giống {round(r.similarity * 100)}%.")
        t = _task(session, run.client, run.week, "BAI_TRUNG", f"dup:{r.id}", f"{r.a_title} ↔ {r.b_title}", reason,
                  "Mỗi chủ đề chỉ còn một bài nhắm tới, Google không phân vân giữa hai bài của mình.", today)
        if t:
            run.made.append(t)
    session.commit()


# ---------- Mạng xã hội (đợt 3) ----------

def _social_links(session: Session, c: Client) -> set[str]:
    daily = daily_posts.item_ids(session, c.id)   # bài Zalo OA / Google hằng ngày không làm hết nguồn của Facebook
    return {u.rstrip("/") for i, u in session.execute(select(ContentItem.id, ContentItem.target_url).where(
        ContentItem.client_id == c.id, ContentItem.channel != "WEB", ContentItem.target_url != "")) if i not in daily}


def _share_sources(session: Session, c: Client, today: date) -> list[WebItem]:
    """Bài trên web mới đăng / mới cập nhật chưa có bài mạng xã hội dẫn về: mới nhất trước."""
    since = datetime.combine(today - timedelta(days=SHARE_DAYS), datetime.min.time(), tzinfo=timezone.utc)
    shared = _social_links(session, c)
    rows = session.scalars(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == "post",
                                                 WebItem.link != "", WebItem.modified_at >= since)
                           .order_by(WebItem.modified_at.desc()))
    return [w for w in rows if w.link.rstrip("/") not in shared]


def _product_sources(session: Session, c: Client, today: date) -> list[WebItem]:
    """Sản phẩm nên quảng bá: vừa đưa bộ ảnh lên web trước, rồi nhiều lượt hiện Google; bỏ sản phẩm vừa quảng bá."""
    since = datetime.combine(today - timedelta(days=PRODUCT_REPEAT_DAYS), datetime.min.time(), tzinfo=timezone.utc)
    recent = set(session.scalars(select(ContentItem.product_ref).where(
        ContentItem.client_id == c.id, ContentItem.channel != "WEB", ContentItem.product_ref != "",
        ContentItem.created_at >= since)))
    with_set = {s.product_ref for s in session.scalars(select(ProductSheet).where(ProductSheet.client_id == c.id))
                if (s.extra or {}).get("web")}
    rows = [w for w in session.scalars(select(WebItem).where(WebItem.client_id == c.id, WebItem.kind == "product",
                                                              WebItem.link != ""))
            if f"product:{w.wp_id}" not in recent]
    rows.sort(key=lambda w: (str(w.wp_id) not in with_set, -int((w.gsc or {}).get("impr") or 0), w.id))
    return rows


def _queue_write(item: ContentItem) -> None:
    from .models import WRITERS
    if item.ai_status is None and not item.body:
        item.ai_status, item.ai_changed_at = "QUEUED", datetime.now(timezone.utc)
        _event(item, ACTOR, f"Giao {WRITERS[item.client.ai_writer]} viết bài {item.channel.title()}")


def _share(session: Session, user: User, run: Run, w: WebItem, channel: str, day: date) -> TeamTask | None:
    from .models import CHANNELS
    c = run.client
    summary = " ".join((w.excerpt or (w.seo or {}).get("description", "")).split())[:600]
    note = f"Bài {CHANNELS[channel]} giới thiệu bài viết trên web, mời khách bấm đọc: {w.link}"
    if summary:
        note += f"\nTóm tắt bài web: {summary}"
    item = ContentItem(client_id=c.id, title=f"Chia sẻ: {w.title}"[:300], channel=channel, planned_date=day,
                       target_url=w.link, request_note=note + "\nCuối bài ghi đúng link trên, không tự thêm link khác.")
    session.add(item)
    _event(item, ACTOR, "Tạo bài chia sẻ bài web", w.link)
    session.flush()
    _queue_write(item)
    impr = int((w.gsc or {}).get("impr") or 0)
    reason = f"Bài web cập nhật {w.modified_at:%d/%m}, chưa có bài {CHANNELS[channel]} dẫn về." + (
        f" Đang có {impr} lượt hiện Google 28 ngày." if impr else "")
    return _task(session, c, run.week, "BAI_MXH", f"content:{item.id}", item.title, reason,
                 "Thêm lượt đọc bài web từ mạng xã hội; anh duyệt rồi đăng tay (app không tự đăng bài mạng xã hội).", day)


def _promote(session: Session, user: User, run: Run, w: WebItem, day: date) -> TeamTask | None:
    from . import product_post
    c = run.client
    try:
        item = product_post.start(session, user, c.id, w.wp_id, "FACEBOOK", day.isoformat())
    except BusinessError as e:
        if e.status == 403:
            raise
        session.rollback()
        run.notes.append(f"Quảng bá {w.title[:60]}: {e.message}")
        return None
    _queue_write(item)
    impr = int((w.gsc or {}).get("impr") or 0)
    reason = "Sản phẩm vừa có bộ ảnh trên web" if any(
        (s.extra or {}).get("web") for s in session.scalars(select(ProductSheet).where(
            ProductSheet.client_id == c.id, ProductSheet.product_ref == str(w.wp_id)))) else "Sản phẩm đang bán trên web"
    reason += f", {impr} lượt hiện Google 28 ngày." if impr else ", chưa quảng bá trên mạng xã hội 60 ngày qua."
    return _task(session, c, run.week, "BAI_MXH", f"content:{item.id}", f"Giới thiệu: {w.title}", reason,
                 "Khách trên Facebook/Zalo bấm xem trang sản phẩm; anh duyệt rồi đăng tay.", day)


def _social(session: Session, user: User, run: Run, n: int) -> None:
    c = run.client
    if n <= 0:
        return
    shares = _share_sources(session, c, run.week)
    products = _product_sources(session, c, run.week)
    used = _mxh_count(session, c, run.week)
    plan = mxh_plan(c, used + n)
    room = fb_room(session, c, run.week) - (session.scalar(select(func.count(ContentItem.id)).where(
        ContentItem.client_id == c.id, ContentItem.channel == "FACEBOOK", ContentItem.one_plan_id.is_(None),
        ContentItem.status.in_(content.DROPPABLE), ContentItem.planned_date >= run.week,
        ContentItem.planned_date < run.week + timedelta(days=7))) or 0)
    full = False
    for i in range(used, used + n):
        source, channel, weekday = plan[i]
        if channel == "GOOGLE" and not base.GOOGLE_POSTS:
            continue
        if channel == "FACEBOOK":
            if room <= 0:   # đủ số bài Facebook của tuần (tính cả bài ONE giao): không soạn thêm
                full = True
                continue
            room -= 1
        day = run.week + timedelta(days=weekday)
        if channel == "GOOGLE" and one_lane.decided(session, c.id, channel, day):
            continue  # anh đã duyệt bài Google ONE giao cho ngày đó (mỗi ngày một bài): không soạn thêm bài thứ hai
        order = [source, "product" if source == "share" else "share"]
        t = None
        for src in order:
            if src == "share" and shares:
                t = _share(session, user, run, shares.pop(0), channel, day)
            elif src == "product" and products:
                if channel != "FACEBOOK":   # suất Google hết bài web để chia sẻ: bài giới thiệu là bài Facebook
                    if room <= 0:
                        full = True
                        continue
                    room -= 1
                t = _promote(session, user, run, products.pop(0), day)
            if t:
                break
        if t is None:
            if not shares and not products:
                run.notes.append("Mạng xã hội: hết bài web mới và sản phẩm cần quảng bá cho tuần này.")
                break
            continue
        run.made.append(t)
        session.commit()
        mine = session.get(ContentItem, int(t.ref.split(":")[1]))
        one_lane.give_way(session, user, c.id, mine.channel, day, run.week)  # bài ONE chưa duyệt nhường ngày
    if full:
        run.notes.append(f"Facebook: tuần này đã đủ {fb_cap(c)} bài (tính cả bài ONE giao đã duyệt), không soạn thêm.")


def _reviews(session: Session, run: Run, today: date) -> None:
    """Đánh giá Google app tự đọc về hoặc anh dán vào (máy trên Z2 soạn trả lời): mỗi đánh giá một phiếu để theo dõi tới khi đăng."""
    from .models import ReviewReply
    c = run.client
    since = datetime.combine(today - timedelta(days=REVIEW_DAYS), datetime.min.time(), tzinfo=timezone.utc)
    have = set(session.scalars(select(TeamTask.ref).where(TeamTask.client_id == c.id, TeamTask.kind == "DANH_GIA")))
    for r in session.scalars(select(ReviewReply).where(ReviewReply.client_id == c.id,
                                                       ReviewReply.status.not_in(("DA_DANG", "BO_QUA")),
                                                       ReviewReply.created_at >= since).order_by(ReviewReply.id)):
        ref = f"review:{r.id}"
        if ref in have:
            continue
        who = r.author or "Khách"
        t = _task(session, c, run.week, "DANH_GIA", ref, f"Trả lời đánh giá {r.stars} sao của {who}"[:300],
                  f"Đánh giá Google {r.stars} sao chưa trả lời." + (" Đánh giá thấp: trả lời sớm, mời liên hệ."
                                                                     if r.stars <= 3 else ""),
                  ("Khách thấy cửa hàng trả lời; anh đọc, sửa rồi bấm Duyệt và đăng lên Google." if r.google_review_id else
                   "Khách thấy cửa hàng trả lời; anh đọc, sửa rồi chép lên Google và bấm Đã đăng."), today + timedelta(days=2))
        if t:
            run.made.append(t)
    session.commit()


# ---------- Chạy ----------

# ---------- Giám đốc chiến dịch (Growth OS Đợt 3) ----------

def _campaign_jobs(session: Session, run: Run) -> None:
    """Mỗi dòng kế hoạch đã duyệt của tuần này thành một phiếu. Chiến dịch tạm dừng thì không giao việc mới."""
    from . import campaign_ai
    from .models import Campaign
    if not base.CAMPAIGN_JOBS:
        return
    for c in session.scalars(select(Campaign).where(Campaign.client_id == run.client.id, Campaign.status == "DANG_CHAY")
                             .order_by(Campaign.id)):
        if c.paused:
            run.notes.append(f"Chiến dịch {c.code} đang tạm dừng: không giao việc mới.")
            continue
        plan = None
        for i, row in campaign_ai.weekly_rows(session, c, run.week):
            from .campaigns import PLAN_CHANNELS, approved_plan
            plan = plan or approved_plan(session, c)
            chan = PLAN_CHANNELS.get(row.get("channel", ""), "")
            t = _task(session, run.client, run.week, "VIEC_CD", f"cd:{c.id}:{i}",
                      f"{c.code}: {row['title']}" + (f" ({chan})" if chan else ""),
                      f"Kế hoạch chiến dịch {c.code} bản {plan.version} đã duyệt, {row['when']}.",
                      "Làm xong trong tuần; bài đăng vẫn qua duyệt như thường, đăng xong dán link.",
                      run.week + timedelta(days=6), data={"campaign_id": c.id, "channel": row.get("channel", "")})
            if t:
                run.made.append(t)


def finish(session: Session, user: User, task_id: int) -> TeamTask:
    """Phiếu việc chiến dịch: người làm bấm Xong (máy không tự biết việc ngoài app đã xong chưa)."""
    t = session.get(TeamTask, task_id)
    if t is None:
        raise BusinessError("NOT_FOUND", "Không thấy phiếu này.", status=404)
    get_client(session, user, t.client_id)
    if t.kind != "VIEC_CD":
        raise BusinessError("INVALID", "Phiếu này tự theo bài / ảnh, không bấm Xong tay.", status=400)
    t.status, t.note, t.done_at = "XONG", f"{user.full_name} báo xong.", datetime.now(timezone.utc)
    session.commit()
    return t


def run_client(session: Session, user: User, client_id: int, today: date | None = None, force: bool = False) -> Run:
    """Trưởng nhóm giao việc tuần kế hoạch cho một khách. Đội AI tắt thì không làm gì (trừ khi bấm tay, force)."""
    c = get_client(session, user, client_id)
    today = today or today_vn()
    run = Run(c, plan_week_of(today))
    if not (c.team_on or force):
        return run
    q = quota(c)
    _research(session, run, today)
    _seo(session, user, run)
    _featured(session, user, run, q["anh_dd"] - _count(session, c, run.week, "ANH_DD"), today)
    _product_sets(session, user, run, q["bo_anh"] - _count(session, c, run.week, "BO_ANH"), today)
    _links(session, user, run, q["link"], today)
    _dups(session, run, q["trung"] - _count(session, c, run.week, "BAI_TRUNG"), today)
    _fix_weak(session, user, run, q["sua"], today)  # sau Bài trùng: bài đang trong cặp trùng không sửa riêng
    _social(session, user, run, q["mxh"] - _mxh_count(session, c, run.week))
    daily_posts.fill(session, run, today)   # sau _social: bài Google thứ Bảy đã có thì ngày đó thôi
    _reviews(session, run, today)
    _campaign_jobs(session, run)
    audit.log(session, user.id, "team.run", c.id, week=run.week.isoformat(), tasks=[t.id for t in run.made])
    session.commit()
    return run


def _count(session: Session, c: Client, week: date, kind: str) -> int:
    return len(session.scalars(select(TeamTask.id).where(TeamTask.client_id == c.id, TeamTask.week_start == week,
                                                         TeamTask.kind == kind)).all())


def _mxh_count(session: Session, c: Client, week: date) -> int:
    """Suất "Bài mạng xã hội" đã giao trong tuần: không tính bài hằng ngày (hạn mức riêng) và bài ONE giao."""
    return sum(1 for t in session.scalars(select(TeamTask).where(
        TeamTask.client_id == c.id, TeamTask.week_start == week, TeamTask.kind == "BAI_MXH"))
        if not daily_posts.is_daily(t) and not (t.data or {}).get(ONE_FLAG))


def run_all(session: Session, owner: User, today: date | None = None) -> list[Run]:
    ids = list(session.scalars(select(Client.id).where(Client.status == "ACTIVE", Client.team_on).order_by(Client.code)))
    return [run_client(session, owner, cid, today) for cid in ids]
