#!/usr/bin/env python3
"""Quét SEO kỹ thuật hằng tuần bằng SEOnaut trên Z2 rồi nhắn Zalo tóm tắt tiếng Việt (docs/GIAM-SAT.md).

Chạy trên Z2 bằng cron của user tuan (chỉ cần python3 và docker):
  0 14 * * 0  cd /home/tuan/DICH-VU-SEO && python3 scripts/seo_ky_thuat.py quet >> /home/tuan/seo-ky-thuat.log 2>&1
  30 7 * * 1  cd /home/tuan/DICH-VU-SEO && python3 scripts/seo_ky_thuat.py bao  >> /home/tuan/seo-ky-thuat.log 2>&1

  quet   đăng nhập SEOnaut bằng tài khoản trong deploy/.env.giam-sat, bấm Crawl cho mọi dự án (web) đã thêm.
  bao    đọc kết quả lần quét mới nhất, so với tuần trước, gửi một tin vào hộp thư ra của app (n8n nhắn Zalo).
  xem    như bao nhưng chỉ in ra màn hình, không gửi.

Script CHỈ ĐỌC database SEOnaut, không đụng database app. Không in mật khẩu. Số tuần trước lưu ở
~/giam-sat/seo-ky-thuat.json (SEOnaut chỉ giữ chi tiết lần quét mới nhất).
"""
from __future__ import annotations

import http.cookiejar
import json
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / "deploy" / ".env.giam-sat"
STATE_FILE = Path.home() / "giam-sat" / "seo-ky-thuat.json"
GS_COMPOSE = ["docker", "compose", "-f", "deploy/docker-compose.giam-sat.yml", "--env-file", "deploy/.env.giam-sat"]
APP_COMPOSE = ["docker", "compose", "-f", "deploy/docker-compose.yml", "--env-file", "deploy/.env"]

MUC = {1: "Lỗi nặng", 2: "Cảnh báo", 3: "Nên xem"}
# Tên lỗi SEOnaut -> câu tiếng Việt dễ hiểu. Loại không có ở đây thì in nguyên tên.
VI = {
    "ERROR_30x": "Link trỏ vào trang đã chuyển hướng (301/302)",
    "ERROR_40x": "Trang không tồn tại (404, link hỏng)",
    "ERROR_50x": "Trang lỗi máy chủ (500)",
    "ERROR_REDIRECT_CHAIN": "Chuyển hướng nối nhiều bước",
    "ERROR_REDIRECT_LOOP": "Chuyển hướng vòng (không mở được)",
    "HTTP_SCHEME": "Trang còn chạy http (chưa https)",
    "ERROR_DUPLICATED_TITLE": "Tiêu đề trùng nhau",
    "ERROR_DUPLICATED_DESCRIPTION": "Mô tả trùng nhau",
    "ERROR_EMPTY_TITLE": "Thiếu tiêu đề",
    "ERROR_SHORT_TITLE": "Tiêu đề quá ngắn",
    "ERROR_LONG_TITLE": "Tiêu đề quá dài (Google cắt bớt)",
    "ERROR_EMPTY_DESCRIPTION": "Thiếu mô tả",
    "ERROR_SHORT_DESCRIPTION": "Mô tả quá ngắn",
    "ERROR_LONG_DESCRIPTION": "Mô tả quá dài",
    "ERROR_LITTLE_CONTENT": "Trang ít chữ",
    "ERROR_IMAGES_NO_ALT": "Ảnh thiếu alt",
    "ERROR_NO_H1": "Thiếu tiêu đề H1",
    "ERROR_NOT_VALID_HEADINGS": "Tiêu đề H1–H3 sai thứ tự",
    "ERROR_HTTP_LINKS": "Trang https có link sang http",
    "ERROR_CANONICALIZED_NON_CANONICAL": "Canonical trỏ sai trang",
    "ERROR_CANONICAL_REDIRECT": "Canonical trỏ vào trang chuyển hướng",
    "ERROR_CANONICAL_ERROR": "Canonical trỏ vào trang lỗi",
    "ERROR_MULTIPLE_CANONICAL_TAGS": "Có nhiều thẻ canonical",
    "ERROR_NOFOLLOW_INDEXABLE": "Link nội bộ nofollow tới trang cần lên Google",
    "ERROR_INTERNAL_NOFOLLOW": "Link nội bộ gắn nofollow",
    "ERROR_NO_INDEXABLE": "Trang chặn Google (noindex)",
    "ERROR_BLOCKED": "Trang bị robots.txt chặn",
    "ERROR_ORPHAN": "Trang mồ côi (không bài nào trỏ tới)",
    "DEAD_END": "Trang cụt (không có link đi tiếp)",
    "NO_INDEX_IN_SITEMAP": "Sitemap có trang noindex",
    "BLOCKED_IN_SITEMAP": "Sitemap có trang bị chặn",
    "NON_CANONICAL_IN_SITEMAP": "Sitemap có trang không chuẩn (canonical khác)",
}
# Loại báo nhiều mà ít giá trị với web bán hàng nhỏ: không đưa lên Zalo (vẫn xem được trên trang SEOnaut).
BO_QUA = {"ERROR_EXTERNAL_WITHOUT_NOFOLLOW", "ERROR_TOO_MANY_LINKS", "ERROR_NO_LANG", "INVALID_LANG"}
TOI_DA_DONG = 8
IT_TRANG = 3   # đọc được ít hơn chừng này trang thì nghi web chặn máy quét


# ---------- phần thuần (có test) ----------

def doc_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return out
    for line in lines:
        line = line.strip().replace("\r", "")
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def doc_bang(text: str) -> list[list[str | None]]:
    """Kết quả mysql -N -B: mỗi dòng một bản ghi, cột cách nhau tab, NULL là None."""
    return [[None if c == "NULL" else c for c in line.split("\t")] for line in text.splitlines() if line.strip()]


def so(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def ten_web(url: str) -> str:
    host = urllib.parse.urlsplit(url).netloc or url
    return host.removeprefix("www.")


def soan_tin(url: str, crawl: dict | None, now: dict[str, tuple[int, int]], truoc: dict[str, int] | None,
             link: str = "") -> str:
    """Soạn tin Zalo cho một web. now: loại lỗi -> (mức, số trang); truoc: loại lỗi -> số trang tuần trước."""
    web = ten_web(url)
    if crawl is None:
        return f"{web}: chưa quét lần nào. Kiểm tra cron quét Chủ nhật (docs/GIAM-SAT.md)."
    if not crawl.get("xong"):
        return f"{web}: lần quét bắt đầu {crawl.get('bat_dau', '?')} chưa xong (đang quét hoặc bị dừng giữa chừng)."
    trang = int(crawl.get("so_trang") or 0)
    if trang < IT_TRANG:
        return (f"{web}: máy quét chỉ đọc được {trang} trang. Có thể web/Cloudflare đang chặn SEOnaut "
                f"(xem mục \"Bị chặn\" trong docs/GIAM-SAT.md).")
    muc = {m: 0 for m in MUC}
    for loai, (m, n) in now.items():
        if loai not in BO_QUA and m in muc:
            muc[m] += n
    dong = [f"{web}, quét {crawl.get('ngay', '')}: {so(trang)} trang. "
            + " · ".join(f"{MUC[m].lower()} {so(muc[m])}" for m in MUC)]
    hien = sorted(((m, n, loai) for loai, (m, n) in now.items() if loai not in BO_QUA and n > 0),
                  key=lambda x: (x[0], -x[1], x[2]))
    for m, n, loai in hien[:TOI_DA_DONG]:
        ten = VI.get(loai, loai)
        if truoc is None:
            them = ""
        elif loai not in truoc:
            them = " (mới)"
        elif truoc[loai] != n:
            them = f" (tuần trước {so(truoc[loai])})"
        else:
            them = ""
        dong.append(f"  {'!' if m == 1 else '·'} {ten}: {so(n)}{them}")
    if len(hien) > TOI_DA_DONG:
        dong.append(f"  · và {len(hien) - TOI_DA_DONG} loại khác")
    if not hien:
        dong.append("  Không còn lỗi đáng kể.")
    if truoc:
        het = sorted(VI.get(k, k) for k, v in truoc.items() if v > 0 and k not in BO_QUA and not now.get(k, (0, 0))[1])
        if het:
            dong.append("  Đã hết: " + ", ".join(het[:5]))
    if link:
        dong.append(f"  Xem từng trang: {link} (Wi-Fi cửa hàng)")
    return "\n".join(dong)


# ---------- phần chạy trên Z2 ----------

def mysql(query: str) -> list[list[str | None]]:
    cmd = GS_COMPOSE + ["exec", "-T", "-e", f"Q={query}", "seonaut-db", "sh", "-c",
                        'MYSQL_PWD="$MYSQL_PASSWORD" mysql -useonaut seonaut -N -B -e "$Q"']
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        raise RuntimeError("Không đọc được database SEOnaut: " + (res.stderr.strip().splitlines() or ["?"])[-1][:200])
    return doc_bang(res.stdout)


def du_an() -> list[tuple[int, str]]:
    return [(int(r[0]), r[1] or "") for r in mysql("SELECT id, url FROM projects WHERE deleting = 0 ORDER BY id")]


def lan_quet(pid: int) -> dict | None:
    rows = mysql("SELECT id, start, end, issues_end, total_urls FROM crawls "
                 f"WHERE project_id = {int(pid)} ORDER BY id DESC LIMIT 1")
    if not rows:
        return None
    cid, start, end, issues_end, total = rows[0]
    ngay = ""
    if start:
        try:
            ngay = datetime.strptime(start[:16], "%Y-%m-%d %H:%M").strftime("%d/%m %H:%M")
        except ValueError:
            ngay = start
    return {"id": int(cid), "bat_dau": ngay, "ngay": ngay, "xong": bool(end and issues_end),
            "so_trang": int(total or 0)}


def dem_loi(cid: int) -> dict[str, tuple[int, int]]:
    rows = mysql("SELECT t.type, t.priority, COUNT(*) FROM issues i JOIN issue_types t ON t.id = i.issue_type_id "
                 f"WHERE i.crawl_id = {int(cid)} GROUP BY t.type, t.priority")
    return {r[0]: (int(r[1] or 3), int(r[2] or 0)) for r in rows if r[0]}


def quet(env: dict[str, str]) -> int:
    # SEOnaut chỉ mở trên IP LAN (GS_BIND), không có 127.0.0.1, nên lấy đúng địa chỉ trong file env.
    base = (env.get("SEONAUT_URL") or "http://127.0.0.1:8026").rstrip("/")
    if not env.get("SEONAUT_EMAIL") or not env.get("SEONAUT_PASSWORD"):
        print("Thiếu SEONAUT_EMAIL / SEONAUT_PASSWORD trong deploy/.env.giam-sat")
        return 1
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    data = urllib.parse.urlencode({"email": env["SEONAUT_EMAIL"], "password": env["SEONAUT_PASSWORD"]}).encode()
    with opener.open(base + "/signin", data=data, timeout=30) as r:
        if urllib.parse.urlsplit(r.geturl()).path.startswith("/signin"):
            print("Đăng nhập SEOnaut không được: kiểm tra email/mật khẩu trong deploy/.env.giam-sat")
            return 1
    ds = du_an()
    if not ds:
        print("SEOnaut chưa có dự án nào. Thêm web thanhduc.vn trên trang SEOnaut trước (docs/GIAM-SAT.md).")
        return 1
    for pid, url in ds:
        with opener.open(f"{base}/crawl/start?pid={pid}", timeout=30) as r:
            ok = "/crawl/live" in r.geturl()
        print(f"{datetime.now():%F %T} {'bắt đầu quét' if ok else 'KHÔNG bắt đầu được (đang quét dở?)'} {url}")
    return 0


def bao(env: dict[str, str], gui: bool) -> int:
    try:
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    phan = []
    for pid, url in du_an():
        crawl = lan_quet(pid)
        now = dem_loi(crawl["id"]) if crawl and crawl["xong"] else {}
        old = state.get(str(pid))
        truoc = old["dem"] if old and crawl and old.get("crawl") != crawl["id"] else (old or {}).get("truoc")
        phan.append(soan_tin(url, crawl, now, truoc, env.get("SEONAUT_URL", "")))
        if crawl and crawl["xong"] and (not old or old.get("crawl") != crawl["id"]):
            state[str(pid)] = {"crawl": crawl["id"], "dem": {k: n for k, (_, n) in now.items()}, "truoc": truoc}
    if not phan:
        phan = ["SEOnaut chưa có web nào để quét (docs/GIAM-SAT.md)."]
    tin = "\n\n".join(phan)
    if not gui:
        print(tin)
        return 0
    res = subprocess.run(APP_COMPOSE + ["exec", "-T", "web", "python", "-m", "scripts.bao_he_thong",
                                        "--chu-de", "SEO_KT", "-"], cwd=ROOT, input=tin, text=True,
                         capture_output=True, timeout=60)
    if res.returncode != 0:
        print("Không gửi được vào hộp thư ra của app:", (res.stderr or res.stdout).strip()[-200:])
        return 1
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    print(f"{datetime.now():%F %T} đã gửi tóm tắt ({len(phan)} web)")
    return 0


def main(argv: list[str]) -> int:
    lenh = argv[0] if argv else ""
    if lenh not in ("quet", "bao", "xem"):
        print(__doc__)
        return 2
    env = doc_env(ENV_FILE)
    if not env:
        print("Thiếu deploy/.env.giam-sat (chép từ deploy/env.giam-sat.example)")
        return 1
    try:
        return quet(env) if lenh == "quet" else bao(env, gui=(lenh == "bao"))
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"{datetime.now():%F %T} LỖI: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
