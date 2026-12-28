"""整篇文档翻译工具：一份文件进，一份译文副本出。"""
from pathlib import Path

from core import translate
from core.infra import config
from core.tools._framework.registry import resolve, tool


@tool(
    "translate_file",
    "把**一整份文档翻成另一种语言**，落一份译文副本（默认放在原文件旁边，"
    "名字是「原名.目标语言.后缀」，比如 报告.md → 报告.英文.md）。"
    "语法结构照原样保留：标题、列表、表格、链接都在；代码块整段不翻、原样带过去。"
    "走的是你当前配置的模型（默认本机），不花钱、也不把文件传出去；长文自动分块，"
    "每块核对段数，缺段会退成逐段翻，不会悄悄少译几段。"
    "只回你摘要（段落数 / 耗时 / 输出路径 / 开头预览），正文用 read_file 看。",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "要翻的文件路径（.md / .txt / .rst 这类纯文本）"},
            "to": {"type": "string",
                   "description": "译成什么语言：zh 中文 / en 英文 / ja 日文 / ko 韩文 / de / fr / ru / es，"
                                  "也可以直接写「英文」"},
            "out": {"type": "string",
                    "description": "译文存到哪。建议给上（界面才会弹产物卡）；"
                                   "省掉就放原文件旁边，名字是「原名.目标语言.后缀」"},
        },
        "required": ["path", "to"],
    },
    group="text",
    mode="write",
    timeout=1800,
)
def translate_file(path: str, to: str, out: str = "") -> str:
    src = resolve(path)
    if not src.is_file():
        return f"文件不存在：{src}"
    if src.suffix.lower() not in (".md", ".markdown", ".txt", ".rst", ".text", ""):
        return (f"{src.suffix or '（无后缀）'} 这类文件不按纯文本翻——"
                "Word / PDF / PPT 先转成文本（doc_read / pdf_read / ppt_read）再看要翻哪几段，"
                "或者用 doc_patch 逐段改。")
    dst = resolve(out) if (out or "").strip() else None
    try:
        res = translate.translate_file(
            src, to, out=str(dst) if dst else None, cfg=config.load())
    except UnicodeDecodeError:
        return f"读不出来：{src.name} 既不是 utf-8 也不是 gbk 编码，先转码再来。"
    if res.get("error"):
        return res["error"]
    head = (f"[翻译 {src.name} → {translate.lang_name(to)} · {res['paras']} 段 · "
            f"{res['chunks']} 块 · 耗时 {res['took']:.1f}s]")
    if res.get("falls"):
        head += f"\n（有 {res['falls']} 块模型的编号对不上，已退回逐段翻——那些段是准的，只是慢）"
    preview = (res["text"] or "").strip().replace("\n\n", "\n")
    preview = preview[:160] + ("…" if len(preview) > 160 else "")
    return (head + f"\n存到：{res['path']}\n"
            f"开头是：\n{preview}\n"
            f"（要核全文用 read_file {res['path']}）")
