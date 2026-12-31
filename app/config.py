"""Cấu hình đọc từ biến môi trường (deploy/.env trên Z2, không đưa lên GitHub)."""
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="SEO_", extra="ignore")

    database_url: str = "postgresql+psycopg://seo:seo@localhost:5432/seo"
    # Khóa ký phiên đăng nhập. Trên máy chủ thật bắt buộc là chuỗi ngẫu nhiên dài.
    secret_key: str = "change-me"
    # Phiên đăng nhập tự gia hạn khi còn dùng (TUẤN 18/11/2026, giống app quản lý): bỏ không mở app quá web_idle_days
    # thì phải đăng nhập lại; dù dùng liên tục cũng phải nhập lại mật khẩu sau web_max_days. Đổi mật khẩu, khóa tài khoản vẫn văng ngay.
    web_idle_days: int = Field(default=7, ge=1, le=90)
    web_max_days: int = Field(default=30, ge=1, le=365)
    # Chạy sau HTTPS (Cloudflare) thì bật để cookie chỉ gửi qua https.
    cookie_secure: bool = False
    app_name: str = "Marketing"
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
    # Đọc app quản lý (ERP) qua cổng chỉ đọc /marketing/v1. Khóa "Growth OS" tạo ở app quản lý › Quản trị › Trợ lý AI,
    # anh tự dán vào deploy/.env (ERP_API_KEY). Trống thì tắt đồng bộ. Chỉ gọi được từ trong Z2 (deploy/docker-compose.erp.yml).
    erp_api_url: str = "http://api:8000"
    erp_api_key: str = ""
    # Khóa thứ hai "Growth OS · Lãi đóng góp (có giá vốn)" (phạm vi marketing_cost), chỉ để gọi POST /contribution.
    # Trống thì không tính lãi; phần còn lại vẫn chạy.
    erp_cost_api_key: str = ""
    # Khóa thứ ba "Growth OS · Gửi ảnh sản phẩm lên Đăng web" (phạm vi marketing_post): Sản phẩm từ ảnh gửi ảnh + mã TD
    # sang màn Đăng web để máy tự đăng (không giá). Trống thì phiếu dừng ở "Chờ tạo trang trên web".
    erp_publish_api_key: str = ""
    # Khóa thứ tư "Growth OS · Danh sách email khách (Email Brevo)" (phạm vi marketing_email): lấy tên + email khách
    # cho kênh Email (app/email_brevo.py). Trống thì không lấy, danh bạ email vẫn thêm tay được.
    erp_email_api_key: str = ""
    erp_client_code: str = "KH001"   # khách nhận dữ liệu ERP (Thành Đức)
    erp_web_url: str = "https://quanlythanhduc.com"  # địa chỉ app quản lý mở trên trình duyệt (link Nhắc mực)
    # Đọc khách hỏi từ ONE (Office AI ONE) qua cổng chỉ đọc /feeds/inquiries (app/one_sync.py, 11/12/2026). Khóa là
    # INQUIRY_FEED_KEY bên ONE, anh tự dán vào deploy/.env (ONE_FEED_KEY). Trống thì tắt, form ghi khách hỏi tay vẫn dùng.
    one_feed_url: str = "http://one-api:8000"
    one_feed_key: str = ""

    # Cổng tải lên trong mạng cửa hàng (app/lan_upload.py, cổng 8025 trên Z2). lan_upload_url là địa chỉ điện thoại mở
    # khi đang dùng Wi-Fi cửa hàng (ví dụ http://192.168.1.10:8025), chỉ để hiện ở trang Cài đặt.
    # lan_upload_nets: dải mạng được phép, cách nhau dấu phẩy; trống thì 10/8, 172.16/12, 192.168/16.
    lan_upload_url: str = ""
    lan_upload_nets: str = ""
    # Khóa cho script D:\video-kit\day-video.ps1 đẩy video thành phẩm vào đúng mục VID-<id> (việc #21, 30/12/2026).
    # Chỉ dùng ở cổng 8025 (trong mạng cửa hàng), chỉ được tải file video thành phẩm của khách video_push_client.
    # Trống thì tắt đường /api/video. Tạo: python -c "import secrets; print(secrets.token_urlsafe(32))".
    video_push_token: str = ""
    video_push_client: str = "KH001"

    # Phiên bản Graph API của Facebook (mỗi bản sống khoảng 2 năm; Meta báo trước khi tắt).
    facebook_graph_version: str = "v24.0"

    # Gemini vẽ ảnh đại diện bài web + ảnh bài Facebook của khách Nội bộ (anh Tuấn chốt 29/11/2026, app/gemini_images.py).
    # Khóa API Gemini của công ty (Google AI Studio, phải bật thanh toán). Trống thì tắt, Codex vẽ như cũ.
    gemini_api_key: str = ""
    gemini_image_model: str = "gemini-3.1-flash-image"  # Nano Banana 2, có trong danh sách model của khóa (29/11)
    gemini_image_vnd: int = Field(default=1800, ge=0)        # ước tính một ảnh 1K (0,067 USD), để đếm trần tháng
    gemini_month_vnd: int = Field(default=200_000, ge=0)     # trần tiền Gemini mỗi tháng; chạm trần thì Codex vẽ

    # Lượt xem YouTube Shorts tự động (app/video_views.py, 13/12/2026): khóa API Google Cloud có bật "YouTube Data API v3"
    # (miễn phí 10.000 lượt/ngày). Trống thì thử GEMINI_API_KEY (nếu cùng dự án Google Cloud đã bật YouTube Data API).
    youtube_api_key: str = ""

    @property
    def is_staging(self) -> bool:
        return self.env.strip().lower() != "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
