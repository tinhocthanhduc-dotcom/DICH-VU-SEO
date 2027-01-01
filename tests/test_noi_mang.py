"""App Marketing không rơi mạng app quản lý khi dựng lại một dịch vụ (sự cố 31/12/2026)."""
import glob
import os
import re
import subprocess

import httpx
import yaml

from app.config import get_settings
from app.models import OutboxEvent
from scripts import kiem_noi

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _read(*path):
    with open(os.path.join(ROOT, *path), encoding="utf-8") as f:
        return f.read()


def _run(tmp_path, networks, script):
    """Chạy đoạn sh với lệnh docker giả: `network inspect` chỉ thấy các mạng cho trước, lệnh khác in lại tham số."""
    fake = tmp_path / "docker"
    fake.write_text('#!/bin/sh\nif [ "$1 $2" = "network inspect" ]; then case " $NETS " in *" $3 "*) exit 0;; esac; exit 1; fi\necho "$@"\n')
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "NETS": networks}
    return subprocess.run(["sh", "-c", script], cwd=ROOT, env=env, capture_output=True, text=True)


def test_lenh_dung_rieng_mot_dich_vu_van_du_mang(tmp_path):
    r = _run(tmp_path, "thanhduc_one_feed one_inquiry_feed", "scripts/dc.sh up -d tai-len")
    assert r.returncode == 0 and r.stdout.strip() == (
        "compose -f deploy/docker-compose.yml -f deploy/docker-compose.erp.yml -f deploy/docker-compose.one.yml "
        "--env-file deploy/.env up -d tai-len")
    r = _run(tmp_path, "thanhduc_one_feed", "scripts/dc.sh ps")            # gỡ ONE: vẫn nối app quản lý
    assert "erp.yml" in r.stdout and "one.yml" not in r.stdout and r.stderr == ""
    r = _run(tmp_path, "", "scripts/dc.sh ps")
    assert "erp.yml" not in r.stdout and "không nối app quản lý" in r.stderr


def test_ten_rieng_va_khong_vao_mang_co_database_khac():
    erp = yaml.safe_load(_read("deploy", "docker-compose.erp.yml"))
    assert erp["services"]["web"]["environment"]["SEO_ERP_API_URL"] == "http://thanhduc-api:8000"
    assert erp["networks"]["erp"]["name"] == "thanhduc_one_feed" and "default" in erp["services"]["web"]["networks"]
    services = yaml.safe_load(_read("deploy", "docker-compose.yml"))["services"]
    for name in ("tai-len", "ai-api"):
        assert list(services[name]["depends_on"]) == ["db"]                 # dựng riêng không kéo theo dựng lại web


def test_huong_dan_khong_con_lenh_thieu_file_mang():
    bad = re.compile(r"docker compose (?:-f deploy/docker-compose\.yml [^`\n]*)?up\b")
    for path in glob.glob(os.path.join(ROOT, "docs", "**", "*.md"), recursive=True):
        if path.endswith("NOI-ONE.md"):                                     # lệnh của ONE, không phải app này
            continue
        with open(path, encoding="utf-8") as f:
            assert not bad.search(f.read()), path


def test_len_z2_kiem_noi_sau_khi_len():
    text = _read("scripts", "len-z2.sh")
    for name in ("len-z2.sh", "dc.sh", "_compose.sh"):
        assert subprocess.run(["sh", "-n", os.path.join(ROOT, "scripts", name)]).returncode == 0
    assert text.index(". scripts/_compose.sh") < text.index("git checkout") < text.index("up -d --build") < text.index("scripts.kiem_noi")


def _http(*replies):
    left, seen = list(replies), []

    def handler(req):
        seen.append(req)
        r = left.pop(0) if len(left) > 1 else left[0]
        if isinstance(r, Exception):
            raise r
        return httpx.Response(r)
    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_kiem_noi(db, monkeypatch, capsys):
    s = get_settings()
    monkeypatch.setattr(s, "erp_api_key", "")
    http, seen = _http(500)
    assert kiem_noi.main(http) == 0 and seen == []                          # chưa nối thì không kiểm
    monkeypatch.setattr(s, "erp_api_key", "tdai_khoa")
    naps = []
    http, seen = _http(httpx.ConnectError("x"), 401)                        # app quản lý vừa khởi động xong
    assert kiem_noi.main(http, naps.append) == 0 and naps == [5]
    assert "authorization" not in seen[0].headers and seen[0].url.path == "/marketing/v1/products"
    assert db.query(OutboxEvent).count() == 0
    http, seen = _http(httpx.ConnectError("x"))
    assert kiem_noi.main(http, naps.append) == 1 and len(seen) == kiem_noi.THU
    http, _ = _http(404)                                                    # trả lời nhưng là app khác (ONE)
    assert kiem_noi.main(http, naps.append) == 1
    db.expire_all()
    events = db.query(OutboxEvent).all()
    assert len(events) == 2 and "len-z2.sh" in events[0].payload["loi"] and len(events[0].payload["loi"]) < 200
    out = capsys.readouterr().out
    assert "ConnectError" in out and "404" in out and "tdai_" not in out
