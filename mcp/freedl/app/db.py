# -*- coding: utf-8 -*-
"""FreeDL 数据层：SQLite（Python 标准库自带，公有领域，零第三方依赖）。

三张表：
  jobs     任务明细（含线程数、耗时、失败原因）
  history  下载历史（搜索、去重都靠它）
  hosts    站点战绩（智能线程的记忆）

旧的 history.json / stats.json 会在第一次启动时自动迁移，旧数据不丢。
"""
import json
import os
import sqlite3
import threading
import time

_FALLBACK_BASE = os.environ.get("FREEDL_DATA") or os.path.dirname(os.path.abspath(__file__))


def base():
    """数据目录。**规则只有一份，就是 job 那套**，这里不自己再算。

    原先是模块级常量、只认 FREEDL_DATA，忘了设就落到 app 目录：从源码原地起服务时
    任务历史/统计会读到一份空的，看着像「历史全没了」；打包成 exe 后更是把数据文件
    写进程序目录（安装目录不可写就直接崩）。13g 修了 job 的落点，这里漏了，
    14 本轮起服务时现场撞出来——app 目录下多了一份 49KB 的空库。

    延迟 import job：眼下 job 不 import db，但别把这个当成约定钉死。
    """
    try:
        import job as _job                            # noqa: PLC0415 - 故意延迟，防将来反向依赖
        if _job.BASE:
            return _job.BASE
    except Exception:                                 # silent-ok: 单独跑 db 的脚本没有 job
        pass
    return _FALLBACK_BASE


def db_path():
    return os.path.join(base(), "freedl.db")


def history_json():
    return os.path.join(base(), "history.json")


def stats_json():
    return os.path.join(base(), "stats.json")

_LOCK = threading.RLock()


# --------------------------------------------------------------------------- #
# 旧版本写坏的字（S7 收尾·#28）
# --------------------------------------------------------------------------- #
# 2026-12 之前的版本把 yt-dlp 的输出硬按 UTF-8 解（errors="replace"），而 yt-dlp
# 在 GBK 控制台下吐的是 GBK 字节——**一个汉字碎成两个 U+FFFD**，然后就这么存进了
# history.title / file。这活儿不可逆：原始字节早没了，没人能把它复原成中文。
#
# download.py 那边已经补了 PYTHONIOENCODING=utf-8 + PYTHONUTF8=1，新记录不会再坏。
# 这里只管两件事，边界要清楚：
#   1. 入库前洗一遍 —— 别让新脏数据进来（万一以后又有别的子进程吐 GBK）；
#   2. 出库时洗一遍给界面看 —— 但**不动库里的原值**。将来真找到追溯办法，
#      原始串还得在。
_FFFD = "\ufffd"


def garbage(s):
    """这串里有没有「已经丢字」的证据。U+FFFD 是硬信号，别的宁可不判。

    GBK 字节按 UTF-8 解，双字节里只要有一个落在非法区就整颗替换成 U+FFFD；
    但偶尔也会解出别的字符，所以判据只认 U+FFFD —— 它不可能出现在正常标题里。
    """
    return bool(s) and _FFFD in s


def _noise(ch):
    """这字符是不是那次解码留下的噪声。

    真实情况（看 id=67 那条修不好的记录就会明白）：GBK 字节被按 UTF-8 硬解，
    除了 U+FFFD，还会解出一大片**根本没道理出现在标题里**的字符——
    拉丁扩展/希腊/西里尔/亚美尼亚、希伯来/阿拉伯/叙利亚/藏文，
    以及 Windows 私用区那几个方框怪符。
    正常中文标题不会长这样——而且只有整串**已经含 U+FFFD** 才会走到这儿，
    所以法语名、俄语名这些真标题伤不到。
    """
    o = ord(ch)
    return (o == 0xFFFD
            or 0x80 <= o <= 0x058F        # 拉丁扩展 / 希腊 / 西里尔 / 亚美尼亚
            or 0x0590 <= o <= 0x0FFF      # 希伯来 / 阿拉伯 / 叙利亚 / 藏文 …… 解码碎片常落这片
            or 0xE000 <= o <= 0xF8FF)     # 私用区


def _is_cjk(ch):
    o = ord(ch)
    return (0x4E00 <= o <= 0x9FFF          # 基本汉字
            or 0x3400 <= o <= 0x4DBF       # 扩展 A
            or 0x20000 <= o <= 0x2FA1F)    # 扩展 B 及以后（𣬺 这种就是这么来的）


def _drop_isolated_cjk(text):
    """剔掉「孤零零一个字」的汉字——那是解码碎片，不是词。

    为什么敢删：正常中文里汉字是成词的（「深度」「学习入门」），
    孤立单字要么是数字夹着（「5 个 人」这种通常也是连续的），
    要么就是这次解码吐出来的残渣（`棬 ֧ ֱ ز 𣬺 ༭` 中间那些）。
    而且只有**整串已含 U+FFFD** 才会走到这儿，真标题碰不到这条逻辑。
    """
    if not text:
        return text
    text = " ".join(text.split())          # 先掐掉首尾空白：剥字之后经常留一颗
    spots = [i for i, ch in enumerate(text)
             if _is_cjk(ch)
             and not _is_cjk(text[i - 1] if i else " ")
             and not _is_cjk(text[i + 1] if i + 1 < len(text) else " ")]
    if not spots:
        return text
    out = list(text)
    for i in spots:
        out[i] = " "
    return " ".join("".join(out).split())


def scrub(s, *, keep_ext=False):
    """剥掉噪声块，返回还能看的部分；不含丢字证据的串原样返回。

    `keep_ext=True` 保留尾部扩展名：文件名废了，但「这是视频还是权重」还有用。
    """
    if not garbage(s):
        return s
    parts, run = [], []
    for ch in s:
        if _noise(ch):
            if run:
                parts.append("".join(run))
                run = []
            continue
        run.append(ch)
    if run:
        parts.append("".join(run))
    text = _drop_isolated_cjk(" ".join(" ".join(parts).split()))
    if keep_ext:
        ext = os.path.splitext(s)[1]
        if ext and not text.endswith(ext):
            text += ext
    return text


def _usable(text, need=4):
    """剥完剩的字符够不够撑起一行字。

    两条都过才算数：①可读字符够 need 个；②里面**至少有一段连着的**——
    `5 棬 |` 这种散字拼不出标题，宁可退回链接。
    """
    n = sum(1 for ch in text if ch.isalnum() or _is_cjk(ch))
    if n < need:
        return ""
    run = best = 0
    for ch in text:
        run = run + 1 if (ch.isalnum() or _is_cjk(ch)) else 0
        best = max(best, run)
    return text if best >= 2 else ""


def clean_title(title, url=""):
    """洗标题：能救则救，救不回来用链接顶——链接一定还在，且一定能点。

    库里那条 id=67 就是典型：75 个字符里 49 个 U+FFFD，剥完只剩
    「5」这种碎片，只能拿 https://youtu.be/5hf04rCNOO0 顶上。
    """
    t = _usable(scrub(title or ""))
    return t or (url or "")


def clean_file(path):
    """洗路径：噪声块切掉、扩展名留住。路径本来就打不开了（名字都丢了），
    但界面上看见 `C:\\Users\\ Desktop\\Rick Astley….mp4` 总比一串方框强。"""
    return scrub(path or "", keep_ext=True) if garbage(path or "") else (path or "")


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          TEXT PRIMARY KEY,
    url         TEXT NOT NULL,
    title       TEXT,
    status      TEXT,
    mode        TEXT,
    quality     TEXT,
    threads     INTEGER,
    opts        TEXT,
    percent     REAL DEFAULT 0,
    file        TEXT,
    host        TEXT,
    created_at  REAL,
    finished_at REAL,
    error       TEXT
);
CREATE TABLE IF NOT EXISTS history (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id     TEXT,
    url        TEXT NOT NULL,
    title      TEXT,
    file       TEXT,
    host       TEXT,
    bytes      INTEGER DEFAULT 0,
    created_at REAL
);
CREATE INDEX IF NOT EXISTS idx_hist_time ON history(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_hist_host ON history(host);
CREATE INDEX IF NOT EXISTS idx_hist_url  ON history(url);
CREATE TABLE IF NOT EXISTS hosts (
    host       TEXT PRIMARY KEY,
    threads    INTEGER DEFAULT 8,
    peak       REAL DEFAULT 0,
    eff        REAL DEFAULT 0,
    samples    INTEGER DEFAULT 1,
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
"""


def conn():
    p = db_path()
    os.makedirs(os.path.dirname(p), exist_ok=True)    # 数据目录可能还没建（首次在新位置起）
    c = sqlite3.connect(p, timeout=20)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
    except Exception:
        pass
    return c


def host_of(url):
    try:
        from urllib.parse import urlparse
        return (urlparse(url).hostname or "").lower()
    except Exception:
        return ""


def init():
    """建表 + 迁移旧 JSON 数据（只迁一次）。"""
    with _LOCK:
        c = conn()
        try:
            c.executescript(SCHEMA)
            c.commit()
            # 老库补列（断点续传需要）
            cols = {r["name"] for r in c.execute("PRAGMA table_info(jobs)").fetchall()}
            if "opts" not in cols:
                c.execute("ALTER TABLE jobs ADD COLUMN opts TEXT")
            if "percent" not in cols:
                c.execute("ALTER TABLE jobs ADD COLUMN percent REAL DEFAULT 0")
            c.commit()
            row = c.execute("SELECT v FROM meta WHERE k='migrated'").fetchone()
            if not row:
                _migrate_json(c)
                c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('migrated',?)",
                          (str(int(time.time())),))
                c.commit()
        finally:
            c.close()


def _migrate_json(c):
    if os.path.isfile(history_json()):
        try:
            with open(history_json(), "r", encoding="utf-8") as f:
                rows = json.load(f) or []
            for r in rows:
                url = r.get("url") or ""
                c.execute(
                    "INSERT INTO history(job_id,url,title,file,host,bytes,created_at) "
                    "VALUES(NULL,?,?,?,?,0,?)",
                    (url, r.get("title"), r.get("file"), host_of(url),
                     time.time()),
                )
        except Exception:
            pass
    if os.path.isfile(stats_json()):
        try:
            with open(stats_json(), "r", encoding="utf-8") as f:
                stats = json.load(f) or {}
            for h, v in stats.items():
                c.execute(
                    "INSERT OR REPLACE INTO hosts(host,threads,peak,eff,samples,updated_at) "
                    "VALUES(?,?,?,?,1,?)",
                    (h, int(v.get("threads") or 8), float(v.get("peak") or v.get("speed") or 0),
                     float(v.get("eff") or 0), float(v.get("ts") or time.time())),
                )
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# 任务
# --------------------------------------------------------------------------- #
def upsert_job(job):
    with _LOCK:
        c = conn()
        try:
            c.execute(
                "INSERT INTO jobs(id,url,title,status,mode,quality,threads,opts,percent,file,"
                "host,created_at,finished_at,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status, title=excluded.title,"
                "threads=excluded.threads, opts=excluded.opts, percent=excluded.percent,"
                "file=excluded.file, finished_at=excluded.finished_at, error=excluded.error",
                (job.id, job.url, clean_title(job.title, job.url), job.status,
                 (job.opts or {}).get("mode"), str((job.opts or {}).get("quality")),
                 int(job.threads or 0),
                 json.dumps(job.opts or {}, ensure_ascii=False),
                 float(job.percent or 0), clean_file(job.file), host_of(job.url),
                 job.created, job.finished or None, job.error),
            )
            c.commit()
        finally:
            c.close()


def pending_jobs(limit=50):
    """上次没跑完的任务（用于重启后恢复；paused 恢复为暂停态）。"""
    with _LOCK:
        c = conn()
        try:
            rows = [dict(r) for r in c.execute(
                "SELECT id,url,title,status,threads,opts,percent,created_at FROM jobs "
                "WHERE status IN ('queued','running','paused') ORDER BY created_at ASC LIMIT ?",
                (int(limit),)).fetchall()]
        finally:
            c.close()
    for r in rows:
        r["title"] = clean_title(r.get("title"), r.get("url"))
    return rows


def delete_jobs(ids):
    """从 jobs 表删除记录（界面“清除已结束”用，避免重启后又被恢复出来）。"""
    ids = [i for i in (ids or []) if i]
    if not ids:
        return 0
    with _LOCK:
        c = conn()
        try:
            q = ",".join("?" * len(ids))
            cur = c.execute("DELETE FROM jobs WHERE id IN (%s)" % q, tuple(ids))
            c.commit()
            return cur.rowcount
        finally:
            c.close()


def add_history(job, nbytes=0):
    with _LOCK:
        c = conn()
        try:
            c.execute(
                "INSERT INTO history(job_id,url,title,file,host,bytes,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (job.id, job.url, clean_title(job.title, job.url), clean_file(job.file),
                 host_of(job.url), int(nbytes or 0), time.time()),
            )
            c.commit()
        finally:
            c.close()


def search_history(q="", limit=200):
    sql = ("SELECT id,url,title,file,host,bytes,created_at FROM history ")
    args = []
    if q:
        sql += "WHERE title LIKE ? OR url LIKE ? OR host LIKE ? "
        like = "%" + q + "%"
        args = [like, like, like]
    sql += "ORDER BY id DESC LIMIT ?"
    args.append(int(limit))
    with _LOCK:
        c = conn()
        try:
            rows = [dict(r) for r in c.execute(sql, args).fetchall()]
        finally:
            c.close()
    for r in rows:
        # 出库洗一遍给界面看，库里原值不动（见 clean_title 上面那段注释）
        r["dirty"] = bool(garbage(r.get("title") or "") or garbage(r.get("file") or ""))
        r["title"] = clean_title(r.get("title"), r.get("url"))
        r["file"] = clean_file(r.get("file"))
        r["time"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created_at"] or 0))
        r["exists"] = bool(r.get("file")) and os.path.isfile(r["file"])
    return rows


def find_done(url):
    """这个链接是否已经成功下过（且文件还在）。"""
    with _LOCK:
        c = conn()
        try:
            r = c.execute(
                "SELECT file, title FROM history WHERE url=? AND file<>'' "
                "ORDER BY id DESC LIMIT 1", (url,),
            ).fetchone()
        finally:
            c.close()
    if not r:
        return None
    f = r["file"]
    if f and os.path.isfile(f):
        return {"file": f, "title": clean_title(r["title"], url)}
    return None


def is_known_file(path):
    """这个路径是否是 FreeDL 记录过的下载文件（历史或任务）。"""
    if not path:
        return False
    with _LOCK:
        c = conn()
        try:
            if c.execute("SELECT 1 FROM history WHERE file=? LIMIT 1", (path,)).fetchone():
                return True
            return bool(c.execute("SELECT 1 FROM jobs WHERE file=? LIMIT 1", (path,)).fetchone())
        finally:
            c.close()


# --------------------------------------------------------------------------- #
# 站点战绩
# --------------------------------------------------------------------------- #
def get_host(host):
    if not host:
        return None
    with _LOCK:
        c = conn()
        try:
            r = c.execute("SELECT * FROM hosts WHERE host=?", (host,)).fetchone()
        finally:
            c.close()
    return dict(r) if r else None


def record_host(host, threads, mbps):
    if not host or mbps <= 0:
        return
    with _LOCK:
        c = conn()
        try:
            r = c.execute("SELECT eff, updated_at, samples FROM hosts WHERE host=?", (host,)).fetchone()
            eff = mbps / max(1, int(threads))
            # 旧记录按 45 天半衰期降权，避免被某次网络好的瞬间锁死
            old_eff = float(r["eff"] or 0) if r else 0.0
            if r and r["updated_at"]:
                age = (time.time() - float(r["updated_at"])) / 86400.0
                old_eff *= 0.5 ** (age / 45.0)
            if not r or eff > old_eff:
                c.execute(
                    "INSERT INTO hosts(host,threads,peak,eff,samples,updated_at) "
                    "VALUES(?,?,?,?,COALESCE((SELECT samples+1 FROM hosts WHERE host=?),1),?) "
                    "ON CONFLICT(host) DO UPDATE SET threads=excluded.threads,"
                    "peak=excluded.peak, eff=excluded.eff, samples=excluded.samples,"
                    "updated_at=excluded.updated_at",
                    (host, int(threads), float(mbps), eff, host, time.time()),
                )
            else:
                c.execute("UPDATE hosts SET samples=samples+1, updated_at=? WHERE host=?",
                          (time.time(), host))
            c.commit()
        finally:
            c.close()


def stats_summary(limit=20):
    with _LOCK:
        c = conn()
        try:
            hosts = [dict(r) for r in c.execute(
                "SELECT host,threads,peak,eff,samples,updated_at FROM hosts "
                "ORDER BY peak DESC LIMIT ?", (limit,)).fetchall()]
            total = c.execute("SELECT COUNT(*) n, COALESCE(SUM(bytes),0) b FROM history").fetchone()
            today = c.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(bytes),0) b FROM history WHERE created_at>=?",
                (time.time() - 86400,)).fetchone()
        finally:
            c.close()
    return {
        "hosts": hosts,
        "total_count": total["n"], "total_bytes": total["b"],
        "day_count": today["n"], "day_bytes": today["b"],
    }
