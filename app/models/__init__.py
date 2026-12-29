"""Cấu trúc bảng. Mọi dữ liệu nghiệp vụ gắn với một khách hàng (client_id) để nhiều khách dùng chung một app.

29/12/2026: tách từ một tệp models.py thành thư mục, mỗi phần một tệp; chỉ dời code, bảng không đổi. Mọi nơi vẫn
`from app.models import ...` như cũ. Thêm bảng mới: viết vào tệp của phần đó rồi thêm tên vào danh sách bên dưới
(tests/test_tach_tep.py báo nếu quên).
"""
from .core import (  # noqa: F401
    AuditLog, BrandProfile, CLIENT_STATUSES, Client, ClientMember, PACKAGES,
    ROLES, TabView, User, WRITERS,
)
from .content import (  # noqa: F401
    ALT_PROBLEMS, ALT_STATUSES, CHANNELS, CONTENT_STATUSES, ContentEvent, ContentItem,
    ImageAlt, KEYWORD_SOURCES, KEYWORD_STATUSES, Keyword, WEB_KINDS, WebConnection,
    WebItem, WorkerHeartbeat,
)
from .media import (  # noqa: F401
    ASSET_KINDS, ASSET_STATUSES, ContentImage, ImageJob, MEDIA_PURPOSES, MEDIA_SOURCES,
    MEDIA_STATUSES, MediaAsset, MediaProject, MediaReview, ProductSheet, WEB_SLOTS,
)
from .seo import (  # noqa: F401
    AppFlag, AppSecret, DUP_ACTIONS, DUP_STATUSES, DupFix, LINK_STATUSES,
    LinkBatch, LinkSuggestion, MonthlyReport, OPPORTUNITY_KINDS, REPLY_STATUSES, ReviewReply,
    ReviewSnapshot, SeoOpportunity,
)
from .team import (  # noqa: F401
    TEAM_KINDS, TEAM_ROLES, TEAM_STATUSES, TeamTask,
)
from .growth import (  # noqa: F401
    AI_POLICIES, AI_PROVIDERS, AI_TIERS, Action, AiCredential, AiPlanFee,
    AiPrice, AiRun, AutopublishPolicy, BRIEF_STATUSES, Budget, BudgetReservation,
    CREDENTIAL_STATUSES, FACT_KINDS, LISTING_CHANNELS, LISTING_STATUSES, Listing, MARGIN_BANDS,
    OutboxEvent, PRODUCT_SOURCES, Product, ProductBrief, PublishBundle,
)
from .campaign import (  # noqa: F401
    CAMPAIGN_GOALS, CAMPAIGN_STATUSES, Campaign, CampaignPlan, CampaignProduct, LEAD_CHANNELS,
    LEAD_EVIDENCE, LEAD_STATUSES, LINK_CHANNELS, Lead, PLAN_STATUSES, PUBLICATION_STATUSES,
    Publication, TrackingLink,
)
from .channels import (  # noqa: F401
    FB_COMMENT_STATUSES, FB_MESSAGE_STATUSES, FacebookComment, FacebookConnection, FacebookMessage, GBP_STATUSES,
    GoogleBusinessConnection, TT_STATUSES, TikTokConnection, YT_PRIVACY, YT_STATUSES, YouTubeConnection,
    ZL_ARTICLE_KINDS, ZL_STATUSES, ZaloOaArticle, ZaloOaConnection,
)
from .sales import (  # noqa: F401
    ATTRIBUTION_LEVELS, Attribution, COUNTED_STATUSES, CampaignCost, ErpOrder, ORDER_KINDS,
    ORDER_STATUSES, ProfitSnapshot, SALES_OPP_KINDS, SALES_OPP_STATUSES, SalesOpportunity, SyncState,
)
from .extra import (  # noqa: F401
    EMAIL_CAMPAIGN_STATUSES, EMAIL_CONSENTS, EMAIL_CONSENT_WAYS, EmailCampaign, EmailConnection, EmailContact,
    INTAKE_STATUSES, MARKETPLACES, MarketplaceConnection, MarketplaceProduct, ProductIntake, REC_KINDS,
    REC_STATUSES, Recommendation, SHORT_VIDEO_CHANNELS, SHORT_VIDEO_KINDS, SHORT_VIDEO_STATUSES, ShortVideo,
)
from ..db import Base  # noqa: F401,E402
