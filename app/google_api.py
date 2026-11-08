"""Gọi Search Console và GA4 bằng tài khoản dịch vụ Google (miễn phí, chỉ đọc).

Một khóa tài khoản dịch vụ dùng chung cho mọi khách: khách (hoặc mình) thêm email của tài khoản dịch vụ vào quyền
xem Search Console / GA4 của web khách là app đọc được. Khóa lưu mã hóa trong bảng app_secrets.
"""
import json
import time
from urllib.parse import quote

import httpx
import jwt
from sqlalchemy.orm import Session

from . import audit
from .errors import BusinessError
from .models import AppSecret, User
from .web_publish import decrypt, encrypt

SECRET_NAME = "google_service_account"
SCOPES = "https://www.googleapis.com/auth/webmasters.readonly https://www.googleapis.com/auth/analytics.readonly"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GSC = "https://www.googleapis.com/webmasters/v3"
GA4 = "https://analyticsdata.googleapis.com/v1beta"


def _parse_key(text: str) -> dict:
    try:
        key = json.loads(text)
    except (ValueError, TypeError):
        raise BusinessError("BAD_KEY", "Tệp khóa không phải JSON. Tải lại tệp .json của tài khoản dịch vụ trong Google Cloud.")
    if not isinstance(key, dict) or key.get("type") != "service_account" or not key.get("client_email") \
            or "PRIVATE KEY" not in str(key.get("private_key", "")):
        raise BusinessError("BAD_KEY", "Đây không phải khóa tài khoản dịch vụ (cần có client_email và private_key).")
    return key


def save_key(session: Session, user: User, text: str) -> str:
    if not user.is_owner:
        raise BusinessError("FORBIDDEN", "Chỉ tài khoản Chủ mới cài được kết nối Google.", status=403)
    key = _parse_key(text)
    row = session.get(AppSecret, SECRET_NAME) or AppSecret(name=SECRET_NAME)
    row.value_enc = encrypt(json.dumps(key))
    session.add(row)
    audit.log(session, user.id, "google.key", email=key["client_email"])
    session.commit()
    return key["client_email"]


def load_key(session: Session) -> dict | None:
    row = session.get(AppSecret, SECRET_NAME)
    return json.loads(decrypt(row.value_enc)) if row else None


def service_email(session: Session) -> str:
    key = load_key(session)
    return key["client_email"] if key else ""


class Google:
    """Gọi API Google bằng một khóa tài khoản dịch vụ. `http` thay được bằng httpx.Client giả khi test."""

    def __init__(self, key: dict, http: httpx.Client | None = None):
        self.key = key
        self.http = http or httpx.Client(timeout=60)
        self._token = ""

    @classmethod
    def from_db(cls, session: Session, http=None) -> "Google":
        key = load_key(session)
        if key is None:
            raise BusinessError("NO_GOOGLE", "Chưa cài kết nối Google. Vào Cài đặt Google để tải khóa tài khoản dịch vụ lên.")
        return cls(key, http)

    def token(self) -> str:
        if self._token:
            return self._token
        now = int(time.time())
        assertion = jwt.encode({"iss": self.key["client_email"], "scope": SCOPES, "aud": TOKEN_URL,
                                "iat": now, "exp": now + 3600}, self.key["private_key"], algorithm="RS256")
        try:
            r = self.http.post(TOKEN_URL, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                                "assertion": assertion})
        except httpx.HTTPError as e:
            raise BusinessError("GOOGLE_DOWN", f"Không kết nối được Google: {e}")
        if r.status_code != 200:
            raise BusinessError("GOOGLE_AUTH", "Google từ chối khóa tài khoản dịch vụ (khóa đã bị xóa hoặc sai). "
                                               "Tạo khóa mới rồi tải lên lại.")
        self._token = r.json()["access_token"]
        return self._token

    def _call(self, method: str, url: str, what: str, body: dict | None = None) -> dict:
        try:
            r = self.http.request(method, url, json=body, headers={"Authorization": f"Bearer {self.token()}"})
        except httpx.HTTPError as e:
            raise BusinessError("GOOGLE_DOWN", f"Không kết nối được Google: {e}")
        if r.status_code == 403:
            raise BusinessError("GOOGLE_FORBIDDEN", f"{what}: tài khoản dịch vụ {self.key['client_email']} chưa được "
                                                    "cấp quyền xem, hoặc API chưa được bật trong Google Cloud.")
        if r.status_code == 404:
            raise BusinessError("GOOGLE_NOT_FOUND", f"{what}: không tìm thấy, kiểm tra lại địa chỉ / mã thuộc tính.")
        if r.status_code != 200:
            try:
                msg = r.json().get("error", {}).get("message", "")
            except ValueError:
                msg = r.text[:200]
            raise BusinessError("GOOGLE_ERROR", f"{what}: Google báo lỗi {r.status_code} {msg}".strip())
        return r.json()

    # ---------- Search Console ----------

    def gsc_sites(self) -> list[str]:
        data = self._call("GET", f"{GSC}/sites", "Search Console")
        return sorted(s["siteUrl"] for s in data.get("siteEntry", []) if s.get("permissionLevel") != "siteUnverifiedUser")

    def gsc_query(self, site: str, start: str, end: str, dimensions: list[str], limit: int = 1000) -> list[dict]:
        """Trả về [{keys: [...], clicks, impressions, ctr, position}]; không có dimension thì 1 dòng tổng."""
        body = {"startDate": start, "endDate": end, "dimensions": dimensions, "rowLimit": limit, "type": "web"}
        data = self._call("POST", f"{GSC}/sites/{quote(site, safe='')}/searchAnalytics/query", "Search Console", body)
        return data.get("rows", [])

    # ---------- GA4 ----------

    def ga4_report(self, prop: str, body: dict) -> list[dict]:
        """Trả về [{dims: [...], mets: [số...]}]."""
        data = self._call("POST", f"{GA4}/properties/{prop}:runReport", "Google Analytics", body)
        out = []
        for row in data.get("rows", []):
            out.append({"dims": [d.get("value", "") for d in row.get("dimensionValues", [])],
                        "mets": [float(m.get("value") or 0) for m in row.get("metricValues", [])]})
        return out
