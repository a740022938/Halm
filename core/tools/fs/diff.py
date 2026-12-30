"""两份内容差在哪：文本、Word、PDF 都按**文字**比，输出统一 diff。

为什么单独一个工具：模型手上能读、能改，但「这一版跟上一版到底改了哪儿」
没有对应的动作——只能把两份都整篇读进来自己看，几万字的文档当场把上下文烧掉。
diff 是只把差异带回来的做法：几十处改动，几百字就说清楚了。

比的是文字，不是格式。两份 Word 排版不同但正文一样，这里会报「一致」——
这是有意的：**改的是内容**，排版差异归 doc_patch 那类工具管。
"""
from __future__ import annotations

import difflib
import re
from pathlib import Path

from core.readers import IMAGE_EXT
from core.readers import dispatch as read_any
from core.readers import size_text
from core.tools._framework.registry import resolve, tool

MAX_BYTES = 8 * 1024 * 1024         # 纯文本直接读的上限，再大就只比前 8MB
MAX_LINES_ARG = 1000


def _text_of(p: Path) -> str:
    """把一个文件变成纯文字：能解析的走 readers（PDF/Word/Excel），其余按文本读。"""
    if p.suffix.lower() in IMAGE_EXT:
        raise ValueError("图片没法按文字比；要比画面得用看图的方式")
    got = read_any(p, 400_000, 0)
    if got is not None:
        return got
    data = p.read_bytes()[:MAX_BYTES]
    for enc in ("utf-8-sig", "gb18030"):        # gb18030 覆盖 GBK/GB2312
        try:
            return data.decode(enc)
        except UnicodeDecodeError:  # silent-ok：这个编码解不开就试下一个，最后还有 replace 兜底
            continue
    return data.decode("utf-8", "replace")       # 实在认不出的，用替换符顶上，别抛


@tool(
    "text_diff",
    "比两份内容差在哪，输出行级 diff（+ 新增 / - 删除，带上下文）。"
    "比版本、比配置、比两段文字都行；Word / PDF / Excel 会先抽出文字再比。"
    "改文档前先跑一遍它，就知道上一版动过什么，不用两份整篇读进来。",
    {
        "type": "object",
        "properties": {
            "path_a": {"type": "string", "description": "旧的那份（文件路径）"},
            "path_b": {"type": "string", "description": "新的那份（文件路径）"},
            "context": {"type": "integer", "description": "改动前后各带几行上下文，默认 3"},
            "ignore_space": {"type": "boolean",
                             "description": "true 时忽略空白差异（只缩进/换行不同不算改动）"},
            "max_lines": {"type": "integer", "description": "最多输出多少行 diff，默认 200"},
        },
        "required": ["path_a", "path_b"],
    },
    group="text",
    par=True,
    timeout=300,
)
def text_diff(path_a: str, path_b: str, context: int = 3,
              ignore_space: bool = False, max_lines: int = 200) -> str:
    a, b = resolve(path_a), resolve(path_b)
    for p in (a, b):
        if not p.is_file():
            return f"文件不在：{p}"

    try:
        ta, tb = _text_of(a), _text_of(b)
    except ValueError as e:
        return f"{e}"
    except Exception as e:                      # noqa: BLE001
        return f"读不出来：{type(e).__name__}: {e}"

    la = ta.splitlines()
    lb = tb.splitlines()
    sa, sb = la, lb
    if ignore_space:
        norm = lambda s: re.sub(r"\s+", " ", s).strip()   # noqa: E731
        sa, sb = [norm(x) for x in la], [norm(x) for x in lb]

    ctx = max(0, min(int(context if context is not None else 3), 20))
    cap = max(20, min(int(max_lines or 200), MAX_LINES_ARG))
    diff = list(difflib.unified_diff(sa, sb, fromfile=a.name, tofile=b.name,
                                     n=ctx, lineterm=""))
    if not diff:
        return (f"两份内容一致（{a.name} {len(la)} 行 / {b.name} {len(lb)} 行"
                + ("，已忽略空白差异）" if ignore_space else "）") + "\n"
                + f"{size_text(a.stat().st_size)} vs {size_text(b.stat().st_size)}")

    added = sum(1 for x in diff if x.startswith("+") and not x.startswith("+++"))
    removed = sum(1 for x in diff if x.startswith("-") and not x.startswith("---"))
    hunks = sum(1 for x in diff if x.startswith("@@"))
    head = (f"[diff] {a.name} → {b.name}：{hunks} 处改动（+{added} / -{removed} 行）"
            + ("，已忽略空白差异" if ignore_space else ""))
    body = diff[:cap]
    out = [head, *body]
    if len(diff) > cap:
        out.append(f"... 还有 {len(diff) - cap} 行没显示（调大 max_lines 或缩小 context 再看）")
    return "\n".join(out)
