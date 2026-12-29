"""密钥落盘加密（Windows DPAPI，当前用户级）。

为什么要有这一层：`config/config.json` 里的 `api_key` 一直是明文。S7b-1 只封住了
「工具去写配置」，封不住「它本来就躺在盘上」——任何能读这个文件的进程、任何一次
目录同步、任何一份手滑复制的备份，都能把 key 整串带走。

DPAPI 是 Windows 自带、按**当前登录用户**派生密钥的加密：密钥本身不用我们保管，
换用户 / 换机就解不开，正好符合「只给这台机器的这个用户用」。零依赖——ctypes 调
crypt32，标准库之外不引任何东西（L1 只许标准库，这条是 `core/infra/__init__.py`
里写死的纪律）。

存储形态：`dpapi:v1:<base64>`。前缀不能省——非 Windows、解不开、老明文配置都要
能一眼分出来。少了前缀，一串 base64 会被当成密钥发出去。
"""
from __future__ import annotations

import base64
import ctypes
import os
from ctypes import wintypes

PREFIX = "dpapi:v1:"
_DESC = "Halm config"
_UI_FORBIDDEN = 0x01          # 不许弹系统对话框（后台进程里弹窗会卡死）


class DpapiError(RuntimeError):
    """加密/解密失败。调用方必须记账，不许当成"没配 key"悄悄咽掉。"""


class _BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


_api = None


def _libs():
    global _api
    if _api is not None:
        return _api
    if os.name != "nt":
        raise DpapiError("DPAPI 只有 Windows 上有")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    proto = [ctypes.POINTER(_BLOB), wintypes.LPCWSTR, ctypes.POINTER(_BLOB),
             ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_BLOB)]
    crypt32.CryptProtectData.argtypes = proto
    crypt32.CryptUnprotectData.argtypes = proto
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    _api = (crypt32, kernel32)
    return _api


def _in_blob(data: bytes):
    """把 bytes 装进 DATA_BLOB；返回 (blob, 保命引用)——buffer 一被回收指针就野了。"""
    buf = ctypes.create_string_buffer(data, max(len(data), 1))
    blob = _BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
    return blob, buf


def is_protected(value) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def protect(text: str) -> str:
    """明文 → `dpapi:v1:<base64>`。已是密文的原样返回（幂等，重复加密不叠层）。"""
    if not isinstance(text, str) or not text:
        return text
    if is_protected(text):
        return text
    crypt32, kernel32 = _libs()
    blob_in, _keep = _in_blob(text.encode("utf-8"))
    blob_out = _BLOB()
    ok = crypt32.CryptProtectData(ctypes.byref(blob_in), _DESC, None, None, None,
                                  _UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise DpapiError("加密失败：%s" % ctypes.WinError(ctypes.get_last_error()))
    try:
        raw = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))
    return PREFIX + base64.b64encode(raw).decode("ascii")


def unprotect(value: str) -> str:
    """`dpapi:v1:<base64>` → 明文。不是密文的原样返回，老配置照样能读。"""
    if not is_protected(value):
        return value
    crypt32, kernel32 = _libs()
    try:
        raw = base64.b64decode(value[len(PREFIX):], validate=True)
    except (ValueError, TypeError) as e:
        raise DpapiError("密文格式坏了：%s" % e) from e
    blob_in, _keep = _in_blob(raw)
    blob_out = _BLOB()
    ok = crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None,
                                    _UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise DpapiError("解密失败（换了用户/换了机器？）：%s"
                         % ctypes.WinError(ctypes.get_last_error()))
    try:
        raw = ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))
    return raw.decode("utf-8")
