"""测试辅助：把项目根加入 sys.path，兼容 python -I 隔离模式。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
