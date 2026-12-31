"""引擎中心「开页不扫盘」（S8-1 待修 #9）：来源总览这条也得吃 S7c-9 的缓存。

S8-1 性能复查量到的原样：`sources.collect()` 里那句 `describe_all(reg, mgr)` 不带
cache、不带 `scan=False`，于是走 `dir_size` 默认的真扫——3 个版本目录 49082 次
`nt.stat`、2521 ms；而 `_rebuild` 全仓 12 处调用（装完/切版/删版本/探活回来）。
引擎中心开页因此白等 2.5 s。这四组断言守的是：

    1. 老行为不变：不给 cache 时照旧真扫（既有调用不受影响）；
    2. 给 cache + `scan=False`：一次都不扫，没算过的回 0、界面显示「算着…」；
    3. 缓存命中：不扫也拿得到存下的数；
    4. 两个后台线程都有关得掉的开关（关页不必等满超时）。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_sources_cache.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication                     # noqa: E402

from core import tools                                         # noqa: E402
from core.infra import config                                  # noqa: E402
from core.infra import engine                                    # noqa: E402
from core.infra import sources as src                           # noqa: E402
from core.infra.engine import overview as ov                    # noqa: E402
from core.infra.engine.manager import EngineManager             # noqa: E402

CFG = config.load()
tools.configure(CFG)
tools.load_all()

app = QApplication([])

PASS = FAIL = 0


def ok(cond, what: str, detail=None) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}" + (f" — {detail}" if detail is not None else ""))


# 真 registry / manager（清单在盘上），但把 `dir_bytes` 换成计数用的假件：
# 既能量「扫没扫」，又不会为这条测试真去 walk 一遍引擎目录。
REAL_BYTES = ov.dir_bytes
COUNT = {"n": 0}


def _fake_bytes(path) -> int:
    COUNT["n"] += 1
    return 4242


ov.dir_bytes = _fake_bytes          # `dir_size` 里是模块全局查找，patch 得上

REG = engine.load(models=CFG.get("models_dir") or config.DEFAULTS["models_dir"])
MGR = EngineManager()

try:
    print("— 1. 不给 cache：老行为不变（照旧真扫）—")
    COUNT["n"] = 0
    got1 = src.collect(REG, MGR, CFG)
    ok(COUNT["n"] > 0, "确实扫了（既有调用不受影响）", f"dir_bytes 调用 {COUNT['n']} 次")
    ok(got1.get("engines"), "三台引擎都还在结果里", len(got1.get("engines") or []))

    print("— 2. 给 cache + scan=False：一次都不扫 —")
    COUNT["n"] = 0
    cache: dict = {}
    got2 = src.collect(REG, MGR, CFG, cache, False)
    ok(COUNT["n"] == 0, "dir_bytes 一次没被调", f"{COUNT['n']} 次")
    useds = [int(e.get("used") or 0) for e in got2.get("engines") or []]
    ok(all(u == 0 for u in useds), "没算过的先回 0（界面显示「算着…」）", useds)
    ok(any(e.get("installed") for e in got2.get("engines") or []),
       "「装没装」不受影响（统计不依赖大小）", "")

    print("— 3. 缓存命中：不扫也拿得到数 —")
    # 拿第一台真装了版本的路径，手工塞一条「签名对得上」的缓存
    target = None
    for e in got2.get("engines") or []:
        rows = e.get("versions") or []
        if rows:
            target = rows[0]
            break
    ok(target is not None, "至少有一台装了版本可作样本", "")
    if target:
        cache2 = {str(target["path"]): {"sig": ov.dir_sig(target["path"]), "size": 777}}
        COUNT["n"] = 0
        got3 = src.collect(REG, MGR, CFG, cache2, False)
        ok(COUNT["n"] == 0, "命中时也不扫", f"{COUNT['n']} 次")
        hit = []
        for e in got3.get("engines") or []:
            for r in e.get("versions") or []:
                if str(r["path"]) == str(target["path"]):
                    hit.append(int(r.get("size") or 0))
        ok(hit == [777], "用的是缓存里那个数（777）", hit)

    print("— 4. 两条后台线程都有关得掉的开关 —")
    from ui.dialogs.engine_center import _Probe, _CheckReleases      # noqa: E402

    got_ev: list = []
    p = _Probe([("a", "http://127.0.0.1:9/x")])
    p.done.connect(lambda d: got_ev.append(d))
    ok(hasattr(p, "stop"), "_Probe 有 stop")
    p.stop.set()
    p.run()                                    # 同线程直接跑：置了 stop 就该立刻返回
    ok(not got_ev, "置了 stop 就不再探、不发结果（关页不必等满 1 s/台）", got_ev)

    q = _CheckReleases([], MGR)
    got_q: list = []
    q.done.connect(lambda d: got_q.append(d))
    ok(hasattr(q, "stop"), "_CheckReleases 有 stop")
    q.stop.set()
    q.run()
    ok(not got_q, "置了 stop 就不再问上游（`latest` 是 10 s/台，不可中断）", got_q)

    print("— 5. 接线：开引擎中心这一下不扫盘 —")
    from ui.dialogs.engine_center import EngineCenter               # noqa: E402

    COUNT["n"] = 0
    with tempfile.TemporaryDirectory() as td:
        center = EngineCenter(CFG)
        center._cache_file = lambda: str(Path(td) / "dirsize.json")   # 别写真实缓存
        COUNT["n"] = 0
        center._rebuild()
        ok(COUNT["n"] == 0, "`_rebuild`（带缓存、不许扫）一次都没扫", f"{COUNT['n']} 次")
        COUNT["n"] = 0
        center._rebuild(scan=True)
        ok(COUNT["n"] > 0, "显式 `scan=True` 时仍会真扫（后台补算那一路还在）", f"{COUNT['n']} 次")
        center.shutdown()
        center.close()
finally:
    ov.dir_bytes = REAL_BYTES

print()
if FAIL:
    print(f"有失败（{FAIL} 个）")
    raise SystemExit(1)
print(f"全绿：{PASS} 项")
