"""会话存取：`data/sessions/<会话id>/`，一个会话一个目录（S7e 会话即目录，D07）。

目录里长这样：

    state.json        元数据 + 当前状态（原子写；`valid_line` 是「有效末行」指针）
    transcript.jsonl  消息流，**只追加**（每轮 append 一行，根治整文件覆盖丢更新）
    overrides.json    本会话的临时配置覆盖（D06，例如「这次用本地模型」）
    artifacts/        这一场生成的产物（core/artifacts.py 落这儿）
    attachments/      这一场的附件（预留；现网附件仍走 data/attachments 全局池）

为什么从「一个会话一个 JSON」改成目录：
    · 旧格式每存一次就把整份文件重写一遍，桌面和手机各持一个 Session 对象时，
      谁后保存谁把对方几轮话抹掉（P1-2，靠 claim 锁临时挡着）；改成 append 之后，
      「后写的」最多是追加，不会把已有行抹掉。
    · 删会话 = 删目录，导出会话 = 打包目录，「会话可携带/可分享」才有实现基础。
    · 重试/编辑不物理删历史行：追加一条 `{"type":"retry","keep":N,"dropped":M}` 标记，
      读取时按标记重建有效视图——审计轨迹留全，`state.json` 的 `valid_line` 指到哪儿就认到哪儿。

兼容：旧的 `data/sessions/<sid>.json` 仍然读得出来（懒迁移：第一次被读到就转成目录，
旧文件挪进 `var/archive/sessions-legacy/`，留 30 天）。批量迁移走
`scripts/ops/migrate_sessions.py`（默认干跑）。

除了「读写一个会话」，这里还管跨会话的两件事：
    找   search()  按关键词翻遍所有旧会话，回命中片段
    列   recent()  最近动过哪几个，给 system prompt 里的「最近会话」用

为什么不建索引：几十个会话、合计几十 KB，全量扫一次几毫秒；
而索引得跟着每次保存维护，一旦落后，搜出来的和实际存的对不上——
这类 bug 最难查。等哪天会话上千了再说。
"""
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

from core import secret
from core.infra import config
from core.session import Session, gist_of

SUBDIR = "sessions"
STATE = "state.json"
TRANSCRIPT = "transcript.jsonl"
OVERRIDES = "overrides.json"
ARTIFACTS = "artifacts"
ATTACH = "attachments"
FORMAT = "dir-v1"
# 旧档冷备：方案 §9「旧文件移 var/archive/ 留 30 天」
LEGACY_ARCHIVE = ("var", "archive", "sessions-legacy")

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


def dir_of(sid: str) -> Path:
    """会话目录（不保证存在）。"""
    return _dir() / safe_id(sid)


def path_of(sid: str) -> Path:
    """会话在盘上的落点。S7e 之后是**目录**（旧调用方把它当「存在/删掉」的判据用）。"""
    return dir_of(sid)


def legacy_path_of(sid: str) -> Path:
    """S7e 之前的一文件会话：`data/sessions/<sid>.json`。"""
    return _dir() / f"{safe_id(sid)}.json"


def archive_dir() -> Path:
    p = Path(config.ROOT).joinpath(*LEGACY_ARCHIVE)
    p.mkdir(parents=True, exist_ok=True)
    return p


def artifacts_dir(sid: str, create: bool = False) -> Path:
    """本会话的产物目录（core/artifacts.dir_of 落这儿）。"""
    d = dir_of(sid) / ARTIFACTS
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def attachments_dir(sid: str, create: bool = False) -> Path:
    """本会话的附件目录（预留位；现网附件仍走 data/attachments 全局池）。"""
    d = dir_of(sid) / ATTACH
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


# ---------- 原子写 / 追加写 ----------

_WRITE_LOCK = threading.Lock()


def _atomic_write(p: Path, text: str) -> None:
    """同目录临时文件 + os.replace。半截文件比没文件更麻烦：读的时候当坏档跳过。"""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def _read_lines(p: Path) -> list:
    """读 transcript，跳过读不了的行（半截行/坏 JSON 不连累整场会话）。"""
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:            # silent-ok: 没有会话就没行，读它的人自己判空
        return []
    except OSError:                      # silent-ok: 读不动当空档，别让一次读盘事故拖垮整个会话库
        return []
    out = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict):
            out.append(d)
    return out


def replay(lines: list) -> list:
    """把 transcript 的行重放成消息列表：msg 追加，retry 截断。"""
    msgs = []
    for ln in lines:
        kind = ln.get("type") or "msg"
        if kind == "retry":
            try:
                keep = int(ln.get("keep") or 0)
            except (TypeError, ValueError):
                keep = 0
            msgs = msgs[:max(0, keep)]
            continue
        if kind != "msg":
            continue                    # 未来别的类型（事件）在这里忽略，不炸
        m = {"role": ln.get("role") or "user", "content": ln.get("content") or ""}
        if ln.get("images"):
            m["images"] = ln["images"]
        if ln.get("ui"):
            m["ui"] = ln["ui"]
        msgs.append(m)
    return msgs


def _read_state(d: Path) -> dict:
    try:
        return json.loads((d / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):        # silent-ok: 读坏了按「没状态」处理，load() 给的是人话错误
        return {}


def _messages_of_dir(d: Path, state: dict = None) -> list:
    st = state if state is not None else _read_state(d)
    lines = _read_lines(d / TRANSCRIPT)
    # 「有效末行」指针：删过尾巴之后，后面的行只是审计轨迹，不算进视图
    try:
        cut = int(st.get("valid_line") or 0)
    except (TypeError, ValueError):
        cut = 0
    if cut and 0 < cut < len(lines):
        lines = lines[:cut]
    return replay(lines)


def _gist(d: dict, msgs: list = None) -> str:
    """摘要以正文为准：每次读都从消息现算。

    文件里存的 `gist` 只是**给人看的快照**（打开 state.json 能一眼看到这轮干了什么），
    不作为读取来源——摘要的规则一改，存下来的旧摘要就成了脏数据。
    """
    if msgs is None:
        msgs = d.get("messages") or []
    return gist_of(msgs) or (d.get("gist") or "").strip()


# ---------- 旧档 → 目录 ----------

def _legacy_load(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise ValueError(f"这条会话读不出来：{e.strerror or e}") from None
    except ValueError:
        raise ValueError("这条会话的文件坏了（不是合法 JSON）") from None


def migrate_legacy(sid: str, archive: bool = True, force: bool = False) -> bool:
    """把一条旧格式会话转成目录。转成了返回 True；没有旧档返回 False。

    只搬消息和元数据；旧文件按方案挪进 `var/archive/sessions-legacy/`（留 30 天）。

    `force=True`：目录档已经在了也照旧档重建——**专给「上一代进程还在跑」的残渣用**
    （R3：旧代码会再写一遍单文件档，可能比目录档新）。重建前把旧目录整个挪进冷备，
    不撕掉任何东西。
    """
    sid = safe_id(sid)
    if not sid:
        return False
    lp = legacy_path_of(sid)
    if not lp.is_file():
        return False
    d = dir_of(sid)
    if (d / STATE).is_file():
        if not force:
            return False                # 已经迁过（双跑不覆盖新档）
        old = archive_dir() / (f"{sid}.dir-" + time.strftime("%Y%m%d-%H%M%S"))
        try:
            shutil.move(str(d), str(old))
        except OSError:
            return False                # silent-ok: 旧目录挪不动就不重建，留着现状比半截强
    raw = _legacy_load(lp)
    raw["id"] = raw.get("id") or sid
    msgs = raw.get("messages") or []
    d.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps({"t": 0, "type": "msg", **m}, ensure_ascii=False) for m in msgs]
    _atomic_write(d / TRANSCRIPT, ("\n".join(lines) + "\n") if lines else "")
    state = {k: v for k, v in raw.items() if k != "messages"}
    state["format"] = FORMAT
    state["count"] = len(msgs)
    state["valid_line"] = len(lines)
    state["migrated_from"] = "json"
    _atomic_write(d / STATE, json.dumps(state, ensure_ascii=False, indent=2))
    if not (d / OVERRIDES).is_file():
        _atomic_write(d / OVERRIDES, "{}\n")
    if archive:
        dst = archive_dir() / lp.name
        try:
            if dst.exists():
                dst = archive_dir() / (lp.stem + "-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
            shutil.move(str(lp), str(dst))
        except OSError:
            pass                        # silent-ok: 挪不动就留着旧文件，下次再挪（目录档已生成）
    return True


def migrate_all(archive: bool = True) -> list:
    """全量迁移，返回迁过的 id 列表（给脚本和测试用）。"""
    out = []
    for lp in sorted(_dir().glob("*.json")):
        sid = safe_id(lp.stem)
        if sid and migrate_legacy(sid, archive=archive):
            out.append(sid)
    return out


# ---------- 元数据 / 列表 ----------

def _meta_rows() -> list:
    """盘上所有会话的 (id, meta, messages)，目录档与旧档都认。

    messages 一并带出来：列表要现算摘要、检索要现查正文，两处都省一次重读。
    """
    rows = []
    for d in sorted(_dir().iterdir() if _dir().exists() else []):
        if not d.is_dir():
            continue
        sid = safe_id(d.name)
        if not sid:
            continue
        st = _read_state(d)
        if not (d / STATE).is_file() and not (d / TRANSCRIPT).is_file():
            continue                    # 只有 artifacts/ 没有会话本体，不算一条会话
        msgs = _messages_of_dir(d, st)
        rows.append({
            "id": st.get("id") or sid,
            "title": st.get("title") or "未命名",
            "gist": _gist(st, msgs),
            "updated": st.get("updated") or st.get("created") or 0,
            "count": len(msgs),
            "created": st.get("created") or 0,
            "messages": msgs,
        })
    for lp in sorted(_dir().glob("*.json")):
        sid = safe_id(lp.stem)
        if not sid:
            continue
        if (dir_of(sid) / STATE).is_file():
            # 目录档已经在了：旧文件只是「上一代代码又写了一遍」的残渣（R3），
            # 别把它当第二条会话列出来（列表会出现同名两条）。
            continue
        try:
            d = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        msgs = d.get("messages") or []
        rows.append({
            "id": d.get("id") or sid,
            "title": d.get("title") or "未命名",
            "gist": _gist(d, msgs),
            "updated": d.get("updated") or d.get("created") or 0,
            "count": len(msgs),
            "created": d.get("created") or 0,
            "messages": msgs,
        })
    return rows


def list_meta(limit: int = 200) -> list:
    """按最近更新倒序：[{id, title, gist, updated, count}]，跳过读不了的会话。"""
    rows = _meta_rows()
    rows.sort(key=lambda r: r["updated"], reverse=True)
    return [{k: r[k] for k in ("id", "title", "gist", "updated", "count")} for r in rows[:limit]]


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
    for r in _meta_rows():
        head_low = ((r["title"] or "") + " " + r["gist"]).lower()

        matched, hits = [], []
        for w in words:
            found = w in head_low
            for m in r["messages"]:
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
            "id": r["id"],
            "title": r["title"] or "未命名",
            "gist": r["gist"],
            "updated": r["updated"],
            "count": r["count"],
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


def search_body(query: str, limit: int = 20) -> list:
    """只搜正文（#60）：问旁挂的 FTS5 索引，回来 [{id, title, snippet, role, ts}]。

    与 `search()` 的分工：`search()` 是给模型翻旧会话用的（要 matched/hits 那套形状，
    还得先严后宽地放宽），这里只服务界面上的一个搜索框——命中就命中，没命中就说没有。
    索引不可用（本机 sqlite 没编 FTS5、库坏了）时回空列表，调用方照实说「只能搜标题」。
    """
    q = (query or "").strip()
    if not q:
        return []
    try:
        from core.index import msg as msgidx
        hits = msgidx.search(q, limit=limit)
    except Exception as e:           # noqa: BLE001 索引是旁挂的，坏了就当没有，但要说一声
        from core.infra.logging import log
        log(f"正文索引检索挂了（当没搜到）：{type(e).__name__} {e}")
        return []
    out, seen = [], {}
    for h in hits:
        sid = h.get("sid") or ""
        if not sid:
            continue
        if sid not in seen:
            seen[sid] = {
                "id": sid,
                "title": _title_of(sid),
                "snippet": h.get("snippet") or "",
                "role": h.get("role") or "",
                "ts": h.get("ts") or 0.0,
                "body": True,
                "n": 0,
            }
            out.append(seen[sid])
        seen[sid]["n"] += 1
    return out


def _title_of(sid: str) -> str:
    """一条会话的标题：只读 state.json（不去读整份 transcript）。"""
    safe = safe_id(sid)
    if not safe:
        return sid
    st = _read_state(dir_of(safe))
    return st.get("title") or "未命名"


# ---------- 读 / 写 / 删 ----------

class SessionGone(ValueError):
    """会话不在了（被删、被挪走、或换了个数据目录）。

    仍然是 ValueError：HTTP 处理器与界面回调都按 ValueError/RuntimeError 兜底，
    另立一个子类只是让调用方能区分「没这条会话」和「文件坏了」。
    """


def load(sid: str) -> Session:
    """按 id 读一条会话。

    读不到一律抛 ValueError（中文），不要漏 FileNotFoundError 上去：
    上层（HTTP 处理器 / 界面回调）只认 ValueError/RuntimeError，
    裸的 OSError 会让手机端直接断连、界面弹崩——用户只看到「重连中」，
    还不知道是哪条会话的锅。

    旧格式（单文件 JSON）第一次被读到时顺手迁成目录（方案 §9 的「迁移器」懒式入口）。
    """
    sid = safe_id(sid)
    if not sid:
        raise SessionGone("找不到这条会话")
    d = dir_of(sid)
    if not (d / STATE).is_file():
        if legacy_path_of(sid).is_file():
            migrate_legacy(sid)          # 迁不动就让下面的读法照旧报错
        else:
            raise SessionGone("找不到这条会话")
    st = _read_state(d)
    if not st:
        raise ValueError("这条会话的状态文件坏了（不是合法 JSON）")
    data = dict(st)
    data["messages"] = _messages_of_dir(d, st)
    return Session.from_dict(data)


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


def _common_prefix(new_msgs: list, old_msgs: list) -> int:
    """新旧消息从头比，到第一条不一样为止。

    这个数就是 retry 标记的 `keep`：截断（重试）和改字（编辑）都能用一条标记表达——
    改字也在「公共前缀之后」重新追加那几条，审计轨迹里旧行还在，只是不再算进视图。
    """
    n = 0
    for a, b in zip(new_msgs, old_msgs):
        if (a.get("role") or "") != (b.get("role") or ""):
            break
        if (a.get("content") or "") != (b.get("content") or ""):
            break
        n += 1
    return n


def save(s: Session) -> Path:
    """把会话写回目录：transcript 只追加，state.json 原子整写。返回会话目录。"""
    s.updated = time.time()
    if not s.title:
        s.title = s.make_title()
    # 摘要每次落盘都重算：它得跟着最后一句答复走，不能是存进去那天的旧结论
    s.gist = s.auto_gist()
    # 落盘前把密钥抹掉：会话文件会被翻出来、拷走、贴给别人看，
    # 里面一句「读一下我的配置」就能把整串 key 带进去。抹了照样读得懂在说什么。
    data = secret.scrub_deep(s.to_dict(), secret.known(config.load()))
    msgs = data.pop("messages", None) or []
    d = dir_of(s.id)
    d.mkdir(parents=True, exist_ok=True)
    tpath = d / TRANSCRIPT
    now = round(s.updated, 3)
    # 桌面和手机两条线程都可能写，追加+换指针这一组动作串行化（只护落盘，不护会话生命周期）
    with _WRITE_LOCK:
        lines = _read_lines(tpath)
        old = replay(lines)
        keep = _common_prefix(msgs, old)
        batch = []
        if keep < len(old):
            batch.append({"t": now, "type": "retry", "keep": keep,
                          "dropped": len(old) - keep})
        for m in msgs[keep:]:
            line = {"t": now, "type": "msg"}
            line.update(m)
            batch.append(line)
        if batch:
            with tpath.open("a", encoding="utf-8", newline="\n") as fh:
                for ln in batch:
                    fh.write(json.dumps(ln, ensure_ascii=False) + "\n")
        total = len(lines) + len(batch)
        data["format"] = FORMAT
        data["count"] = len(msgs)
        # 「有效末行」指针：这批追加完之后有效视图到第几行。没追加也记一次现有行数,
        # 免得删掉尾巴（clear/重试）之后旧行又被当成有效内容重新读出来。
        data["valid_line"] = total
        _atomic_write(d / STATE, json.dumps(data, ensure_ascii=False, indent=2))
    return d


# ── 会话写占用：同一进程里桌面和手机各有一套 Agent，可能各持一个同 id 的 Session ──
# 两个对象各自整文件覆盖时，谁后保存谁把对方的几轮话抹掉（P1-2）。这里只记「谁正占着
# 这条会话」，让后到的一方知道自己该另存一条，而不是上去就覆盖。不落盘、不跨进程。
_CLAIM: dict = {}                 # sid -> owner
_CLAIM_LOCK = threading.Lock()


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


# ---------- 会话级配置覆盖（D06） ----------

def get_overrides(sid: str) -> dict:
    """本会话的临时配置覆盖；没有就是空 dict。读坏了也当没有（覆盖丢了不该拦路）。"""
    sid = safe_id(sid)
    if not sid:
        return {}
    try:
        d = json.loads((dir_of(sid) / OVERRIDES).read_text(encoding="utf-8"))
    except (OSError, ValueError):        # silent-ok: 覆盖表丢了不该拦路，回空表等于「这次不改配置」
        return {}
    return d if isinstance(d, dict) else {}


def set_overrides(sid: str, data: dict) -> Path:
    """整体替换覆盖表（原子写）。空 dict 等于清掉。"""
    sid = safe_id(sid)
    if not sid:
        return Path()
    d = dir_of(sid)
    d.mkdir(parents=True, exist_ok=True)
    p = d / OVERRIDES
    _atomic_write(p, json.dumps(data or {}, ensure_ascii=False, indent=2) + "\n")
    return p


def drop_overrides(sid: str) -> None:
    try:
        (dir_of(sid) / OVERRIDES).unlink()
    except FileNotFoundError:
        pass


def delete(sid: str) -> None:
    """删一个会话：目录整个删掉（含 artifacts），旧格式文件也在的话一并删。"""
    sid = safe_id(sid)
    if not sid:
        return
    shutil.rmtree(dir_of(sid), ignore_errors=True)
    try:
        legacy_path_of(sid).unlink()
    except FileNotFoundError:
        pass                            # silent-ok: 没有旧档就是删干净了
    except OSError:
        pass                            # silent-ok: 旧档锁着就不删了，目录已经删掉，用户看到的是「会话没了」
