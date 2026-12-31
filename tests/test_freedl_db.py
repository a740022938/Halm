# -*- coding: utf-8 -*-
"""FreeDL 历史里的旧乱码（#28）：洗得掉噪声，改不动原值。

背景（别删）：2026-12 之前的版本把 yt-dlp 输出硬按 UTF-8 解，而它在 GBK 控制台
吐的是 GBK 字节——一个汉字碎成两个 U+FFFD，存进 history.title / file。
**不可逆**，所以这里的口径只有两条：
  1. 入库前洗：新记录不许再带 U+FFFD；
  2. 出库时洗给界面看：但库里那条原始串必须原封不动（将来好追溯）。
外加一条底线：不含 U+FFFD 的正常标题，一个字符都不许动。

跑法：venv\\Scripts\\python.exe -X utf8 tests\\test_freedl_db.py
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "mcp" / "freedl" / "app"
sys.path.insert(0, str(APP))

import db                                                      # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


# 真实库里那条 id=67 的原样（49 个 U+FFFD），别再拿别的凑
BAD_TITLE = ("\ufffd\ufffd\ufffd\ufffd\ufffd\u037c\u01ac\u0123\ufffd\u0363\ufffd5 "
             "\ufffd\uefea\u0534\u053d\ufffd\ufffd\ufffd\u68ec\ufffd\ufffd\ufffd")
BAD_FILE = ("D:\\agent-shell\\work\\yt_shell\\\ufffd\ufffd\ufffd\ufffd\ufffd5 "
            "\ufffd\ufffd\ufffd\ufffd\ufffd\ufffd\ufffd\ufffd\ufffd\ufffd.mp4")
GOOD_TITLE = "正版 windows10系统安装教程、官网原版下载、无需秘钥"
GOOD_FILE = "C:\\Users\\卷王\\Downloads\\FreeDL\\ubuntu-26.04.1-desktop-amd64.iso"

print("— 判据 —")
ok(db.garbage(BAD_TITLE), "含 U+FFFD 的串被判为丢字")
ok(not db.garbage(GOOD_TITLE), "正常中文标题不算丢字")
ok(not db.garbage(""), "空串不算丢字")
ok(not db.garbage("Hello — Ünïcode / ΟΔΥΣΣΕΙΑ"), "纯正的拉丁/希腊字母不算丢字（没 FFFD 就不动）")

print()
print("— 剥噪声 —")
ok(db.scrub(GOOD_TITLE) == GOOD_TITLE, "正常标题原样返回，一个字符不动")
ok(db.scrub(GOOD_FILE) == GOOD_FILE, "正常路径原样返回")
s = db.scrub(BAD_FILE, keep_ext=True)
ok("\ufffd" not in s, "路径里的替换符全没了")
ok(s.endswith(".mp4"), "扩展名留住了（还能看出这是视频）")
ok("yt_shell" in s, "路径里没坏的那段还在")
ok(db.scrub("普通标题\ufffd尾巴") == "普通标题 尾巴", "只坏一小段时，前后能读的部分都留着")
ok(db.scrub("\ufffd\ufffd\ufffd MV\ufffd\ufffdNever Gonna Give You Up")
   == "MV Never Gonna Give You Up", "剥完不留首尾空白（历史页上一颗空格很扎眼）")

print()
print("— 洗标题：救不回来用链接顶 —")
ok(db.clean_title(GOOD_TITLE, "https://x/y") == GOOD_TITLE, "正常标题不被链接顶掉")
ok(db.clean_title(BAD_TITLE, "https://youtu.be/5hf04rCNOO0") == "https://youtu.be/5hf04rCNOO0",
   "整条烂完 → 用链接顶（链接一定还在、一定点得动）")
mid = db.clean_title("深度\ufffd\ufffd学习入门", "https://x/y")
ok(mid == "深度 学习入门", f"半烂的救回可读部分：{mid!r}")

print()
print("— 真库进出（临时库，不碰用户数据）—")
work = Path(tempfile.mkdtemp(prefix="freedl-db-"))
db.base = lambda: str(work)                                      # 脱离真实数据目录
db.init()


def job(**kw):
    base = dict(id="j1", url="https://www.bilibili.com/video/BV1GJ411x7h7",
                title=GOOD_TITLE, status="done", opts={}, threads=8,
                percent=100.0, file=GOOD_FILE, created=0.0, finished=0.0, error="")
    base.update(kw)
    return types.SimpleNamespace(**base)


db.upsert_job(job(id="j-clean"))
db.add_history(job(id="j-clean"), nbytes=123)
db.upsert_job(job(id="j-bad", title=BAD_TITLE, file=BAD_FILE))
db.add_history(job(id="j-bad", title=BAD_TITLE, file=BAD_FILE), nbytes=456)

with sqlite3.connect(str(work / "freedl.db")) as c:
    c.row_factory = sqlite3.Row
    clean = c.execute("SELECT * FROM history WHERE job_id='j-clean'").fetchone()
    bad = c.execute("SELECT * FROM history WHERE job_id='j-bad'").fetchone()

ok(clean["title"] == GOOD_TITLE, "正常记录入库后一字不差")
ok(clean["file"] == GOOD_FILE, "正常路径入库后一字不差")
ok(bad["title"] == "https://www.bilibili.com/video/BV1GJ411x7h7",
   "坏标题入库前已被洗成链接（脏的不许进库）")
ok("\ufffd" not in (bad["file"] or ""), "坏路径入库前也洗过了")

with sqlite3.connect(str(work / "freedl.db")) as c:
    cid = c.execute("SELECT id FROM history WHERE job_id='j-clean'").fetchone()[0]
    bid = c.execute("SELECT id FROM history WHERE job_id='j-bad'").fetchone()[0]

rows = {r["id"]: r for r in db.search_history()}
ok(rows[cid]["title"] == GOOD_TITLE, "出库：正常记录照旧")
ok(rows[cid]["dirty"] is False, "出库：正常记录不标脏")
ok(rows[bid]["dirty"] is False,
   "出库：新记录脏值在入库前就洗净了，出库没什么可标的")
ok(rows[bid]["exists"] is False, "出库：洗过的路径不会假装文件还在")

# 库里还留着一条**历史**行（模拟老版本直接写进去的），确认出库洗、入库不动
with sqlite3.connect(str(work / "freedl.db")) as c:
    c.execute("INSERT INTO history(job_id,url,title,file,host,bytes,created_at) "
              "VALUES(NULL,?,?,?,?,0,?)",
              ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", BAD_TITLE,
               "C:\\Users\\\ufffd\ufffd\ufffd\ufffd\\Desktop\\Rick Astley.mp4",
               "youtube.com", 0.0))
    c.commit()
raw_before = c.execute("SELECT title FROM history WHERE job_id IS NULL").fetchone()[0]

got = [r for r in db.search_history()
       if r["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"][0]
ok(got["title"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
   "老记录出库时洗成链接给界面看")
ok(got["dirty"] is True, "老记录标了脏（界面可以提示「这条标题是旧版本弄坏的」）")
ok("\ufffd" not in (got["file"] or ""), "老记录路径出库时也洗了")
with sqlite3.connect(str(work / "freedl.db")) as c:
    raw_after = c.execute("SELECT title FROM history WHERE job_id IS NULL").fetchone()[0]
ok(raw_after == raw_before, "库里那条原值一个字节都没动（将来好追溯）")

p = db.pending_jobs()
db.upsert_job(job(id="j-q", title=BAD_TITLE, status="queued"))
pend = {r["id"]: r for r in db.pending_jobs()}
ok(pend["j-q"]["title"] == "https://www.bilibili.com/video/BV1GJ411x7h7",
   "恢复队列里的标题也是洗过的（不给界面塞方框）")

print()
print(f"FreeDL 历史乱码 {PASS}/{PASS + FAIL}" + ("" if not FAIL else f"（{FAIL} 条没过）"))
sys.exit(0 if not FAIL else 1)
