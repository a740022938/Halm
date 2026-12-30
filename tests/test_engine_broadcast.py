"""装完引擎，别的页要自己变（S7m-2c-13q）。

**为什么专门验这一条。** 打包版真机验的时候撞见了：引擎中心里 sd-server 从「未安装」
点「安装」→ 下 985 MB → 自动切版 → 起得来、图也出来了，可**先开着的出图页仍写着
「还没装引擎包」**、开始按钮还是灰的——那一页是在装之前建的，装完没人通知它。
用户的口径是「装了 exe 就傻瓜式操作」，那么「装完得关掉重开才看见」就是硬伤。

于是装完 / 卸完 / 切版在总线上喊一声 `engine.changed`，出图页与出视频页订阅它重算
自己的状态。这里守住四件事：

    1. 两端用的是同一个事件名（发的人在自己文件里写一遍、收的人在两页里各写一遍，
       这种字符串最容易改一处漏两处）；
    2. 真总线：发出去订阅者收得到，退订之后就收不到；
    3. 页面只认 `engine.changed`——同一频道上还跑着对话流，全重算等于给每轮对话
       加一次模型目录扫描；
    4. 关窗退订（否则关掉的页还挂在总线上，界面一重建就是一根死线）。

跑法：& .\\venv\\Scripts\\python.exe -X utf8 tests\\test_engine_broadcast.py
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])

import core.runtime as runtime                                   # noqa: E402
from core import imagegen as ig                                  # noqa: E402
from core import videogen as vg                                  # noqa: E402
from core.runtime.bus import Bus                                 # noqa: E402
from ui.dialogs import engine_center as ec_mod                   # noqa: E402
from ui.views import imagegen as ig_ui                           # noqa: E402
from ui.views import videogen as vg_ui                           # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


# 页面构造时会读真实状态（扫模型目录、探端口）：测试里换成固定答案，
# 这一支验的是「谁在听、听到之后做什么」，不是状态怎么算出来的。
ig.status = lambda: {"ok": True, "engine": "sd-server", "port": 8188, "running": False,
                     "busy": False, "why": "", "kind": "", "stray": False}
vg.status = lambda: {"ok": True, "engine": "sd-server", "port": 8188, "running": False,
                     "busy": False, "why": "", "kind": "", "flavor": "image"}

# ---- 1. 事件名两端一致 ----
print("— 事件名 —")
chk("引擎中心发的是 engine.changed", ec_mod.ENGINE_EVENT == "engine.changed",
    ec_mod.ENGINE_EVENT)
chk("出图页收的是同一个串", ig_ui.ENGINE_EVENT == ec_mod.ENGINE_EVENT, ig_ui.ENGINE_EVENT)
chk("出视频页收的是同一个串", vg_ui.ENGINE_EVENT == ec_mod.ENGINE_EVENT, vg_ui.ENGINE_EVENT)

# ---- 2. 真总线：订了收得到、退了收不到 ----
print("— 总线本身 —")
bus = Bus()
got = []
tok = bus.subscribe(lambda ev: got.append(ev))
bus.publish({"type": ec_mod.ENGINE_EVENT, "name": "sd-server", "what": "install"})
chk("发一条 engine.changed，订阅者收到了", len(got) == 1, str(len(got)))
chk("带上了 name 与 what", got and got[0].get("name") == "sd-server"
    and got[0].get("what") == "install", str(got[0] if got else ""))
bus.unsubscribe(tok)
bus.publish({"type": ec_mod.ENGINE_EVENT, "name": "sd-server", "what": "uninstall"})
chk("退订之后不再收到", len(got) == 1, str(len(got)))

# ---- 3. 页面收到就重算；别的事件不重算 ----
print("— 出图页 —")
runtime.BUS.clear()
page = ig_ui.ImageGenPage()
hits = []
page.refresh = lambda: hits.append(1)          # 只看「有没有被叫到」，真刷新走别的测试
chk("页面订阅上了总线", getattr(page, "_bus_tok", 0) > 0, str(getattr(page, "_bus_tok", 0)))
runtime.BUS.publish({"type": ec_mod.ENGINE_EVENT, "name": "sd-server", "what": "install"})
chk("收到 engine.changed → 重算一次", len(hits) == 1, str(len(hits)))
runtime.BUS.publish({"type": "turn.delta", "sid": "s1", "text": "…"})
chk("对话流那些事件不触发重算", len(hits) == 1, str(len(hits)))
page.close()
runtime.BUS.publish({"type": ec_mod.ENGINE_EVENT, "name": "sd-server", "what": "uninstall"})
chk("关窗退订了就收不到（不留死线）", len(hits) == 1, str(len(hits)))
chk("总线上没剩订阅", runtime.BUS.subscribers() == 0, str(runtime.BUS.subscribers()))

print("— 出视频页 —")
vpage = vg_ui.VideoGenPage()
vhits = []
vpage.refresh = lambda: vhits.append(1)
runtime.BUS.publish({"type": ec_mod.ENGINE_EVENT, "name": "sd-server", "what": "install"})
chk("收到 engine.changed → 重算一次", len(vhits) == 1, str(len(vhits)))
runtime.BUS.publish({"type": "turn.done", "sid": "s1"})
chk("别的类型不触发", len(vhits) == 1, str(len(vhits)))
vpage.close()
chk("关窗后总线上没剩订阅", runtime.BUS.subscribers() == 0, str(runtime.BUS.subscribers()))

# ---- 4. 引擎中心：装完 / 卸完真的喊了，喊失败也不带崩 ----
print("— 引擎中心那边怎么喊 —")
seen = []
tok2 = runtime.BUS.subscribe(lambda ev: seen.append(ev))
ec_mod._notify_changed("sd-server", "install")
chk("_notify_changed 广播出一条", len(seen) == 1 and seen[0].get("type") == ec_mod.ENGINE_EVENT,
    str(seen))
chk("广播里带 name/what", seen and seen[0].get("name") == "sd-server"
    and seen[0].get("what") == "install", str(seen[0] if seen else ""))
runtime.BUS.unsubscribe(tok2)

src_after = __import__("inspect").getsource(ec_mod.EngineCenter._on_after_install)
chk("装完那一支喊了一声", "_notify_changed(" in src_after)
src_un = __import__("inspect").getsource(ec_mod.EngineCenter._on_uninstalled)
chk("卸完那一支喊了一声", "_notify_changed(" in src_un)
src_chk = __import__("inspect").getsource(ec_mod.EngineCenter._install)
chk("开装时说的是「装完自动切过去」（别再说不会切）",
    "自动切过去" in src_chk and "不会自动切" not in src_chk)

# 总线没装配 / 一喊就炸：安装结果不许被它带崩
class _Boom:
    def publish(self, ev):
        raise RuntimeError("总线炸了")


_keep = runtime.BUS
runtime.BUS = _Boom()
try:
    ec_mod._notify_changed("sd-server", "install")
    quiet = True
except Exception as e:                              # noqa: BLE001
    quiet = False
    print("       ", e)
finally:
    runtime.BUS = _keep
chk("广播炸了也不抛（装好的结果不会变成失败）", quiet)
runtime.BUS.clear()

fails = checks.count(False)
print(f"\n{len(checks) - fails}/{len(checks)} 通过")
sys.exit(1 if fails else 0)
