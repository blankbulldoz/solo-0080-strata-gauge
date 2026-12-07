"""单点证据投影：单块追查的 HTTP 形态。

覆盖与来源规则全部在 :mod:`stratagauge.view.resolver` 中；这里只负责把
共享扫描的按层步骤与首次命中组织成追查响应，避免追查入口另写一套
清零/继承判断。
"""
from .resolver import trace_block


def trace(view, lba):
    return trace_block(view, lba)
