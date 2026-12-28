"""Git 工具：看仓库现状 / 看历史 / 看改动 / 提交。

为什么不交给 `run_shell`：
1. 每次都要模型自己拼一条命令行，`-C`、`--`、引号错一个就得到一节看不懂的报错；
2. 只读的 `git status` 会走 exec 闸门，标准档下每次都弹「允许执行」——问得人都麻了，
   结果就是模型干脆不查，直接瞎改；
3. 提交这件事值得一个明确的入口：说清楚「提交什么、消息是什么」，而不是 `add -A`
   一把梭（那会把 work/、日志、临时图一起卷进历史）。

两个工具分开，是为了**权限分开**：
    git_info    只读（read 档就能用，不弹窗）
    git_commit  会改仓库（write 档，只读档不给）
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from core import execenv
from core.infra import config
from core.tools._framework.registry import resolve, tool

MAX_OUT = 6000
TIMEOUT = 60


def _exe() -> str:
    """git.exe 在哪：PATH 里找一遍，再试两个默认安装位。都没有就空串。"""
    hit = shutil.which("git")
    if hit:
        return hit
    for c in (r"C:\Program Files\Git\cmd\git.exe",
              r"C:\Program Files (x86)\Git\cmd\git.exe"):
        if os.path.exists(c):
            return c
    return ""


def _trim(text: str, limit: int = MAX_OUT) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（太长，只给了前 {limit} 字，要细节就缩小范围再看）"


def _run(repo: Path, args: list, timeout: int = TIMEOUT) -> tuple[int, str]:
    """在 repo 里跑一条 git 命令，返回 (退出码, 输出)。找不到 git 抛 RuntimeError。"""
    exe = _exe()
    if not exe:
        raise RuntimeError("这台机器上找不到 git（PATH 和默认安装位都没有）")
    try:
        p = subprocess.run(
            [exe, "-c", "core.quotepath=false", "-c", "color.ui=never"] + list(args),
            cwd=str(repo), capture_output=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env=execenv.child_env(root=config.ROOT),
        )
    except subprocess.TimeoutExpired:
        return -1, f"git 卡了 {timeout} 秒还没完，已经放弃（换个小范围再看）"
    out = (p.stdout or b"") + (p.stderr or b"")
    return p.returncode, _trim(out.decode("utf-8", "replace"))


def _repo_of(path: str) -> Path:
    """路径 → 仓库根。不是仓库就直接说明白，别让模型自己猜。"""
    p = resolve(path or ".")
    if not p.is_dir():
        p = p.parent
    code, out = _run(p, ["rev-parse", "--show-toplevel"])
    if code != 0:
        raise LookupError(f"{p} 不是 git 仓库：" + (out.splitlines()[-1] if out else "git 没给原因"))
    line = out.strip().splitlines()[-1].strip()
    try:
        return Path(line).resolve()
    except OSError:
        return p


def _short(text: str, n: int = 1) -> str:
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    return "\n".join(lines[:n]) if lines else ""


@tool(
    "git_info",
    "看 git 仓库：status 有哪些改动 / log 最近的提交 / diff 具体改了什么 / "
    "show 某次提交动了哪些文件 / branch 有哪些分支和远端。只读，不改任何东西。"
    "提交用 git_commit。",
    {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["status", "log", "diff", "show", "branch"],
                "description": "看什么：status 现状 / log 历史 / diff 改动 / show 某次提交 / branch 分支",
            },
            "path": {"type": "string", "description": "仓库目录，默认工作目录"},
            "count": {"type": "integer", "description": "log 看几条，默认 10"},
            "rev": {"type": "string", "description": "diff / show 的版本：HEAD~1、某个 commit sha、分支名"},
            "target": {"type": "string", "description": "diff 只看某个文件或目录"},
            "staged": {"type": "boolean", "description": "diff 时看已暂存的改动（git diff --staged）"},
        },
        "required": ["action"],
    },
    group="fs",
    par=True,
)
def git_info(action: str, path: str = "", count: int = 10, rev: str = "",
             target: str = "", staged: bool = False) -> str:
    act = str(action or "").strip().lower()
    if act not in ("status", "log", "diff", "show", "branch"):
        return "action 只能是 status / log / diff / show / branch。"
    try:
        repo = _repo_of(path)
    except (PermissionError, LookupError, RuntimeError) as e:
        return str(e)
    branch = _short(_run(repo, ["rev-parse", "--abbrev-ref", "HEAD"])[1])
    head = f"仓库 {repo}" + (f" · 分支 {branch}" if branch else "")

    if act == "status":
        code, out = _run(repo, ["status", "-sb"])
        if code != 0:
            return f"{head}\n{out}"
        # `-sb` 第一行永远是 `## 分支…`，干净的时候也有——判断干不干净要看去掉它之后
        body = "\n".join(ln for ln in (out or "").splitlines()
                         if ln.strip() and not ln.startswith("##"))
        if not body:
            return f"{head}\n工作区是干净的（没有未提交的改动）。"
        return f"{head}\n{out}"

    if act == "log":
        n = max(1, min(50, int(count or 10)))
        code, out = _run(repo, ["log", f"-{n}", "--date=short",
                                "--pretty=format:%h  %ad  %an  %s"])
        if code != 0:
            return f"{head}\n{out or '还没有任何提交。'}"
        return f"{head}\n最近 {n} 条提交：\n{out}"

    if act == "diff":
        args = ["diff", "--stat", "--patch"] if not staged else ["diff", "--staged"]
        if rev.strip():
            args.append(rev.strip())
        if target.strip():
            args += ["--", target.strip()]
        code, out = _run(repo, args)
        if not out.strip():
            return f"{head}\n没有改动（{('暂存区' if staged else '工作区')}是空的）。"
        return f"{head}\n{out}"

    if act == "show":
        args = ["show", "--stat", rev.strip() or "HEAD"]
        code, out = _run(repo, args)
        return f"{head}\n{out}"

    # branch
    code, out = _run(repo, ["branch", "-vv"])
    remotes = _run(repo, ["remote", "-v"])[1]
    body = out or "（没有分支？）"
    if remotes.strip():
        body += "\n\n远端：\n" + remotes
    return f"{head}\n{body}"


@tool(
    "git_commit",
    "把改动提交到仓库。默认只提交**已有文件**的改动（git add -u：改动/删除，"
    "不会把新文件、临时目录卷进来）；要连新文件一起提交，就把 paths 列出来。"
    "提交前先 git_info action=status 看一眼，别把不想交的东西带上。",
    {
        "type": "object",
        "properties": {
            "message": {"type": "string", "description": "提交说明：一句话说清改了什么、为什么"},
            "paths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "要一起提交的新文件/目录（相对仓库或绝对路径）；不给就只 add -u 已有文件",
            },
            "path": {"type": "string", "description": "仓库目录，默认工作目录"},
        },
        "required": ["message"],
    },
    group="fs",
    mode="write",
)
def git_commit(message: str, paths: list = None, path: str = "") -> str:
    msg = str(message or "").strip()
    if not msg:
        return "提交说明不能空：一句话说清改了什么、为什么。"
    try:
        repo = _repo_of(path)
    except (PermissionError, LookupError, RuntimeError) as e:
        return str(e)

    paths = [str(p).strip() for p in (paths or []) if str(p).strip()]
    add_args = ["add", "--"] + paths if paths else ["add", "-u"]
    code, out = _run(repo, add_args)
    if code != 0:
        return f"暂存失败（{repo}）：\n{out}"

    code, out = _run(repo, ["commit", "-m", msg])
    if code != 0:
        low = (out or "").lower()
        if "nothing to commit" in low or "no changes added" in low:
            return f"{repo} 没有要提交的改动（工作区是干净的，或者改动都在未给的 paths 里）。"
        return f"提交没成（{repo}）：\n{out}"

    head = _short(_run(repo, ["log", "-1", "--pretty=format:%h  %s"])[1])
    stat = _short(_run(repo, ["show", "--stat", "--oneline", "HEAD"])[1], 12)
    left = _run(repo, ["status", "-s"])[1]
    tail = "工作区跟着干净了。" if not left.strip() else f"还剩这些没交：\n{left}"
    return f"提交好了（{repo}）：{head}\n{stat}\n{tail}"
