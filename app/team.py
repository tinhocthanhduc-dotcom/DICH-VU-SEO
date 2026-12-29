"""Đội AI, đợt 1: Trưởng nhóm theo luật giao việc cho các vai, theo dõi tiến độ, gom về hàng chờ anh duyệt.

Trưởng nhóm KHÔNG tự viết, không tự vẽ, không có quyền duyệt hay đăng. Nó chỉ chọn việc dựa trên số liệu đã có trong app,
gọi đúng các phần đã có (lập lịch, Search Console, Xưởng ảnh, Bộ ảnh sản phẩm) rồi ghi một phiếu cho mỗi việc: vì sao chọn,
kết quả kỳ vọng. Máy Codex/Claude trên Z2 làm như cũ; xong việc nào cũng dừng ở bản nháp chờ người duyệt.

Chạy sáng Thứ 2 cùng n8n lập lịch (POST /n8n/lap-lich) cho tuần kế hoạch, hoặc bấm "Giao việc ngay" ở trang Đội AI.
Mỗi khách phải bật Đội AI; hạn mức tuần chặn việc sinh quá nhiều bản nháp. Chạy lại cùng tuần không tạo thêm phiếu.

Luật chọn việc (đợt 1):
- Nghiên cứu: quét Search Console 28 ngày nếu lần quét trước cũ hơn 20 giờ, báo số gợi ý tối ưu đang có.
- SEO: gợi ý Search Console (từ khóa sát trang 1, ít bấm, bài không hiện) có bài trên web thì chiếm suất "sửa bài cũ" của
  tuần trước tiên; phần còn lại do bộ lập lịch lấp (từ khóa Đã chọn chưa có bài, bài điểm SEO thấp). Số bài theo
  "Bài web mỗi tuần" của khách.
- Sửa bài điểm thấp (22/11/2026): ngoài suất trên, mỗi tuần thêm tối đa "sua" bài cũ điểm SEO dưới 80 cho AI viết lại,
  rải đều Thứ 2–Thứ 7. Bài dưới 50 có lượt hiện Google trước, rồi bài dưới 50, rồi bài 50–79 nhiều lượt hiện. Bài vừa
  sửa trong 90 ngày không lấy lại. Bài sửa đi đường tự đăng sau 24h có Zalo báo + Hoãn, trần 4 bài sửa/ngày
  (10/12/2026: mặc định 14 bài/tuần).
- Thiết kế: bài trên web thiếu ảnh đại diện → AI vẽ ảnh đại diện (tối đa anh_dd/tuần); sản phẩm chưa có bộ ảnh, nhiều
  lượt hiện Google trước → làm Bộ ảnh sản phẩm (tối đa bo_anh/tuần). Từ 29/12/2026 chỉ chọn sản phẩm là máy in
  (app/printer_only.py).
- Mạng xã hội (đợt 3): chia sẻ bài web mới lên Facebook/Zalo và Google Business, giới thiệu sản phẩm (tối đa mxh/tuần);
  mỗi đánh giá Google chưa trả lời một phiếu. Không bao giờ tự đăng.

29/12/2026: tệp này chỉ còn là mặt tiền. Code nằm ở team_base (hằng số, hạn mức), team_plan (giao việc tuần),
team_track (theo dõi, cài đặt, giao ban), team_auto (tự đăng, gỡ). Mọi tên cũ vẫn gọi được qua `team.<tên>`.
Thay thế tạm trong test: thay ở `team_base` (auto, GOOGLE_POSTS, CAMPAIGN_JOBS), thay ở đây không có hiệu lực
(tests/test_tach_tep.py canh việc này).
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from . import audit, content, content_plan, opportunities, planner
from .clients import get_client
from .content import _event
from .printer_only import is_printer
from .update_guard import problem
from .errors import BusinessError
from .models import (OPPORTUNITY_KINDS, TEAM_KINDS, Client, ContentItem, ImageJob, MediaProject, ProductSheet,
                     Publication, SeoOpportunity, TeamTask, User, WebConnection, WebItem)
from .web_publish import today_vn
from . import team_base as base
from .team_base import (  # noqa: F401
    ACTOR, ADOPT_AHEAD_DAYS, ADOPT_DAYS, APP_CHANNELS, AUTO, AUTO_KINDS,
    AUTO_LABELS, AUTO_RANGE, CAMPAIGN_JOBS, CAMPAIGN_JOB_GRACE, DAILY_CAP, DESIGN_DAYS,
    FB_DAYS, FB_TAKEN, FB_WEEK, FB_WEEK_MAX, FINAL, GOOGLE_DAY, GOOGLE_POSTS,
    KINDS_SHORT, NOTICE_HOURS, NOTICE_MIN_HOURS, ONE_FLAG, PRODUCT_REPEAT_DAYS, QUOTA,
    QUOTA_LABELS, QUOTA_MAX, RESCAN_HOURS, REVIEW_DAYS, Run, SHARE_DAYS,
    STATUS_ORDER, UNDO_DAYS, WEEKDAYS, _fb_count, _fb_from_form, _task,
    fb_cap, fb_days, fb_one_room, fb_per_week, fb_room, mxh_plan,
    plan_week_of, quota,
)
from .team_plan import (  # noqa: F401
    _campaign_jobs, _content_task, _count, _dups, _featured, _fix_weak, _mxh_count,
    _gsc_reason, _gsc_update, _links, _product_sets, _product_sources, _promote,
    _queue_write, _research, _reviews, _seo, _share, _share_sources,
    _social, _social_links, finish, product_dict, run_all, run_client,
    weak_posts,
)
from .team_track import (  # noqa: F401
    _adopt_one_social, _adopt_orphans, _auto_from_form, _close_stale_jobs, _media_state, _monday,
    _state, adopt_ahead, adopt_manual, adopt_update, brief, counts,
    late, link, refresh, save_auto, save_settings, set_on,
    skip, tasks, weeks,
)
from .team_auto import (  # noqa: F401
    AutoRun, _approve_channel, _channel_block, _done_today, _is_product, _item_of,
    _need_image, _orphan_why, _publish, _redirect_block, autopublish, block_reason,
    can_undo, cap_key, drop_fb_extra, due_at, fb_extra, from_one,
    goes_live, set_hold, short_kind, undo_auto, unnotify, wait_hours,
    why_not_auto,
)


def auto(client: Client) -> dict[str, int]:
    """Chính sách tự đăng của khách. Gọi qua team_base để chỗ nào trong app cũng theo cùng một hàm (kể cả khi test thay)."""
    return base.auto(client)
