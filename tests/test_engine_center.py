"""引擎中心（S7m-2c-3）：卡片、参数页、整页——只画不做事的那一层。

三组断言，都不碰进程、不碰网络：
    1. 三个小函数（`hms` / `model_arg` / `summary`）——卡片上那几行字怎么长出来的；
    2. `EngineCard`：没装的那台按钮是灰的、说「未安装」；装了的那台能把状态
       改写成「运行中／停止」；版本抽屉默认藏着，点一下展开、按钮改文案；
    3. `ParamsDialog`：控件按 `type` 长出来，「恢复默认」不动磁盘，`values()` 出来
       的值已经是规整过的；`EngineCenter` 一台引擎一张卡、四张指标卡、外部启动器
       那半段还在（`test_launchers.py` 依赖 `.bar`，这里顺带守住）。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_engine_center.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])

from core.infra.engine import params as pm                     # noqa: E402
from core.infra.engine.manager import EngineManager            # noqa: E402
from ui.dialogs.engine_center import EngineCenter              # noqa: E402
from ui.dialogs.engine_params import ParamsDialog              # noqa: E402
from ui.widgets.engine_card import EngineCard, hms, model_arg, summary  # noqa: E402
from ui.widgets.launch_bar import LauncherBar                  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


print("— 卡片上那几行字 —")
chk("hms 补零到小时", hms(0) == "00:00:00" and hms(3661) == "01:01:01", hms(3661))
chk("hms 吃脏值不炸", hms(None) == "00:00:00" and hms("x") == "00:00:00")
chk("认得出 -m 那个模型", model_arg(["-m", "D:\\m\\a.gguf", "--jinja"]) == "D:\\m\\a.gguf")
chk("sd 的 --diffusion-model 也认",
    model_arg(["--diffusion-model", "x.safetensors"]) == "x.safetensors")
chk("认不出给空串", model_arg(["--port", "1"]) == "")

PS = pm.parse([
    {"key": "ctx", "label": "上下文", "type": "int", "default": 32768},
    {"key": "flash", "label": "Flash Attn", "type": "bool", "default": True},
    {"key": "kv", "label": "KV 缓存", "type": "choice", "default": "f16",
     "options": [{"value": "f16", "label": "f16"}]},
    {"key": "extra", "label": "额外参数", "type": "args"},
])
chk("摘要用默认值", summary([p.brief() for p in PS]) == "上下文 32768 · Flash Attn · KV 缓存 f16",
    summary([p.brief() for p in PS]))
chk("摘要不吃 args 那格", "额外参数" not in summary([p.brief() for p in PS]))
chk("改过的值压住默认", "上下文 8192" in summary([p.brief() for p in PS], {"ctx": 8192}))
chk("bool 关掉就不写", "Flash" not in summary([p.brief() for p in PS], {"flash": False}))
many = pm.parse([{"key": f"k{i}", "label": f"项{i}", "type": "int", "default": i}
                 for i in range(6)])
chk("超过四项折成省略号", summary([p.brief() for p in many]).endswith("…"),
    summary([p.brief() for p in many]))
chk("一项都没有就说没开放", summary([]) == "没开放参数")

print("\n— 卡片：没装 / 装了 / 在跑 —")
tmp = Path(tempfile.mkdtemp(prefix="engcard-"))
mgr = EngineManager(root=tmp / "engines")

bare = {"name": "demo", "label": "演示引擎", "installed": False, "port": 9999,
        "url": "http://127.0.0.1:9999/v1", "binary": "demo.exe",
        "args": ["-m", "D:\\m\\a.gguf"], "params": [p.brief() for p in PS],
        "versions": [], "current": None, "used_text": "0 B"}
c1 = EngineCard(bare, ctl={})
chk("没装说「未安装」", c1.state.text() == "未安装", c1.state.text())
chk("没装那颗「启动」是按不动的", not c1.go.isEnabled())
chk("没装时副标说还没装", "还没装" in c1.sub.text(), c1.sub.text())
chk("没装时右上说往哪放", "engines/demo/" in c1.where.text(), c1.where.text())

ver = mgr.engine_dir("demo") / "b1-cuda-12.4"
ver.mkdir(parents=True)
(ver / "demo.exe").write_bytes(b"x")
mgr.activate("demo", "b1", "cuda-12.4", "demo.exe")
from core.infra.engine import overview as ov                   # noqa: E402
from core.infra.engine.registry import Registry               # noqa: E402

(tmp / "manifests").mkdir(parents=True, exist_ok=True)
(tmp / "manifests" / "demo.json").write_text(
    '{"name":"demo","label":"演示引擎","kind":"llm","exe":"%s","binary":"demo.exe",'
    '"args":["-m","D:\\\\m\\\\a.gguf"],"port":9999,"params":[{"key":"ctx","type":"int",'
    '"arg":"-c","default":32768}]}' % str(tmp / "nope" / "demo.exe").replace("\\", "\\\\"),
    encoding="utf-8")
reg = Registry(tmp / "manifests").load(root=tmp, models=tmp / "models")
full = ov.describe(reg.get("demo"), mgr)
c2 = EngineCard(full, ctl={})
chk("装了：启动按得动", c2.go.isEnabled() and c2.go.text() == "启动", c2.go.text())
chk("装了：副标报当前那版", "b1 · cuda-12.4" in c2.sub.text(), c2.sub.text())
chk("装了：右上报几版多大", "1 版" in c2.where.text(), c2.where.text())
chk("版本抽屉默认藏着", not c2.drawer.isVisible())
c2._toggle_drawer()
chk("点开抽屉，按钮改文案", c2.ver_btn.text() == "收起版本", c2.ver_btn.text())

c2.set_state("ok", "", "00:01:02")
chk("在跑：按钮变「停止」", c2.go.text() == "停止", c2.go.text())
chk("在跑：胶囊说运行中", c2.state.text() == "运行中", c2.state.text())
chk("在跑：灯是实心绿那一档", c2.dot.property("state") == "ok")
chk("在跑：计时显示在卡上", c2.uptime.text() == "00:01:02", c2.uptime.text())
c2.set_state("down")
chk("停了：计时清掉、按钮回「启动」",
    c2.uptime.text() == "" and c2.go.text() == "启动")

print("\n— 参数页 —")
page = ParamsDialog(full, reg.get("demo").manifest.params, {"ctx": 8192})
chk("标题带引擎名", page.windowTitle() == "调整参数 · 演示引擎", page.windowTitle())
chk("控件按 key 收好", list(page._fields) == ["ctx"])
chk("存下的值填进去了", page.values() == {"ctx": 8192}, page.values())
field = page._fields["ctx"][1]
field.setValue(4096)
chk("改了就跟着变", page.values() == {"ctx": 4096}, page.values())
page._reset()
chk("恢复默认不动磁盘也回默认", page.values() == {"ctx": 32768}, page.values())

blank = ParamsDialog({"name": "白板"}, (), {})
chk("没 params 的引擎也能开一页", blank.values() == {})

print("\n— 整页 —")
ec = EngineCenter({"models_dir": str(tmp / "models"), "launchers": []}, None,
                  on_switch=None, manager=mgr)
chk("两份清单都在页上", sorted(ec.cards) == ["llama-server", "sd-server"], sorted(ec.cards))
chk("每张卡都拿到了总览",
    all("installed" in c.brief and "params" in c.brief for c in ec.cards.values()))
chk("四张指标卡", len(ec.stat_cards) == 4, len(ec.stat_cards))
chk("指标卡第一张报在跑/已装", "/" in ec.stat_cards[0].num.text(),
    ec.stat_cards[0].num.text())
chk("外部启动器那半段还在", isinstance(ec.bar, LauncherBar))
chk("探活只探装上的那几台", isinstance(ec._urls, dict))
ec.shutdown()
chk("shutdown 之后 timer 停了", not ec._timer.isActive() and not ec._tick.isActive())
ec.close()

print()
if not all(checks):
    print(f"有失败（{checks.count(False)} 个）")
    raise SystemExit(1)
print(f"全绿：{len(checks)} 项")
