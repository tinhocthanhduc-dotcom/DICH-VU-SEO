"""Đổi Markdown đơn giản (AI hay trả về) sang HTML an toàn: mọi chữ đều được thoát ký tự trước."""
import html
import re

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
# Ảnh trong bài: một dòng riêng ![chữ mô tả](thu-vien:<mã ảnh Thư viện>). Lúc đăng app tải ảnh lên web khách.
IMG_LINE = re.compile(r"^!\[([^\]\n]*)\]\(thu-vien:(\d+)\)\s*$")
# Chỗ máy viết gợi ý nên có ảnh: một dòng riêng [ẢNH: mô tả]. Không chèn ảnh vào thì khi đăng tự bỏ.
SLOT_LINE = re.compile(r"^\[\s*(?:ẢNH|ANH|Ảnh|Anh|ảnh|anh)\s*:\s*([^\]\n]*)\]\s*$")


def _inline(text: str) -> str:
    t = html.escape(text, quote=True)
    t = _LINK.sub(lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', t)
    t = _BOLD.sub(r"<strong>\1</strong>", t)
    return _ITALIC.sub(r"<em>\1</em>", t)


def image_refs(md: str) -> list[tuple[int, str]]:
    """Ảnh đang chèn trong bài: [(mã ảnh Thư viện, chữ mô tả)] theo thứ tự trong bài."""
    out = []
    for raw in (md or "").splitlines():
        m = IMG_LINE.match(raw.strip())
        if m:
            out.append((int(m.group(2)), m.group(1).strip()))
    return out


def image_slots(md: str) -> list[str]:
    """Các chỗ máy viết gợi ý chèn ảnh mà chưa có ảnh."""
    return [m.group(1).strip() for raw in (md or "").splitlines() if (m := SLOT_LINE.match(raw.strip()))]


def to_html(md: str, img_src=None, slots: bool = False) -> str:
    """img_src(mã ảnh) trả về link ảnh, None thì bỏ ảnh đó. slots=True: hiện ô chỗ gợi ý chèn ảnh (xem trước trong app)."""
    out: list[str] = []
    para: list[str] = []
    list_tag = ""

    def flush_para():
        if para:
            out.append("<p>" + "<br>".join(_inline(x) for x in para) + "</p>")
            para.clear()

    def close_list():
        nonlocal list_tag
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = ""

    for raw in (md or "").replace("\r\n", "\n").split("\n"):
        line = raw.strip()
        if not line:
            flush_para()
            close_list()
            continue
        m_img, m_slot = IMG_LINE.match(line), SLOT_LINE.match(line)
        if m_img or m_slot:
            flush_para()
            close_list()
            if m_img and img_src is not None:
                src = img_src(int(m_img.group(2)))
                if src:
                    alt = html.escape(m_img.group(1).strip(), quote=True)
                    out.append(f'<figure class="wp-block-image"><img src="{html.escape(src, quote=True)}" alt="{alt}" '
                               f'loading="lazy"></figure>')
            elif m_slot and slots:
                out.append(f'<div class="img-slot">Chỗ gợi ý chèn ảnh: {html.escape(m_slot.group(1).strip())}</div>')
            continue
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            flush_para()
            close_list()
            level = max(2, len(m.group(1)))  # '#' và '##' đều thành h2: tiêu đề bài là h1 của web
            out.append(f"<h{level}>{_inline(m.group(2).strip('# '))}</h{level}>")
            continue
        m_ul = re.match(r"^[-*•]\s+(.*)$", line)
        m_ol = re.match(r"^\d+[.)]\s+(.*)$", line)
        if m_ul or m_ol:
            flush_para()
            tag = "ul" if m_ul else "ol"
            if list_tag != tag:
                close_list()
                out.append(f"<{tag}>")
                list_tag = tag
            out.append(f"<li>{_inline((m_ul or m_ol).group(1))}</li>")
            continue
        close_list()
        para.append(line)
    flush_para()
    close_list()
    return "\n".join(out)


def to_text(md: str) -> str:
    """Bản chữ thuần cho Facebook/Zalo: bỏ dấu Markdown."""
    t = "\n".join(x for x in (md or "").splitlines() if not (IMG_LINE.match(x.strip()) or SLOT_LINE.match(x.strip())))
    t = re.sub(r"^#{1,4}\s+", "", t, flags=re.M)
    t = _LINK.sub(r"\1 (\2)", t)
    return _BOLD.sub(r"\1", t).strip()


def word_count(md: str) -> int:
    return len(re.findall(r"\w+", to_text(md)))
