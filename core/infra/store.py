"""会话存取：data/sessions/<会话id>.json，一个会话一个文件。

写坏一个文件不会连累其他会话；删会话就是删文件。

除了「读写一个会话」，这里还管跨会话的两件事：
    找   search()  按关键词翻遍所有旧会话，回命中片段
    列   recent()  最近动过哪几个，给 system prompt 里的「最近会话」用

为什么不建索引：几十个 JSON、合计几十 KB，全量扫一次几毫秒；
而索引得跟着每次保存维护，一旦落后，搜出来的和实际存的对不上——
这类 bug 最难查。等哪天会话上千了再说。
"""
import json
import os
import re
import threading
import time
from pathlib import Path

from core import secret
from core.infra import config
from core.session import Session, gist_of

SUBDIR = "sessions"
# id 会被拼进路径，先验再用：只认自家生成的样子（时间戳 + 随机尾巴）
SID_OK = re.compile(r"^[0-9A-Za-z][0-9A-Za-z\-]*$")
SNIP_PAD = 36          # 命中片段前后各留多少字
MSG_CAP = 400          # 单条消息最多贡献这么多字


def _dir() -> Path:
    return config.data_dir(SUBDIR)


def safe_id(sid: str) -> str:
    """合规就原样返回，不合规返回空串。"""
    sid = (sid or "").strip()
    return sid if SID_OK.match(sid) else ""


def path_of(sid: str) -> Path:
    return _dir() / f"{sid}.json"


def _gist(d: dict) -> str:
    """摘要以正文为准：每次读都从消息现算。

    文件里存的 `gist` 只是**给人看的快照**（打开 JSON 能一眼看到这轮干了什么），
    不作为读取来源——摘要的规则一改（比如这次洗掉 markdown 记号），
    存下来的旧摘要就成了脏数据，还得等每条会话被重新保存才更新。
    现算的代价是扫一遍消息、遇到最后一条答复就停，几十个会话也就几毫秒。
    """
    return gist_of(d.get("messages") or []) or (d.get("gist") or "").strip()


def list_meta(limit: int = 200) -> list:
    """按最近更新倒序：[{id, title, gist, updated, count}]，跳过读不了的文件。"""
    out = []
    for p in _dir().glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        out.append({
            "id": d.get("id") or p.stem,
            "title": d.get("title") or "未命名",
            "gist": _gist(d),
            "updated": d.get("updated") or d.get("created") or 0,
            "count": len(d.get("messages") or []),
        })
    out.sort(key=lambda x: x["updated"], reverse=True)
    return out[:limit]


def recent(n: int = 3, exclude: str = "") -> list:
    """最近动过的几个会话，去掉当前这个（不然模型会以为自己就是上一条活）。"""
    metas = [m for m in list_meta(limit=n + 4) if m.get("id") != exclude]
    return metas[:n]


def _snip(text: str, word: str, pad: int = SNIP_PAD) -> str:
    """命中点前后各留一点。整条塞回去，几条就把上下文吃光了。"""
    t = " ".join((text or "").split())
    if not t:
        return ""
    i = t.lower().find((word or "").lower())
    if i < 0:
        return t[:MSG_CAP]
    a, b = max(0, i - pad), min(len(t), i + len(word) + pad)
    return ("…" if a else "") + t[a:b] + ("…" if b < len(t) else "")


_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")


def _slices(query: str, n: int = 2, cap: int = 12) -> list:
    """把中文长句切成二字切片：`压缩图片体积` → 压缩/缩图/图片/片体/体积。

    中文没有空格，用户（和模型）常常一口气打一整句，整段当一个词去比几乎召回不到
    ——「压缩一下体积」和「压缩图片体积」差一个字就全灭。只有整段一个都没命中时
    才退到切片（见 search），从严到宽，不先用噪声换召回。
    """
    out, seen = [], set()
    for run in _CJK_RUN.findall((query or "").lower()):
        for i in range(len(run) - n + 1):
            s = run[i:i + n]
            if s not in seen:
                seen.add(s)
                out.append(s)
            if len(out) >= cap:
                return out
    return out


def _search_words(words: list, limit: int, per: int) -> list:
    rows = []
    for p in _dir().glob("*.json"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        gist = _gist(d)
        head_low = ((d.get("title") or "") + " " + gist).lower()

        matched, hits = [], []
        for w in words:
            found = w in head_low
            for m in d.get("messages") or []:
                txt = m.get("content") or ""
                if w not in txt.lower():
                    continue
                found = True
                if len(hits) < per:
                    hits.append({"role": m.get("role") or "",
                                 "text": _snip(txt, w), "word": w})
                break                      # 一个词只取第一条，别让同一个词刷满名额
            if found:
                matched.append(w)
        if not matched:
            continue

        rows.append({
            "id": d.get("id") or p.stem,
            "title": d.get("title") or "未命名",
            "gist": gist,
            "updated": d.get("updated") or d.get("created") or 0,
            "count": len(d.get("messages") or []),
            "matched": matched,
            "hits": hits,
        })

    # 全中的一组在前；组内按命中词数、再按最近更新。同分时时间说了算。
    rows.sort(key=lambda r: (len(r["matched"]) == len(words),
                             len(r["matched"]), r["updated"]), reverse=True)
    return rows[:limit]


def search(query: str = "", limit: int = 6, per: int = 2) -> list:
    """按关键词翻旧会话，返回 [{id, title, gist, updated, count, matched, hits}]。

    多词**先严后宽**，不是死板的 AND：全都命中的排前面；一个都没全中也不会空手而归。
    实测本地 35B 第一句就会堆三四个词（「list_tools 元工具 提交 测试」），
    严格 AND 直接回「没找到」，它只好换个词再来一遍——白烧两步。
    `matched` 记着这个会话命中了哪几个词，上层据此提示「没有全中」。

    整段一个都没命中时，中文再退一层二字切片（`_slices`）；这一层的行带
    `loose=True`，只留命中 ≥2 片（命中一片基本等于噪声），上层可据此改口风。
    """
    words = [w for w in (query or "").lower().split() if w]
    if not words:
        return []

    rows = _search_words(words, limit, per)
    if rows:
        return rows

    cut = _slices(query)
    if len(cut) < 2:
        return []
    loose = [r for r in _search_words(cut, limit * 2, per) if len(r["matched"]) >= 2]
    for r in loose:
        r["loose"] = True
    return loose[:limit]


class SessionGone(ValueError):
    """会话文件不在了（被删、被挪走、或换了个数据目录）。

    仍然是 ValueError：HTTP 处理器与界面回调都按 ValueError/RuntimeError 兜底，
    另立一个子类只是让调用方能区分「没这条会话」和「文件坏了」。
    """


def load(sid: str) -> Session:
    """按 id 读一条会话。

    读不到一律抛 ValueError（中文），不要漏 FileNotFoundError 上去：
    上层（HTTP 处理器 / 界面回调）只认 ValueError/RuntimeError，
    裸的 OSError 会让手机端直接断连、界面弹崩——用户只看到「重连中」，
    还不知道是哪条会话的锅。
    """
    try:
        raw = path_of(sid).read_text(encoding="utf-8")
    except FileNotFoundError:
        raise SessionGone("找不到这条会话") from None
    except OSError as e:
        raise ValueError(f"这条会话读不出来：{e.strerror or e}") from None
    try:
        d = json.loads(raw)
    except ValueError:
        raise ValueError("这条会话的文件坏了（不是合法 JSON）") from None
    return Session.from_dict(d)


_BAD_NAME = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def to_markdown(s: Session) -> str:
    """把一个会话摊平成 Markdown：导出、贴给别人、丢进 git 都用得着。

    只写对话本身（用户说了什么、Agent 答了什么），工具调用不入档——跟存盘口径一致，
    否则导出来的东西一半是 `list_dir` 的回执。
    """
    title = (s.title or "未命名对话").strip()
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(s.updated or time.time()))
    lines = [f"# {title}", "", f"> 共 {len(s.messages)} 条消息 · 最后更新 {when}", ""]
    for m in s.messages:
        text = (m.get("content") or "").strip()
        if not text:
            continue
        who = "你" if m.get("role") == "user" else "Halm"
        lines += [f"## {who}", "", text, ""]
    return "\n".join(lines).rstrip() + "\n"


def export_md(sid: str, folder) -> Path:
    """导出一场会话到 `folder`，文件名带上标题和时间，返回落点。

    同名不覆盖：时间戳到分钟，同一分钟内导两次会得到同一个名字——
    这是有意的（重复点两下不该多出一堆文件）。
    """
    s = load(sid)
    name = _BAD_NAME.sub("_", (s.title or "未命名").strip())[:40].strip(" ._") or "未命名"
    dst = Path(folder) / f"对话-{name}-{time.strftime('%Y%m%d-%H%M')}.md"
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(to_markdown(s), encoding="utf-8")
    return dst


def save(s: Session) -> Path:
    s.updated = time.time()
    if not s.title:
        s.title = s.make_title()
    # 摘要每次落盘都重算：它得跟着最后一句答复走，不能是存进去那天的旧结论
    s.gist = s.auto_gist()
    p = path_of(s.id)
    # 落盘前把密钥抹掉：会话文件会被翻出来、拷走、贴给别人看，
    # 里面一句「读一下我的配置」就能把整串 key 带进去。抹了照样读得懂在说什么。
    data = secret.scrub_deep(s.to_dict(), secret.known(config.load()))
    text = json.dumps(data, ensure_ascii=False, indent=2)
    # 先写临时文件再原子换名：整份 write_text 中途被杀 / 断电会留半截 JSON，
    # 下次 list_meta / load 直接当坏文件跳过，整个会话像没存过。桌面和手机两条
    # 线程都可能写，写这一下也串行化（只护住落盘动作，不护整个会话生命周期）。
    with _WRITE_LOCK:
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, p)
    return p


# ── 会话写占用：同一进程里桌面和手机各有一套 Agent，可能各持一个同 id 的 Session ──
# 两个对象各自整文件覆盖时，谁后保存谁把对方的几轮话抹掉（P1-2）。这里只记「谁正占着
# 这条会话」，让后到的一方知道自己该另存一条，而不是上去就覆盖。不落盘、不跨进程。
_CLAIM: dict = {}                 # sid -> owner
_CLAIM_LOCK = threading.Lock()
_WRITE_LOCK = threading.Lock()


def claim(sid: str, owner: str) -> bool:
    """占住一条会话的写权。已被别的 owner 占着返回 False，且不抢。"""
    sid = safe_id(sid)
    if not sid:
        return False
    with _CLAIM_LOCK:
        cur = _CLAIM.get(sid) or ""
        if cur and cur != owner:
            return False
        _CLAIM[sid] = owner
        return True


def release(sid: str, owner: str) -> None:
    """放开一条会话（切走 / 关窗时调）。只放自己占的那把。"""
    sid = safe_id(sid)
    if not sid:
        return
    with _CLAIM_LOCK:
        if _CLAIM.get(sid) == owner:
            _CLAIM.pop(sid, None)


def owner_of(sid: str) -> str:
    """现在谁占着这条会话；没人占返回空串。"""
    sid = safe_id(sid)
    if not sid:
        return ""
    with _CLAIM_LOCK:
        return _CLAIM.get(sid) or ""


def delete(sid: str) -> None:
    try:
        path_of(sid).unlink()
    except FileNotFoundError:
        pass
