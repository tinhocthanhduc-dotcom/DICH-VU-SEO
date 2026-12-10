"""Nhập bài từ cuộc trò chuyện ChatGPT (anh Tuấn duyệt 04/12/2026).

Người trong công ty hỏi đáp, sửa đi sửa lại với ChatGPT tới khi ra kết quả rồi dán toàn văn cuộc chat vào app.
Từ 12/2026 ChatGPT chỉ trả cho máy chủ trang xem trước "Check out this chat" (không có nội dung), nên link
chia sẻ thường không đọc được; app vẫn thử đọc link, không được thì báo rõ để anh dán toàn văn.

Sau đó đi đúng luồng bài web sẵn có, không viết luồng mới:
máy trên Z2 viết (lọc bỏ phần hỏi lại / cách sai, chỉ giữ kết luận cuối) → gắn từ khóa + quét trùng theo tiêu đề máy đặt
→ chèn ảnh Thư viện / nhờ vẽ ảnh → soát chéo → phiếu Đội AI "Viết bài mới" → tự đăng theo cấu hình
(Zalo báo trước + Hoãn; giá / bảo hành / thông số, trùng bài, chưa đạt soát chéo thì chờ anh duyệt tay).
"""
import html as html_lib
import json
import re
from datetime import timedelta

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import audit, web_index
from .clients import get_client
from .errors import BusinessError
from .models import WRITERS, ContentEvent, ContentItem, Keyword, TeamTask, User
from .web_publish import today_vn

PLACEHOLDER = "Bài từ chat ChatGPT (máy tự đặt tiêu đề)"
PHOTOS_HEAD = "=== HÌNH ANH TẢI KÈM (ảnh thật trong Thư viện) ==="
ACTOR = "Nhập từ ChatGPT"
MAX_CHARS = 60000        # cuộc chat dài hơn: giữ câu hỏi đầu + phần cuối (kết luận nằm ở cuối)
HEAD_CHARS = 4000
MIN_CHARS = 150
TIMEOUT = 25
_SHARE = re.compile(r"^https://(?:www\.)?(?:chatgpt\.com|chat\.openai\.com)/(?:g/[\w-]+/)?share/([0-9a-fA-F-]{16,})/?(?:[?#].*)?$")
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/131.0.0.0 Safari/537.36")
_PASTE = ("Anh mở cuộc chat trong ChatGPT, bấm Ctrl+A (điện thoại: giữ tay chọn hết), chép rồi dán vào ô "
          "\"Dán toàn văn cuộc chat\".")
ROLES = {"user": "NGƯỜI HỎI", "assistant": "CHATGPT"}


# ---------- Đọc trang chia sẻ ----------

def share_id(url: str) -> str:
    m = _SHARE.match((url or "").strip())
    if not m:
        raise BusinessError("BAD_CHAT_URL", "Link phải là link chia sẻ ChatGPT, dạng https://chatgpt.com/share/... "
                                            "(trong ChatGPT bấm Chia sẻ → Sao chép liên kết).")
    return m.group(1)


def _turbo(arr: list):
    """Giải mảng phẳng turbo-stream (trang ChatGPT mới dùng React Router): {"_k": v} = khóa ở ô k, giá trị ở ô v."""
    memo: dict[int, object] = {}

    def val(i, depth=0):
        if not isinstance(i, int) or isinstance(i, bool):
            return i
        if i < 0 or i >= len(arr) or depth > 400:
            return None
        if i in memo:
            return memo[i]
        v = arr[i]
        if isinstance(v, dict):
            out: dict = {}
            memo[i] = out
            for k, ref in v.items():
                if k.startswith("_") and k[1:].isdigit():
                    ki = int(k[1:])
                    key = arr[ki] if ki < len(arr) and isinstance(arr[ki], str) else k
                    out[key] = val(ref, depth + 1)
                else:
                    out[k] = ref
            return out
        if isinstance(v, list):
            if v and isinstance(v[0], str):  # mảng có nhãn (ngày, promise...): giữ nguyên
                memo[i] = v
                return v
            lst: list = []
            memo[i] = lst
            lst.extend(val(x, depth + 1) for x in v)
            return lst
        memo[i] = v
        return v

    return val(0)


def _json_roots(page: str) -> list:
    """Mọi khối dữ liệu JSON trong trang chia sẻ: __NEXT_DATA__ (kiểu cũ) và các đoạn turbo-stream (kiểu mới)."""
    roots: list = []
    m = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, flags=re.S)
    if m:
        try:
            roots.append(json.loads(html_lib.unescape(m.group(1)) if "&quot;" in m.group(1) else m.group(1)))
        except ValueError:
            pass
    chunks = []
    for s in re.findall(r'enqueue\(("(?:[^"\\]|\\.)*")\)', page, flags=re.S):
        try:
            chunks.append(json.loads(s))
        except ValueError:
            continue
    for line in "".join(chunks).splitlines():
        line = re.sub(r"^P\d+:", "", line.strip())
        if not line.startswith("["):
            continue
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, list):
            try:
                roots.append(_turbo(data))
            except RecursionError:
                continue
    return roots


def _message_text(msg: dict) -> str:
    content = msg.get("content")
    if not isinstance(content, dict):
        return ""
    parts = content.get("parts")
    if isinstance(parts, list):
        texts = []
        for p in parts:  # giữ đúng thứ tự chữ / hình trong câu trả lời
            if isinstance(p, str):
                texts.append(p)
            elif isinstance(p, dict) and isinstance(p.get("text"), str):
                texts.append(p["text"])
            elif isinstance(p, dict) and "image" in str(p.get("content_type", "")):
                texts.append(image_marker(p))
        return "\n".join(t for t in texts if t.strip()).strip()
    return content.get("text", "").strip() if isinstance(content.get("text"), str) else ""


IMAGE_MARK = "[HÌNH TRONG CHAT: "


def image_marker(part: dict) -> str:
    """Hình trong cuộc chat (ảnh người gửi, ảnh ChatGPT vẽ): Z2 không tải được ảnh gốc (cần đăng nhập ChatGPT), nên
    để một dấu đúng chỗ kèm mô tả; máy viết đặt chỗ [ẢNH: ...] tại đó, app lấy ảnh Thư viện hoặc nhờ vẽ lại."""
    meta = part.get("metadata") if isinstance(part.get("metadata"), dict) else {}
    dalle = meta.get("dalle") if isinstance(meta.get("dalle"), dict) else {}
    about = dalle.get("prompt") or meta.get("alt") or "hình minh họa"
    return IMAGE_MARK + " ".join(str(about).split())[:400] + "]"


def _messages(root) -> list[dict]:
    found: list[dict] = []
    seen: set[int] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if id(node) in seen:
            continue
        if isinstance(node, dict):
            seen.add(id(node))
            author = node.get("author")
            if isinstance(author, dict) and isinstance(author.get("role"), str) and isinstance(node.get("content"), dict):
                found.append(node)
            stack.extend(reversed(list(node.values())))
        elif isinstance(node, list):
            seen.add(id(node))
            stack.extend(reversed(node))
    return found


def parse_share_html(page: str) -> list[tuple[str, str]]:
    """[(vai, chữ)] theo thứ tự cuộc chat; chỉ lấy câu người hỏi và câu ChatGPT trả lời có chữ."""
    out: list[tuple[str, str]] = []
    for root in _json_roots(page):
        msgs, ids = [], set()
        for msg in _messages(root):
            key = msg.get("id") or id(msg)
            if key in ids:
                continue
            ids.add(key)
            meta = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else {}
            role = msg["author"]["role"]
            text = _message_text(msg)
            if role == "tool" and text and all(x.startswith(IMAGE_MARK) for x in text.splitlines() if x.strip()):
                role = "assistant"  # ảnh ChatGPT vẽ nằm trong tin của công cụ vẽ: tính là câu trả lời
            if role in ROLES and text and not meta.get("is_visually_hidden_from_conversation"):
                msgs.append((msg.get("create_time"), len(msgs), role, text))
        if all(isinstance(m[0], (int, float)) for m in msgs):
            msgs.sort(key=lambda m: (m[0], m[1]))
        if len(msgs) > len(out):
            out = [(m[2], m[3]) for m in msgs]
    return out


def is_preview_only(page: str) -> bool:
    """Trang xem trước ChatGPT trả cho máy (khoảng 3 KB, không có script, chỉ một link "Check out this chat"):
    không có nội dung cuộc chat để đọc, dù trang có mã 200."""
    return "<script" not in page.lower() and ("Check out this chat" in page or "renderer=lightweight" in page
                                              or len(page) < 10000)


def fetch_share(url: str, http: httpx.Client | None = None) -> str:
    """Tải link chia sẻ và trả toàn văn cuộc chat. Không đọc được thì báo lỗi kèm cách dán tay."""
    share_id(url)
    try:
        if http is None:
            with httpx.Client(timeout=TIMEOUT, follow_redirects=True) as c:
                r = c.get(url.strip(), headers={"User-Agent": _UA, "Accept-Language": "vi,en;q=0.8"})
        else:
            r = http.get(url.strip(), headers={"User-Agent": _UA, "Accept-Language": "vi,en;q=0.8"})
    except httpx.HTTPError:
        raise BusinessError("CHAT_FETCH", "Z2 không tải được link ChatGPT (mạng hoặc ChatGPT không trả lời). " + _PASTE)
    if r.status_code == 404:
        raise BusinessError("CHAT_FETCH", "Link chia sẻ không còn hoặc đã bị xóa. Anh tạo lại link chia sẻ, hoặc dán "
                                          "toàn văn cuộc chat.")
    if r.status_code != 200 or "Just a moment" in r.text[:3000]:
        raise BusinessError("CHAT_FETCH", f"ChatGPT chặn không cho Z2 đọc link này (mã {r.status_code}). " + _PASTE)
    msgs = parse_share_html(r.text)
    if not msgs and is_preview_only(r.text):
        raise BusinessError("CHAT_FETCH", "ChatGPT chỉ cho máy chủ xem trang giới thiệu \"Check out this chat\", không cho "
                                          "đọc nội dung cuộc chat qua link (đổi từ tháng 12/2026). " + _PASTE)
    if not msgs:
        raise BusinessError("CHAT_FETCH", "Z2 tải được trang nhưng không đọc ra cuộc chat (ChatGPT đổi cách hiển thị). "
                            + _PASTE)
    return format_messages(msgs)


def format_messages(msgs: list[tuple[str, str]]) -> str:
    return "\n\n".join(f"{ROLES[role]}:\n{text.strip()}" for role, text in msgs)


def clean_text(text: str) -> str:
    """Chuẩn hóa chữ dán tay / tải về; cuộc chat quá dài thì giữ đoạn đầu (câu hỏi) và phần cuối (kết luận)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > MAX_CHARS:
        tail = MAX_CHARS - HEAD_CHARS - 100
        text = text[:HEAD_CHARS] + "\n\n[... lược bớt phần giữa cuộc chat ...]\n\n" + text[-tail:]
    return text


def topic(item: ContentItem) -> str:
    """Chữ dùng để tìm bài liên quan / link nội bộ: tiêu đề, hoặc câu hỏi đầu tiên khi máy chưa đặt tiêu đề."""
    if item.title != PLACEHOLDER or not item.chat_source:
        return item.title
    first = item.chat_source.split("\n\n")[0]
    first = re.sub(r"^NGƯỜI HỎI:\s*", "", first).strip()
    return " ".join(first.split())[:200]


# ---------- Tạo bài ----------

def _week_start():
    d = today_vn()
    return d - timedelta(days=d.weekday())


MAX_PHOTOS = 10
PHOTO_TAG = "Ảnh từ chat ChatGPT"

# Soát trùng đoạn chat lúc dán (10/12/2026: cùng một cuộc chat dán 2 lần cách 44 phút ra 2 bài 147/148).
SHINGLE = 8              # so theo cụm 8 chữ liền nhau: câu chữ đổi chút ít vẫn bắt được
CHAT_DUP = 0.6           # từ 60% cụm chữ của đoạn ngắn hơn nằm trong đoạn kia: coi là cùng cuộc chat
CHAT_DUP_RECENT = 300    # chỉ so với 300 bài nhập từ chat gần nhất của khách
_W = re.compile(r"\w+", re.U)


def _shingles(text: str) -> set[int]:
    ws = _W.findall((text or "").lower())
    if len(ws) < SHINGLE:
        return {hash(" ".join(ws))} if ws else set()
    return {hash(" ".join(ws[i:i + SHINGLE])) for i in range(len(ws) - SHINGLE + 1)}


def _body_of(source: str) -> str:
    """Bỏ phần danh sách hình tải kèm (app tự thêm), chỉ so chữ của cuộc chat."""
    return source.split("\n\n" + PHOTOS_HEAD)[0]


def overlap(a: str, b: str) -> float:
    """Tỷ lệ cụm chữ của đoạn ngắn hơn có trong đoạn dài hơn (0–1)."""
    sa, sb = _shingles(_body_of(a)), _shingles(_body_of(b))
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / min(len(sa), len(sb))


def same_chat(session: Session, client_id: int, source: str, url: str = "",
              before_id: int | None = None) -> tuple[ContentItem, float] | None:
    """Bài đã nhập từ cùng cuộc chat (cùng link chia sẻ, hoặc trùng phần lớn chữ). Trả về bài giống nhất.
    before_id: chỉ so với bài nhập trước bài này (bài nhập trước giữ nguyên, bài nhập sau mới là bài trùng)."""
    q = (select(ContentItem).where(ContentItem.client_id == client_id, ContentItem.chat_source != "",
                                   ContentItem.status != "DROPPED")
         .order_by(ContentItem.id.desc()).limit(CHAT_DUP_RECENT))
    if before_id:
        q = q.where(ContentItem.id < before_id)
    best: tuple[ContentItem, float] | None = None
    for it in session.scalars(q):
        s = 1.0 if url and it.chat_url == url else overlap(source, it.chat_source)
        if s >= CHAT_DUP and (best is None or s > best[1]):
            best = (it, s)
    return best


def _save_photos(session: Session, client_id: int, actor: str, photos: list[tuple[str, bytes]]) -> list[str]:
    """Hình anh tải kèm (tải từ ChatGPT về máy rồi chọn): lưu Thư viện, trả về dòng "thu-vien:<mã>: tên file"."""
    from .studio import save_raw
    if len(photos) > MAX_PHOTOS:
        raise BusinessError("TOO_MANY_PHOTOS", f"Tải kèm tối đa {MAX_PHOTOS} hình mỗi lần.")
    out = []
    for name, data in photos:
        name = " ".join((name or "hình").rsplit(".", 1)[0].replace("_", " ").replace("-", " ").split())[:120]
        a = save_raw(session, client_id, actor, data, name, f"{PHOTO_TAG}: {name}"[:200])
        a.tags = [PHOTO_TAG]
        session.flush()
        out.append(f"- thu-vien:{a.id}: {name}")
    return out


def create(session: Session, user: User, client_id: int, url: str = "", text: str = "", note: str = "",
           http: httpx.Client | None = None, photos: list[tuple[str, bytes]] | None = None,
           force: bool = False) -> ContentItem:
    client = get_client(session, user, client_id)
    url, text = (url or "").strip(), (text or "").strip()
    if url:
        share_id(url)
    if not url and not text:
        raise BusinessError("CHAT_REQUIRED", "Dán link chia sẻ ChatGPT, hoặc dán toàn văn cuộc chat.")
    source = clean_text(text) if text else clean_text(fetch_share(url, http))
    if len(source) < MIN_CHARS:
        raise BusinessError("CHAT_SHORT", "Cuộc chat quá ngắn, chưa đủ ý để viết thành bài.")
    dup = same_chat(session, client.id, source, url)
    if dup and not force:
        old, s = dup
        err = BusinessError("CHAT_DUP", f"Cuộc chat này đã nhập rồi: bài số {old.id} \"{old.title}\" "
                            f"(ngày {old.created_at:%d/%m}, trùng {round(s * 100)}% nội dung). Anh mở bài đó để sửa "
                            "tiếp. Nếu thật sự muốn viết thêm một bài khác góc, quay lại tick \"Vẫn nhập dù trùng\" "
                            "rồi bấm lại.", status=409)
        err.link = (f"/bai/{old.id}", f"Mở bài số {old.id}")
        raise err
    if photos:
        source += "\n\n" + PHOTOS_HEAD + "\n" + "\n".join(_save_photos(session, client.id, user.full_name, photos))
    item = ContentItem(client_id=client.id, title=PLACEHOLDER, channel="WEB", planned_date=today_vn(),
                       request_note=(note or "").strip(), chat_url=url[:500], chat_source=source)
    item.ai_status, item.ai_changed_at = "QUEUED", func.now()
    session.add(item)
    item.events.append(ContentEvent(actor=user.full_name, action="Nhập từ cuộc chat ChatGPT",
                                    note=(url or "Dán toàn văn") + f" · {len(source):,} ký tự".replace(",", ".")))
    item.events.append(ContentEvent(actor=user.full_name, action=f"Gửi {WRITERS[client.ai_writer]} viết"))
    if dup:  # anh xác nhận vẫn nhập: ghi lại, không tự đăng, chờ anh duyệt tay
        item.dup_note = f"{dup[0].title} (Trong app · cùng cuộc chat, trùng {round(dup[1] * 100)}%)"[:2000]
        item.events.append(ContentEvent(actor=user.full_name, action="Vẫn nhập dù trùng cuộc chat đã nhập",
                                        note=item.dup_note))
    session.flush()
    if client.team_on:  # vào Đội AI như bài mới: soát chéo rồi tự đăng theo cấu hình
        from .team import _task
        _task(session, client, _week_start(), "BAI_MOI", f"content:{item.id}", PLACEHOLDER,
              "Anh nhập từ cuộc chat ChatGPT; máy viết lại thành bài web theo kết luận cuối.",
              "Có thêm bài giải đáp đúng vấn đề khách hay hỏi; sau 4–8 tuần xem lượt hiện trong Search Console.",
              today_vn())
    audit.log(session, user.id, "content.chat_import", client.id, content_id=item.id, chars=len(source))
    session.commit()
    return item


def _match_keyword(session: Session, item: ContentItem) -> Keyword | None:
    title = " ".join(item.title.lower().split())
    best = None
    for kw in session.scalars(select(Keyword).where(Keyword.client_id == item.client_id, Keyword.status != "SKIPPED")):
        k = " ".join(kw.keyword.lower().split())
        if k and k in title and (best is None or len(k) > len(best.keyword)):
            best = kw
    return best


def after_write(session: Session, item: ContentItem) -> None:
    """Máy viết xong: gắn từ khóa theo tiêu đề máy đặt, quét trùng bài cũ (trùng thì không tự đăng), đổi tên phiếu."""
    if not item.chat_source:
        return
    if item.keyword_id is None:
        kw = _match_keyword(session, item)
        if kw is not None:
            item.keyword_id = kw.id
            if kw.status == "NEW":
                kw.status = "CHOSEN"
            item.events.append(ContentEvent(actor=ACTOR, action=f"Gắn từ khóa \"{kw.keyword}\" theo tiêu đề"))
    dups = [f"{m.title} ({m.where})" for m in
            web_index.similar(session, item.client_id, item.title, exclude_item_id=item.id) if m.is_dup]
    same = same_chat(session, item.client_id, item.chat_source, item.chat_url, before_id=item.id)
    if same:  # cùng cuộc chat với bài khác: dù máy đặt tiêu đề khác hẳn vẫn là bài trùng
        note = f"{same[0].title} (Trong app · cùng cuộc chat, trùng {round(same[1] * 100)}%)"
        if not any(d.startswith(same[0].title + " (") for d in dups):
            dups.insert(0, note)
    item.dup_note = "\n".join(dups)[:2000]
    if dups:
        item.events.append(ContentEvent(actor="Quét trùng", action="Có thể trùng bài khác, không tự đăng",
                                        note=item.dup_note))
    for t in session.scalars(select(TeamTask).where(TeamTask.client_id == item.client_id,
                                                    TeamTask.ref == f"content:{item.id}")):
        t.title = item.title[:300]
