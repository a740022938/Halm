"""整篇文档翻译：按段切开、逐块交给当前配置的模型，落一份保留结构的译文副本。

为什么是「按块 + 编号」而不是「整篇丢进去」：
  1. 一篇报告动辄上万字，整篇塞进去会顶到上下文上限，模型后半段开始瞎翻、漏段；
  2. 分块之后每块的输出短，模型不会中途偷懒省略；
  3. 但分块有个坑——模型会把段落合并、把中间几段吞掉。所以每块前面打 `<<<n>>>`
     标记，要求原样带回，回来按标记核对段数：缺了就退回「一段一请求」慢但准的走法，
     绝不悄悄少译几段。

代码块（``` 围起来）整段原样保留，不送模型——命令、代码、JSON 里翻出来的中文是垃圾，
而且最容易把缩进弄坏。
"""
from __future__ import annotations

import re
import time
from pathlib import Path

CHUNK = 2200               # 每块大约多少字。本机小模型 4k 上下文下这个量稳
MAX_CHARS = 200_000        # 一次最多翻多少字，防手滑把整个语料库丢进来
RETRY = 1                  # 块内段数对不上时，整块重发几次

LANGS = {
    "zh": "中文", "en": "英文", "ja": "日文", "ko": "韩文",
    "de": "德文", "fr": "法文", "ru": "俄文", "es": "西班牙文",
}

SYS = (
    "你是专业译者。把用户给的文本翻成{lang}。硬要求：\n"
    "1. 保持 Markdown 结构：标题层级、列表符号、引用、加粗/斜体、链接、表格列数都不变；\n"
    "2. 编号标记 <<<数字>>> 原样保留在对应段落最前面，不许改号、不许合并段落、"
    "不许少输出任何一段；\n"
    "3. 代码、命令、路径、变量名、URL、邮箱、版本号、人名地名机构名不译，原样保留；\n"
    "4. 只输出译文本身，不要开场白、不要解释、不要总结，也不要用 ``` 把整体包起来。"
)

_FENCE = re.compile(r"(```[^\n]*\n.*?```)", re.S)
_MARK = re.compile(r"<<<(\d+)>>>")


def lang_name(to: str) -> str:
    """'en' / 'English' / '英文' 都能认，认不出就当它本来就是语言名。"""
    key = (to or "").strip().lower()
    return LANGS.get(key) or (to or "").strip() or "中文"


def split_blocks(text: str) -> list[dict]:
    """正文切成 [{'kind':'text'|'code','body':...}]，代码块整段不碰。"""
    out = []
    for piece in _FENCE.split(text):
        if not piece:
            continue
        if piece.startswith("```"):
            out.append({"kind": "code", "body": piece})
        else:
            out.append({"kind": "text", "body": piece})
    return out


def paragraphs(body: str) -> list[str]:
    """按空行切段，保住原样的分隔。返回的是段落正文（不含分隔空行）。"""
    parts = re.split(r"(\n[ \t]*\n)", body)
    return parts


def _chat(cfg: dict, lang: str, user_text: str, timeout: float = 180.0) -> str:
    from core.client import LLMClient
    c = dict(cfg or {})
    prov = (c.get("providers") or {}).get(c.get("provider") or "")
    if isinstance(prov, dict):
        prov = dict(prov)
        prov["request_timeout"] = max(float(prov.get("request_timeout") or 0), timeout)
        c["providers"] = dict(c["providers"])
        c["providers"][c["provider"]] = prov
    msgs = [{"role": "system", "content": SYS.format(lang=lang)},
            {"role": "user", "content": user_text}]
    text, _calls = LLMClient(c).stream(msgs, [], thinking=False)
    return text or ""


def _pack(paras: list[str]) -> list[list[int]]:
    """把段落下标打包成若干块，每块总字数不超过 CHUNK。"""
    groups, cur, size = [], [], 0
    for i, p in enumerate(paras):
        if cur and size + len(p) > CHUNK:
            groups.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += len(p)
    if cur:
        groups.append(cur)
    return groups


def _parse(text: str, n: int) -> list[str] | None:
    """按 <<<n>>> 拆回 n 段；少一段、多一段、编号乱都返回 None。"""
    hits = list(_MARK.finditer(text))
    if len(hits) != n:
        return None
    heads = [int(h.group(1)) for h in hits]
    if sorted(heads) != list(range(1, n + 1)):
        return None
    out = []
    for k, h in enumerate(hits):
        start = h.end()
        end = hits[k + 1].start() if k + 1 < len(hits) else len(text)
        out.append(text[start:end].strip("\n"))
    return out


def translate_text(text: str, to: str, cfg: dict, on_step=None) -> dict:
    """正文 → 译文。返回 {text, chunks, blocks, falls, took, chars}。"""
    lang = lang_name(to)
    t0 = time.time()
    blocks = split_blocks(text)
    paras_all: list[str] = []
    plan: list[tuple[int, str]] = []       # 每段属于哪个 code 块（code 原样）

    out_blocks = []
    chunks = falls = 0
    chars = len(text)
    for b in blocks:
        if b["kind"] == "code":
            out_blocks.append(b["body"])
            continue
        parts = paragraphs(b["body"])
        # parts 是 [段, 分隔, 段, 分隔, ..., 段]
        idx_of = {}
        for i, p in enumerate(parts):
            if p and p.strip() and not re.fullmatch(r"\n[ \t]*\n", p):
                idx_of[i] = len(paras_all)
                paras_all.append(p)
        groups = _pack([paras_all[j] for j in idx_of.values()])
        cursor = 0
        order = list(idx_of.items())       # (parts 下标, 段号)
        new_parts = list(parts)
        for gi, g in enumerate(groups):
            pick = [order[cursor + k] for k in range(len(g))]
            cursor += len(g)
            numbered = "\n".join(
                f"<<<{k + 1}>>>\n{paras_all[sid]}" for k, (_pi, sid) in enumerate(pick))
            got = None
            for attempt in range(RETRY + 1):
                try:
                    back = _chat(cfg, lang, numbered)
                except Exception as e:                     # noqa: BLE001
                    if attempt >= RETRY:
                        return {"text": "", "chunks": chunks, "falls": falls,
                                "took": time.time() - t0, "chars": chars,
                                "error": f"模型没答上来：{type(e).__name__}: {e}"}
                    continue
                got = _parse(back, len(pick))
                if got:
                    break
            chunks += 1
            if not got:
                # 整块对不上编号：退回一段一请求，慢但一段不丢
                falls += 1
                got = []
                for k, (_pi, sid) in enumerate(pick):
                    try:
                        one = _chat(cfg, lang, paras_all[sid])
                    except Exception as e:                 # noqa: BLE001
                        return {"text": "", "chunks": chunks, "falls": falls,
                                "took": time.time() - t0, "chars": chars,
                                "error": f"模型没答上来：{type(e).__name__}: {e}"}
                    got.append((one or "").strip())
            for (pi, _sid), tr in zip(pick, got):
                new_parts[pi] = tr
            if on_step:
                on_step(min(99, int((cursor / max(1, len(order))) * 100)))
        out_blocks.append("".join(new_parts))
    return {"text": "".join(out_blocks), "chunks": chunks, "falls": falls,
            "paras": len(paras_all), "took": time.time() - t0, "chars": chars}


def out_name(path: Path, to: str) -> Path:
    tag = (to or "zh").strip().lower()
    tag = LANGS.get(tag) or tag
    return path.with_name(f"{path.stem}.{tag}{path.suffix or '.md'}")


def read_text(path: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return path.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError("utf-8", b"", 0, 1, "既不是 utf-8 也不是 gbk")


def translate_file(path, to: str, out=None, cfg: dict = None, on_step=None) -> dict:
    """文件 → 译文文件（默认落在原文件旁边：名字.<语言>.后缀）。"""
    src = Path(path)
    text = read_text(src)
    if len(text) > MAX_CHARS:
        return {"error": f"这篇 {len(text)} 字，超过一次能翻的上限（{MAX_CHARS}）。"
                         "先拆成几篇再来，或者先用 read_file 只取要翻的那几章。"}
    if cfg is None:
        from core.infra import config as cfgmod
        cfg = cfgmod.load()
    res = translate_text(text, to, cfg, on_step=on_step)
    if res.get("error"):
        return res
    dst = Path(out) if out else out_name(src, to)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(res["text"], encoding="utf-8")
    res["path"] = str(dst)
    res["source"] = str(src)
    return res
