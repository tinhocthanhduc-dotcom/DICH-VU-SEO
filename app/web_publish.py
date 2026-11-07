"""Đưa bài lên WordPress của khách ở dạng Bản nháp, qua REST API và mật khẩu ứng dụng (Application Password)."""
import base64
import hashlib
import html
import re

import httpx
from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings
from .errors import BusinessError

_TAGS = re.compile(r"<[^>]+>")
USER_AGENT = "DichVuSEO/1.0 (+https://marketing.quanlythanhduc.com)"


def _fernet() -> Fernet:
    key = hashlib.sha256(("web-connection:" + get_settings().secret_key).encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(secret: str) -> str:
    return _fernet().encrypt(secret.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        raise BusinessError("BAD_SECRET", "Không đọc được mật khẩu web đã lưu (khóa máy chủ đã đổi). Nhập lại kết nối.")


class WordPress:
    def __init__(self, url: str, user: str, app_password: str, client: httpx.Client | None = None):
        self.url = url.rstrip("/")
        token = base64.b64encode(f"{user}:{app_password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}", "User-Agent": USER_AGENT}
        self.client = client or httpx.Client(timeout=httpx.Timeout(60.0, connect=15.0), follow_redirects=True)

    def _call(self, method: str, path: str, **kw) -> dict:
        try:
            headers = {**self.headers, **kw.pop("headers", {})}
            r = self.client.request(method, f"{self.url}/wp-json/{path}", headers=headers, **kw)
        except httpx.HTTPError as e:
            raise BusinessError("WEB_UNREACHABLE", f"Không nối được tới {self.url}: {e}")
        if r.status_code >= 400:
            try:
                msg = r.json().get("message", "")
            except ValueError:
                msg = r.text[:200]
            if r.status_code in (401, 403):
                msg = "sai tên đăng nhập hoặc mật khẩu ứng dụng, hoặc tài khoản không có quyền viết bài. " + msg
            raise BusinessError("WEB_ERROR", f"Web trả lỗi {r.status_code}: {msg}")
        return r.json()

    def whoami(self) -> str:
        return self._call("GET", "wp/v2/users/me", params={"context": "edit"}).get("name", "")

    def upload_image(self, data: bytes, filename: str, alt: str = "") -> int:
        """Tải ảnh vào thư viện ảnh WordPress, trả về mã ảnh để đặt làm ảnh đại diện bài."""
        media = self._call("POST", "wp/v2/media", content=data, headers={
            "Content-Type": "image/jpeg", "Content-Disposition": f'attachment; filename="{filename}"'})
        if alt:
            self._call("POST", f"wp/v2/media/{int(media['id'])}", json={"alt_text": alt})
        return int(media["id"])

    def save_draft(self, post_id: int | None, title: str, html: str, excerpt: str,
                   featured_media: int | None = None) -> dict:
        """Tạo mới hoặc ghi đè bài nháp. Không bao giờ đăng công khai: người duyệt bấm Đăng trong wp-admin."""
        payload = {"title": title, "content": html, "excerpt": excerpt}
        if featured_media:
            payload["featured_media"] = int(featured_media)
        if post_id:
            current = self._call("GET", f"wp/v2/posts/{int(post_id)}", params={"context": "edit"})
            if current.get("status") != "draft":
                raise BusinessError("WEB_ALREADY_LIVE", "Bài trên web không còn là bản nháp (đã đăng hoặc đã xóa), "
                                                        "không ghi đè. Sửa trực tiếp trong wp-admin.")
            return self._call("POST", f"wp/v2/posts/{int(post_id)}", json=payload)
        return self._call("POST", "wp/v2/posts", json={**payload, "status": "draft"})

    def products(self, search: str = "", per_page: int = 30) -> list[dict]:
        """Sản phẩm WooCommerce của khách (tên, mô tả ngắn, ảnh, link). Không lấy giá.

        Dùng Store API (công khai, sẵn có từ WooCommerce 6); web chặn thì thử REST v3 bằng mật khẩu ứng dụng.
        """
        params = {"per_page": max(1, min(per_page, 100))}
        if search.strip():
            params["search"] = search.strip()[:100]
        try:
            rows = self._call("GET", "wc/store/v1/products", params=params)
        except BusinessError:
            rows = self._call("GET", "wc/v3/products", params={**params, "status": "publish"})
        if not isinstance(rows, list):
            raise BusinessError("WEB_ERROR", "Web không trả về danh sách sản phẩm (có cài WooCommerce không?).")
        out = []
        for p in rows:
            imgs = p.get("images") or []
            out.append({
                "id": str(p.get("id", "")),
                "name": html.unescape(_TAGS.sub("", str(p.get("name", "")))).strip(),
                "text": html.unescape(_TAGS.sub(" ", str(p.get("short_description") or p.get("description") or "")))
                .split("\n\n")[0].strip()[:1500],
                "image": str(imgs[0].get("src", "")) if imgs and isinstance(imgs[0], dict) else "",
                "url": str(p.get("permalink", "")),
            })
        return [p for p in out if p["id"] and p["name"]]

    def fetch_image(self, url: str, limit: int = 15 * 1024 * 1024) -> bytes:
        """Tải ảnh sản phẩm (chỉ https, có giới hạn dung lượng)."""
        if not url.startswith("https://"):
            raise BusinessError("BAD_IMAGE_URL", "Ảnh sản phẩm phải là link https.")
        try:
            with self.client.stream("GET", url, headers={"User-Agent": USER_AGENT}) as r:
                if r.status_code >= 400:
                    raise BusinessError("WEB_ERROR", f"Không tải được ảnh sản phẩm (lỗi {r.status_code}).")
                data = b""
                for chunk in r.iter_bytes():
                    data += chunk
                    if len(data) > limit:
                        raise BusinessError("TOO_BIG", "Ảnh sản phẩm quá lớn (tối đa 15 MB).")
                return data
        except httpx.HTTPError as e:
            raise BusinessError("WEB_UNREACHABLE", f"Không tải được ảnh sản phẩm: {e}")
