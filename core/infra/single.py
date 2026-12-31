"""单实例：同一个安装目录只许开一份壳（S8-4，S7a 遗留的 P2-3）。

**为什么要有**：两份壳同时开着，坏的不是界面，是**盘上的账**——配置各写各的
（后写的把先写的盖掉）、会话文件互相覆盖、引擎被两份进程同时起停（一份按不住
另一份起的子进程）。以前靠「人自己别点两次」，那不算约束。

做法是 Windows 命名互斥体（`CreateMutexW`），不是锁文件：

* 锁文件要处理「进程被强杀后留下的僵尸锁」，得写 pid + 校验进程还活着，
  而 pid 会被复用——判错一次就是「程序再也打不开」；
* 命名互斥体是内核对象，进程怎么死都由内核收尸，没有僵尸问题。

**锁名带仓库根目录的哈希**：`D:\\Halm` 与将来某个 `E:\\Halm` 是两套程序、两套配置，
不该互相挡。同一目录下再开一份才叫「重复开」。

**留一个绕过的口**：设环境变量 `HALM_ALLOW_MULTI=1` 就不挡。跑离线截图、并排
对比两版界面、自动化测试要开第二份时用它，而不是去改代码。
"""
from __future__ import annotations

import hashlib
import os
import sys

_ERROR_ALREADY_EXISTS = 183

# 拿到的互斥体句柄要一直攥着：句柄一关锁就没了，而 Python 的 GC 会在没人引用时
# 直接关掉它。所以存模块级变量，进程活多久它活多久。
_HANDLE = None
_ACQUIRED = False


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def lock_name(app: str = "Halm", root: str = "") -> str:
    """锁名：`Local\\<app>-<root 哈希前 12 位>`。

    用 `Local\\`（当前登录会话内唯一）而不是 `Global\\`：同一台机器上两个用户
    各开一份是合理的，那不是「重复开」。
    """
    tag = hashlib.sha1(str(root or os.getcwd()).lower().encode("utf-8")).hexdigest()[:12]
    return f"Local\\{app}-{tag}"


def acquire(app: str = "Halm", root: str = "") -> bool:
    """抢锁。抢到返回 True；已经有一份在跑返回 False。

    非 Windows 或 ctypes 叫不起来时**一律返回 True**：这是「防止开两份」的便利，
    不是安全边界——它不该成为程序起不来的原因。
    """
    global _HANDLE, _ACQUIRED
    if _ACQUIRED:
        return True
    if os.environ.get("HALM_ALLOW_MULTI", "").strip() not in ("", "0"):
        return True
    if not _is_windows():
        return True
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        k32.CreateMutexW.restype = wintypes.HANDLE
        handle = k32.CreateMutexW(None, True, lock_name(app, root))
        if not handle:
            return True                     # 建不出来就当没这回事，别拦着开机
        if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
            k32.CloseHandle(handle)
            return False
        _HANDLE = handle
        _ACQUIRED = True
        return True
    except Exception:                # noqa: BLE001  silent-ok: 锁只是便利，拿不到照样得起壳
        return True


def held() -> bool:
    """这一份进程现在是不是攥着锁（测试与退出路径用）。"""
    return _ACQUIRED


def release() -> None:
    """主动放锁（正常退出时内核也会收，这里只是让测试能干净重来）。"""
    global _HANDLE, _ACQUIRED
    if _HANDLE and _is_windows():
        try:
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(_HANDLE)
        except Exception:            # noqa: BLE001  silent-ok: 关句柄失败时进程退出会收掉，没有要修的东西
            pass
    _HANDLE = None
    _ACQUIRED = False


def activate_existing(title_prefix: str = "Halm") -> bool:
    """尽力把已经在跑的那个窗口提到前台。做不到就返回 False，由调用方提示。

    只按标题前缀找窗口：主窗口标题是「Halm v1.16.5」这种，版本号会变。
    """
    if not _is_windows():
        return False
    try:
        import ctypes
        from ctypes import wintypes

        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
        u32.FindWindowW.restype = wintypes.HWND
        u32.SetForegroundWindow.argtypes = (wintypes.HWND,)
        u32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)

        # FindWindowW 只认完整标题。壳的标题带版本号，所以用 EnumWindows 找前缀。
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(hwnd, _lp):
            n = u32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.strip().lower().startswith(str(title_prefix).lower()):
                if u32.IsWindowVisible(hwnd):
                    found.append(hwnd)
                    return False            # 找到第一个就够了
            return True

        u32.EnumWindows(_cb, 0)
        if not found:
            return False
        hwnd = found[0]
        u32.ShowWindow(hwnd, 9)             # SW_RESTORE
        u32.SetForegroundWindow(hwnd)
        return True
    except Exception:                # noqa: BLE001  silent-ok: 提不起前台只影响体验，提示一句就够
        return False
