#!/usr/bin/env python3
"""Tên cũ, giữ để dòng cron đã cài trên Z2 vẫn chạy. Dùng scripts/may_ai.py --may codex."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from may_ai import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(["--may", "codex"]))
