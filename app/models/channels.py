"""Kết nối kênh: Google Business, YouTube, TikTok, Zalo OA, Facebook (bình luận, tin nhắn)."""
from datetime import date, datetime

from sqlalchemy import (BigInteger, Boolean, Date, DateTime, Float, ForeignKey, ForeignKeyConstraint, Integer, String, Text,
                        UniqueConstraint, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..db import Base
from .core import Client

GBP_STATUSES = {"CHUA_NOI": "Chưa đăng nhập Google", "CHO_DUYET": "Chờ Google duyệt quyền API",
                "CHUA_BAT_API": "Chưa bật API trong Cloud", "CHON_DIA_DIEM": "Chọn địa điểm", "SAN_SANG": "Sẵn sàng",
                "LOI": "Lỗi, cần kết nối lại"}


class GoogleBusinessConnection(Base):
    """Nối hồ sơ Google Business (Google Maps) của khách qua OAuth của dự án Google Cloud của chính khách.

    Quyền Business Profile API phải xin Google duyệt (hạn mức 0 → 300/phút). Mã OAuth client secret và refresh token
    lưu mã hóa (app/google_business.py), không hiện lại trên màn hình. Chỉ đọc; trả lời đánh giá vẫn duyệt tay.
    """
    __tablename__ = "google_business_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    oauth_client_id: Mapped[str] = mapped_column(String(120))
    oauth_secret_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    google_email: Mapped[str] = mapped_column(String(200), default="")
    account_name: Mapped[str] = mapped_column(String(80), default="")     # accounts/123
    location_name: Mapped[str] = mapped_column(String(80), default="")    # locations/456
    location_title: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(14), default="CHUA_NOI")  # GBP_STATUSES
    error: Mapped[str] = mapped_column(Text, default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


YT_STATUSES = {"CHUA_NOI": "Chưa đăng nhập Google", "SAN_SANG": "Sẵn sàng", "LOI": "Lỗi, cần kết nối lại"}
YT_PRIVACY = {"public": "Công khai", "unlisted": "Không công khai (ai có link mới xem)", "private": "Riêng tư"}


class YouTubeConnection(Base):
    """Nối kênh YouTube của khách để tự đăng video ngắn (Shorts) đã duyệt (app/video_youtube.py, 14/12/2026).

    OAuth của dự án Google Cloud của chính khách (có thể dùng chung Client ID với Google Business). Client secret và
    refresh token lưu mã hóa, không hiện lại trên màn hình. Quyền xin: youtube.upload + youtube.readonly.
    """
    __tablename__ = "youtube_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    oauth_client_id: Mapped[str] = mapped_column(String(120))
    oauth_secret_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    google_email: Mapped[str] = mapped_column(String(200), default="")
    channel_id: Mapped[str] = mapped_column(String(40), default="")
    channel_title: Mapped[str] = mapped_column(String(200), default="")
    privacy: Mapped[str] = mapped_column(String(10), default="public")      # YT_PRIVACY: chế độ video đăng lên
    status: Mapped[str] = mapped_column(String(10), default="CHUA_NOI")     # YT_STATUSES
    error: Mapped[str] = mapped_column(Text, default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


TT_STATUSES = {"CHUA_NOI": "Chưa đăng nhập TikTok", "SAN_SANG": "Sẵn sàng", "LOI": "Lỗi, cần kết nối lại"}


class TikTokConnection(Base):
    """Nối tài khoản TikTok của khách để gửi video ngắn đã duyệt vào hộp thư TikTok (app/video_tiktok.py, 14/12/2026).

    App TikTok for Developers của chính khách (Login Kit + Content Posting API, quyền video.upload, chạy Sandbox được).
    Client secret, access token (24 giờ) và refresh token (365 ngày, TikTok có thể đổi mỗi lần làm mới) lưu mã hóa.
    Khác TikTok Shop (bảng marketplace): đây là tài khoản TikTok đăng video.
    """
    __tablename__ = "tiktok_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    client_key: Mapped[str] = mapped_column(String(64))
    client_secret_enc: Mapped[str] = mapped_column(Text, default="")
    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    open_id: Mapped[str] = mapped_column(String(100), default="")
    display_name: Mapped[str] = mapped_column(String(200), default="")
    username: Mapped[str] = mapped_column(String(60), default="")       # @tên TikTok (Chủ nhập) để ghi link video đã đăng
    status: Mapped[str] = mapped_column(String(10), default="CHUA_NOI")  # TT_STATUSES
    error: Mapped[str] = mapped_column(Text, default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


ZL_STATUSES = {"CHUA_NOI": "Chưa đăng nhập Zalo OA", "SAN_SANG": "Sẵn sàng", "LOI": "Lỗi, cần kết nối lại"}


class ZaloOaConnection(Base):
    """Nối Zalo OA của khách để tự đăng video ngắn đã duyệt thành bài viết video trên OA (app/video_zalo.py, 14/12/2026).

    App Zalo for Developers riêng của app Marketing (không dùng chung app của app quản lý để không giành token OA).
    OAuth v4 + PKCE. Access token ~25 giờ, refresh token 3 tháng và chỉ dùng được 1 lần (mỗi lần làm mới phải lưu mã mới).
    """
    __tablename__ = "zalo_oa_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(40))
    secret_enc: Mapped[str] = mapped_column(Text, default="")
    access_token_enc: Mapped[str] = mapped_column(Text, default="")
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refresh_token_enc: Mapped[str] = mapped_column(Text, default="")
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    code_verifier_enc: Mapped[str] = mapped_column(Text, default="")
    verify_file: Mapped[str] = mapped_column(String(120), default="")   # tệp HTML Zalo đòi để xác thực tên miền app
    verify_body: Mapped[str] = mapped_column(Text, default="")
    oa_id: Mapped[str] = mapped_column(String(40), default="")
    oa_name: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(10), default="CHUA_NOI")  # ZL_STATUSES
    error: Mapped[str] = mapped_column(Text, default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


ZL_ARTICLE_KINDS = {"normal": "Bài viết", "video": "Bài video"}


class ZaloOaArticle(Base):
    """Bài viết trên Zalo OA của khách (app/zalo_article.py, việc #9, 15/12/2026): bài app đăng (content_id) và bài đọc
    về từ OA (article/getslice). Chỉ để xem, ẩn/hiện và đếm số; nội dung bài nằm trên OA."""
    __tablename__ = "zalo_oa_articles"
    __table_args__ = (UniqueConstraint("client_id", "zl_id", name="zalo_oa_articles_client_zl"),
                      ForeignKeyConstraint(["client_id", "content_id"], ["content_items.client_id", "content_items.id"],
                                           name="zalo_oa_articles_bai_cung_khach", ondelete="SET NULL (content_id)"))
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    zl_id: Mapped[str] = mapped_column(String(40))
    kind: Mapped[str] = mapped_column(String(10), default="normal")      # ZL_ARTICLE_KINDS
    title: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(10), default="show")      # show / hide (trạng thái trên OA)
    link: Mapped[str] = mapped_column(String(500), default="")
    thumb: Mapped[str] = mapped_column(String(1000), default="")
    views: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)
    created_on: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # lúc tạo trên OA
    content_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


class FacebookConnection(Base):
    """Nối Facebook Page của khách qua app Meta của chính khách (chế độ Development, không cần Meta xét duyệt).

    App Secret và mã Page (page access token) lưu mã hóa (app/facebook.py), không hiện lại trên màn hình.
    Mã Page lấy từ mã người dùng dài hạn nên không hết hạn, trừ khi người cấp đổi mật khẩu / gỡ quyền app.
    """
    __tablename__ = "facebook_connections"
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(String(40))
    app_secret_enc: Mapped[str] = mapped_column(Text, default="")
    user_token_enc: Mapped[str] = mapped_column(Text, default="")   # mã người dùng dài hạn (chỉ để chọn Page)
    page_id: Mapped[str] = mapped_column(String(40), default="")
    page_name: Mapped[str] = mapped_column(String(200), default="")
    page_token_enc: Mapped[str] = mapped_column(Text, default="")
    oauth_state: Mapped[str] = mapped_column(String(64), default="")
    connected_by: Mapped[str] = mapped_column(String(120), default="")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str] = mapped_column(Text, default="")             # lỗi gần nhất (mã hết hạn, bị gỡ quyền...)
    auto_reply: Mapped[bool] = mapped_column(Boolean, default=True)  # tự trả lời bình luận thường (nút tắt ở tab)
    comments_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    comments_error: Mapped[str] = mapped_column(Text, default="")
    # Tin nhắn Messenger (12/12/2026, quyền pages_messaging): nút tắt riêng, lần đọc gần nhất, lỗi đọc
    auto_reply_messages: Mapped[bool] = mapped_column(Boolean, default=True)
    messages_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    messages_error: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())


FB_COMMENT_STATUSES = {"CHO_MAY": "Chờ máy soạn", "DANG_SOAN": "Máy đang soạn", "DA_TRA_LOI": "Đã trả lời",
                       "CHO_DUYET": "Chờ duyệt (quá giới hạn / đã tắt tự trả lời)", "CHO_ANH": "Cần anh xem",
                       "BO_QUA": "Bỏ qua", "LOI": "Lỗi"}


class FacebookComment(Base):
    """Bình luận trên bài của Page. Máy AI phân loại + soạn trả lời; câu hỏi thường thì app tự trả lời (giới hạn mỗi giờ),
    hỏi giá / khiếu nại / chê thì không trả lời, báo Zalo cho anh (app/facebook_comments.py)."""
    __tablename__ = "facebook_comments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    comment_id: Mapped[str] = mapped_column(String(80), unique=True)
    post_id: Mapped[str] = mapped_column(String(80), default="")
    post_text: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(120), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    commented_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="CHO_MAY")
    kind: Mapped[str] = mapped_column(String(12), default="")      # THUONG / HOI_GIA / KHIEU_NAI / BO_QUA
    reason: Mapped[str] = mapped_column(String(300), default="")
    reply: Mapped[str] = mapped_column(Text, default="")
    reply_id: Mapped[str] = mapped_column(String(80), default="")
    replied_by: Mapped[str] = mapped_column(String(120), default="")
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_tries: Mapped[int] = mapped_column(Integer, default=0)
    ai_error: Mapped[str] = mapped_column(Text, default="")
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()


FB_MESSAGE_STATUSES = {**FB_COMMENT_STATUSES, "QUA_24H": "Quá 24 giờ, trả lời trong Meta Business Suite"}


class FacebookMessage(Base):
    """Một lượt khách nhắn Page qua Messenger (các tin liền nhau chưa được trả lời gộp làm một). Máy AI phân loại + soạn;
    câu thường tự trả lời (giới hạn mỗi giờ, trong cửa sổ 24 giờ của Messenger), hỏi giá / đặt hàng / khiếu nại thì
    Zalo báo anh kèm câu gợi ý để duyệt (app/facebook_messages.py). Không lưu số điện thoại vào khách hỏi (Lead)."""
    __tablename__ = "facebook_messages"
    __table_args__ = (
        ForeignKeyConstraint(["client_id", "lead_id"], ["leads.client_id", "leads.id"],
                             name="facebook_messages_lead_cung_khach", ondelete="SET NULL (lead_id)"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    client_id: Mapped[int] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"), index=True)
    conv_id: Mapped[str] = mapped_column(String(80), index=True)
    psid: Mapped[str] = mapped_column(String(40), default="")      # mã khách theo Page, để gửi trả lời
    last_mid: Mapped[str] = mapped_column(String(120), unique=True)  # mã tin mới nhất của khách trong lượt này
    author: Mapped[str] = mapped_column(String(120), default="")
    message: Mapped[str] = mapped_column(Text, default="")
    history: Mapped[str] = mapped_column(Text, default="")          # vài tin trước đó (để máy hiểu ngữ cảnh)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="CHO_MAY")
    kind: Mapped[str] = mapped_column(String(12), default="")
    reason: Mapped[str] = mapped_column(String(300), default="")
    reply: Mapped[str] = mapped_column(Text, default="")
    reply_mid: Mapped[str] = mapped_column(String(120), default="")
    replied_by: Mapped[str] = mapped_column(String(120), default="")
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lead_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ai_tries: Mapped[int] = mapped_column(Integer, default=0)
    ai_error: Mapped[str] = mapped_column(Text, default="")
    ai_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    client: Mapped[Client] = relationship()
