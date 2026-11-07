"""Đổi Markdown đơn giản (AI hay trả về) sang HTML an toàn: mọi chữ đều được thoát ký tự trước."""
import html
import re

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def _inline(text: str) -> str:
    t = html.escape(text, quote=True)
    t = _LINK.sub(lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', t)
    t = _BOLD.sub(r"<strong>\1</strong>", t)
    return _ITALIC.sub(r"<em>\1</em>", t)


def to_html(md: str) -> str:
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
    t = re.sub(r"^#{1,4}\s+", "", md or "", flags=re.M)
    t = _LINK.sub(r"\1 (\2)", t)
    return _BOLD.sub(r"\1", t).strip()


def word_count(md: str) -> int:
    return len(re.findall(r"\w+", to_text(md)))
