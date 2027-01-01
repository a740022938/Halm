"""静默失败审计 护栏测试：清单不许变多，高风险的必须是 0。

为什么把审计做成回归里的一条「预算」：261 处静默不可能一次修完，但**数量本身
就是趋势**——今天 240、下周 300，说明新代码在继续往兜底里塞 `pass`。
所以钉两条线：

1. **高风险必须为 0**。高风险的口径是「函数名就在承诺办成某事（save/stop/kill/
   upload…）却静默返回空」。#218 那种「界面写已停、进程还活着」正是这一类。
2. **总数不许超过基线**。修一处就往下调一次基线（`MID_BASELINE`）；要往上调，
   等于在提交一条「我明知这里静默但不管」，得在封板记录里写清理由。

另外验一下审计器自己的两件小事：`silent-ok` 标记真能免检，且标记必须带理由。
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.ops.audit_silent import EXEMPT_DIRS, V, active, scan  # noqa: E402

# 基线：2026-12-27 静默失败审计这一轮修完之后实测值。只能往下调。
# 2027-01-01 上调一次（+9 / +9）：本轮 #39~#54 新增 6 个文件（`update.py`、`tls.py`、
# `engine/reap.py`、`engine/diskeval.py`、`ui/dialogs/update_page.py` 等），新代码里的
# 兜底分支（网络不通、盘不在、进程已退、PID 复用）本来就该 return 一个「没办成」而不是抛，
# 逐条复核过：高风险 0 处（`update.install` 那处已改成 `logging.problem()` 出声）。
HIGH_BASELINE = 0
MID_BASELINE = 73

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


hits = scan()
todo = active(hits)
high = [h for h in todo if h["risk"] == "high"]
mid = [h for h in todo if h["risk"] == "mid"]
low = [h for h in todo if h["risk"] == "low"]

print(f"— 全仓现状：{len(todo)} 处待看（高 {len(high)} / 中 {len(mid)} / 低 {len(low)}）"
      f"，另 {len(hits) - len(todo)} 处已判定 —")

print("— 高风险必须清零 —")
for h in high:
    print(f"      高：{h['file']}:{h['line']} {h['func']}  {h['exc']}")
chk(f"高风险 {len(high)} 处 ≤ {HIGH_BASELINE}", len(high) <= HIGH_BASELINE,
    "有新的「承诺办成却静默」：要么用 logging.problem() 出声，要么标 silent-ok 并写理由")

print("— 总数只许降不许涨 —")
chk(f"待看 {len(todo)} 处 ≤ 基线 {HIGH_BASELINE + MID_BASELINE + 165}",
    len(todo) <= HIGH_BASELINE + MID_BASELINE + 165,
    "涨了说明新代码又往兜底里塞了静默 return/pass")
chk(f"中风险 {len(mid)} 处 ≤ 基线 {MID_BASELINE}", len(mid) <= MID_BASELINE,
    "修掉一处就把 MID_BASELINE 往下调，别留余量")

print("— 标记必须带理由 —")
marked = [h for h in hits if h["marked"]]
chk("确实有被标记的点（标记机制在生效）", len(marked) > 0, len(marked))
empty_reason = [f"{h['file']}:{h['line']}" for h in marked if not h["reason"].strip()]
chk("每处 silent-ok 都写了理由", not empty_reason, empty_reason)

print("— 免审目录不能变胖 —")
# 免审只给「搬进仓库的母本原样」这一种。目录一变胖，说明有人往后塞壳自己的代码，
# 那它的静默就该按壳的规矩逐处判定，不能躲在这张免死牌后面。
VENDOR = ROOT / "mcp" / "freedl" / "app"
VENDOR_PY = ["api.py", "db.py", "dlfile.py", "download.py", "hf.py",
            "job.py", "make_icon.py", "pan.py", "server.py"]
chk("免审目录只有 FreeDL 母本这一块", EXEMPT_DIRS == ["mcp/freedl/app"], EXEMPT_DIRS)
got_py = sorted(p.name for p in VENDOR.glob("*.py"))
chk(f"母本里还是那 {len(VENDOR_PY)} 个 py 文件", got_py == VENDOR_PY,
    [n for n in got_py if n not in VENDOR_PY])

print("— 审计器自检：临时文件上的判定 —")
tmp = Path(tempfile.mkdtemp(prefix="audittest-"))
try:
    sample = tmp / "sample.py"
    sample.write_text(
        'def stop_service():\n'
        '    try:\n'
        '        raise OSError("x")\n'
        '    except OSError:\n'
        '        return False\n'
        '\n'
        '\n'
        'def close_handle():\n'
        '    try:\n'
        '        raise OSError("x")\n'
        '    except OSError:          # silent-ok: 收尾失败没东西可做\n'
        '        pass\n'
        '\n'
        '\n'
        'def save_thing():\n'
        '    try:\n'
        '        raise OSError("x")\n'
        '    except OSError as e:\n'
        '        log_problem("save_thing", e)\n'
        '        return False\n',
        encoding="utf-8")
    v = V(sample)
    import ast
    v.visit(ast.parse(sample.read_text(encoding="utf-8")))
    got = {h["func"]: h for h in v.hits}
    chk("未标记的 stop_ 静默算高风险",
        "def stop_service" in got and got["def stop_service"]["risk"] == "high"
        and not got["def stop_service"]["marked"], got.get("def stop_service"))
    chk("带 silent-ok 的算已判定", "def close_handle" in got
        and got["def close_handle"]["marked"], got.get("def close_handle"))
    chk("出声的那处根本不算静默", "def save_thing" not in got, got.get("def save_thing"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
print(f"静默失败审计测试 {ok}/{ok + bad}" + ("" if not bad else f"，失败 {bad}"))
sys.exit(0 if not bad else 1)
