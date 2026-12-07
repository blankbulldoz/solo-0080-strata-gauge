#!/usr/bin/env python3
"""层尺轻量交接双仓演示入口。

用法（在项目根目录）：
    python3 -m examples.light_handoff

场景见 examples/handoff_lab.py：源仓建立共同基底与两个分支，暖仓先收
格式 1 共同基底、再轻量接收格式 2 分支后缀并重送幂等；冷仓与部分祖先仓
验证缺口拒绝、无半链残留，以及格式 1 完整包恢复后字节与来源一致。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from examples.handoff_lab import run  # noqa: E402

if __name__ == '__main__':
    run(verbose=True)
