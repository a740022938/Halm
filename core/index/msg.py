"""跨会话正文索引（待修 #60）：把「我以前问过什么」变成一秒能答的事。

现场：壳本体**没有任何数据库**——会话是 `data/sessions/<…>/transcript.jsonl`，
手机端搜索只搜标题，翻正文只能一个个 session 目录去 grep。桌面那边 `store.search`
虽然是搜正文的，但它每敲一个字就把所有会话整份读进内存线性比一遍。

解法（**只加旁挂，不动主存储**）：

    · `data/index/msg.db`：SQLite + **FTS5**，标准库自带、零新依赖；
    · 索引库**可抛**：删了下次自动重建，坏了当没有——绝不让搜索失败拖垮会话；
    · 增量：按 transcript 的 mtime + 字节长度记账，只灌变过的会话；
    · 中文：FTS5 的 unicode61 会把一整串汉字当一个词，所以正文另存一份
      **二字切片的影子文本**（`bi` 列），查询也切成二字并 AND——这是不用引
      jieba 也能让「压缩图片体积」搜到「压缩一下体积」的做法。

**不做**：向量索引（要引 embedding 模型，另排一档）、跨设备同步（服务端无关）。
向量那层留的接口就是 `search()` 这一个函数——将来接只加一路，不改调用方。
"""
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

from core.infra import config
from core.infra.logging import log

DB_NAME = "msg.db"
TRANSCRIPT = "transcript.jsonl"
STATE = "state.json"

# 一条消息存进索引的正文上限：几万字的长回答灌进 FTS 只会把库撑大，
# 检索要的是「这句话在哪条会话里」，留 4000 字足够定位。
MSG_CAP = 4000

# 「可抛」的边界：索引库坏了就让路，别拿搜索把整条链路带塌。
_LOCK = threading.Lock()
_READY = None                 # None=没试过；False=FTS5 不可用；True=可用
_CACHE_DIR = None


def db_path() -> Path:
    return Path(config.DATA_DIR) / "index" / DB_NAME


def _sessions_dir() -> Path:
    """会话目录：`data/sessions`（与 store 同一处口径，不另立一套）。"""
    return Path(config.DATA_DIR) / "sessions"


def available() -> bool:
    """这台机器的 sqlite 有没有 FTS5。没有就整条链路当没有索引（照旧能搜标题）。"""
    global _READY
    if _READY is not None:
        return _READY
    try:
        con = sqlite3.connect(":memory:")
        con.execute("CREATE VIRTUAL TABLE t USING fts5(x)")
        con.close()
        _READY = True
    except sqlite3.Error:
        _READY = False
        log("正文索引：本机 sqlite 没编 FTS5，跳过（搜索照旧只搜标题/内存扫描）")
    return _READY


def _cjk_runs(text: str):
    return re.findall(r"[\u4e00-\u9fff]+", text or "")


def bigrams(text: str) -> str:
    """影子文本：每段汉字切成二字切片，非汉字原样按词留一份。

    为什么这么切：FTS5 默认把一串汉字当**一个** token，「压缩图片体积」整段当词，
    查「压缩一下体积」就一个都对不上。切成二字之后，两边重叠的字就能对上；
    英文/数字按原词留着，`pytest`、`1.1.8` 还能精确命中。
    """
    parts = []
    for run in _cjk_runs(text):
        if len(run) == 1:
            parts.append(run)
            continue
        parts.extend(run[i:i + 2] for i in range(len(run) - 1))
    ascii_words = re.findall(r"[A-Za-z0-9_.\-/]{1,64}", text or "")
    parts.extend(w.lower() for w in ascii_words)
    return " ".join(parts)


def query_terms(q: str) -> list:
    """查询切成同样口径的词：汉字取二字、英文取整词。"""
    out, seen = [], set()
    for run in _cjk_runs(q):
        if len(run) == 1:
            cand = [run]
        else:
            cand = [run[i:i + 2] for i in range(len(run) - 1)]
        for s in cand:
            if s not in seen:
                seen.add(s)
                out.append(s)
    for w in re.findall(r"[A-Za-z0-9_.\-/]{1,64}", q or ""):
        w = w.lower()
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def _connect() -> sqlite3.Connection:
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=5.0)
    try:
        # PRAGMA 是第一条真碰文件的语句：库文件被写坏/被别的进程占着，就炸在这里。
        # 炸了必须把连接关掉——Windows 上手柄不关，文件就锁着删不掉，
        # 「重建」会变成「删了个寂寞，还是那个坏库」。
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.Error:
        try:
            con.close()
        except sqlite3.Error:       # silent-ok: 关都关不掉时只能放着——外面正要抛真错误，别再盖一层
            pass
        raise
    return con


def _safe_connect():
    """打开索引库；文件被写坏 / 被锁住都回 None（索引是可抛的，不许把调用方拖挂）。"""
    try:
        return _connect()
    except sqlite3.Error as e:
        log(f"正文索引库打不开（当没有索引）：{type(e).__name__} {e}")
        return None


def _ensure(con: sqlite3.Connection) -> None:
    con.execute("""CREATE TABLE IF NOT EXISTS files(
        sid TEXT PRIMARY KEY, mtime REAL, size INTEGER, n INTEGER)""")
    con.execute("""CREATE TABLE IF NOT EXISTS msgs(
        sid TEXT, i INTEGER, role TEXT, ts REAL, body TEXT,
        PRIMARY KEY(sid, i))""")
    con.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS msgs_fts
        USING fts5(bi, sid UNINDEXED, i UNINDEXED, tokenize='unicode61')""")
    con.commit()


def _read_transcript(path: Path) -> list:
    """读一条会话的消息：[{i, role, ts, text}]。坏行跳过、不中断整批。"""
    out = []
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return out
    for i, line in enumerate(raw.splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("type") not in (None, "msg"):
            continue
        text = obj.get("content")
        if not isinstance(text, str):
            text = obj.get("text") if isinstance(obj.get("text"), str) else ""
        text = text.strip()
        if not text:
            continue
        out.append({
            "i": i,
            "role": str(obj.get("role") or ""),
            "ts": float(obj.get("t") or 0.0),
            "text": text[:MSG_CAP],
        })
    return out


def sync(force: bool = False) -> dict:
    """把变过的会话灌进索引；返回 {scanned, indexed, skipped, removed}。

    判据只有「mtime + 字节长度」：它俩都没变就当这条会话没动过（足矣，
    免得每次启动都整库重灌）。`force=True` 用于测试与「重建」。
    """
    if not available():
        return {"scanned": 0, "indexed": 0, "skipped": 0, "removed": 0, "ok": False,
                "why": "本机 sqlite 没编 FTS5"}
    root = _sessions_dir()
    stat = {"scanned": 0, "indexed": 0, "skipped": 0, "removed": 0, "ok": True}
    with _LOCK:
        con = _safe_connect()
        if con is None:
            stat["ok"] = False
            stat["why"] = "索引库打不开"
            return stat
        try:
            _ensure(con)
            known = {r[0]: (r[1], r[2]) for r in
                     con.execute("SELECT sid, mtime, size FROM files").fetchall()}
            seen = set()
            for d in sorted(root.iterdir()) if root.exists() else []:
                if not d.is_dir():
                    continue
                tp = d / TRANSCRIPT
                if not tp.is_file():
                    continue
                sid = d.name
                seen.add(sid)
                stat["scanned"] += 1
                try:
                    st = tp.stat()
                except OSError:
                    continue
                old = known.get(sid)
                if not force and old and abs(old[0] - st.st_mtime) < 1e-6 and old[1] == st.st_size:
                    stat["skipped"] += 1
                    continue
                msgs = _read_transcript(tp)
                con.execute("DELETE FROM msgs WHERE sid=?", (sid,))
                con.execute("DELETE FROM msgs_fts WHERE sid=?", (sid,))
                for m in msgs:
                    con.execute(
                        "INSERT INTO msgs(sid, i, role, ts, body) VALUES(?,?,?,?,?)",
                        (sid, m["i"], m["role"], m["ts"], m["text"]))
                    con.execute(
                        "INSERT INTO msgs_fts(bi, sid, i) VALUES(?,?,?)",
                        (bigrams(m["text"]), sid, m["i"]))
                con.execute(
                    "INSERT INTO files(sid, mtime, size, n) VALUES(?,?,?,?) "
                    "ON CONFLICT(sid) DO UPDATE SET mtime=excluded.mtime, "
                    "size=excluded.size, n=excluded.n",
                    (sid, st.st_mtime, st.st_size, len(msgs)))
                stat["indexed"] += 1
            # 会话被删了：索引里也别留着（不然搜出来点进去是空）
            for sid in list(known):
                if sid in seen:
                    continue
                con.execute("DELETE FROM msgs WHERE sid=?", (sid,))
                con.execute("DELETE FROM msgs_fts WHERE sid=?", (sid,))
                con.execute("DELETE FROM files WHERE sid=?", (sid,))
                stat["removed"] += 1
            con.commit()
        except sqlite3.Error as e:
            log(f"正文索引灌库失败（当没有索引，搜索照旧）：{type(e).__name__} {e}")
            stat["ok"] = False
            stat["why"] = f"{type(e).__name__}: {e}"
        finally:
            con.close()
    return stat


def rebuild() -> dict:
    """整库重建：删掉 db 再灌一遍。删不掉也不硬来（可抛的东西不值得为此报错）。

    Windows 上文件被别的进程（或自己没关的连接）占着时删不掉：那就改名让路
    ——留一个 `.bad-<时间>` 在旁边，也比「重建完还是那个坏库」强。
    """
    p = db_path()
    for f in (p, Path(str(p) + "-wal"), Path(str(p) + "-shm")):
        try:
            f.unlink()
        except OSError:
            pass
    if p.exists():
        try:
            p.rename(p.with_name(p.name + ".bad-" + time.strftime("%Y%m%d-%H%M%S")))
            log("正文索引：旧库删不掉，改名让路后重建")
        except OSError as e:
            log(f"正文索引：旧库删不掉也改不了名（{type(e).__name__}），本次跳过重建")
    return sync(force=True)


def _snip(body: str, terms: list, pad: int = 40) -> str:
    """命中点前后各留一点（索引里存的是正文，回给人看要短）。"""
    t = " ".join((body or "").split())
    low = t.lower()
    for w in terms:
        i = low.find(w.lower())
        if i >= 0:
            a, b = max(0, i - pad), min(len(t), i + len(w) + pad)
            return ("…" if a else "") + t[a:b] + ("…" if b < len(t) else "")
    return t[:80]


def search(q: str, limit: int = 20, sync_first: bool = True) -> list:
    """搜正文，返回 [{sid, i, role, ts, snippet, terms}]。

    打分用 FTS5 的 bm25（越小越相关）；同分按消息时间倒序。
    索引不可用 / 查询为空 → 回空列表，调用方照旧走老路（不报错）。
    """
    terms = query_terms(q)
    if not terms or not available():
        return []
    if sync_first:
        sync()
    # 用 OR 而不是 AND：二字切片里总有一两片是「承上启下」的（压缩/缩一/一下/下体/体积），
    # 死要求全中会把「压缩图片体积」这种本该命中的句子挡在外面。所以 OR 捞候选，
    # 回 Python 数命中几片再排序——命中的片数才是相关度。
    expr = " OR ".join('"%s"' % t.replace('"', '""') for t in terms)
    with _LOCK:
        con = _safe_connect()
        if con is None:
            return []
        try:
            _ensure(con)
            rows = con.execute(
                "SELECT f.sid, f.i, m.role, m.ts, m.body, bm25(msgs_fts) FROM msgs_fts f "
                "JOIN msgs m ON m.sid=f.sid AND m.i=f.i "
                "WHERE msgs_fts MATCH ? ORDER BY bm25(msgs_fts) LIMIT ?",
                (expr, max(1, int(limit)) * 8)).fetchall()
        except sqlite3.Error as e:
            log(f"正文索引查询失败（当没搜到）：{type(e).__name__} {e}")
            rows = []
        finally:
            con.close()
    scored = []
    for sid, i, role, ts, body, rank in rows:
        low = " ".join((body or "").split()).lower()
        n = sum(1 for t in terms if t in low)
        if len(terms) > 1 and n < 2:      # 只撞上一片基本等于噪声（与 store 的老口径一致）
            continue
        scored.append((n, rank, ts or 0.0, sid, i, role, body))
    scored.sort(key=lambda r: (-r[0], r[1], -r[2]))
    out = []
    for n, _rank, ts, sid, i, role, body in scored[:max(1, int(limit))]:
        out.append({"sid": sid, "i": i, "role": role or "", "ts": ts or 0.0,
                    "snippet": _snip(body, terms), "terms": terms, "hits_n": n})
    return out


def stats() -> dict:
    """索引规模（设置页/排障用）：几条会话、几条消息、库多大。"""
    p = db_path()
    if not p.is_file():
        return {"db": str(p), "exists": False, "sessions": 0, "msgs": 0, "bytes": 0}
    with _LOCK:
        con = _safe_connect()
        if con is None:
            return {"db": str(p), "exists": True, "sessions": 0, "msgs": 0,
                    "bytes": p.stat().st_size, "broken": True}
        try:
            _ensure(con)
            s = con.execute("SELECT COUNT(*) FROM files").fetchone()[0]
            m = con.execute("SELECT COUNT(*) FROM msgs").fetchone()[0]
        except sqlite3.Error:
            s = m = 0
        finally:
            con.close()
    return {"db": str(p), "exists": True, "sessions": s, "msgs": m,
            "bytes": p.stat().st_size, "mtime": p.stat().st_mtime}
