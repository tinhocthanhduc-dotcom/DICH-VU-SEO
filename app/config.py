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
    # Khóa cho máy viết trên Z2 hỏi việc (scripts/may_ai.py). Trống thì cổng /ai tắt.
    ai_worker_key: str = ""
    # Khóa cho n8n trên Z2 lấy tóm tắt việc chờ để nhắn Zalo (app/n8n_api.py). Trống thì cổng /n8n tắt.
    n8n_key: str = ""
    # Địa chỉ app mà người mở link trong tin Zalo dùng.
    public_url: str = "https://marketing.quanlythanhduc.com"
    # Thư mục lưu ảnh tải lên, logo khách và ảnh đã ghép (trên Z2 là ổ dữ liệu Docker "media").
    media_dir: str = "media"
    # "production" (bản thật) hoặc "staging" (bản thử). Bản thử KHÔNG BAO GIỜ ghi ra web khách, kể cả khi
    # database khôi phục từ bản thật có sẵn mật khẩu web: mọi lệnh ghi WordPress bị chặn ở app/web_publish.py.
    env: str = "production"
    # Mã commit đang chạy, do scripts/len-z2.sh truyền vào lúc build. /health trả về để biết Z2 chạy bản nào.
    git_commit: str = "unknown"

    @property
    def is_staging(self) -> bool:
        return self.env.strip().lower() != "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
