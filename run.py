"""根目录启动脚本，便于在隔离模式（python -I）下直接运行：

    python -I run.py --data data/sample_full --out output
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from drift_sheet.__main__ import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
