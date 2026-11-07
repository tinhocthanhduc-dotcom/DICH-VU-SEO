"""Cấu hình đọc từ biến môi trường (deploy/.env trên Z2, không đưa lên GitHub)."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="SEO_", extra="ignore")

    database_url: str = "postgresql+psycopg://seo:seo@localhost:5432/seo"
    # Khóa ký phiên đăng nhập. Trên máy chủ thật bắt buộc là chuỗi ngẫu nhiên dài.
    secret_key: str = "change-me"
    session_hours: int = 12
    # Chạy sau HTTPS (Cloudflare) thì bật để cookie chỉ gửi qua https.
    cookie_secure: bool = False
    app_name: str = "Dịch vụ SEO"
    # Khóa cho Codex trên Z2 hỏi việc viết bài (scripts/codex_viet_bai.py). Trống thì cổng /ai tắt.
    ai_worker_key: str = ""
    # Thư mục lưu ảnh tải lên, logo khách và ảnh đã ghép (trên Z2 là ổ dữ liệu Docker "media").
    media_dir: str = "media"


@lru_cache
def get_settings() -> Settings:
    return Settings()
