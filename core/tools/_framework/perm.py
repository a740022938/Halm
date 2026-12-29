# -*- coding: utf-8 -*-
"""权限四件套的只读快照（S7b-5 · ADR-002 D01-C）。

以前这四样是 `registry` 里的六个模块级可变全局：`ACCESS` / `SHELL_ALLOWED` /
`EXTRA_ROOTS` / `SESSION_ROOTS` / `WRITE_DENY` / `PROTECT_SOURCE`。谁都能改一行，
所以「这一轮是什么权限」和「这一次调用是什么权限」从来不是同一件事：

- 界面切档改 `ACCESS`，正在跑的另一个会话立刻跟着变（桌面在改文件，手机那边把
  档位切到只读，桌面这一刀就莫名其妙被拒了）；
- 自治任务为了让某一步跑得通去改全局，收工忘了改回来，人回来干活时权限是错的；
- 手机会话与桌面会话共用一份名单，一边加了临时目录，另一边也看得见。

现在收成**一个冻结对象**：`Perm` 造出来就不能改，要变就整体换一份
（`with_access()` 返新对象）。`registry.configure()` 造一份进程级快照，
每次工具调用再把「这一次用哪份」显式传下去——**不再有谁能偷偷改掉别人手里的那份**。

一句话口径：`Perm` 是值，不是状态。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path

# 每一档允许哪些 mode（read 永远允许：看不会出事）
ALLOWED_MODES = {
    "read": ("read",),
    # 标准档**允许** exec 类工具，但每次执行要人工确认（闸门在 agent/dialog 那层）。
    # 这里写成 "不许" 会把「标准档跑命令先问我」变成「标准档干脆跑不了」。
    "standard": ("read", "write", "exec"),
    "full": ("read", "write", "exec"),
}

ACCESS_LABELS = {
    "read": "只读",
    "standard": "标准",
    "full": "完全",
}

ACCESS_HINTS = {
    "read": "只能看不能改：列目录、读文件、问你需要选什么",
    "standard": "能改文件（改前自动备份），跑命令要先问你",
    "full": "全部放行，跑命令也不再问你——只适合你盯着的时候。"
            "注意：这档管的是「能不能做」，不管「能在哪儿做」，"
            "能碰哪些目录仍由工作目录 + 额外目录决定",
}

WRITE_DENY_HINT = (
    "这个位置是写禁区：{d0}\n"
    "配置、会话记录和项目源码不许用工具直接写（写了模型就能自我提权或篡改历史）。\n"
    "要改配置请用户在「设置」里改；新文件请放到 data/ 或 var/ 下。\n"
    "别换个工具再试——同一处换个写法还是这个错。")


def _norm(path_str) -> Path:
    """展开环境变量与 ~，解析成绝对路径（不检查存在）。"""
    return Path(os.path.expandvars(str(path_str))).expanduser().resolve()


@dataclass(frozen=True)
class Perm:
    """一次工具调用所依据的权限快照。

    字段全是不可变的（tuple 不是 list），所以拿在手里的这份不会被别人改掉——
    这正是它替代六个全局的理由。
    """

    access: str = "standard"
    shell_allowed: bool = False
    work_dir: Path = Path.cwd()
    extra_roots: tuple = ()          # 长期名单（设置 → 额外目录）
    session_roots: tuple = ()        # 本次会话临时放行（内存，重启失效）
    write_deny: tuple = ()           # 写禁前缀
    protect_source: bool = True      # 项目源码也算写禁区

    # ── 能不能做 ──────────────────────────────────────────────────────────
    def modes(self) -> tuple:
        return ALLOWED_MODES.get(self.access, ALLOWED_MODES["read"])

    def can(self, mode: str) -> bool:
        """这一档允不允许 mode 类操作（read / write / exec）。"""
        return mode in self.modes()

    def label(self) -> str:
        return ACCESS_LABELS.get(self.access, self.access)

    # ── 能在哪儿做 ────────────────────────────────────────────────────────
    def roots(self) -> tuple:
        """放行目录根：工作目录 + 长期例外 + 会话临时放行，保序。"""
        return (self.work_dir,) + tuple(self.extra_roots) + tuple(self.session_roots)

    def inside(self, p) -> bool:
        """这个路径落在某个放行根里吗。接受 str 也接受 Path。

        只标 Path 不转换是 S7b-5 留下的坑：闸门自己内部都先 resolve 再传，所以
        回归里一路绿；但任何一处调用方顺手丢了个 str 进来，就是
        `AttributeError: 'str' object has no attribute 'parents'`——不是 PermissionError，
        会穿透工具那层的「越界就拒」被当成工具异常。
        """
        q = p if isinstance(p, Path) else Path(os.path.expandvars(str(p))).expanduser()
        for r in self.roots():
            if q == r or r in q.parents:
                return True
        return False

    def resolve_read(self, path_str) -> Path:
        """相对路径按工作目录解析；越界直接拒绝（文件类工具的公共闸门）。"""
        p = Path(os.path.expandvars(str(path_str))).expanduser()
        if not p.is_absolute():
            p = self.work_dir / p
        p = p.resolve()
        if self.inside(p):
            return p
        # 报错要给出路：模型会把这句话原样转述，用户才知道去哪儿加目录
        raise PermissionError(
            f"路径越界，不在工作目录内：{p}"
            f"（要让它能碰这个位置，请到 设置 → 额外目录 里加上；"
            f"注意「完全」权限只放开能不能做，不放开能碰哪些目录）")

    def deny_hit(self, p) -> Path | None:
        """这个路径落在哪个写禁区里（不在任何禁区返回 None）。"""
        try:
            p = Path(p).resolve()
        except OSError:
            return None   # silent-ok: 解析不出路径（坏盘符/超长）就当不在禁区，写路径 resolve 那关还会再拦一次
        for d in self.write_deny:
            if p == d or p == d.parent or d in p.parents:
                return d
        return None

    def resolve_write(self, path_str) -> Path:
        """写类工具的统一闸门：先过路径沙箱，再过写禁区。

        跟读分开是有意的——读配置、读会话记录是正常工作（模型要能看历史、
        要能解释配额），封的只是「写」。
        """
        p = self.resolve_read(path_str)
        hit = self.deny_hit(p)
        if hit:
            raise PermissionError(WRITE_DENY_HINT.format(d0=hit))
        return p

    # ── 换一份（不改自己） ────────────────────────────────────────────────
    def with_access(self, level: str) -> "Perm":
        lv = level if level in ALLOWED_MODES else "standard"
        return replace(self, access=lv)

    def with_work_dir(self, work_dir: Path) -> "Perm":
        """换工作目录（测试与「换项目」用；改的是快照，不是那份全局）。"""
        return replace(self, work_dir=Path(work_dir).resolve())

    def with_session_root(self, p: Path) -> "Perm":
        """加一条会话临时放行（重复的忽略）。"""
        if p in self.session_roots:
            return self
        return replace(self, session_roots=self.session_roots + (p,))

    def without_session_root(self, target: str) -> tuple["Perm", bool]:
        """按字符串移掉一条会话临时放行；返回 (新 Perm, 是否真删掉了)。"""
        kept = tuple(r for r in self.session_roots if str(r) != target)
        return replace(self, session_roots=kept), len(kept) != len(self.session_roots)

    def list_roots(self) -> list:
        """长期名单 + 会话临时放行，去重保序（界面与授权工具要的那份）。"""
        out, seen = [], set()
        for r in self.roots():
            key = str(r)
            if key not in seen:
                seen.add(key)
                out.append(key)
        return out

    def summary(self) -> dict:
        """给界面/日志看的一行口径（别把整个对象塞进事件里）。"""
        return {
            "access": self.access,
            "shell": self.shell_allowed,
            "roots": len(self.roots()),
            "session": len(self.session_roots),
            "deny": len(self.write_deny),
            "protect_source": self.protect_source,
        }

    @classmethod
    def from_cfg(cls, cfg: dict, guard_root: Path, deny: tuple = ()) -> "Perm":
        """按 config 组装一份快照。deny 由调用方算好传进来（registry 那层知道口径）。"""
        roots = []
        for x in (cfg or {}).get("extra_roots") or []:
            try:
                roots.append(_norm(x))
            except Exception:   # noqa: BLE001
                pass           # silent-ok: 配错一条额外目录就跳过那一条，别让整个配置加载失败
        a = (cfg or {}).get("access") or "standard"
        return cls(
            access=a if a in ALLOWED_MODES else "standard",
            shell_allowed=bool((cfg or {}).get("enable_shell")),
            work_dir=Path((cfg or {}).get("work_dir") or Path.cwd()).resolve(),
            extra_roots=tuple(roots),
            session_roots=(),
            write_deny=tuple(deny),
            protect_source=bool(((cfg or {}).get("guard") or {})
                                .get("protect_source", True)),
        )
