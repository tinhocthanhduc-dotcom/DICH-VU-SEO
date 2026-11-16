"""Biên bản hiện trạng + số mốc (baseline) cho Đợt 1 Growth OS (D1-1, D1-2).

Chỉ ĐỌC database, chỉ ra số tổng hợp: không in nội dung bài, mật khẩu, khóa hay thông tin khách.
Chạy trên Z2: docker compose -f deploy/docker-compose.yml --env-file deploy/.env exec web python -m scripts.hien_trang
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import team
from .models import (CONTENT_STATUSES, TEAM_STATUSES, AuditLog, Client, ContentEvent, ContentItem, ImageJob, TeamTask,
                     WorkerHeartbeat)

PUBLISH = ("Đăng lên web", "Tự đăng có hẹn giờ", "Đánh dấu đã đăng", "Cập nhật bài cũ trên web", "Đã đăng trên web (tự cập nhật)")
APPROVE = ("Nhóm duyệt", "Duyệt (khách nội bộ)", "Khách duyệt qua link", "Ghi nhận khách đã duyệt")
QC_OK = ("Đạt soát chéo",)
QC_BAD = ("Chưa đạt soát chéo, gửi viết lại", "Chưa đạt soát chéo, cần anh xem")
QC_ERR = ("Soát chéo lỗi",)
WRITE_FAIL = ("Không viết được",)


def _is_write_request(action: str) -> bool:
    return (action.startswith("Gửi ") and action.endswith(" viết")) or action.startswith("Tự gửi ") \
        or action.startswith("Giao ") and " viết bài" in action or action.startswith("Đổi chủ đề, hết trùng")


def _pct(a: int, b: int) -> str:
    return f"{a * 100 / b:.0f}% ({a}/{b})" if b else "chưa có"


def _hours(xs: list[float]) -> str:
    return f"{median(xs):.1f} giờ (trung vị, {len(xs)} bài)" if xs else "chưa có"


def collect(session: Session, days: int = 30, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=days)
    out = {"days": days, "at": now, "clients": [], "workers": [], "audit": {}}
    for c in session.scalars(select(Client).order_by(Client.id)):
        status = Counter(dict(session.execute(
            select(ContentItem.status, func.count()).where(ContentItem.client_id == c.id).group_by(ContentItem.status)).all()))
        ev = session.execute(
            select(ContentEvent.content_id, ContentEvent.action, ContentEvent.at)
            .join(ContentItem, ContentItem.id == ContentEvent.content_id)
            .where(ContentItem.client_id == c.id, ContentEvent.at >= since)
            .order_by(ContentEvent.content_id, ContentEvent.at, ContentEvent.id)).all()
        writes = sum(1 for _, a, _ in ev if _is_write_request(a))
        write_fail = sum(1 for _, a, _ in ev if a in WRITE_FAIL)
        published = sum(1 for _, a, _ in ev if a in PUBLISH)
        # Soát chéo lần đầu của mỗi bài; thời gian từ lúc đạt soát chéo / có nháp tới lúc duyệt.
        first_qc: dict[int, str] = {}
        ready_at: dict[int, datetime] = {}
        waits: list[float] = []
        for cid, a, at in ev:
            if a in QC_OK + QC_BAD and cid not in first_qc:
                first_qc[cid] = a
            if a in QC_OK:
                ready_at.setdefault(cid, at)
            if a in APPROVE and cid in ready_at:
                waits.append((at - ready_at.pop(cid)).total_seconds() / 3600)
        qc_ok = sum(1 for a in first_qc.values() if a in QC_OK)
        qc_err = sum(1 for _, a, _ in ev if a in QC_ERR)
        tasks = Counter(dict(session.execute(
            select(TeamTask.status, func.count()).where(TeamTask.client_id == c.id, TeamTask.created_at >= since)
            .group_by(TeamTask.status)).all()))
        img = Counter(dict(session.execute(
            select(ImageJob.status, func.count()).join(ContentItem, ContentItem.id == ImageJob.content_id)
            .where(ContentItem.client_id == c.id).group_by(ImageJob.status)).all()))
        out["clients"].append({
            "code": c.code, "name": c.name, "auto": team.auto(c), "status": status,
            "writes": writes, "write_fail": write_fail, "published": published,
            "per_week": published * 7 / days, "qc_first": (qc_ok, len(first_qc)), "qc_err": qc_err,
            "waits": waits, "tasks": tasks, "img": img,
        })
    from .ai_runs import summary
    out["ai_runs"] = summary(session, days, now)
    out["workers"] = [(w.name, w.seen_at) for w in session.scalars(select(WorkerHeartbeat).order_by(WorkerHeartbeat.name))]
    out["audit"] = Counter(dict(session.execute(
        select(AuditLog.action, func.count()).where(AuditLog.at >= since,
                                                    AuditLog.action.in_(("team.autopublish",)))
        .group_by(AuditLog.action)).all()))
    return out


def render(d: dict) -> str:
    at = d["at"].astimezone(timezone(timedelta(hours=7)))
    L = [f"# Biên bản hiện trạng app Dịch vụ SEO", "",
         f"Đo lúc {at:%d/%m/%Y %H:%M} (giờ VN), cửa sổ {d['days']} ngày gần nhất. Chỉ số tổng hợp, không có nội dung bài.", ""]
    L += ["## Máy AI (lần cuối báo còn sống)", ""]
    if not d["workers"]:
        L.append("- Chưa có máy nào báo.")
    for name, seen in d["workers"]:
        age = (d["at"] - seen).total_seconds() / 3600
        L.append(f"- {name}: {seen.astimezone(at.tzinfo):%d/%m %H:%M} ({age:.1f} giờ trước)")
    L += ["", "## Lượt chạy AI (nhật ký ai_runs, từ Đợt 2)", ""]
    if not d.get("ai_runs"):
        L.append("- Chưa có lượt nào được ghi (nhật ký bắt đầu từ bản Đợt 2).")
    else:
        from .ai_runs import ERROR_CLASSES
        L += ["| Việc | Máy | Lượt | Lỗi | Loại lỗi | Đang chạy | Thời gian trung vị |", "|---|---|---|---|---|---|---|"]
        for r in d["ai_runs"]:
            mid = f"{r['median_min']} phút" if r["median_min"] is not None else "—"
            cls = ", ".join(f"{ERROR_CLASSES.get(k, k).split(' (')[0]} {n}" for k, n in sorted(r.get("classes", {}).items()))
            L.append(f"| {r['label']} | {r['writer'] or '—'} | {r['runs']} | {_pct(r['failed'], r['runs'])} | {cls or '—'} "
                     f"| {r['running']} | {mid} |")
    L += ["", f"Lượt tự đăng có hẹn giờ trong {d['days']} ngày: {d['audit'].get('team.autopublish', 0)}", ""]
    for c in d["clients"]:
        st = ", ".join(f"{CONTENT_STATUSES.get(k, k)} {v}" for k, v in sorted(c["status"].items())) or "chưa có bài"
        tk = ", ".join(f"{TEAM_STATUSES.get(k, k)} {v}" for k, v in sorted(c["tasks"].items())) or "không có"
        im = ", ".join(f"{k} {v}" for k, v in sorted(c["img"].items())) or "không có"
        L += [f"## {c['code']} · {c['name']}", "",
              "| Chỉ số | Giá trị |", "|---|---|",
              f"| Tự đăng có hẹn giờ | {'BẬT' if c['auto']['tu_dang'] else 'tắt'} (bài sửa {c['auto']['cho_sua']}h, bài mới {c['auto']['cho_moi']}h, điểm SEO ≥ {c['auto']['diem_moi']}) |",
              f"| Bài theo trạng thái (hiện tại) | {st} |",
              f"| Lượt nhờ máy viết | {c['writes']} |",
              f"| Máy viết lỗi | {_pct(c['write_fail'], c['writes'])} |",
              f"| Bài đăng / cập nhật lên web | {c['published']} (≈ {c['per_week']:.1f} bài/tuần) |",
              f"| Đạt soát chéo ngay lần đầu (baseline E1) | {_pct(*c['qc_first'])} |",
              f"| Lượt soát chéo bị lỗi máy | {c['qc_err']} |",
              f"| Thời gian từ đạt soát chéo tới duyệt (baseline) | {_hours(c['waits'])} |",
              f"| Phiếu Đội AI tạo trong kỳ | {tk} |",
              f"| Việc vẽ ảnh đang tồn (toàn thời gian) | {im} |", ""]
    L += ["## Chưa đo được bằng app", "",
          "- Số lần n8n chạy và tin Zalo đã gửi: xem lịch sử chạy trong n8n.",
          "- Khách hỏi và đơn TD-0045 30 ngày trước: cần app quản lý (phiếu ERP) hoặc đếm tay.",
          "- Lượt xem / hiển thị Google: xem báo cáo tháng (Search Console, GA4)."]
    return "\n".join(L) + "\n"
