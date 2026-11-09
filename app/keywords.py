"""Từ khóa: gợi ý miễn phí từ ô tìm kiếm Google (Autocomplete) theo từ gốc × khu vực của khách."""
import json
import time
import urllib.parse

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .clients import get_client, plain
from .errors import BusinessError
from .models import KEYWORD_STATUSES, Keyword, User

SUGGEST_URL = "https://suggestqueries.google.com/complete/search"
MAX_SEEDS = 10       # mỗi lần bấm tối đa 10 từ gốc để không gọi Google quá nhiều
PAUSE_SECONDS = 0.3  # nghỉ giữa các lần hỏi Google


def google_suggest(query: str, client: httpx.Client | None = None) -> list[str]:
    """Các cụm người Việt hay gõ bắt đầu bằng `query`. Lỗi mạng thì trả danh sách rỗng."""
    params = {"client": "firefox", "hl": "vi", "gl": "vn", "q": query}
    own = client is None
    client = client or httpx.Client(timeout=10.0)
    try:
        r = client.get(SUGGEST_URL, params=params, headers={"User-Agent": "Mozilla/5.0"})
        if r.status_code != 200:
            return []
        data = json.loads(r.content.decode(r.encoding or "utf-8", errors="replace"))
        return [s for s in data[1] if isinstance(s, str)]
    except (httpx.HTTPError, ValueError, IndexError):
        return []
    finally:
        if own:
            client.close()


def _area_of(text: str, areas: list[str]) -> str:
    t = plain(text)
    for a in areas:
        p = plain(a)
        if p and p in t:
            return a
    return ""


def _add(session: Session, client_id: int, kw: str, source: str, areas: list[str]) -> bool:
    kw = " ".join(kw.split())
    if not kw or len(kw) > 200:
        return False
    key = plain(kw)
    if session.scalar(select(Keyword.id).where(Keyword.client_id == client_id, Keyword.keyword_plain == key)):
        return False
    session.add(Keyword(client_id=client_id, keyword=kw, keyword_plain=key, area=_area_of(kw, areas), source=source))
    session.flush()
    return True


def suggest(session: Session, user: User, client_id: int, seeds_text: str, with_areas: bool = True,
            fetch=google_suggest) -> int:
    """Hỏi Google cho từng từ gốc (và từ gốc + từng khu vực của khách), lưu cụm mới. Trả số cụm thêm được."""
    client = get_client(session, user, client_id)
    seeds = [s.strip() for s in seeds_text.replace(",", "\n").splitlines() if s.strip()]
    if not seeds:
        raise BusinessError("NO_SEED", "Nhập ít nhất một từ gốc, ví dụ: nạp mực máy in.")
    if len(seeds) > MAX_SEEDS:
        raise BusinessError("TOO_MANY_SEEDS", f"Mỗi lần tối đa {MAX_SEEDS} từ gốc.")
    areas = list(client.brand.areas or []) if client.brand else []
    queries = []
    for s in seeds:
        queries.append(s)
        if with_areas:
            queries += [f"{s} {a}" for a in areas]
    added = 0
    for i, q in enumerate(queries):
        if i and fetch is google_suggest:
            time.sleep(PAUSE_SECONDS)
        for kw in fetch(q):
            added += _add(session, client.id, kw, "GOOGLE_GOI_Y", areas)
    audit.log(session, user.id, "keyword.suggest", client.id, seeds=seeds, added=added)
    session.commit()
    return added


def add_manual(session: Session, user: User, client_id: int, text: str) -> int:
    client = get_client(session, user, client_id)
    areas = list(client.brand.areas or []) if client.brand else []
    added = sum(_add(session, client.id, line, "NHAP_TAY", areas) for line in text.splitlines())
    session.commit()
    return added


def list_keywords(session: Session, user: User, client_id: int, status: str = "", area: str = "") -> list[Keyword]:
    client = get_client(session, user, client_id)
    stmt = select(Keyword).where(Keyword.client_id == client.id)
    if status:
        stmt = stmt.where(Keyword.status == status)
    if area:
        stmt = stmt.where(Keyword.area == area)
    return list(session.scalars(stmt.order_by(Keyword.status, Keyword.area, Keyword.keyword)))


def choices(session: Session, client_id: int, keep_id: int | None = None) -> list[Keyword]:
    """Từ khóa chọn được để gắn vào bài: Đã chọn trước, rồi Mới; bỏ qua thì không hiện (trừ từ khóa bài đang gắn)."""
    stmt = select(Keyword).where(Keyword.client_id == client_id)
    if keep_id:
        stmt = stmt.where((Keyword.status != "SKIPPED") | (Keyword.id == keep_id))
    else:
        stmt = stmt.where(Keyword.status != "SKIPPED")
    return list(session.scalars(stmt.order_by(Keyword.status, Keyword.keyword)))


def get_keyword(session: Session, user: User, client_id: int, keyword_id: int) -> Keyword:
    client = get_client(session, user, client_id)
    kw = session.get(Keyword, keyword_id)
    if kw is None or kw.client_id != client.id:
        raise BusinessError("NOT_FOUND", "Không tìm thấy từ khóa.", status=404)
    return kw


def set_status(session: Session, user: User, client_id: int, keyword_ids: list[int], status: str) -> int:
    if status not in KEYWORD_STATUSES:
        raise BusinessError("BAD_STATUS", "Trạng thái từ khóa không hợp lệ.")
    n = 0
    for kid in keyword_ids:
        get_keyword(session, user, client_id, kid).status = status
        n += 1
    session.commit()
    return n


def search_link(keyword: str) -> str:
    """Mở Google xem ai đang đứng top cho cụm này (xem tay, không tốn tiền)."""
    return "https://www.google.com/search?hl=vi&gl=vn&q=" + urllib.parse.quote_plus(keyword)
