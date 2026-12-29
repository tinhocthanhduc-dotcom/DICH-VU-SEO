"""Test chạy trên PostgreSQL thật. Đặt SEO_TEST_DATABASE_URL tới một database rỗng dành riêng cho test."""
import os
import re
import tempfile

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

TEST_URL = os.environ.get("SEO_TEST_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/seo_test")
os.environ["SEO_DATABASE_URL"] = TEST_URL
os.environ["SEO_SECRET_KEY"] = "test-secret-key-at-least-32-bytes-long"
os.environ["SEO_AI_WORKER_KEY"] = "khoa-may-viet-bai-test"
os.environ.setdefault("SEO_CUTOUT", "off")  # test không tải mô hình tách nền (180 MB): dùng cách nền trắng
os.environ["SEO_MEDIA_DIR"] = tempfile.mkdtemp(prefix="seo-media-test-")

from app.config import get_settings  # noqa: E402
from app.db import new_session, reset_engine  # noqa: E402
from app.main import app  # noqa: E402
from app.users import create_user  # noqa: E402

PASSWORD = "matkhau-test-123"
ROOT = os.path.join(os.path.dirname(__file__), "..")


@pytest.fixture(scope="session")
def engine():
    get_settings.cache_clear()
    reset_engine()
    eng = create_engine(TEST_URL)
    with eng.begin() as conn:
        conn.execute(text("drop schema public cascade; create schema public"))
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "migrations"))
    cfg.attributes["database_url"] = TEST_URL
    command.upgrade(cfg, "head")
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean(engine):
    with engine.begin() as conn:
        conn.execute(text("truncate sync_state, tab_views, app_flags, ai_plan_fees, ai_prices, image_alts, monthly_reports, app_secrets, web_items, media_assets, image_jobs, media_projects, media_reviews, content_images, worker_heartbeats, content_events, content_items, keywords, web_connections, audit_log, client_members, brand_profiles, clients, users restart identity cascade"))
    yield


@pytest.fixture
def db(engine):
    with new_session() as s:
        yield s


@pytest.fixture
def make_user(db):
    def _make(username: str, role: str = "editor"):
        return create_user(db, None, username, username.title(), PASSWORD, role)
    return _make


class Browser(TestClient):
    """Trình duyệt giả: đăng nhập, tự lấy mã csrf từ trang rồi gửi form."""

    def login(self, username: str, password: str = PASSWORD):
        r = self.post("/dang-nhap", data={"username": username, "password": password}, follow_redirects=False)
        assert r.status_code == 303, r.text
        return r

    def csrf(self, path: str = "/tai-khoan") -> str:
        m = re.search(r'name="csrf" value="([0-9a-f]+)"', self.get(path).text)
        assert m, "Không thấy mã csrf"
        return m.group(1)

    def submit(self, path: str, data: dict, page: str = "/tai-khoan", **kw):
        return self.post(path, data={**data, "csrf": self.csrf(page)}, follow_redirects=False, **kw)


@pytest.fixture
def browser(engine):
    with Browser(app) as c:
        yield c
