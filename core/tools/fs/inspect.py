"""盘上查检：算哈希 / 看谁吃盘 / 找重复文件。

这三件事的共同点：**只看不改**。回答的都是「这台机器现在什么状况」——
核对一个下载下来的模型是不是完整的那一份、判断哪块盘被什么吃满了、
确认这两个几百兆的文件是不是同一份东西。

几条硬约束（都是这台机器上踩过的）：
- 一律走 `registry.resolve`：越界直接拒绝，不给「顺手扫全盘」的口子；
- 递归**不跟 junction / symlink**：`D:\\Halm\\engines` 下挂的就是 junction，
  跟着走过去，C 盘的量里就混进了 E 盘的引擎包，报出来的数没有意义；
- 遍历有文件数上限，扫到上限必须**说出来**——「没扫完」不能装成「就这么多」。
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from core.readers import size_text
from core.tools._framework import registry
from core.tools._framework.registry import resolve, tool

CHUNK = 1024 * 1024
ALGOS = ("sha256", "sha1", "md5")
MAX_FILES_ARG = 12                  # 一次最多核这么多文件的指纹


def _is_link(path: str) -> bool:
    """这个目录项是不是「指到别处去」的：符号链接或 Windows junction。

    junction 在 os.walk 里不算 dir 链接（`is_symlink()` 未必真），
    所以还得单独问 `os.path.isjunction`，否则引擎包那些挂载点会被重复计量。
    """
    try:
        if os.path.islink(path):
            return True
    except OSError:  # silent-ok：查不出是不是链接就当链接：宁可少算一块，也不要顺着挂载点把别的盘算进来
        return True
    is_junction = getattr(os.path, "isjunction", None)
    if is_junction is not None:
        try:
            return bool(is_junction(path))
        except OSError:  # silent-ok：同上，isjunction 问不出来也按链接处理
            return True
    return False


def _split_paths(text: str) -> list:
    """把一坨路径拆成列表：换行 / 分号 / 竖线 / 逗号都认，引号去掉。"""
    raw = str(text or "").replace("\r", "\n")
    for sep in ("\n", ";", "|", "，"):
        raw = raw.replace(sep, ",")
    out = []
    for part in raw.split(","):
        p = part.strip().strip('"').strip("'").strip()
        if p:
            out.append(p)
    return out


def _digest(p: Path, algo: str, report_total: int = 0) -> str:
    """分块算一个文件的指纹。大文件按 1MB 走，顺手报进度给人看。"""
    h = hashlib.new(algo)
    done = 0
    with p.open("rb") as fh:
        while True:
            buf = fh.read(CHUNK)
            if not buf:
                break
            h.update(buf)
            done += len(buf)
            if report_total:
                registry.report("file_hash", done, report_total, p.name)
    return h.hexdigest()


@tool(
    "file_hash",
    "算文件的指纹（sha256/sha1/md5），核对「这份是不是我要的那份」时用："
    "下载的模型/安装包对不对、两份文件是不是同一份、传输有没有坏。"
    "path 可以是单个文件，也可以用逗号或换行一次给多个（最多 12 个）。"
    "给了 expect 就直接回一句「一致/不一致」，不用自己比。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径，多个用逗号或换行分隔"},
            "algo": {"type": "string", "description": "sha256（默认）/ sha1 / md5",
                     "enum": ["sha256", "sha1", "md5"]},
            "expect": {"type": "string", "description": "期望的指纹值，给了就顺手比对。可选"},
        },
        "required": ["path"],
    },
    group="fs",
    par=True,
    timeout=1800,
)
def file_hash(path: str, algo: str = "sha256", expect: str = "") -> str:
    want = str(algo or "sha256").strip().lower()
    if want not in ALGOS:
        return f"不认识的算法：{algo}（只支持 {' / '.join(ALGOS)}）"
    raw = _split_paths(path)
    if not raw:
        return "没给路径。"
    if len(raw) > MAX_FILES_ARG:
        return f"一次最多算 {MAX_FILES_ARG} 个文件的指纹，你给了 {len(raw)} 个。"

    got, skipped = [], []
    for item in raw:
        try:
            f = resolve(item)
        except PermissionError as e:
            skipped.append(f"{item}（{e}）")
            continue
        if f.is_dir():
            skipped.append(f"{f}（是目录；要找同内容文件用 find_duplicates）")
            continue
        if not f.is_file():
            skipped.append(f"{f}（不存在）")
            continue
        try:
            got.append((f, _digest(f, want, f.stat().st_size), f.stat().st_size))
        except OSError as e:
            skipped.append(f"{f}（读不动：{e}）")

    if not got:
        return "这些路径都没法算：\n" + "\n".join(f"- {s}" for s in skipped)

    lines = [f"[{want}]"]
    by_hash = {}
    for f, h, size in got:
        lines.append(f"{h}  {size_text(size)}  {f}")
        by_hash.setdefault(h, []).append(f.name)

    expect_v = str(expect or "").strip().lower().replace(" ", "")
    if expect_v:
        hit = [f.name for f, h, _ in got if h.lower() == expect_v]
        if hit:
            lines.append(f"✔ 与给出的指纹一致：{'、'.join(hit)}")
        else:
            lines.append(f"✘ 与给出的指纹不一致（你给的是 {expect_v[:64]}…）")

    for h, names in by_hash.items():
        if len(names) > 1:
            lines.append(f"↔ {'、'.join(names)} 指纹相同，是同一份内容")

    if skipped:
        lines.append("没算成：")
        lines.extend(f"- {s}" for s in skipped)
    return "\n".join(lines)


def _scan_size(root: Path, budget: list) -> tuple:
    """递归求和一个目录：返回 (字节数, 文件数)。budget=[还剩多少文件可扫]，就地扣。"""
    total = files = 0
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if budget[0] <= 0:
                        return total, files
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if _is_link(e.path):
                                continue
                            stack.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                            budget[0] -= 1
                    except OSError:  # silent-ok：单个目录项 stat 失败就跳过，整份统计不能因为一个坏文件作废
                        continue
        except OSError:  # silent-ok：同上，坏目录项跳过
            continue
    return total, files


@tool(
    "dir_usage",
    "看盘被谁吃满了：给一个目录，按子项排出占用排行（含各自占总量的百分比）。"
    "min_mb 大于 0 时切成另一种用法——把这个目录下所有大于这个大小的**文件**列出来，"
    "很长的目录里找「那个几十 G 的东西藏在哪」用它。只看不改。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "从哪个目录看起，默认工作目录"},
            "top": {"type": "integer", "description": "排行显示几项，默认 15"},
            "min_mb": {"type": "number",
                       "description": "大于 0 时改成「找大文件」模式，单位 MB，如 500"},
            "max_scan": {"type": "integer", "description": "最多扫多少个文件，默认 20 万"},
        },
    },
    group="fs",
    par=True,
    timeout=900,
)
def dir_usage(path: str = ".", top: int = 15, min_mb: float = 0,
              max_scan: int = 200000) -> str:
    root = resolve(path)
    if not root.is_dir():
        return f"不是目录：{root}"
    top = max(3, min(int(top or 15), 50))
    cap = max(1000, min(int(max_scan or 200000), 1000000))
    budget = [cap]
    floor = max(0.0, float(min_mb or 0)) * 1024 * 1024

    if floor > 0:
        return _big_files(root, top, floor, budget)

    rows, scanned = [], 0
    try:
        entries = list(root.iterdir())
    except OSError as e:
        return f"这个目录读不动：{e}"
    for e in entries:
        try:
            if e.is_dir() and not _is_link(str(e)):
                size, n = _scan_size(e, budget)
                scanned += n
            elif e.is_file():
                size, n = e.stat().st_size, 1
                scanned += 1
                budget[0] -= 1
            else:
                continue
        except OSError:  # silent-ok：子项 stat 失败就跳过，排行少一项好过整页报错
            continue
        rows.append((size, e.name, e.is_dir()))

    total = sum(r[0] for r in rows)
    partial = budget[0] <= 0
    head = (f"{root}  合计 {size_text(total)}，扫了 {scanned} 个文件"
            + ("（到上限就停了，数偏小）" if partial else ""))
    if not rows:
        return head + "\n(空目录)"

    rows.sort(key=lambda x: -x[0])
    lines = [head]
    for size, name, is_dir in rows[:top]:
        pct = (size * 100.0 / total) if total else 0.0
        lines.append(f"{size_text(size):>9}  {pct:5.1f}%  {name}{'/' if is_dir else ''}")
    if len(rows) > top:
        rest = sum(r[0] for r in rows[top:])
        lines.append(f"{size_text(rest):>9}  {'':5}  其余 {len(rows) - top} 项")
    return "\n".join(lines)


def _big_files(root: Path, top: int, floor: float, budget: list) -> str:
    """找大文件模式：走一遍，只留超过门限的，按大小降序。"""
    hits = []
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if budget[0] <= 0:
                        break
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if not _is_link(e.path):
                                stack.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            budget[0] -= 1
                            size = e.stat(follow_symlinks=False).st_size
                            if size >= floor:
                                hits.append((size, Path(e.path)))
                    except OSError:  # silent-ok：单个文件 stat 失败就跳过
                        continue
        except OSError:  # silent-ok：同上，读不到大小就当它不存在
            continue
        if budget[0] <= 0:
            break

    if not hits:
        return (f"在 {root} 下没找到大于 {size_text(int(floor))} 的文件"
                + ("（扫到上限就停了，可能还没扫完）" if budget[0] <= 0 else ""))
    hits.sort(key=lambda x: -x[0])
    total = sum(h[0] for h in hits)
    lines = [f"[大文件] {root} 下 {len(hits)} 个文件 ≥ {size_text(int(floor))}，"
             f"合计 {size_text(total)}"
             + ("（扫到上限就停了，可能还有没扫到的）" if budget[0] <= 0 else "")]
    for size, p in hits[:top]:
        lines.append(f"{size_text(size):>9}  {p}")
    if len(hits) > top:
        lines.append(f"... 还有 {len(hits) - top} 个没列出来")
    return "\n".join(lines)


@tool(
    "find_duplicates",
    "找内容重复的文件（按大小分组再逐个算指纹，名字不同也认得出是同一份）。"
    "清盘时先跑它：结果里直接给出「删掉能省多少」。只看不改，删不删用户自己定。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "从哪个目录找，默认工作目录"},
            "min_mb": {"type": "number", "description": "只算这么大的文件，单位 MB，默认 1"},
            "top": {"type": "integer", "description": "最多列几组，默认 20"},
            "max_scan": {"type": "integer", "description": "最多扫多少个文件，默认 6 万"},
        },
    },
    group="fs",
    par=True,
    timeout=1800,
)
def find_duplicates(path: str = ".", min_mb: float = 1, top: int = 20,
                    max_scan: int = 60000) -> str:
    root = resolve(path)
    if not root.is_dir():
        return f"不是目录：{root}"
    top = max(1, min(int(top or 20), 100))
    cap = max(1000, min(int(max_scan or 60000), 500000))
    floor = max(0, float(min_mb if min_mb is not None else 1)) * 1024 * 1024
    budget = [cap]

    pooled: dict = {}
    stack = [root]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if budget[0] <= 0:
                        break
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if not _is_link(e.path):
                                stack.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            budget[0] -= 1
                            size = e.stat(follow_symlinks=False).st_size
                            if size >= floor:
                                pooled.setdefault(size, []).append(Path(e.path))
                    except OSError:  # silent-ok：单个目录项 stat 失败就跳过
                        continue
        except OSError:  # silent-ok：同上
            continue
        if budget[0] <= 0:
            break

    # 只有「大小一模一样」的才有必要算指纹：大小不同的内容必然不同，那是白读盘
    cand = [(s, ps) for s, ps in pooled.items() if len(ps) > 1]
    cand.sort(key=lambda x: -x[0])
    cand = cand[:200]
    truncated = budget[0] <= 0

    groups = []
    for size, paths in cand:
        by_hash = {}
        for p in paths[:12]:            # 一组里最多比 12 份，再多也没人一个个看
            try:
                by_hash.setdefault(_digest(p, "sha256"), []).append(p)
            except OSError:  # silent-ok：单个文件哈希失败就跳过，不能因为一个坏文件丢掉整组结果
                continue
        for hs in by_hash.values():
            if len(hs) > 1:
                groups.append((size, hs))
    groups.sort(key=lambda x: -x[0] * (len(x[1]) - 1))

    if not groups:
        return (f"[重复文件] 在 {root} 下扫了 {cap - budget[0]} 个文件（≥{min_mb}MB），"
                "没有内容重复的。" + ("（扫到上限就停了，可能还没扫完）" if truncated else ""))

    saved = sum(size * (len(hs) - 1) for size, hs in groups)
    lines = [f"[重复文件] 在 {root} 下扫了 {cap - budget[0]} 个文件（≥{min_mb}MB），"
             f"发现 {len(groups)} 组重复，全删多余的能省 {size_text(saved)}"
             + ("（扫到上限就停了，可能还有没扫到的）" if truncated else "")]
    for size, hs in groups[:top]:
        lines.append(f"▸ {len(hs)} 份 × {size_text(size)}（可省 {size_text(size * (len(hs) - 1))}）")
        lines.extend(f"   {p}" for p in hs)
    if len(groups) > top:
        lines.append(f"... 还有 {len(groups) - top} 组没列出来")
    return "\n".join(lines)
