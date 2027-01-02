"""验收标准草稿与手填解析：别把「空判据」甩给人。

为什么要有这个模块（#61）：
  规划轮的提示词只要求「列步骤 + 一句怎样算做成」，那句验收说明从来没落地成
  `acceptance` 条目。于是任务进 `awaiting` 时 `acceptance` 是空，手机上点
  「接受验收」必然撞 `ValueError`——死的不是按钮，是整条路。

两条纪律：
  1. **只认目标里写得明白的东西**（点名的文件名、点名的命令），不猜。
     尤其不自动编数值判据：区间猜错了比不给更坏（会把人引向错误的"达标"）。
  2. 草稿必须能过 `critic.validate()`；抽不出来就明说抽不出来，
     不塞一条「看着能过」的假判据。

手填解析（`parse_lines`）是同一条路的另一半：手机和桌面都拿这一份规则，
不许前端各写一套正则。
"""
from __future__ import annotations

import re

from core.autonomous import critic

# 草稿里每条都带这句，界面上一眼能认出「这是机器起的稿，可以改」。
DRAFT_NOTE = "草稿，可改"

# 认得出来的产物后缀。刻意不含 `.0`、`.81` 这种纯数字尾巴——
# 目标里常写版本号 `8.0.81`、端口 `8765`，别把它们当文件名。
_EXT = (
    "py md json jsonl csv tsv txt yaml yml html htm css js ts sh ps1 bat "
    "exe zip png jpg jpeg svg pdf xlsx docx pptx mp4 wav log db"
).split()
_EXT_SET = set(_EXT)
_FILE_RE = re.compile(
    r"(?<![\w./\\:-])((?:[\w.\-]+[/\\])*[\w\-][\w.\-]*\.(" + "|".join(_EXT) + r"))(?![\w])",
    re.IGNORECASE,
)

# 命令：只认这几种明确的可执行开头，后面跟到句末标点为止。
_CMD_HEAD = ("python3", "python", "py", "pytest", "node", "npm", "npx", "pip",
             "bash", "sh", "pwsh", "powershell", "uv")
_CMD_RE = re.compile(
    r"(?:^|[\s（(、，,：:])"
    r"((?:" + "|".join(_CMD_HEAD) + r")\s+[^\n。！？；;，,）)]*)",
    re.IGNORECASE,
)
_CMD_TAIL = " \t`'\"”’。.、,，;；:：)"

# 一条判据最多抽这么多，免得目标写成长文时把验收表撑爆。
_MAX_FILES = 6
_MAX_CMDS = 3


def _clean_path(raw: str) -> str:
    p = (raw or "").strip().strip(_CMD_TAIL)
    while p.startswith("./") or p.startswith(".\\"):
        p = p[2:]
    return p


def _clean_cmd(raw: str) -> str:
    s = (raw or "").strip().strip(_CMD_TAIL)
    # 命令在中文句子里常直接接下去（「跑 python verify.py 通过」）：命令本体不会
    # 含中日韩字与全角标点，遇到就截断，别把后面的散文塞进 argv。
    s = re.split(r"[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]", s, maxsplit=1)[0]
    return s.strip().strip(_CMD_TAIL).strip()


def draft_acceptance(goal: str, workdir: str = "") -> list[dict]:
    """从目标文字抽一版可执行的验收草稿；抽不出来就返回空表。"""
    text = goal or ""
    files: list[str] = []
    seen_base: set[str] = set()
    for m in _FILE_RE.finditer(text):
        path = _clean_path(m.group(1))
        ext = path.rsplit(".", 1)[-1].lower()
        if ext not in _EXT_SET or path in files:
            continue
        # 同名只留最先出现的那条：目标里往往先写全路径、后面在命令里再提一次裸文件名，
        # 重复登记会让用户以为要交两份。
        base = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if base in seen_base:
            continue
        seen_base.add(base)
        files.append(path)
        if len(files) >= _MAX_FILES:
            break

    cmds: list[str] = []
    for m in _CMD_RE.finditer(text):
        cmd = _clean_cmd(m.group(1))
        # 太短的（比如只剩 "python" 两个字）不算一条命令
        if len(cmd.split()) < 2 or cmd in cmds:
            continue
        cmds.append(cmd)
        if len(cmds) >= _MAX_CMDS:
            break

    out: list[dict] = []
    for path in files:
        out.append({"kind": "file", "path": path,
                    "note": f"{DRAFT_NOTE}：目标里点名了这个文件"})
    for cmd in cmds:
        out.append({"kind": "exit_code", "cmd": cmd, "timeout": 300,
                    "note": f"{DRAFT_NOTE}：目标里点名了这条命令"})
    return out


# ── 手填：一行一条，手机 / 桌面共用这套规则 ────────────────────

_LINE_HELP = ("一行一条：`file: 相对路径` / `cmd: 命令` / "
              "`tests: 命令 | 期望字样` / `json: 文件 键 最小 最大`")

_KIND_ALIAS = {
    "file": "file", "path": "file", "文件": "file", "产物": "file",
    "cmd": "exit_code", "exit": "exit_code", "exit_code": "exit_code",
    "命令": "exit_code", "run": "exit_code",
    "tests": "tests", "test": "tests", "测试": "tests",
    "json": "json_range", "json_range": "json_range",
    "数字": "json_range", "range": "json_range",
}


def _num(tok: str):
    """把 `90` / `90.5` / `-` 这类记号转成数字或 None（`-` 表示那头不设限）。"""
    s = (tok or "").strip()
    if s in ("", "-", "_", "*"):
        return None
    try:
        return float(s) if ("." in s or "e" in s.lower()) else int(s)
    except ValueError:
        return s                      # 原样带回，交给 critic 报「不是数字」


def parse_lines(text: str) -> dict:
    """把多行手填文本解析成判据列表。

    返回 `{acceptance, issues}`；issues 每条一句人话（带行号），
    解析不出来的行不静默跳过——不然用户以为填上了，其实没生效。
    """
    acc: list[dict] = []
    issues: list[str] = []
    for i, raw in enumerate((text or "").splitlines(), 1):
        ln = raw.strip()
        if not ln or ln.startswith("#"):
            continue
        head, sep, rest = ln.partition(":")
        kind = _KIND_ALIAS.get(head.strip().lower(), "") if sep else ""
        if not sep or not kind:
            issues.append(f"第 {i} 行认不出是什么判据：{ln[:40]}（{_LINE_HELP}）")
            continue
        body = rest.strip()
        if kind == "file":
            p = _clean_path(body)
            if not p:
                issues.append(f"第 {i} 行 file 判据没写路径")
                continue
            acc.append({"kind": "file", "path": p, "note": "手填"})
        elif kind in ("exit_code", "tests"):
            cmd, _, expect = body.partition("|")
            cmd = _clean_cmd(cmd)
            if not cmd:
                issues.append(f"第 {i} 行 {head} 判据没写命令")
                continue
            item = {"kind": kind, "cmd": cmd, "timeout": 300, "note": "手填"}
            ex = expect.strip()
            if ex and kind == "tests":
                item["expect"] = ex
            elif ex:
                issues.append(f"第 {i} 行只有 tests 判据能接「| 期望字样」，已忽略那半")
            acc.append(item)
        else:                                   # json_range
            toks = body.split()
            if len(toks) < 2:
                issues.append(f"第 {i} 行 json 判据至少要 `文件 键`（可再跟 最小 最大）")
                continue
            path, key = _clean_path(toks[0]), toks[1]
            lo = _num(toks[2]) if len(toks) > 2 else None
            hi = _num(toks[3]) if len(toks) > 3 else None
            item = {"kind": "json_range", "path": path, "key": key,
                    "timeout": 300, "note": "手填"}
            if lo is not None:
                item["min"] = lo
            if hi is not None:
                item["max"] = hi
            acc.append(item)

    # 统一过一遍体检：字段写错（min>max、缺 path…）在这里就点出来，
    # 而不是等确认后跑到验收那一步才发现。
    for issue in critic.validate(acc)["issues"]:
        idx = int(issue.get("index", 0)) + 1
        issues.append(f"第 {idx} 条判据有问题：{issue.get('msg')}")
    return {"acceptance": acc, "issues": issues}


def to_lines(acceptance: list[dict]) -> str:
    """把判据列表还原成手填格式（编辑框预填、草稿给人看都走它）。"""
    out = []
    for a in acceptance or []:
        if not isinstance(a, dict):
            continue
        kind = a.get("kind")
        if kind == "file":
            out.append(f"file: {a.get('path') or ''}")
        elif kind == "exit_code":
            out.append(f"cmd: {a.get('cmd') or ''}")
        elif kind == "tests":
            ex = a.get("expect") or ""
            out.append(f"tests: {a.get('cmd') or ''}" + (f" | {ex}" if ex else ""))
        elif kind == "json_range":
            bits = [str(a.get("path") or ""), str(a.get("key") or "")]
            if a.get("min") is not None:
                bits.append(f"{a['min']}")
            if a.get("max") is not None:
                bits.append(f"{a['max']}")
            out.append("json: " + " ".join(bits))
    return "\n".join(out)


def explain_empty(goal: str) -> str:
    """抽不出草稿时给人看的那句话：说清为什么、以及能填哪几种。"""
    return ("目标里没有点名具体文件或命令，自动草稿抽不出来。"
            "你可以自己填几条再确认——" + _LINE_HELP)
