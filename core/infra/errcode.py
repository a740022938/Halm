"""稳定错误码：同一个出错点永远是同一个码，凭码能把全链路翻出来（S7j / D11）。

**为什么不用递增编号**：递增号每跑一次都变，昨天用户截的图、今天日志里的行对不上，
「查一下这个码」就无从下手。这里用「出错点」的 sha1 前 8 位——同一个 `where`
（写成 `模块.函数` 的点分名）永远得同一个码，换机器、换版本、重启都不变；
反过来，拿到码就能知道是哪一层出的问题。

**为什么码里不含异常类型**：同一个位置可能抛三种异常（超时、权限、格式），
按类型拆码会把「这一层坏了」拆成三个互不相干的码，反而看不出「这块一直有毛病」。
类型和原话进 `detail`，码只回答「哪里」。

格式：`HALM-E-` + 8 位十六进制。故意保持短、可 grep、不会跟正文里的数字撞。
"""
import hashlib
import re

PREFIX = "HALM-E-"
_SHAPE = re.compile(r"^HALM-E-[0-9a-f]{8}$")

# 进程内见过的码 → 出错点。重启后靠日志里的同现关系复原，不落盘。
_WHERE: dict[str, str] = {}


def code_for(where: str) -> str:
    """给出错点算码。`where` 写「模块.函数」，别写中文句子（要能 grep）。"""
    w = " ".join(str(where or "").split()) or "unknown"
    code = PREFIX + hashlib.sha1(w.encode("utf-8")).hexdigest()[:8]
    _WHERE.setdefault(code, w)
    return code


def where_of(code: str) -> str:
    """反查：这个码是哪一层。没见过就空字符串（不编）。"""
    return _WHERE.get(str(code or ""), "")


def is_code(text: str) -> bool:
    return bool(_SHAPE.match(str(text or "")))


def seen() -> list[dict]:
    """本进程见过的码（按首次出现顺序）。给自检与排障用。"""
    return [{"code": c, "where": w} for c, w in _WHERE.items()]


def clear() -> None:
    _WHERE.clear()
