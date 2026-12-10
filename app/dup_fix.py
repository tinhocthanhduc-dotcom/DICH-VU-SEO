"""Xử lý bài trùng chủ đề / ăn thịt từ khóa (anh Tuấn chốt 18/11/2026, "Như đề xuất").

Trang Điểm SEO chỉ phát hiện cặp bài trùng. Ở đây Đội AI xử lý từng cặp (bài viết với bài viết):

1. Mỗi tuần Trưởng nhóm lấy tối đa `trung` cặp (mặc định 3) chưa xử lý: cặp Google cho hiện cùng từ khóa trước, rồi
   cặp tiêu đề giống nhất. Mỗi cặp một phiếu BAI_TRUNG; máy AI trên Z2 đọc 2 bài và chọn 1 trong 3 cách:
   - GOP (gộp): 2 bài cùng ý. Bài mạnh (theo số liệu Google, điểm SEO, độ dài) được viết lại, gom phần hay của bài yếu.
   - TACH (tách hướng): tiêu đề giống nhưng ý khác. Bài yếu được viết lại theo hướng mới, đổi tiêu đề.
   - BO_QUA: không phải trùng (khác sản phẩm / dịch vụ). Cặp không hiện lại ở Điểm SEO.
2. Bản viết lại là bài cập nhật bình thường (phiếu BAI_SUA): đi đường tự đăng sau 24h có Zalo báo + Hoãn như cũ.
3. Gộp: bài mạnh đã thay xong thì sinh phiếu CHUYEN_301 chờ anh duyệt tay (KHÔNG BAO GIỜ tự chạy). Bấm duyệt: web ghi
   chuyển hướng 301 bài yếu → bài mạnh (plugin thanhduc-tools 1.8.6.1), bài yếu về nháp (không xóa). Link nội bộ trỏ
   vào bài yếu được web đổi sang bài mạnh lúc hiển thị. Hoàn tác: xóa chuyển hướng, đăng lại bài yếu.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import Client, ContentItem, DupFix, TeamTask, User, WebConnection, WebItem

KIND = "PHAN_LOAI_TRUNG"   # loại việc AI (ai_runs / ai_gate / máy Z2)
STUCK_MINUTES = 30
TEXT_CHARS = 2500           # mỗi bài gửi máy tối đa chừng này chữ
MERGE_WEAK_CHARS = 3500     # phần bài yếu gộp vào nguồn cho máy viết lại bài mạnh
ACTIVE = ("CHO_AI", "DANG_AI", "LOI", "DANG_SUA", "CHO_301")
HIDDEN = ("BO_QUA", "XONG")  # cặp đã xử lý: không hiện lại trong danh sách trùng của Điểm SEO
REDIRECT_PATH = "thanhduc-tools/v1/chuyen-huong"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def ref_of(w: WebItem) -> str:
    return f"{w.kind}:{w.wp_id}"


def pair_key(a: str, b: str) -> str:
    return "|".join(sorted((a, b)))


def _item(session: Session, client_id: int, ref: str) -> WebItem | None:
    kind, _, wp = ref.partition(":")
    if not wp.isdigit():
        return None
    return session.scalar(select(WebItem).where(WebItem.client_id == client_id, WebItem.kind == kind,
                                                WebItem.wp_id == int(wp)))


def strength(w: WebItem) -> tuple:
    """Bài nào mạnh hơn: lượt bấm, lượt hiện Google 28 ngày, điểm SEO, độ dài, rồi bài cũ hơn (mã nhỏ)."""
    g = w.gsc or {}
    return (int(g.get("clicks") or 0), int(g.get("impr") or 0), w.score or 0, len(w.content or ""), -w.wp_id)


# ---------- Tìm cặp ----------

def candidates(session: Session, client: Client) -> list[tuple[float, WebItem, WebItem, str]]:
    """Cặp bài viết đang trùng: (độ giống, bài a, bài b, từ khóa Google cho hiện cả hai). Cặp có từ khóa chung lên đầu."""
    from . import internal_links, seo_score
    from .update_guard import problem
    items = list(session.scalars(select(WebItem).where(WebItem.client_id == client.id)))
    posts = {w.id: w for w in items if w.kind == "post" and not problem(w.kind, w.link, w.content)}
    host = internal_links.site_host(session, client)
    by_link = {internal_links.norm(w.link, host): w for w in posts.values() if w.link}
    # 10/12/2026: bài viết tranh từ khóa với trang dịch vụ / danh mục sản phẩm (vd "Máy in cũ") cũng xử lý, nhưng chỉ
    # Tách hướng bài viết hoặc Bỏ qua (mixed). Trang chủ, trang hệ thống, trang dựng kéo thả: không bao giờ.
    for w in items:
        if w.kind in ("page", "product_cat") and w.link and not problem(w.kind, w.link, w.content):
            by_link.setdefault(internal_links.norm(w.link, host), w)
    out: dict[str, tuple[float, WebItem, WebItem, str]] = {}
    sim = {pair_key(ref_of(a), ref_of(b)): s for s, a, b in seo_score.dup_pairs(list(posts.values()))}
    for w in posts.values():
        for c in w.conflicts or []:
            o = by_link.get(internal_links.norm(c.get("other", ""), host))
            if o is None or o.id == w.id:
                continue
            k = pair_key(ref_of(w), ref_of(o))
            if k not in out:
                out[k] = (sim.get(k, 0.0), w, o, str(c.get("query") or "")[:300])
    for s, a, b in seo_score.dup_pairs(list(posts.values())):
        k = pair_key(ref_of(a), ref_of(b))
        out.setdefault(k, (s, a, b, ""))
    # Cặp Google cho hiện cùng từ khóa trước; trong đó cặp nhiều lượt hiện nhất trước (10/12/2026: các cặp "máy in cũ",
    # "thu mua máy in" đang tranh nhau nhiều lượt hiện nhất), rồi độ giống tiêu đề.
    return sorted(out.values(), key=lambda x: (not x[3], -(_impr(x[1]) + _impr(x[2])), -x[0]))


def _impr(w: WebItem) -> int:
    return int((w.gsc or {}).get("impr") or 0)


def mixed(r: DupFix) -> bool:
    """Cặp bài viết ↔ trang / danh mục: chỉ Tách hướng bài viết hoặc Bỏ qua, không Gộp, không 301."""
    return not (r.a_ref.startswith("post:") and r.b_ref.startswith("post:"))


def hidden_keys(session: Session, client_id: int) -> set[str]:
    return set(session.scalars(select(DupFix.pair_key).where(DupFix.client_id == client_id,
                                                             DupFix.status.in_(HIDDEN))))


def rows(session: Session, client_id: int) -> list[DupFix]:
    order = {k: i for i, k in enumerate(("CHO_301", "LOI", "DANG_SUA", "DANG_AI", "CHO_AI", "XONG", "DA_GO", "BO_QUA"))}
    out = list(session.scalars(select(DupFix).where(DupFix.client_id == client_id)))
    return sorted(out, key=lambda r: (order.get(r.status, 9), -r.id))


def _busy_refs(session: Session, client_id: int) -> set[str]:
    """Bài đang nằm trong cặp khác chưa xong, hoặc đang có bản sửa trong app: không lấy thêm cặp đụng bài đó."""
    busy = set()
    for r in session.scalars(select(DupFix).where(DupFix.client_id == client_id, DupFix.status.in_(ACTIVE))):
        busy |= {r.a_ref, r.b_ref}
    busy |= set(session.scalars(select(ContentItem.update_ref).where(
        ContentItem.client_id == client_id, ContentItem.update_ref != "", ContentItem.status != "PUBLISHED")))
    return busy


def queue(session: Session, client: Client, n: int, week: date | None = None) -> list[DupFix]:
    """Ghi tối đa n cặp mới chờ máy AI xem. Cặp đã từng xử lý (bất kỳ trạng thái nào) không lấy lại."""
    if n <= 0 or session.get(WebConnection, client.id) is None:
        return []
    have = set(session.scalars(select(DupFix.pair_key).where(DupFix.client_id == client.id)))
    busy = _busy_refs(session, client.id)
    made = []
    for s, a, b, query in candidates(session, client):
        if len(made) >= n:
            break
        ra, rb = ref_of(a), ref_of(b)
        k = pair_key(ra, rb)
        if k in have or ra in busy or rb in busy:
            continue
        if a.kind != "post":
            strong = a        # cặp lẫn trang / danh mục: luôn viết lại bài viết, giữ nguyên trang
        elif b.kind != "post":
            strong = b
        else:
            strong = a if strength(a) >= strength(b) else b
        r = DupFix(client_id=client.id, pair_key=k, a_ref=ra, b_ref=rb, a_title=a.title[:500], b_title=b.title[:500],
                   a_link=a.link[:1000], b_link=b.link[:1000], similarity=round(float(s), 2), query=query,
                   strong_ref=ref_of(strong), status="CHO_AI", ai_by=(client.ai_writer or "CODEX").lower(),
                   ai_changed_at=_now(), week_start=week)
        session.add(r)
        session.flush()
        made.append(r)
        busy |= {ra, rb}
    return made


# ---------- Máy AI trên Z2 ----------

def _text(w: WebItem | None) -> str:
    from .content_plan import _source
    return _source(w.content if w is not None else "")[:TEXT_CHARS] or "(không lấy được chữ bài này)"


def _facts(w: WebItem | None) -> str:
    if w is None:
        return "không còn trên web"
    g = w.gsc or {}
    qs = ", ".join(f"\"{q[0]}\"" for q in (g.get("queries") or [])[:5])
    return (f"Google 28 ngày: {g.get('clicks', 0)} lượt bấm, {g.get('impr', 0)} lượt hiện, vị trí {g.get('pos', 0)}"
            + (f"; từ khóa đang hiện: {qs}" if qs else "") + f". Điểm SEO {w.score if w.score is not None else '?'}/100.")


def prompt(session: Session, r: DupFix) -> str:
    wa, wb = _item(session, r.client_id, r.a_ref), _item(session, r.client_id, r.b_ref)
    strong = "A" if r.strong_ref == r.a_ref else "B"
    if mixed(r):
        weak = "B" if strong == "A" else "A"
        options = [
            f"Bài {strong} là trang dịch vụ / danh mục sản phẩm, giữ nguyên. Bài {weak} là bài viết. Chọn MỘT cách xử lý:",
            f"- TACH: viết lại bài {weak} theo hướng riêng (vd. kinh nghiệm, hỏi đáp, so sánh, báo lỗi) để không tranh "
            f"từ khóa mua/bán với trang {strong}, đổi tiêu đề, trong bài dẫn link sang trang {strong}.",
            "- BO_QUA: hai trang phục vụ nhu cầu khác nhau rõ ràng, để nguyên.",
            "KHÔNG chọn GOP với cặp này. Khi phân vân, chọn TACH.",
        ]
    else:
        options = [
            "Chọn MỘT cách xử lý:",
            "- GOP: hai bài trả lời cùng một nhu cầu của người tìm (cùng dịch vụ / sản phẩm / câu hỏi, chỉ khác chữ). Bài "
            "mạnh sẽ được viết lại gom phần hay của bài yếu, bài yếu chuyển hướng 301 về bài mạnh.",
            "- TACH: tiêu đề giống nhưng thật ra nói hai chuyện khác (vd. một bài báo lỗi, một bài báo giá). Bài yếu sẽ "
            "được viết lại theo hướng riêng, đổi tiêu đề để không tranh với bài kia.",
            "- BO_QUA: không phải trùng (khác sản phẩm, khác dịch vụ, khác hãng/quận rõ ràng), để nguyên cả hai.",
            f"Theo số liệu, bài mạnh hơn là bài {strong}. Khi phân vân giữa GOP và TACH, chọn TACH (an toàn hơn).",
        ]
    lines = [
        f"Bạn là chuyên viên SEO của {r.client.name} (cửa hàng ở TP.HCM). Hai bài dưới đây trên web của khách bị phát hiện "
        "trùng chủ đề" + (f" (Google cho hiện cả hai cho từ khóa \"{r.query}\")" if r.query else
                          f" (tiêu đề giống {round(r.similarity * 100)}%)") + ".",
        *options,
        "",
        f"BÀI A: {r.a_title}\nLink: {r.a_link}\n{_facts(wa)}\nNội dung:\n{_text(wa)}",
        "",
        f"BÀI B: {r.b_title}\nLink: {r.b_link}\n{_facts(wb)}\nNội dung:\n{_text(wb)}",
        "",
        "TRẢ VỀ ĐÚNG MẪU SAU (không thêm lời bình):",
        "CACH: GOP hoặc TACH hoặc BO_QUA",
        "LY_DO: <một câu, vì sao>",
        "HUONG_MOI: <chỉ khi TACH: hướng chủ đề mới và tiêu đề gợi ý cho bài yếu; GOP/BO_QUA để trống>",
    ]
    return "\n".join(lines)


def parse(answer: str) -> tuple[str, str, str]:
    text = (answer or "").replace("\r\n", "\n").replace("**", "")
    m = re.search(r"^\s*C[AÁ]CH\s*:\s*([A-Z_ ]+)", text, flags=re.M | re.I)
    action = re.sub(r"\s+", "_", m.group(1).strip().upper()) if m else ""
    action = {"GỘP": "GOP", "TÁCH": "TACH", "BOQUA": "BO_QUA"}.get(action, action)
    if action not in ("GOP", "TACH", "BO_QUA"):
        raise BusinessError("BAD_ANSWER", "AI không trả về CACH: GOP / TACH / BO_QUA")
    m = re.search(r"^\s*L[YÝ]_?\s*DO\s*:\s*(.+)$", text, flags=re.M | re.I)
    reason = m.group(1).strip()[:600] if m else ""
    m = re.search(r"^\s*H[UƯ][OƠ]NG_?\s*M[OỚ]I\s*:\s*(.*)$", text, flags=re.M | re.I)
    angle = m.group(1).strip()[:600] if m else ""
    if action == "TACH" and len(angle) < 10:
        raise BusinessError("BAD_ANSWER", "Chọn TACH nhưng không ghi hướng chủ đề mới")
    return action, reason, angle


def take(session: Session, may: str, limit: int = 3) -> list[dict]:
    from . import ai_gate
    if may not in ("codex", "claude"):
        raise BusinessError("BAD_MACHINE", "Tên máy phải là codex hoặc claude.")
    session.execute(update(DupFix).where(DupFix.status == "DANG_AI",
                                         DupFix.ai_changed_at < _now() - timedelta(minutes=STUCK_MINUTES))
                    .values(status="CHO_AI"))
    blocked = ai_gate.blocked_client_ids(session)
    out = []
    for r in session.scalars(select(DupFix).where(DupFix.status == "CHO_AI", DupFix.ai_by == may)
                             .order_by(DupFix.id).with_for_update(skip_locked=True).limit(20)).all():
        if r.client_id in blocked:
            continue
        if not ai_gate.admit(session, r.client, KIND, r.id):
            blocked.add(r.client_id)
            continue
        r.status, r.ai_changed_at, r.ai_error = "DANG_AI", _now(), ""
        out.append({"id": r.id, "loai": KIND, "ten": f"{r.client.code} · bài trùng · {r.a_title[:60]}",
                    "lenh": prompt(session, r)})
        if len(out) >= limit:
            break
    session.commit()
    return out


def _running(session: Session, row_id: int) -> DupFix:
    r = session.get(DupFix, row_id)
    if r is None or r.status != "DANG_AI":
        raise BusinessError("NOT_RUNNING", "Cặp bài này không còn chờ máy.", status=409)
    return r


def submit(session: Session, row_id: int, answer: str) -> dict:
    r = _running(session, row_id)
    try:
        action, reason, angle = parse(answer)
    except BusinessError as e:
        r.status, r.ai_error, r.ai_changed_at = "LOI", e.message, _now()
        session.commit()
        return {"ok": False, "ly_do": e.message}
    owner = _owner(session)
    try:
        apply(session, owner, r, action, reason, angle, "Đội AI")
    except BusinessError as e:
        session.rollback()
        r = session.get(DupFix, row_id)
        r.status, r.ai_error, r.ai_changed_at = "LOI", e.message[:300], _now()
        session.commit()
        return {"ok": False, "ly_do": e.message}
    return {"ok": True}


def fail(session: Session, row_id: int, reason: str) -> None:
    r = _running(session, row_id)
    r.status, r.ai_error, r.ai_changed_at = "LOI", (reason or "Máy báo lỗi.")[:300], _now()
    session.commit()


def _owner(session: Session) -> User:
    u = session.scalar(select(User).where(User.role == "owner", User.active).order_by(User.id).limit(1))
    if u is None:
        raise BusinessError("NO_OWNER", "Chưa có tài khoản Chủ để ghi bài viết lại.")
    return u


# ---------- Làm theo cách đã chọn ----------

def _week(r: DupFix) -> date:
    from .team import plan_week_of
    from .web_publish import today_vn
    return r.week_start or plan_week_of(today_vn())


def apply(session: Session, user: User, r: DupFix, action: str, reason: str = "", angle: str = "",
          by: str = "") -> DupFix:
    """Ghi cách xử lý; Gộp / Tách hướng tạo bài cập nhật (phiếu BAI_SUA, tự đăng theo chính sách) cho máy viết lại."""
    from . import content_plan
    from .content import _event
    from .team import ACTOR, _queue_write, _task
    from .web_publish import today_vn
    if action not in ("GOP", "TACH", "BO_QUA"):
        raise BusinessError("BAD_ACTION", "Cách xử lý không hợp lệ.")
    if action == "GOP" and mixed(r):
        raise BusinessError("NO_MERGE", "Cặp bài viết với trang / danh mục sản phẩm: chỉ Tách hướng bài viết hoặc Bỏ qua.")
    if r.status in ("DANG_SUA", "CHO_301", "XONG", "DA_GO") and r.action:
        raise BusinessError("ALREADY", "Cặp này đã xử lý rồi.")
    r.action, r.reason, r.new_angle, r.decided_by, r.ai_error = action, reason, angle, by or user.full_name, ""
    r.ai_changed_at = _now()
    if action == "BO_QUA":
        r.status = "BO_QUA"
        audit.log(session, user.id, "dup.skip", r.client_id, dup_id=r.id, by=r.decided_by)
        session.commit()
        return r
    strong_ref, weak_ref = r.strong_ref, r.weak_ref
    target_ref = strong_ref if action == "GOP" else weak_ref
    w = _item(session, r.client_id, target_ref)
    if w is None:
        raise BusinessError("NOT_ON_WEB", "Bài cần viết lại không còn trong Bài trên web. Bấm \"Lấy bài từ web\" rồi thử lại.")
    other_title, other_link = r.side(weak_ref if action == "GOP" else strong_ref)
    if action == "GOP":
        weak = _item(session, r.client_id, weak_ref)
        qs = ", ".join(f"\"{q[0]}\"" for q in ((weak.gsc or {}).get("queries") or [])[:5]) if weak else ""
        note = (f"Gộp bài trùng: gom phần hay, còn thiếu của bài \"{other_title}\" vào bài này (bài kia sẽ chuyển hướng "
                f"301 về đây)" + (f"; phủ thêm các từ khóa bài kia đang có: {qs}" if qs else ""))
    else:
        note = (f"Tách hướng để khỏi trùng bài \"{other_title}\": {angle}. Đổi tiêu đề theo hướng mới, không lặp nội "
                "dung bài kia")
    item = content_plan.create_update_from_web(session, user, r.client, w, None, note, today_vn())
    if action == "GOP" and weak is not None:
        from .content_plan import SOURCE_CHARS, _source
        merged = (_source(w.content)[:SOURCE_CHARS - MERGE_WEAK_CHARS - 200]
                  + f"\n\nBÀI TRÙNG SẼ GỘP VÀO BÀI NÀY ({other_title}):\n" + _source(weak.content)[:MERGE_WEAK_CHARS])
        item.update_source = merged[:SOURCE_CHARS]
    _queue_write(item)
    _event(item, ACTOR, "Xử lý bài trùng", f"{r.decided_by} chọn: {'Gộp' if action == 'GOP' else 'Tách hướng'}. {reason}")
    r.content_id, r.status = item.id, "DANG_SUA"
    t = _task(session, r.client, _week(r), "BAI_SUA", f"content:{item.id}", item.title,
              ("Gộp bài trùng chủ đề" if action == "GOP" else "Tách hướng bài trùng chủ đề")
              + f" với \"{other_title}\"" + (f" (cùng hiện cho \"{r.query}\")" if r.query else "") + ".",
              "Chỉ còn một bài nhắm chủ đề này; sau 4 tuần xem vị trí trong Search Console.", today_vn())
    if t:
        t.data = {**(t.data or {}), "dup": r.id}
    audit.log(session, user.id, "dup.apply", r.client_id, dup_id=r.id, cach=action, content_id=item.id)
    session.commit()
    return r


def advance(session: Session, client_ids: list[int]) -> None:
    """Bài viết lại đã thay trên web: Tách hướng thì xong; Gộp thì sinh phiếu CHUYEN_301 (tự chạy sau giờ chờ nếu qua
    redirect_block, không thì chờ Chủ bấm)."""
    from .team import _task
    from .web_publish import today_vn
    changed = False
    for r in session.scalars(select(DupFix).where(DupFix.client_id.in_(client_ids or [0]), DupFix.status == "DANG_SUA")):
        item = session.get(ContentItem, r.content_id) if r.content_id else None
        if item is None:
            r.status, r.ai_error, changed = "LOI", "Bài viết lại đã bị xóa trong app.", True
            continue
        if item.status != "PUBLISHED":
            continue
        changed = True
        if r.action == "TACH":
            r.status = "XONG"
            continue
        r.status = "CHO_301"
        weak_title, weak_link = r.side(r.weak_ref)
        strong_title, strong_link = r.side(r.strong_ref)
        t = _task(session, r.client, _week(r), "CHUYEN_301", f"dup:{r.id}", f"Gộp: {weak_title} → {strong_title}",
                  f"Bài \"{strong_title}\" đã viết lại gom nội dung bài trùng. Bước cuối: chuyển hướng 301 {weak_link} "
                  f"→ {strong_link}, bài yếu về nháp (không xóa, có Hoàn tác).",
                  "Google dồn tín hiệu của 2 bài về 1 bài; sau 4 tuần bài giữ lại lên vị trí tốt hơn.", today_vn(),
                  "CHO_DUYET")
        if t:
            t.ready_at = _now()
    if changed:
        session.commit()


def redirect_block(session: Session, r: DupFix) -> str:
    """Vì sao KHÔNG được tự chuyển hướng 301 cặp này (anh Tuấn 10/12/2026 cho tự duyệt 301, giữ rào an toàn).
    Trống = được tự chạy sau giờ chờ (Zalo báo trước, có Hoãn). Có chữ = chờ Chủ bấm tay."""
    from .update_guard import path_of, problem
    if r.status != "CHO_301":
        return "chưa tới bước chuyển hướng"
    weak, strong = _item(session, r.client_id, r.weak_ref), _item(session, r.client_id, r.strong_ref)
    if weak is None or strong is None:
        return "một trong 2 bài không còn trong Bài trên web"
    if mixed(r):
        return "cặp bài viết với trang / danh mục: không chuyển hướng"
    if weak.kind != "post" or strong.kind != "post":
        return "chỉ tự chuyển hướng bài viết sang bài viết (không đụng trang, sản phẩm)"
    wl, sl = r.side(r.weak_ref)[1], r.side(r.strong_ref)[1]
    if not path_of(wl) or not path_of(sl) or not path_of(weak.link) or not path_of(strong.link):
        return "đường dẫn là trang chủ"
    if path_of(wl) == path_of(sl):
        return "2 bài cùng đường dẫn"
    if problem(strong.kind, strong.link, strong.content):
        return "bài giữ lại không còn đăng trên web"
    if problem(weak.kind, weak.link, weak.content):
        return "bài sẽ chuyển hướng không còn đăng trên web"
    products = set(session.scalars(select(WebItem.link).where(WebItem.client_id == r.client_id,
                                                              WebItem.kind == "product")))
    if any(path_of(p) == path_of(wl) for p in products if p):
        return "đường dẫn bài yếu trùng trang sản phẩm đang bán"
    wc, sc = int((weak.gsc or {}).get("clicks") or 0), int((strong.gsc or {}).get("clicks") or 0)
    if wc > sc:
        return f"bài sẽ chuyển có nhiều lượt bấm Google hơn bài giữ lại ({wc} > {sc})"
    return ""


def task_state(session: Session, t: TeamTask) -> tuple[str, str]:
    """Trạng thái phiếu Đội AI gắn cặp bài (ref dup:<id>)."""
    r = session.get(DupFix, int(t.ref.split(":")[1]))
    if r is None:
        return "BO", "Cặp bài đã bị xóa."
    if t.kind == "CHUYEN_301":
        if r.status == "CHO_301":
            why = redirect_block(session, r)
            return "CHO_DUYET", (f"Chờ Chủ duyệt tay: {why}." if why else
                                 "Tự chuyển hướng sau giờ chờ (Zalo báo trước); anh bấm Duyệt ngay, hoặc Hoãn.")
        return {"XONG": ("XONG", ""),
                "DA_GO": ("BO", "Đã hoàn tác chuyển hướng."), "BO_QUA": ("BO", "Đã bỏ qua cặp này.")
                }.get(r.status, (t.status, t.note))
    if r.status in ("CHO_AI", "DANG_AI"):
        return "GIAO", "Máy trên Z2 đang đọc 2 bài."
    if r.status == "LOI":
        return "LOI", r.ai_error[:300]
    from .models import DUP_ACTIONS
    return "XONG", f"{DUP_ACTIONS.get(r.action, r.action)}: {r.reason}"[:300]


# ---------- Chuyển hướng 301 (Đội AI tự chạy sau giờ chờ, hoặc Chủ bấm) ----------

def _get(session: Session, user: User, row_id: int) -> DupFix:
    from .clients import get_client
    r = session.get(DupFix, row_id)
    if r is None:
        raise BusinessError("NOT_FOUND", "Không thấy cặp bài này.", status=404)
    get_client(session, user, r.client_id)
    return r


def _require_owner(user: User) -> None:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ duyệt hoặc hoàn tác chuyển hướng 301.", status=403)


def _plugin_error(e: BusinessError) -> BusinessError:
    if getattr(e, "web_status", 0) == 404 and getattr(e, "web_code", "") == "rest_no_route":
        return BusinessError("NO_PLUGIN", "Web chưa có chỗ ghi chuyển hướng: cần lên plugin thanhduc-tools bản 1.8.6.1 "
                             "trở lên rồi bấm lại.")
    return e


def _sync_task(session: Session, r: DupFix, status: str, note: str) -> None:
    for t in session.scalars(select(TeamTask).where(TeamTask.client_id == r.client_id, TeamTask.kind == "CHUYEN_301",
                                                    TeamTask.ref == f"dup:{r.id}")):
        t.status, t.note = status, note
        t.done_at = _now() if status in ("XONG", "BO") else None


def approve_redirect(session: Session, user: User, row_id: int, http=None) -> DupFix:
    """Ghi chuyển hướng 301 bài yếu → bài mạnh trên web rồi đưa bài yếu về nháp. Nháp lỗi thì gỡ chuyển hướng vừa ghi."""
    from . import content
    _require_owner(user)
    r = _get(session, user, row_id)
    if r.status != "CHO_301":
        raise BusinessError("NOT_READY", "Cặp này chưa tới bước chuyển hướng (bài mạnh phải viết lại và thay xong trước).")
    weak_title, weak_link = r.side(r.weak_ref)
    strong_title, strong_link = r.side(r.strong_ref)
    kind, _, wp_id = r.weak_ref.partition(":")
    wp = content.wordpress_for(session, r.client_id, http)
    try:
        wp._call("POST", REDIRECT_PATH, json={"tu": weak_link, "den": strong_link, "ghi_chu": f"Gộp bài trùng #{r.id}"})
    except BusinessError as e:
        raise _plugin_error(e)
    try:
        wp._call("POST", f"wp/v2/posts/{int(wp_id)}", json={"status": "draft"})
    except BusinessError:
        try:
            wp._call("DELETE", REDIRECT_PATH, params={"tu": weak_link})
        except BusinessError:
            pass
        raise
    r.status = "XONG"
    r.redirect = {"tu": weak_link, "den": strong_link, "luc": _now().isoformat(), "boi": user.full_name}
    _sync_task(session, r, "XONG", f"{user.full_name} duyệt: {weak_link} chuyển 301 về {strong_link}, bài yếu về nháp.")
    audit.log(session, user.id, "dup.redirect", r.client_id, dup_id=r.id, tu=weak_link, den=strong_link)
    session.commit()
    return r


def undo_redirect(session: Session, user: User, row_id: int, http=None) -> DupFix:
    """Hoàn tác: xóa chuyển hướng trên web, đăng lại bài yếu. Bài mạnh giữ bản đã viết lại (có Hoàn tác riêng ở bài)."""
    from . import content
    _require_owner(user)
    r = _get(session, user, row_id)
    if r.status != "XONG" or not (r.redirect or {}).get("tu"):
        raise BusinessError("NOT_REDIRECTED", "Cặp này chưa có chuyển hướng để hoàn tác.")
    kind, _, wp_id = r.weak_ref.partition(":")
    wp = content.wordpress_for(session, r.client_id, http)
    try:
        wp._call("DELETE", REDIRECT_PATH, params={"tu": r.redirect["tu"]})
    except BusinessError as e:
        raise _plugin_error(e)
    wp._call("POST", f"wp/v2/posts/{int(wp_id)}", json={"status": "publish"})
    r.status = "DA_GO"
    r.redirect = {**r.redirect, "go_luc": _now().isoformat(), "go_boi": user.full_name}
    _sync_task(session, r, "BO", f"{user.full_name} hoàn tác: bỏ chuyển hướng, đăng lại bài yếu.")
    audit.log(session, user.id, "dup.undo", r.client_id, dup_id=r.id)
    session.commit()
    return r


# ---------- Người bấm tay ----------

def queue_now(session: Session, user: User, client_id: int, n: int = 5) -> list[DupFix]:
    from .clients import get_client
    c = get_client(session, user, client_id)
    if session.get(WebConnection, c.id) is None:
        raise BusinessError("NO_CONNECTION", "Cần kết nối web để xử lý bài trùng.")
    made = queue(session, c, n)
    session.commit()
    return made


def decide(session: Session, user: User, row_id: int, action: str, angle: str = "") -> DupFix:
    """Người chọn thay AI (cặp chưa viết lại): Gộp / Tách hướng / Bỏ qua. Tách hướng cần ghi hướng mới."""
    r = _get(session, user, row_id)
    if r.status not in ("CHO_AI", "LOI", "BO_QUA"):
        raise BusinessError("ALREADY", "Cặp này đang viết lại hoặc đã xong, không đổi cách được nữa.")
    if action == "TACH" and len(angle.strip()) < 10:
        raise BusinessError("ANGLE_REQUIRED", "Tách hướng: ghi hướng chủ đề mới cho bài yếu (ít nhất 10 chữ).")
    r.action = ""
    return apply(session, user, r, action, "Người chọn tay.", angle.strip(), user.full_name)


def retry(session: Session, user: User, row_id: int) -> DupFix:
    r = _get(session, user, row_id)
    if r.status not in ("LOI", "BO_QUA"):
        raise BusinessError("ALREADY", "Chỉ giao lại cặp đang lỗi hoặc đã bỏ qua.")
    r.status, r.action, r.ai_error, r.ai_changed_at = "CHO_AI", "", "", _now()
    session.commit()
    return r
