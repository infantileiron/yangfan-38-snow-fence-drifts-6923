"""Pytest bootstrap：确保从 backend/ 直接运行 pytest 时可以导入 src 包。"""
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
