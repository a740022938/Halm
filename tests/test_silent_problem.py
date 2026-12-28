"""静默失败出声器 测试：`logging.problem()` 本身，以及真修过的那几处兜底。

为什么要有它：`except: pass` 的问题不是「错了」，是**事后无从查起**（#218：
`stop()` 静默 False，界面写「已停」而进程还活着，日志里一个字都没有）。
这批改动把兜底路径统一改成「调用方照旧降级 + `problem()` 留一行」，
测试钉两件事：

1. 出声器本身可靠——写日志、进环形、压成单行、不因日志写不成而反抛；
2. 每处修过的地方**真的会出声**，而且返回值还跟以前一样（降级语义不能变）。

最后一条比第一条重要：只测「problem 能写日志」等于没测这批改动。
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 先改道再导：jobs / pending 这些模块在 import 时就把路径定死了
_TMP = Path(tempfile.mkdtemp(prefix="silenttest-"))
os.environ["AGENT_LOG_DIR"] = str(_TMP)

from core import attach, execproc, jobs
from core.infra import config, journal, logging as logmod
from core import mcp, memory, pending, searxng  # noqa: E402

ok = 0
bad = 0


def chk(name, cond, extra=""):
    global ok, bad
    if cond:
        ok += 1
        print("  ok ", name)
    else:
        bad += 1
        print("  FAIL", name, extra)


def last_where() -> str:
    items = logmod.recent_problems(1)
    return items[-1]["where"] if items else ""


def today_log() -> str:
    p = logmod.log_dir() / f"agent-{__import__('time').strftime('%Y%m%d')}.log"
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


class BoomPath(type(Path("."))):
    """所有会碰磁盘的方法都抛 OSError 的假路径——用来逼出兜底分支。"""

    def stat(self, **kw):
        raise OSError("boom-stat")

    def is_file(self):
        raise OSError("boom-is_file")

    def unlink(self, **kw):
        raise OSError("boom-unlink")


print("— problem()：留痕、压行、不反抛 —")
logmod.clear_problems()
logmod.problem("t.where", RuntimeError("坏了"))
items = logmod.recent_problems(1)
chk("进了内存环形", items and items[-1]["where"] == "t.where", items)
chk("细节带异常类型", items and "RuntimeError: 坏了" == items[-1]["detail"], items)
chk("日志里有一行 [problem]", "[problem] t.where —— RuntimeError: 坏了" in today_log())

logmod.clear_problems()
logmod.problem("t.str", "直接给一句话")
chk("也能直接传字符串", last_where() == "t.str"
    and logmod.recent_problems(1)[-1]["detail"] == "直接给一句话")

logmod.clear_problems()
logmod.problem("t.multiline", ValueError("第一行\n第二行\t第三行"))
d = logmod.recent_problems(1)[-1]["detail"]
chk("压成单行（日志要能 grep）", "\n" not in d and "\t" not in d, repr(d))
chk("单行后内容还在", "第一行" in d and "第三行" in d, repr(d))

logmod.clear_problems()
logmod.problem("t.long", "x" * 900)
chk("超长截到 300", len(logmod.recent_problems(1)[-1]["detail"]) == 300)

logmod.clear_problems()
for i in range(60):
    logmod.problem(f"t.many{i}", "x")
chk("环形只留最近 50", len(logmod.recent_problems(99)) == 50)
chk("留的是最新的那批", last_where() == "t.many59", last_where())
logmod.clear_problems()
chk("clear 之后是空的", logmod.recent_problems() == [])

saved_log = logmod.log
logmod.log = lambda msg: (_ for _ in ()).throw(OSError("盘满了"))
try:
    raised = False
    try:
        logmod.problem("t.nowrite", "写不进去也不能再抛")
    except Exception:                                    # noqa: BLE001
        raised = True
    chk("日志写不成也不反抛", not raised)
    chk("内存里照样留了一条", last_where() == "t.nowrite", last_where())
finally:
    logmod.log = saved_log

print("— 修过的地方：降级照旧 + 出声 —")
logmod.clear_problems()
saved_write = pending._write
saved_read = pending._read
pending._write = lambda items: (_ for _ in ()).throw(OSError("盘满了"))
try:
    chk("pending.add 还是返回 0", pending.add(["一条候选"]) == 0)
    chk("pending.add 出声", last_where() == "core.pending.add", last_where())
    logmod.clear_problems()
    pending._read = lambda: [{"date": "", "sid": "", "text": "很长的一条候选内容在这里"}]
    chk("pending.consume 还是返回 0",
        pending.consume("很长的一条候选内容在这里") == 0)
    chk("pending.consume 出声", last_where() == "core.pending.consume", last_where())
finally:
    pending._write = saved_write
    pending._read = saved_read

logmod.clear_problems()
saved_backup = memory.BACKUP_DIR
blocker = _TMP / "not-a-dir.txt"
blocker.write_text("x", encoding="utf-8")
memory.BACKUP_DIR = blocker / "sub"          # 父是文件 → mkdir 抛 NotADirectoryError
try:
    chk("memory._backup 还是返回空串", memory._backup() == "")
    chk("memory._backup 出声", last_where() == "core.memory._backup", last_where())
finally:
    memory.BACKUP_DIR = saved_backup

logmod.clear_problems()
saved_jobs_file = jobs.FILE
broken = _TMP / "jobs-broken.json"
broken.write_text("{这不是 json", encoding="utf-8")
jobs.FILE = broken
try:
    chk("jobs.load 坏文件还是返回空表", jobs.load() == [])
    chk("jobs.load 出声", last_where() == "core.jobs.load", last_where())
finally:
    jobs.FILE = saved_jobs_file

logmod.clear_problems()
saved_pending_file = jobs.PENDING_FILE
jobs.PENDING_FILE = blocker / "pending.json"
try:
    jobs.push_pending("run", "标题", "正文")      # 不抛就是降级对
    chk("jobs.push_pending 降级不抛", True)
    chk("jobs.push_pending 出声", last_where() == "core.jobs.push_pending", last_where())
finally:
    jobs.PENDING_FILE = saved_pending_file

logmod.clear_problems()
bad_cfg = _TMP / "cfg-broken.json"
bad_cfg.write_text("{坏", encoding="utf-8")
chk("config._read 坏文件还是返回空 dict", config._read(bad_cfg) == {})
chk("config._read 出声（带文件名）", last_where() == "core.infra.config._read[cfg-broken.json]",
    last_where())
logmod.clear_problems()
chk("config._read 文件不存在时返回空", config._read(_TMP / "nope.json") == {})
chk("文件不存在不算故障（不刷屏）", logmod.recent_problems() == [],
    logmod.recent_problems())

logmod.clear_problems()
saved_sub = execproc.subprocess
try:
    class _FakeSub:
        SubprocessError = execproc.subprocess.SubprocessError

        @staticmethod
        def run(*a, **kw):
            raise OSError("taskkill 叫不动")
    execproc.subprocess = _FakeSub
    chk("kill_tree 还是返回 False", execproc.kill_tree(4321) is False)
    chk("kill_tree 出声（带 pid）", last_where() == "core.execproc.kill_tree", last_where())
    chk("kill_tree 记下是哪个 pid", "pid=4321" in logmod.recent_problems(1)[-1]["detail"],
        logmod.recent_problems(1))
finally:
    execproc.subprocess = saved_sub

logmod.clear_problems()
saved_procs = searxng._py_procs
searxng._py_procs = lambda: (_ for _ in ()).throw(RuntimeError("wmic/CIM 都不答"))
try:
    chk("searxng.stop 还是返回 False", searxng.stop({}) is False)
    chk("searxng.stop 出声（#218 就是这样丢的）", last_where() == "core.searxng.stop",
        last_where())
finally:
    searxng._py_procs = saved_procs

logmod.clear_problems()
saved_path_of = attach.path_of
attach.path_of = lambda _id: BoomPath("x")
try:
    chk("attach.size_of 还是返回 0", attach.size_of("abcdef0123456789") == 0)
    chk("attach.size_of 出声", last_where().startswith("core.attach.size_of["), last_where())
finally:
    attach.path_of = saved_path_of

logmod.clear_problems()
saved_save = attach.save_bytes
attach.save_bytes = lambda data, ext: (_ for _ in ()).throw(OSError("附件库满了"))
try:
    chk("mcp._save_image 还是返回空串", mcp._save_image(
        {"data": "aGVsbG8=" * 20, "mimeType": "image/png"}) == "")
    chk("mcp._save_image 出声", last_where() == "core.mcp._save_image", last_where())
finally:
    attach.save_bytes = saved_save

logmod.clear_problems()
chk("小图/空图仍然静默当没有（不是故障）",
    mcp._save_image({"data": "", "mimeType": "image/png"}) == ""
    and logmod.recent_problems() == [], logmod.recent_problems())

logmod.clear_problems()
saved_jpath = journal._path
journal._path = lambda sid: BoomPath(f"{sid}.json")
try:
    journal.clear("s1")                       # 不抛就是对的
    chk("journal.clear 降级不抛", True)
    chk("journal.clear 出声", last_where() == "core.infra.journal.clear", last_where())
finally:
    journal._path = saved_jpath

print()
print(f"静默失败出声器测试 {ok}/{ok + bad}" + ("" if not bad else f"，失败 {bad}"))
shutil.rmtree(_TMP, ignore_errors=True)
sys.exit(0 if not bad else 1)
