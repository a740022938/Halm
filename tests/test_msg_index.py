"""跨会话正文索引（#60）：`data/index/msg.db`（SQLite FTS5）。

要验的是「旁挂」这件事本身成立，全都不起壳、不联网：

1. **能搜到中文正文**：FTS5 默认把一串汉字当一个词，「压缩图片体积」查不到
   「压缩一下体积」——影子文本切成二字之后必须能对上（这是这一版的核心手艺）；
2. **增量**：transcript 变了才重灌，没变的会话第二次全部跳过；
3. **可抛**：删掉库能重建；库坏了当没有（搜索回空，不抛异常）；
4. **坏文件不中断**：一条会话的 jsonl 里混了坏行，其余行照样进索引；
5. **删会话要跟着删**：索引里留着会搜出一条点进去是空壳；
6. **接口接上**：store.search_body 会标 body=True 并带标题与片段；
   手机端 `/api/sessions/search` 存在、前端标「正文匹配」。
"""
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


tmp = Path(tempfile.mkdtemp(prefix="msgidx-"))
real_data = config.DATA_DIR
config.DATA_DIR = tmp                       # 索引与会话都落到临时目录
sessions = tmp / "sessions"

from core.index import msg as msgidx  # noqa: E402
from core.infra import store  # noqa: E402


def make_session(sid, msgs, title=""):
    d = sessions / sid
    d.mkdir(parents=True, exist_ok=True)
    lines = []
    for i, (role, text) in enumerate(msgs):
        lines.append(json.dumps({"t": 1000 + i, "type": "msg", "role": role,
                                 "content": text}, ensure_ascii=False))
    (d / "transcript.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (d / "state.json").write_text(json.dumps(
        {"id": sid, "title": title or sid, "created": 1000, "updated": 2000,
         "count": len(msgs), "format": "dir"}, ensure_ascii=False), encoding="utf-8")


try:
    print("— 1. 本机 FTS5 可用性 —")
    check("这块 sqlite 编了 FTS5", msgidx.available() is True)

    make_session("s1", [("user", "帮我把压缩图片体积的脚本找出来"),
                        ("assistant", "在 tools/media 里，convert_media 就是干这个的")],
                 title="压缩图片")
    make_session("s2", [("user", "今天天气不错"),
                        ("assistant", "要不要出去走走")], title="闲聊")
    make_session("s3", [("user", "pytest 里怎么只跑一个用例")], title="测试笔记")

    print("— 2. 灌库与中文二字检索 —")
    st = msgidx.sync()
    check("三条会话都灌进去了", st["indexed"] == 3, st)
    check("索引里有消息行", msgidx.stats()["msgs"] >= 5, msgidx.stats())

    hits = msgidx.search("压缩一下体积")
    check("换个说法也能搜到（二字切片起作用）",
          any(h["sid"] == "s1" for h in hits), [(h["sid"], h["snippet"][:20]) for h in hits])
    check("片段里带命中词附近的内容",
          any("压缩" in h["snippet"] for h in hits), [h["snippet"] for h in hits][:2])

    hits_en = msgidx.search("pytest")
    check("英文词照原样精确命中", any(h["sid"] == "s3" for h in hits_en),
          [h["sid"] for h in hits_en])
    check("搜不到就说没搜到（不硬凑）", msgidx.search("量子力学") == [])

    print("— 3. 增量：只看变过的 —")
    st2 = msgidx.sync()
    check("没变过的一条都没重灌", st2["indexed"] == 0 and st2["skipped"] == 3, st2)
    with open(sessions / "s2" / "transcript.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": 3000, "type": "msg", "role": "user",
                            "content": "顺带问一句：图片压缩率怎么调"}, ensure_ascii=False) + "\n")
    # 有些文件系统 mtime 精度只有秒，人为把 mtime 推后一点，免得「同一秒」被当成没变
    import os
    p = sessions / "s2" / "transcript.jsonl"
    os.utime(p, (time.time() + 2, time.time() + 2))
    st3 = msgidx.sync()
    check("变过的那条被重灌、其余跳过",
          st3["indexed"] == 1 and st3["skipped"] == 2, st3)
    check("新加的话立刻能搜到",
          any(h["sid"] == "s2" for h in msgidx.search("压缩率")),
          [(h["sid"], h["snippet"][:16]) for h in msgidx.search("压缩率")])

    print("— 4. 坏行不中断 —")
    d = sessions / "s4"
    d.mkdir(parents=True, exist_ok=True)
    (d / "transcript.jsonl").write_text(
        '{"type":"msg","role":"user","content":"好行一：索引可以重建"}\n'
        '这不是 json\n'
        '{"type":"msg","role":"assistant","content":"好行二：坏行跳过不中断"}\n',
        encoding="utf-8")
    (d / "state.json").write_text(json.dumps({"id": "s4", "title": "坏行样本"}),
                                  encoding="utf-8")
    msgidx.sync()
    check("坏行跳过、好行照进", any(h["sid"] == "s4" for h in msgidx.search("重建")),
          [(h["sid"], h["snippet"][:16]) for h in msgidx.search("重建")])

    print("— 5. 可抛：删库能重建 —")
    db = msgidx.db_path()
    before = msgidx.stats()["msgs"]
    r = msgidx.rebuild()
    check("删库重建后消息条数对得上", msgidx.stats()["msgs"] >= before, (before, r))
    check("重建后照样搜得到", any(h["sid"] == "s1" for h in msgidx.search("压缩图片体积")))

    # 库文件被写坏：搜索回空，不抛
    db.write_bytes(b"not a sqlite file at all")
    try:
        bad_hits = msgidx.search("压缩")
        crashed = False
        why = ""
    except Exception as e:                 # noqa: BLE001
        crashed = True
        why = f"{type(e).__name__}: {e}"
        bad_hits = []
    check("库坏了：搜索回空而不是抛异常", not crashed and bad_hits == [], why)
    msgidx.rebuild()

    print("— 6. 删会话要跟着删 —")
    shutil.rmtree(sessions / "s2")
    msgidx.sync()
    check("会话删了，索引里也不再有它",
          msgidx.search("压缩率") == [], msgidx.search("压缩率"))

    print("— 7. 接上 store 与手机端 —")
    rows = store.search_body("压缩图片体积")
    check("store.search_body 回得出来", bool(rows), rows)
    check("行的形状带 id/title/snippet 并标 body",
          bool(rows) and all(k in rows[0] for k in ("id", "title", "snippet")) and rows[0]["body"])

    server_src = (ROOT / "core" / "phone" / "server.py").read_text(encoding="utf-8")
    check("手机服务端有 /api/sessions/search", '"/api/sessions/search"' in server_src)
    check("响应带 index 字段（不可用时要照实说）", '"index": on' in server_src)
    js = (ROOT / "core" / "phone" / "static" / "v2" / "js" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "core" / "phone" / "static" / "v2" / "css" / "app.css").read_text(encoding="utf-8")
    check("手机前端问这个接口", '"/api/sessions/search?q="' in js)
    check("命中标「正文匹配」", "正文匹配" in js and ".srow-tag" in css)
    check("搜不到时明说没搜到", "没搜到：标题和正文都没有" in js)
    check("索引没开起来时照实说", "只能搜标题" in js)

    # 起手机服务时会先在后台摸一遍索引，别让第一个进手机的人等全量灌
    check("起手机服务时后台预灌索引", "_warm_index" in server_src
          and "msg-index-warm" in server_src)
    msgidx.rebuild()
    from core.phone.server import PhoneServer
    PhoneServer._warm_index()          # 静态方法，不用真起 HTTP
    check("预灌之后再搜，不用等第一次 sync",
          bool(msgidx.search("压缩", sync_first=False)),
          msgidx.search("压缩", sync_first=False))
finally:
    config.DATA_DIR = real_data
    shutil.rmtree(tmp, ignore_errors=True)

print()
if all(checks):
    print(f"正文索引测试：{len(checks)} 通过 / 0 失败")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
