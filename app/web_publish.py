"""Đưa bài đã duyệt lên WordPress của khách (đăng ngay hoặc hẹn ngày), qua REST API và mật khẩu ứng dụng."""
import base64
import hashlib
import html
import re
from datetime import date, datetime, timedelta, timezone

import httpx
from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings
from .errors import BusinessError
from .image_specs import html_lines, specs_from_product, specs_text

_TAGS = re.compile(r"<[^>]+>")
_THUMB = re.compile(r"-(\d{2,4})x(\d{2,4})(\.(?:jpe?g|png|webp))$", re.I)


def full_size_url(url: str) -> str:
    """https://web/wp-content/uploads/a-450x450.jpg → https://web/wp-content/uploads/a.jpg (ảnh gốc WordPress)."""
    base, _, query = (url or "").partition("?")
    if "/wp-content/uploads/" not in base:
        return url
    return _THUMB.sub(r"\3", base) + (f"?{query}" if query else "")
PUBLISH_HOUR = "08:00:00"  # giờ đăng của bài hẹn ngày, theo giờ của web khách


def today_vn() -> date:
    return datetime.now(timezone(timedelta(hours=7))).date()  # giờ Việt Nam, không đổi giờ mùa hè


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


def explain_web_error(status: int, code: str, msg: str) -> str:
    """Lỗi WordPress thành câu người không rành kỹ thuật đọc được: nguyên nhân + cách xử lý, kèm chi tiết gốc để tra."""
    detail = f" (Chi tiết: lỗi {status}{', ' + code if code else ''}{': ' + msg if msg else ''})"
    if status == 401 or code in ("invalid_username", "incorrect_password", "rest_not_logged_in"):
        text = ("Web từ chối đăng nhập: mật khẩu ứng dụng sai, đã bị xóa hoặc tên đăng nhập không đúng. Cách xử lý: "
                "vào wp-admin tạo mật khẩu ứng dụng mới rồi nhập lại ở Kết nối web.")
    elif status == 403 and code.startswith("rest_"):
        text = ("Tài khoản WordPress đang dùng không đủ quyền làm việc này. Cách xử lý: trong wp-admin đổi vai trò tài "
                "khoản thành Biên tập viên (Editor) hoặc Quản trị viên, hoặc nhập tài khoản khác ở Kết nối web.")
    elif status == 403:
        text = ("Web chặn kết nối từ máy chủ của mình (tường lửa, Cloudflare hoặc plugin bảo mật như Wordfence). "
                "Cách xử lý: cho phép đường /wp-json và mật khẩu ứng dụng trong plugin bảo mật, hoặc nhờ bên hosting mở chặn.")
    elif status == 404 and code == "rest_no_route":
        text = ("Web không mở cổng dữ liệu WordPress (REST API) hoặc thiếu plugin cần dùng (sản phẩm cần WooCommerce). "
                "Cách xử lý: kiểm tra plugin bảo mật có tắt REST API không.")
    elif status == 404 and code in ("rest_post_invalid_id", "rest_invalid_id"):
        text = "Bài hoặc ảnh này không còn trên web (đã bị xóa trong wp-admin). Cách xử lý: bấm đăng lại để tạo bài mới."
    elif status == 404:
        text = "Web không tìm thấy địa chỉ dữ liệu WordPress. Cách xử lý: kiểm tra địa chỉ web ở Kết nối web (phải là trang chủ, có https://)."
    elif status == 413:
        text = "Ảnh hoặc bài quá lớn so với giới hạn tải lên của web. Cách xử lý: dùng ảnh nhỏ hơn hoặc nhờ bên hosting tăng giới hạn."
    elif status == 429:
        text = "Web đang hạn chế số lần gửi (quá nhiều yêu cầu). Cách xử lý: chờ vài phút rồi bấm lại."
    elif status >= 500:
        text = ("Web của khách đang bị lỗi phía máy chủ. Cách xử lý: thử lại sau vài phút; nếu vẫn lỗi thì mở wp-admin "
                "xem web có chạy không hoặc báo bên hosting.")
    else:
        text = "Web không nhận yêu cầu."
    return text + detail


_ENDPOINT = {"post": "posts", "page": "pages", "product_cat": "product_cat"}  # product_cat: danh mục sản phẩm


class WordPress:
    def __init__(self, url: str, user: str, app_password: str, client: httpx.Client | None = None):
        self.url = url.rstrip("/")
        token = base64.b64encode(f"{user}:{app_password}".encode()).decode()
        self.headers = {"Authorization": f"Basic {token}", "User-Agent": USER_AGENT}
        self.client = client or httpx.Client(timeout=httpx.Timeout(60.0, connect=15.0), follow_redirects=True)

    def _call(self, method: str, path: str, **kw) -> dict:
        if method.upper() != "GET" and get_settings().is_staging:
            # Bản thử chỉ được đọc web, không được đăng/sửa/xóa gì (PRD S7).
            raise BusinessError("STAGING_LOCKED", "Đây là BẢN THỬ nên không đăng hay sửa gì lên web thật. "
                                "Muốn đăng thật thì làm trên bản chính marketing.quanlythanhduc.com.")
        try:
            headers = {**self.headers, **kw.pop("headers", {})}
            r = self.client.request(method, f"{self.url}/wp-json/{path}", headers=headers, **kw)
        except httpx.TimeoutException:
            raise BusinessError("WEB_UNREACHABLE", f"Web {self.url} trả lời quá chậm nên app dừng chờ. "
                                "Cách xử lý: mở thử web trên trình duyệt; web chạy bình thường thì bấm lại sau vài phút.")
        except httpx.HTTPError as e:
            raise BusinessError("WEB_UNREACHABLE", f"Không vào được web {self.url}: web đang sập, sai địa chỉ hoặc mạng "
                                f"máy chủ Z2 có vấn đề. Cách xử lý: mở thử web trên trình duyệt, kiểm tra địa chỉ ở "
                                f"Kết nối web. (Chi tiết: {e})")
        if r.status_code >= 400:
            code, msg = "", ""
            try:
                body = r.json()
                code, msg = str(body.get("code", "")), str(body.get("message", ""))
            except (ValueError, AttributeError):
                msg = r.text[:200]
            err = BusinessError("WEB_ERROR", explain_web_error(r.status_code, code, msg))
            err.web_status, err.web_code = r.status_code, code  # để nơi gọi phân biệt "hết trang" với web lỗi thật
            raise err
        try:
            return r.json()
        except ValueError:
            raise BusinessError("WEB_ERROR", "Web trả về một trang thường thay vì dữ liệu WordPress: thường do plugin bảo mật "
                                "hoặc plugin cache chặn đường /wp-json, hoặc địa chỉ web nhập chưa đúng. Cách xử lý: "
                                "kiểm tra địa chỉ ở Kết nối web, mở thử địa chỉ-web/wp-json trên trình duyệt.")

    def whoami(self) -> str:
        return self._call("GET", "wp/v2/users/me", params={"context": "edit"}).get("name", "")

    def upload_image(self, data: bytes, filename: str, alt: str = "") -> int:
        """Tải ảnh vào thư viện ảnh WordPress, trả về mã ảnh để đặt làm ảnh đại diện bài."""
        return self.upload_media(data, filename, alt)["id"]

    def media_url(self, media_id: int) -> str:
        """Link ảnh đã có trong thư viện ảnh WordPress; ảnh đã bị xóa trên web thì trả về chuỗi rỗng."""
        try:
            return str(self._call("GET", f"wp/v2/media/{int(media_id)}").get("source_url") or "")
        except BusinessError:
            return ""

    def publish_post(self, post_id: int | None, title: str, html: str, excerpt: str,
                     featured_media: int | None = None, when: date | None = None, meta: dict | None = None) -> dict:
        """Đăng bài đã có người duyệt trong app: ngày đăng là hôm nay hoặc đã qua thì đăng ngay,
        ngày trong tương lai thì hẹn giờ (WordPress tự đăng lúc 8:00 ngày đó). Bài đã đăng công khai thì không ghi đè."""
        payload = {"title": title, "content": html, "excerpt": excerpt}
        if meta:
            payload["meta"] = meta
        if featured_media:
            payload["featured_media"] = int(featured_media)
        if when and when > today_vn():
            payload.update(status="future", date=f"{when.isoformat()}T{PUBLISH_HOUR}")
        else:
            payload["status"] = "publish"
        if post_id:
            current = self._call("GET", f"wp/v2/posts/{int(post_id)}", params={"context": "edit"})
            if current.get("status") not in ("draft", "future", "pending"):
                raise BusinessError("WEB_ALREADY_LIVE", "Bài trên web đã đăng (hoặc đã xóa), không ghi đè. "
                                                        "Sửa trực tiếp trong wp-admin.")
            return self._call("POST", f"wp/v2/posts/{int(post_id)}", json=payload)
        return self._call("POST", "wp/v2/posts", json=payload)

    def page(self, page_id: int) -> dict:
        """Một Trang WordPress (cả nháp), để biết trạng thái và link thật."""
        return self._call("GET", f"wp/v2/pages/{int(page_id)}", params={"context": "edit"})

    def save_page(self, page_id: int | None, payload: dict) -> dict:
        """Tạo hoặc sửa Trang. Nơi gọi tự kiểm trang còn là nháp trước khi sửa."""
        return self._call("POST", f"wp/v2/pages/{int(page_id)}" if page_id else "wp/v2/pages", json=payload)

    def category_by_link(self, url: str) -> dict | None:
        """Danh mục sản phẩm WooCommerce đúng link (vd https://thanhduc.vn/may-in-cu/), không có thì None."""
        from urllib.parse import urlparse
        slug = (urlparse(url).path or "").strip("/").split("/")[-1]
        if not slug:
            return None
        rows = self._call("GET", "wp/v2/product_cat", params={"slug": slug, "context": "edit"})
        key = url.split("?")[0].rstrip("/").lower()
        for c in rows if isinstance(rows, list) else []:
            if str(c.get("link") or "").rstrip("/").lower() == key:
                return c
        return None

    def post_text(self, kind: str, post_id: int) -> str:
        """Chữ của bài / trang đang có trên web (bỏ thẻ HTML), để máy viết lại bài cập nhật."""
        p = self._call("GET", f"wp/v2/{_ENDPOINT[kind]}/{int(post_id)}", params={"context": "edit"})
        raw = p.get("content", {})
        raw = raw.get("raw") or raw.get("rendered", "") if isinstance(raw, dict) else str(raw or "")
        raw = re.sub(r"(?i)<\s*(br|/p|/h[1-6]|/li)\s*/?>", "\n", raw)
        text = html.unescape(_TAGS.sub(" ", raw))
        return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())

    def post_raw(self, kind: str, post_id: int) -> dict:
        """Bản gốc của bài / trang đang đăng (chưa qua bộ lọc giao diện), để lưu lại trước khi thay."""
        p = self._call("GET", f"wp/v2/{_ENDPOINT[kind]}/{int(post_id)}", params={"context": "edit"})
        if kind == "product_cat":  # danh mục sản phẩm: "bài" là phần mô tả danh mục, tên danh mục giữ nguyên
            return {"title": str(p.get("name") or ""), "content": str(p.get("description") or ""), "excerpt": "",
                    "featured_media": 0, "link": str(p.get("link") or "")}

        def raw(field: str) -> str:
            v = p.get(field)
            if isinstance(v, dict):
                return str(v.get("raw") if v.get("raw") is not None else v.get("rendered", ""))
            return str(v or "")
        return {"title": raw("title"), "content": raw("content"), "excerpt": raw("excerpt"),
                "featured_media": int(p.get("featured_media") or 0), "link": str(p.get("link") or ""),
                "status": str(p.get("status") or "")}

    @staticmethod
    def seo_meta(description: str, keyword: str = "") -> dict:
        """Ô Yoast gửi kèm khi đăng/cập nhật: mô tả Google + từ khóa chính. Web chưa mở hai ô này (plugin thanhduc-tools
        từ 1.8.5.3 mới mở) thì WordPress bỏ qua, không báo lỗi; xem seo_meta_saved() để biết đã ghi chưa."""
        meta = {"_yoast_wpseo_metadesc": description} if description else {}
        if description and keyword:
            meta["_yoast_wpseo_focuskw"] = keyword
        return meta

    @staticmethod
    def seo_meta_saved(post: dict, description: str) -> bool:
        return (post.get("meta") or {}).get("_yoast_wpseo_metadesc") == description

    def update_body(self, kind: str, post_id: int, html_body: str) -> dict:
        """Chỉ thay nội dung (giữ tiêu đề, tóm tắt, ảnh): dùng khi chèn / gỡ link nội bộ đã có người duyệt."""
        return self._call("POST", f"wp/v2/{_ENDPOINT[kind]}/{int(post_id)}", json={"content": html_body})

    def update_live(self, kind: str, post_id: int, title: str, html_body: str, excerpt: str,
                    featured_media: int | None = None, meta: dict | None = None) -> dict:
        """Thay nội dung bài / trang đang đăng bằng bản cập nhật đã có người duyệt. Giữ đường dẫn và ngày đăng;
        WordPress tự lưu bản cũ trong Bản sửa đổi (Revisions) nên khôi phục được trong wp-admin."""
        if kind == "product_cat":  # chỉ thay mô tả danh mục; không đổi tên, đường dẫn, ảnh danh mục
            return {**self._call("POST", f"wp/v2/product_cat/{int(post_id)}", json={"description": html_body}),
                    "status": "updated"}
        payload = {"title": title, "content": html_body}
        if meta:
            payload["meta"] = meta
        if kind == "post":
            payload["excerpt"] = excerpt
        if featured_media:
            payload["featured_media"] = int(featured_media)
        return self._call("POST", f"wp/v2/{_ENDPOINT[kind]}/{int(post_id)}", json=payload)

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
                # các ảnh album còn lại (tối đa 5), mỗi dòng một link: bộ ảnh cho chọn ảnh gốc riêng từng ô
                "gallery": "\n".join(str(im.get("src", "")) for im in imgs[1:6] if isinstance(im, dict) and im.get("src")),
                "url": str(p.get("permalink", "")),
                "specs": specs_text(specs_from_product(p.get("attributes") or [], html_lines(
                    f"{p.get('short_description') or ''}\n{p.get('description') or ''}"))),
            })
        return [p for p in out if p["id"] and p["name"]]

    def fetch_image(self, url: str, limit: int = 15 * 1024 * 1024) -> bytes:
        """Tải ảnh sản phẩm (chỉ https, có giới hạn dung lượng). Link là ảnh thu nhỏ của WordPress (-450x450.jpg)
        thì thử lấy ảnh gốc trước cho nét, không được mới lấy ảnh nhỏ."""
        full = full_size_url(url)
        if full != url:
            try:
                return self._fetch_image(full, limit)
            except BusinessError:
                pass
        return self._fetch_image(url, limit)

    def _fetch_image(self, url: str, limit: int) -> bytes:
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

    # ---------- Ảnh đang có trên web: xem và thay ----------

    def upload_media(self, data: bytes, filename: str, alt: str = "", content_type: str = "image/jpeg") -> dict:
        """Tải ảnh vào thư viện WordPress, trả về {id, src}. Có alt thì tiêu đề ảnh cũng lấy theo alt (mặc định
        WordPress đặt tiêu đề là tên file)."""
        media = self._call("POST", "wp/v2/media", content=data, headers={
            "Content-Type": content_type, "Content-Disposition": f'attachment; filename="{filename}"'})
        if alt:
            self._call("POST", f"wp/v2/media/{int(media['id'])}", json={"alt_text": alt, "title": alt})
        return {"id": int(media["id"]), "src": str(media.get("source_url", ""))}

    def posts(self, search: str = "", per_page: int = 30) -> list[dict]:
        params = {"per_page": max(1, min(per_page, 100)), "context": "edit", "status": "publish,draft,future"}
        if search.strip():
            params["search"] = search.strip()[:100]
        rows = self._call("GET", "wp/v2/posts", params=params)
        out = []
        for p in rows if isinstance(rows, list) else []:
            title = (p.get("title") or {}).get("raw") or (p.get("title") or {}).get("rendered", "")
            excerpt = (p.get("excerpt") or {}).get("raw") or (p.get("excerpt") or {}).get("rendered", "")
            out.append({"id": str(p.get("id", "")), "name": html.unescape(_TAGS.sub("", str(title))).strip(),
                        "text": html.unescape(_TAGS.sub(" ", str(excerpt))).strip()[:1500],
                        "url": str(p.get("link", "")), "status": str(p.get("status", ""))})
        return [p for p in out if p["id"] and p["name"]]

    def media_src(self, media_id: int | None) -> str:
        if not media_id:
            return ""
        try:
            return str(self._call("GET", f"wp/v2/media/{int(media_id)}").get("source_url", ""))
        except BusinessError:
            return ""

    def post_images(self, post_id: str) -> dict:
        """Bài trên web: tên, đoạn mở, ảnh đại diện và các ảnh trong bài."""
        p = self._call("GET", f"wp/v2/posts/{int(post_id)}", params={"context": "edit"})
        raw = (p.get("content") or {}).get("raw", "")
        featured = int(p.get("featured_media") or 0)
        images = []
        if featured:
            images.append({"slot": "FEATURED", "media_id": featured, "src": self.media_src(featured), "alt": ""})
        images += [{"slot": "INLINE", **im} for im in inline_images(raw)]
        title = (p.get("title") or {}).get("raw", "")
        return {"id": str(p.get("id", post_id)), "name": title, "url": str(p.get("link", "")),
                "text": html.unescape(_TAGS.sub(" ", raw)).strip()[:3000], "images": images}

    def product_images(self, product_id: str) -> dict:
        """Sản phẩm WooCommerce (REST v3, cần mật khẩu ứng dụng có quyền quản lý cửa hàng): ảnh đại diện, album,
        ảnh trong mô tả. Không lấy giá."""
        p = self._call("GET", f"wc/v3/products/{int(product_id)}", params={"context": "edit"})
        images = []
        for i, im in enumerate(p.get("images") or []):
            images.append({"slot": "FEATURED" if i == 0 else "GALLERY", "media_id": int(im.get("id") or 0) or None,
                           "src": str(im.get("src", "")), "alt": str(im.get("alt", ""))})
        desc = str(p.get("description") or "")
        images += [{"slot": "INLINE", **im} for im in inline_images(desc)]
        return {"id": str(p.get("id", product_id)), "name": str(p.get("name", "")), "url": str(p.get("permalink", "")),
                "text": html.unescape(_TAGS.sub(" ", str(p.get("short_description") or desc))).strip()[:3000],
                "images": images,
                "specs": specs_from_product(p.get("attributes") or [],
                                            html_lines(f"{p.get('short_description') or ''}\n{desc}"))}

    def replace_image(self, kind: str, item_id: str, slot: str, old_src: str, old_media_id: int | None,
                      new: dict) -> None:
        """Thay một ảnh của sản phẩm / bài bằng ảnh mới (đã tải lên thư viện WordPress). Không đụng chỗ khác."""
        if kind == "POST":
            path = f"wp/v2/posts/{int(item_id)}"
            if slot == "FEATURED":
                self._call("POST", path, json={"featured_media": int(new["id"])})
                return
            raw = (self._call("GET", path, params={"context": "edit"}).get("content") or {}).get("raw", "")
            self._call("POST", path, json={"content": swap_inline(raw, old_src, old_media_id, new)})
            return
        path = f"wc/v3/products/{int(item_id)}"
        p = self._call("GET", path, params={"context": "edit"})
        if slot in ("FEATURED", "GALLERY"):
            imgs = [{"id": int(im["id"])} for im in p.get("images") or [] if im.get("id")]
            hit = next((i for i, im in enumerate(imgs) if im["id"] == old_media_id), None)
            if hit is None:
                raise BusinessError("WEB_CHANGED", "Ảnh cũ không còn trong sản phẩm (ai đó đã sửa trên web). "
                                                   "Mở lại trang ảnh của sản phẩm rồi làm lại.")
            imgs[hit] = {"id": int(new["id"])}
            self._call("PUT", path, json={"images": imgs})
            return
        self._call("PUT", path, json={"description": swap_inline(str(p.get("description") or ""), old_src,
                                                                 old_media_id, new)})

    def product_image_ids(self, product_id: str) -> list[int]:
        """Mã ảnh sản phẩm theo thứ tự trên web (ảnh đầu là ảnh đại diện, sau là album)."""
        p = self._call("GET", f"wc/v3/products/{int(product_id)}", params={"context": "edit"})
        return [int(im["id"]) for im in p.get("images") or [] if im.get("id")]

    def set_product_images(self, product_id: str, ids: list[int]) -> None:
        """Đặt lại toàn bộ ảnh sản phẩm theo thứ tự: ảnh đầu là ảnh đại diện. Ảnh gỡ ra vẫn còn trong thư viện."""
        self._call("PUT", f"wc/v3/products/{int(product_id)}", json={"images": [{"id": int(i)} for i in ids]})

    def add_image(self, kind: str, item_id: str, slot: str, new: dict) -> None:
        """Thêm ảnh vào mục đang thiếu: ảnh đại diện (bài, sản phẩm) hoặc cuối album sản phẩm."""
        if kind == "POST":
            if slot != "FEATURED":
                raise BusinessError("CANNOT_ADD", "Bài viết chỉ thêm được ảnh đại diện.")
            path = f"wp/v2/posts/{int(item_id)}"
            if int(self._call("GET", path, params={"context": "edit"}).get("featured_media") or 0):
                raise BusinessError("WEB_CHANGED", "Bài đã có ảnh đại diện (ai đó vừa đặt trên web). "
                                                   "Mở lại trang ảnh rồi chọn \"Thay bằng ảnh khác\".")
            self._call("POST", path, json={"featured_media": int(new["id"])})
            return
        path = f"wc/v3/products/{int(item_id)}"
        imgs = [{"id": int(im["id"])} for im in self._call("GET", path, params={"context": "edit"}).get("images") or []
                if im.get("id")]
        if slot == "FEATURED":
            if imgs:
                raise BusinessError("WEB_CHANGED", "Sản phẩm đã có ảnh đại diện (ai đó vừa đặt trên web). "
                                                   "Mở lại trang ảnh rồi chọn \"Thay bằng ảnh khác\".")
            imgs = [{"id": int(new["id"])}]
        elif slot == "GALLERY":
            if not imgs:
                raise BusinessError("NO_FEATURED", "Sản phẩm chưa có ảnh đại diện: thêm ảnh đại diện trước.")
            imgs.append({"id": int(new["id"])})
        else:
            raise BusinessError("CANNOT_ADD", "Chỉ thêm được ảnh đại diện hoặc ảnh album.")
        self._call("PUT", path, json={"images": imgs})

    def remove_image(self, kind: str, item_id: str, slot: str, media_id: int) -> None:
        """Hoàn tác thêm ảnh: gỡ ảnh đã thêm ra khỏi bài / sản phẩm (ảnh vẫn nằm trong thư viện WordPress)."""
        if kind == "POST":
            path = f"wp/v2/posts/{int(item_id)}"
            if int(self._call("GET", path, params={"context": "edit"}).get("featured_media") or 0) != int(media_id):
                raise BusinessError("WEB_CHANGED", "Ảnh đại diện trên web đã bị đổi sau khi thêm, sửa tay trong wp-admin.")
            self._call("POST", path, json={"featured_media": 0})
            return
        path = f"wc/v3/products/{int(item_id)}"
        imgs = [{"id": int(im["id"])} for im in self._call("GET", path, params={"context": "edit"}).get("images") or []
                if im.get("id")]
        keep = [im for im in imgs if im["id"] != int(media_id)]
        if len(keep) == len(imgs):
            raise BusinessError("WEB_CHANGED", "Ảnh đã thêm không còn trong sản phẩm (ai đó đã sửa trên web).")
        self._call("PUT", path, json={"images": keep})


_IMG = re.compile(r"<img\b[^>]*>", re.I)
_SRC = re.compile(r"""\bsrc\s*=\s*["']([^"']+)["']""", re.I)
_ALT = re.compile(r"""\balt\s*=\s*["']([^"']*)["']""", re.I)
_WPID = re.compile(r"\bwp-image-(\d+)\b")


def inline_images(content: str) -> list[dict]:
    out = []
    for tag in _IMG.findall(content or ""):
        src = _SRC.search(tag)
        if not src:
            continue
        mid = _WPID.search(tag)
        alt = _ALT.search(tag)
        out.append({"src": html.unescape(src.group(1)), "media_id": int(mid.group(1)) if mid else None,
                    "alt": html.unescape(alt.group(1)) if alt else ""})
    return out


def swap_inline(content: str, old_src: str, old_media_id: int | None, new: dict) -> str:
    """Đổi đúng thẻ <img> của ảnh cũ sang ảnh mới; bỏ srcset/sizes cũ để trình duyệt không hiện lại ảnh cũ.

    Bài soạn bằng Gutenberg có chú thích <!-- wp:image {"id":...} --> ngay trước ảnh: đổi luôn mã ảnh ở đó để
    trình soạn thảo không báo khối lỗi.
    """
    content = content or ""
    for m in _IMG.finditer(content):
        tag = m.group(0)
        src = _SRC.search(tag)
        if not src or html.unescape(src.group(1)) != old_src:
            continue
        new_tag = _SRC.sub(f'src="{html.escape(new["src"], quote=True)}"', tag, count=1)
        new_tag = re.sub(r"""\s(srcset|sizes)\s*=\s*["'][^"']*["']""", "", new_tag, flags=re.I)
        before = content[:m.start()]
        if old_media_id:
            new_tag = new_tag.replace(f"wp-image-{int(old_media_id)}", f"wp-image-{int(new['id'])}")
            start = before.rfind("<!-- wp:image")
            if start != -1 and "<!-- /wp:image" not in before[start:]:
                end = before.find("-->", start)
                if end != -1:
                    block = before[start:end].replace(f'"id":{int(old_media_id)}', f'"id":{int(new["id"])}', 1)
                    before = before[:start] + block + before[end:]
        return before + new_tag + content[m.end():]
    raise BusinessError("WEB_CHANGED", "Không thấy ảnh cũ trong nội dung nữa (ai đó đã sửa trên web). "
                                       "Mở lại trang ảnh rồi làm lại.")
