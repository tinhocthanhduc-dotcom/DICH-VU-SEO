"""Tự gỡ bài kẹt (anh Tuấn chốt 09/12/2026): Codex trên Z2 tự sửa bài đang chờ anh vì 3 lý do, rồi bài đi tiếp
luồng tự đăng sẵn có (Zalo báo trước, chờ 24 giờ, có nút Hoãn, trần mỗi ngày không đổi).

1. Bài web không đạt soát chéo (ảnh Thư viện sai hãng / sai máy, alt sai mã, lặp ý...): gửi máy viết sửa theo góp ý,
   ảnh bị chê thì bỏ hẳn và không chèn lại; viết xong máy kia soát lại như thường.
2. Bài sản phẩm có thông số trên web đã đổi (trước đây phải bấm "Cập nhật theo web" rồi "Viết lại"): lấy dữ liệu mới
   trên web rồi gửi máy viết lại; AI tự đối chiếu thông số như bài khác (PR #158, #160).
3. Bài có chữ "bảo hành": luật cũ giữ nguyên (bài có bảo hành luôn duyệt tay), nên máy viết lại BỎ hết câu bảo hành để
   bài đi tiếp. Bài mà chủ đề chính là bảo hành (tiêu đề / từ khóa có chữ bảo hành) thì vẫn để anh duyệt tay.
4. Bài còn chỗ trống [điền giá] (27/12/2026 anh Tuấn chọn bớt duyệt tay): máy viết lại bỏ chỗ trống, thay bằng lời mời
   liên hệ để được báo giá; không tự đoán giá. Bài vẫn còn giá thật thì vẫn chờ anh như cũ. Bài Zalo OA có giá (kênh này
   cấm ghi giá) thì máy bỏ giá luôn.

Chỉ đụng bài do Đội AI giao (phiếu Bài sửa / Bài mới / Facebook đang chờ duyệt, anh chưa bấm Hoãn) hoặc bài Facebook
của chiến dịch đang chạy; khách nội bộ, bật Đội AI. Giá tiền, thông số lệch web (không phải do web đổi) vẫn chờ anh.
Mỗi bài tự sửa tối đa MAX_TRIES lượt cho mỗi lý do; quá thì để anh xem. Chạy nhờ lượt n8n mỗi giờ (/n8n/dong-bo-erp).
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit, markdown, safety_rules
from .content import _event
from .models import Campaign, Client, ContentItem, TeamTask, User

ACTOR = "Trưởng nhóm AI"
MAX_TRIES = 3       # mỗi bài tối đa 3 lượt tự sửa cho mỗi lý do (27/12/2026, trước là mọi lý do cộng lại), quá thì chờ anh
STOPPED = 99        # content.py ghi n = 99 khi anh hủy lượt tự sửa
PER_RUN = 6         # mỗi giờ gửi máy viết tối đa chừng này bài, không dồn việc cho Codex
KINDS = ("BAI_SUA", "BAI_MOI", "BAI_MXH")
REASONS = {"SOAT_CHEO": "không đạt soát chéo", "WEB_DOI": "thông số trên web đã đổi",
           "BAO_HANH": "có câu bảo hành", "SO_LIEU": "có con số không có căn cứ",
           "DIEN_GIA": "còn chỗ trống [điền giá]", "GIA_ZALO": "bài Zalo OA có giá"}
_NOT_ON_WEB = re.compile(r'^"([^"]+)" không có trong thông số trên web$')
_WARRANTY = safety_rules.WARRANTY   # bộ luật an toàn dùng chung
_REF = re.compile(r"thu-vien:(\d+)")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def state(item: ContentItem) -> dict:
    return dict((item.qc or {}).get("tu_go") or {})


def _set(item: ContentItem, **kw) -> None:
    item.qc = {**(item.qc or {}), "tu_go": {**state(item), **kw}}


def banned(item: ContentItem) -> set[int]:
    """Ảnh Thư viện soát chéo đã chê (sai hãng / sai máy) hoặc máy viết đã bỏ khi sửa: không chèn lại vào bài này."""
    return {int(x) for x in state(item).get("bo_anh") or [] if str(x).isdigit()}


def warranty_topic(item: ContentItem) -> bool:
    """Bài mà chủ đề chính là bảo hành: không tự bỏ câu bảo hành, để anh duyệt tay."""
    kw = item.keyword.keyword if item.keyword is not None else ""
    return bool(_WARRANTY.search(f"{item.title or ''} {kw}"))


def reasons(session: Session, item: ContentItem) -> list[str]:
    """Các lý do kẹt mà máy tự sửa được (trống = không tự sửa)."""
    from .autopublish_policy import never_reason
    from .product_post import stale
    out = []
    if item.product_ref and stale(session, item) is not None:
        out.append("WEB_DOI")
    if item.channel == "WEB" and (item.qc or {}).get("status") == "KHONG_DAT":
        out.append("SOAT_CHEO")
    text = " ".join([item.title or "", item.meta_description or "", item.body or ""])
    why_never = never_reason(session, f"content:{item.id}")
    if why_never == "còn chỗ trống [điền giá]":
        out.append("DIEN_GIA")
    elif why_never == "có giá tiền" and item.channel == "ZALO":
        out.append("GIA_ZALO")  # bài Zalo OA không bao giờ được ghi giá (15/12/2026): bỏ giá là đúng luật, không cần anh
    if _WARRANTY.search(text) and not warranty_topic(item):
        # Chỉ khi bảo hành là lý do chặn: bài có giá tiền vẫn chờ anh vì giá.
        if never_reason(session, f"content:{item.id}") == "có nội dung bảo hành":
            out.append("BAO_HANH")
    if not out and numbers(session, item):
        out.append("SO_LIEU")
    return out


def numbers(session: Session, item: ContentItem) -> list[str]:
    """Con số + đơn vị chặn tự đăng mà máy bỏ đi được (09/12/2026): bài sản phẩm có số không có trên trang sản phẩm
    web; bài thường / bài sửa có số mới thêm (số bài cũ trên web đã có thì không tính). Giá tiền không thuộc phần này."""
    from .autopublish_policy import never_reason, spec_hits
    why = never_reason(session, f"content:{item.id}")
    if item.product_ref:
        from .spec_verify import problems
        if not why.startswith("thông số chưa khớp"):
            return []
        probs = problems(session, item)
        hits = [m.group(1) for p in probs if (m := _NOT_ON_WEB.match(p))]
        return hits if hits and len(hits) == len(probs) else []
    if why != "có thông số sản phẩm":
        return []
    text = " ".join([item.title or "", item.meta_description or "", item.body or ""])
    return spec_hits(text, (item.update_source or "") if item.update_ref else "")


def _owned_by_team(session: Session, item: ContentItem) -> tuple[TeamTask | None, Campaign | None]:
    t = session.scalar(select(TeamTask).where(TeamTask.client_id == item.client_id, TeamTask.ref == f"content:{item.id}",
                                              TeamTask.kind.in_(KINDS), TeamTask.status.in_(("CHO_DUYET", "GIAO")))
                       .order_by(TeamTask.id.desc()).limit(1))
    if t is not None:
        return (None, None) if t.hold else (t, None)
    c = session.scalar(select(Campaign).where(Campaign.client_id == item.client_id, Campaign.status == "DANG_CHAY",
                                              Campaign.auto["content_id"].astext == str(item.id)).limit(1))
    return None, c


def tries(st: dict, reason: str) -> int:
    """Số lượt đã tự sửa vì một lý do. 27/12/2026: mỗi lý do có MAX_TRIES lượt riêng, để bài đã hết lượt vì soát chéo
    vẫn được tự bỏ câu bảo hành / chỗ [điền giá]. Bài sửa trước ngày này chỉ có tổng "n": tính cho các lý do lượt cuối."""
    if int(st.get("n") or 0) >= STOPPED:  # anh hủy lượt tự sửa (content.py): không tự gửi lại bài này nữa
        return STOPPED
    per = st.get("luot")
    if isinstance(per, dict):
        return int(per.get(reason) or 0)
    return int(st.get("n") or 0) if reason in (st.get("ly_do") or []) else 0


def candidates(session: Session) -> list[ContentItem]:
    ids = [c.id for c in session.scalars(select(Client).where(Client.team_on, Client.status == "ACTIVE",
                                                             Client.package == "NOI_BO"))]
    if not ids:
        return []
    return list(session.scalars(select(ContentItem).where(
        ContentItem.client_id.in_(ids), ContentItem.status.in_(("DRAFT", "TEAM_OK")), ContentItem.ai_status.is_(None),
        ContentItem.channel.in_(("WEB", "FACEBOOK", "GOOGLE", "ZALO"))).order_by(ContentItem.id)))


def run(session: Session, owner: User, limit: int = PER_RUN) -> list[int]:
    """Lượt mỗi giờ: gửi máy viết sửa các bài kẹt sửa được. Trả về mã bài đã gửi."""
    sent: list[int] = []
    items = candidates(session)
    if items:  # phiếu Đội AI theo đúng bài: bài vừa sửa xong về Chờ duyệt (tính lại 24 giờ), bài đang sửa thành Đang giao
        from .team import refresh
        refresh(session, sorted({i.client_id for i in items}))
        restart_wait(session, items)
    for item in items:
        if len(sent) >= limit:
            break
        if not item.body or (item.qc or {}).get("status") in ("CHO", "DANG", "VIET_LAI"):
            continue
        st = state(item)
        if st.get("dang"):
            continue
        task, camp = _owned_by_team(session, item)
        if task is None and camp is None:
            continue
        why = reasons(session, item)
        if not why:
            continue
        n = int(st.get("n") or 0)
        left = [r for r in why if tries(st, r) < MAX_TRIES]
        if not left:
            if not st.get("het"):
                _set(item, het=True)
                _event(item, ACTOR, f"Tự sửa {n} lượt chưa hết lỗi, chờ anh xem",
                       "Còn: " + ", ".join(REASONS[r] for r in why))
                session.commit()
            continue
        try:
            fix(session, owner, item, left, camp)
            sent.append(item.id)
        except Exception:  # noqa: BLE001  một bài lỗi không chặn bài khác
            session.rollback()
    return sent


def restart_wait(session: Session, items: list[ContentItem]) -> int:
    """Bài vừa tự sửa xong mà phiếu chưa từng rời "Chờ duyệt" (máy viết xong trước lượt cập nhật phiếu): tính lại giờ
    chờ từ lúc viết xong và xóa mốc "Zalo đã báo", để bản mới được báo lại và chờ đủ 24 giờ như bài sửa khác."""
    n = 0
    for item in items:
        done = _parse(state(item).get("xong"))
        if done is None:
            continue
        for t in session.scalars(select(TeamTask).where(TeamTask.client_id == item.client_id,
                                                        TeamTask.ref == f"content:{item.id}",
                                                        TeamTask.status == "CHO_DUYET")):
            if t.ready_at is None or t.ready_at < done:
                t.ready_at, t.notified_at = done, None
                n += 1
    if n:
        session.commit()
    return n


def _parse(ts) -> datetime | None:
    try:
        return datetime.fromisoformat(ts) if ts else None
    except ValueError:
        return None


def fix(session: Session, owner: User, item: ContentItem, why: list[str], camp: Campaign | None = None) -> None:
    if "WEB_DOI" in why:
        from .product_post import refresh_from_web
        refresh_from_web(session, owner, item.id)  # commit; ảnh mẫu Thông số ghép lại theo số mới
        session.refresh(item)
    st = state(item)
    bad = banned(item)
    if "SOAT_CHEO" in why:
        notes = " ".join((item.qc or {}).get("notes") or [])
        bad |= {int(x) for x in _REF.findall(notes)}
    qc = dict(item.qc or {})
    if "SOAT_CHEO" in why:
        qc["status"] = "VIET_LAI"  # cross_check.rewrite_lines gửi kèm góp ý + bản đã viết
    per = {r: tries(st, r) for r in {*REASONS, *(st.get("luot") or {})} if tries(st, r)}
    per.update({r: per.get(r, 0) + 1 for r in why})
    qc["tu_go"] = {**st, "n": int(st.get("n") or 0) + 1, "luot": per, "ly_do": why, "dang": True, "het": False,
                   "luc": _now().isoformat(),
                   "so": numbers(session, item) if "SO_LIEU" in why else [],
                   "bo_anh": sorted(bad), "anh_truoc": sorted({a for a, _ in markdown.image_refs(item.body or "")})}
    item.qc = qc
    item.ai_status, item.ai_error, item.ai_changed_at = "QUEUED", "", _now()
    _event(item, ACTOR, f"Tự gửi Codex sửa bài kẹt (lượt {max(per[r] for r in why)}/{MAX_TRIES})",
           ", ".join(REASONS[r] for r in why))
    if camp is not None:  # chiến dịch: viết xong thì lượt mỗi giờ duyệt + đăng lại phần bài Facebook
        camp.auto = {**(camp.auto or {}), "post_done": False, "pending": True, "tu_go_at": _now().isoformat()}
    audit.log(session, owner.id, "stuck_fix.queue", item.client_id, content_id=item.id, reasons=why,
              campaign_id=camp.id if camp is not None else None)
    session.commit()


def prompt_lines(item: ContentItem) -> list[str]:
    """Thêm vào yêu cầu gửi máy viết khi bài đang được tự sửa (content.build_prompt)."""
    st = state(item)
    if not st.get("dang") or not item.body:
        return []
    why = st.get("ly_do") or []
    lines = ["", "ĐÂY LÀ BẢN SỬA một bài đã viết đang bị kẹt chưa đăng được. Sửa đúng các điểm dưới, giữ phần còn lại:"]
    if "SOAT_CHEO" in why:
        lines += ["- Ảnh mà góp ý nói sai hãng, sai máy, không liên quan bài: XÓA hẳn dòng ảnh đó (![...](thu-vien:...)),"
                  " không chỉ sửa chữ alt. Góp ý chỉ nói chữ alt ghi sai mã thì sửa alt cho đúng máy / mã trong bài.",
                  "- Không tự thêm ảnh Thư viện khác. Chỗ cần ảnh thì để một dòng [ẢNH: mô tả đúng máy / mã trong bài] "
                  "(app sẽ vẽ ảnh minh họa). Ảnh nào không chắc khớp đúng máy và đúng đoạn văn thì xóa luôn dòng đó.",
                  "- Chữ alt của ảnh giữ lại: chỉ tả đúng nội dung ảnh như chữ alt cũ, không tự thêm mã máy / mã mực.",
                  "- Thông tin không chắc đúng (số điện thoại, khu vực, đường đi menu...) mà góp ý nhắc: bỏ, không bịa."]
    if "BAO_HANH" in why:
        lines += ["- BỎ HẾT mọi câu, dòng, ô bảng, chữ gắn link nói về bảo hành (thời hạn, điều kiện, chính hãng, "
                  "\"máy cũ có bảo hành\"...). Không dùng chữ \"bảo hành\" ở bất kỳ đâu trong tiêu đề, mô tả, nội dung. "
                  "Câu bỏ chữ đó mà vô nghĩa thì bỏ cả câu; bảng còn thừa cột thì bỏ cột."]
    if "DIEN_GIA" in why:
        lines += ["- Bỏ mọi chỗ trống [điền giá] (cả dòng / câu giá chứa nó). Thay bằng một câu mời khách liên hệ để được "
                  "báo giá (bài Google: \"Bấm Gọi ngay để được báo giá\"). KHÔNG tự đoán hay thêm con số giá nào."]
    if "GIA_ZALO" in why:
        lines += ["- Bài Zalo OA KHÔNG được ghi giá: bỏ mọi con số giá tiền, thay bằng lời mời nhắn OA để được báo giá."]
    text = "\n".join([item.title or "", item.meta_description or "", item.body or ""])
    for code, rules in (("BAO_HANH", ("BAO_HANH",)), ("DIEN_GIA", ("DIEN_GIA",)), ("GIA_ZALO", ("GIA", "GIA_OA"))):
        f = safety_rules.first(text, oa=True, rules=rules) if code in why else None
        if f is not None:   # chỉ đúng câu đang bị luật bắt (bộ luật an toàn dùng chung), để máy sửa trúng chỗ
            lines += [f"  Câu đang bị chặn ({REASONS[code]}): \"{f.quote}\". Sửa câu này trước, rồi rà cả bài."]
    if "SO_LIEU" in why:
        lines += ["- BỎ các con số sau vì không có căn cứ (không có trên trang sản phẩm web / không có trong bài cũ): "
                  + "; ".join(st.get("so") or []) + ". Không thay bằng số khác; câu chỉ để nêu số đó thì bỏ cả câu."]
    if "WEB_DOI" in why:
        lines += ["- Thông số sản phẩm trên web vừa đổi: viết lại theo đúng mục SẢN PHẨM CẦN GIỚI THIỆU bên dưới; con số, "
                  "mã, tên cũ không còn trong danh sách thì bỏ."]
    if (item.qc or {}).get("status") != "VIET_LAI":  # soát chéo đã gửi kèm bản cũ (cross_check.rewrite_lines)
        lines += ["", "BẢN ĐÃ VIẾT:", f"TIÊU ĐỀ: {item.title}"]
        if item.meta_description:
            lines.append(f"MÔ TẢ: {item.meta_description}")
        lines += [item.body, ""]
    return lines


def after_write(item: ContentItem) -> bool:
    """Gọi khi máy viết xong (content.ai_submit), trước khi app tự chèn ảnh Thư viện: bỏ ảnh đã bị chê, ghi nhớ ảnh máy
    viết vừa bỏ để không chèn lại. True = bài vừa được tự sửa: app KHÔNG tự chèn ảnh Thư viện (chỗ [ẢNH] để Codex vẽ),
    vì soát chéo 09/12 chê hầu hết ảnh Thư viện app tự chèn (sai máy, sai ngữ cảnh)."""
    st = state(item)
    if not st.get("dang"):
        return False
    now = {a for a, _ in markdown.image_refs(item.body or "")}
    bad = banned(item) | ({int(x) for x in st.get("anh_truoc") or []} - now)
    if bad & now:
        lines = [x for x in (item.body or "").split("\n")
                 if not ((m := markdown.IMG_LINE.match(x.strip())) and int(m.group(2)) in bad)]
        item.body = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        _event(item, ACTOR, f"Bỏ {len(bad & now)} ảnh Thư viện soát chéo đã chê")
    st.update(dang=False, bo_anh=sorted(bad), xong=_now().isoformat())
    st.pop("anh_truoc", None)
    item.qc = {**(item.qc or {}), "tu_go": st}
    return True
