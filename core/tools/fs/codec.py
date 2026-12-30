"""文本编码：先认出来，再转过去。

中文 Windows 上最烦的一件事：一个 .txt 打开是乱码，而你并不知道它原本是 GBK，
还是 UTF-8 被谁用记事本存成了带 BOM。所以这个工具分两步：

1. **认**：按 BOM → UTF-8 严格解码 → GB18030 兜底的顺序试，报出「它到底是什么」；
2. **转**：默认另存一份目标编码（不动原件），要原地改得显式说 `in_place`，
   那时原件先进 `data/backups`，改坏了能用 restore_file 捞回来。

只处理纯文本。二进制（含带 \\x00 的）直接拒绝——把 exe 转成 UTF-8 没有任何意义。
"""
from __future__ import annotations

import codecs
from pathlib import Path

from core.readers import size_text
from core.tools._framework.registry import resolve, resolve_write, tool
from core.tools.fs.fs import _backup

MAX_MB = 50

TARGETS = {
    "utf-8": "utf-8", "utf8": "utf-8",
    "utf-8-sig": "utf-8-sig", "utf8-sig": "utf-8-sig",
    "gbk": "gbk", "gb2312": "gbk", "gb18030": "gb18030",
}

# BOM 一定要长的先判：UTF-32-LE 的开头是 FF FE 00 00，先判 UTF-16-LE 就会认错
_BOMS = (
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)


def _detect(data: bytes) -> tuple:
    """返回 (编码名, 说明)。认不出返回 ("", 原因)。"""
    for bom, enc in _BOMS:
        if data.startswith(bom):
            return enc, f"带 BOM（{len(bom)} 字节）"
    if b"\x00" in data[:8192]:
        return "", "看着是二进制（前 8KB 里有 \\x00），不是纯文本"
    try:
        data.decode("utf-8")
        return "utf-8", "无 BOM，UTF-8 能严格解开"
    except UnicodeDecodeError:  # silent-ok：UTF-8 解不开本就是预期分支，接着试下一种编码
        pass
    try:
        data.decode("gb18030")
        return "gb18030", "UTF-8 解不开，GB18030 能（多半是 GBK/GB2312 存的中文）"
    except UnicodeDecodeError:
        return "", "UTF-8 和 GB18030 都解不开，认不出是什么编码"


def _free_name(base: Path) -> Path:
    """同名就加 -1、-2，绝不悄悄覆盖用户已有的文件。"""
    if not base.exists():
        return base
    for i in range(1, 100):
        cand = base.with_name(f"{base.stem}-{i}{base.suffix}")
        if not cand.exists():
            return cand
    return base.with_name(f"{base.stem}-{len(base.name)}{base.suffix}")


@tool(
    "encoding_fix",
    "修乱码：认出文本文件原本的编码（BOM / UTF-8 / GBK），转成想要的那种。"
    "默认另存一份不动原件（如 报告.gbk.txt），要原地改就 in_place=true（原件先备份）。"
    "只处理纯文本，二进制直接拒绝。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文本文件路径"},
            "to": {"type": "string", "description": "转成什么编码，默认 utf-8",
                   "enum": ["utf-8", "utf-8-sig", "gbk", "gb18030"]},
            "in_place": {"type": "boolean",
                         "description": "true 时直接改原件（先备份），false 时另存一份"},
        },
        "required": ["path"],
    },
    group="text",
    mode="write",
    timeout=300,
)
def encoding_fix(path: str, to: str = "utf-8", in_place: bool = False) -> str:
    src = resolve(path)
    if not src.is_file():
        return f"文件不在：{src}"
    size = src.stat().st_size
    if size > MAX_MB * 1024 * 1024:
        return f"这个文件 {size_text(size)}，超过 {MAX_MB}MB 的处理上限——这么大的文本不该整份读进内存。"

    target = TARGETS.get(str(to or "utf-8").strip().lower())
    if not target:
        return f"不认识的目标编码：{to}（只支持 utf-8 / utf-8-sig / gbk / gb18030）"

    data = src.read_bytes()
    enc, why = _detect(data)
    if not enc:
        return f"{src}：{why}。"

    try:
        text = data.decode(enc)
    except UnicodeDecodeError as e:
        return f"按 {enc} 解不开（{e}）——说明我认错了，别猜了，先看它是不是被截断过。"

    if enc == target and (not target.endswith("-sig") or data.startswith(codecs.BOM_UTF8)):
        return f"{src} 本来就是 {enc}（{why}），不用转。"

    try:
        out = text.encode(target)
    except UnicodeEncodeError as e:
        return (f"转成 {target} 时有个字编不出来（{e.reason}：{e.object[e.start:e.end]!r}）。"
                "目标换成 gb18030 就能带上生僻字；保持 utf-8 也没这个问题。")

    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    notes = [f"检测到 {enc}（{why}）→ 转成 {target}，共 {lines} 行"]

    if in_place:
        dest = resolve_write(str(src))
        bak = _backup(src)
        dest.write_bytes(out)
        notes.append(f"已原地改写：{dest}")
        if bak:
            notes.append(f"原件备份在：{bak}（改坏了用 restore_file 退回去）")
    else:
        dest = resolve_write(str(_free_name(src.with_name(f"{src.stem}.{target}{src.suffix}"))))
        dest.write_bytes(out)
        notes.append(f"已另存：{dest}（原件没动）")

    notes.append(f"大小 {size_text(len(out))}（原 {size_text(size)}）")
    return "\n".join(notes)
