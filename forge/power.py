"""任务运行期间阻止电脑自动睡眠（Windows / macOS / Linux 尽力而为）。

只能阻止"闲置自动睡眠"；合上笔记本盖子会不会睡，由系统电源设置决定
（Windows：控制面板 → 电源选项 → 选择关闭盖子的功能 → 接通电源时"不采取任何操作"）。
"""
from __future__ import annotations

import platform
import subprocess
from contextlib import contextmanager

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


@contextmanager
def keep_awake(enabled: bool = True):
    if not enabled:
        yield False
        return
    system = platform.system()
    proc = None
    ok = False
    try:
        if system == "Windows":
            import ctypes
            ok = bool(ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED))
        elif system == "Darwin":
            proc = subprocess.Popen(["caffeinate", "-i"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            ok = True
        else:
            try:
                proc = subprocess.Popen(["systemd-inhibit", "--what=idle:sleep", "--why=forge task", "sleep", "infinity"],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                ok = True
            except OSError:
                ok = False
    except Exception:  # noqa: BLE001  阻止睡眠失败不影响任务本身
        ok = False
    try:
        yield ok
    finally:
        try:
            if system == "Windows" and ok:
                import ctypes
                ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            if proc is not None:
                proc.terminate()
        except Exception:  # noqa: BLE001
            pass
