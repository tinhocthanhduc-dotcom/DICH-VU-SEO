"""Canh việc tách tệp 29/12/2026 (team.py thành team_base/plan/track/auto, models.py thành thư mục app/models/):
mọi tên cũ vẫn gọi được qua `app.team` và `app.models`, bảng nào cũng có mặt ở `app.models`, và test không thay thế tạm
nhầm chỗ (thay ở `team` không còn hiệu lực với code bên trong, test sẽ xanh mà không kiểm gì)."""
import ast
import importlib
import pkgutil
import re
from pathlib import Path

import app
from app import models, team, team_auto, team_base, team_plan, team_track
from app.db import Base

ROOT = Path(__file__).resolve().parent.parent


def _top(path):
    out = set()
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out.add(node.name)
        elif isinstance(node, ast.Assign):
            out |= {t.id for t in node.targets if isinstance(t, ast.Name)}
    return out


def test_team_gom_du_moi_ten_cua_bon_tep():
    for mod in (team_base, team_plan, team_track, team_auto):
        for name in _top(Path(mod.__file__)):
            assert hasattr(team, name), f"team.py chưa gom tên {name} của {mod.__name__}"
            if name != "auto":
                assert getattr(team, name) is getattr(mod, name)
    for name in ("_done_today", "_state", "_need_image", "_monday", "_fix_weak", "_close_stale_jobs", "_task", "_queue_write",
                 "autopublish", "run_client", "refresh", "brief", "undo_auto", "fb_room", "DAILY_CAP", "FINAL", "ACTOR"):
        assert hasattr(team, name)


def test_thay_the_o_team_base_co_hieu_luc_moi_noi(monkeypatch):
    monkeypatch.setattr(team_base, "auto", lambda client: {"dau": 1})
    assert team.auto(None) == {"dau": 1} and team_auto.base.auto(None) == {"dau": 1} and team_track.base.auto(None) == {"dau": 1}
    for mod in (team_plan, team_track, team_auto):                         # code bên trong không giữ bản sao riêng
        for name in ("auto", "GOOGLE_POSTS", "CAMPAIGN_JOBS"):
            assert name not in vars(mod), f"{mod.__name__} phải gọi base.{name}, không import thẳng"


def test_test_khong_thay_the_nham_cho():
    bad = []
    for f in sorted((ROOT / "tests").glob("*.py")):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r'setattr\(\s*team\s*,|setattr\(\s*"app\.team\.', line) and f.name != Path(__file__).name:
                bad.append(f"{f.name}:{i}")
    assert not bad, f"Thay thế tạm phải nhắm vào team_base / team_plan / team_track / team_auto, không phải team: {bad}"


def test_models_gom_du_bang_va_ten():
    pkg = Path(models.__file__).parent
    for f in sorted(pkg.glob("*.py")):
        if f.name == "__init__.py":
            continue
        for name in _top(f):
            assert hasattr(models, name), f"app/models/__init__.py chưa gom tên {name} của {f.name}"
    classes = [m.class_ for m in Base.registry.mappers if m.class_.__module__.startswith("app.models")]
    assert len(classes) >= 69                                              # vài bảng nhỏ khai ở tệp riêng ngoài app/models
    for cls in classes:
        assert getattr(models, cls.__name__) is cls


def test_moi_tep_trong_app_nap_duoc():
    for m in pkgutil.walk_packages(app.__path__, "app."):
        importlib.import_module(m.name)
