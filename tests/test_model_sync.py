"""模型清单同步：自动看一眼只提示、手动同步才写，且对齐到服务端。

跑法：& .\venv\Scripts\python.exe tests\test_model_sync.py
"""
import copy
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtGui import QShowEvent                        # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox           # noqa: E402

from core import config                                        # noqa: E402
import ui.dialogs.settings as S                                 # noqa: E402

ok = 0
bad = []


def chk(name, cond, extra=""):
    global ok
    if cond:
        ok += 1
        print(f"  ok  {name}")
    else:
        bad.append(name)
        print(f" FAIL {name}  {extra}")


app = QApplication.instance() or QApplication([])

# 确认框一律按「是」，弹窗只记账不阻塞
_asked, _info = [], []
QMessageBox.question = staticmethod(
    lambda *a, **k: (_asked.append(a[2] if len(a) > 2 else ""), QMessageBox.Yes)[1])
QMessageBox.information = staticmethod(
    lambda *a, **k: (_info.append(a[2] if len(a) > 2 else ""), QMessageBox.Ok)[1])
QMessageBox.warning = staticmethod(
    lambda *a, **k: (_info.append(a[2] if len(a) > 2 else ""), QMessageBox.Ok)[1])


def _dlg(models, model, base="", aut=None):
    """base 故意留空：构造函数里那次自动探测就不发起线程，
    免得后台线程还没跑完测试就退了（QThread 活着时退出会崩）。"""
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["providers"] = {"local": {
        "label": "测试本地", "base_url": base, "api_key": "",
        "model": model, "models": list(models),
        "model_ctx": {}, "model_caps": {}, "model_steps": {},
    }}
    cfg["provider"] = "local"
    if aut is not None:
        cfg["autonomous"] = dict(aut)
    d = S.SettingsDialog(cfg)
    d._auto_probe = None                       # 别让构造函数那次后台探测干扰
    return d


print("— 自动看一眼：只提示，不改数据 —")
d0 = _dlg(["a", "b"], "a", base="http://127.0.0.1:9999/v1")
chk("还没显示就不发请求", getattr(d0, "_auto_probe", None) is None)
d0.showEvent(QShowEvent())                 # 真显示那一刻才去问
chk("显示之后才起探测", getattr(d0, "_auto_probe", None) is not None)
if getattr(d0, "_auto_probe", None) is not None:
    d0._auto_probe.wait(5000)              # 等它跑完，别让活线程陪进程一起退出
d = _dlg(["a", "b"], "a")
before = copy.deepcopy(d.cfg["providers"]["local"]["models"])
d._on_auto_checked(True, ["a", "b", "c"], "local")
chk("线上多一个会说出来", "线上多 1 个" in d.models_hint.text(), d.models_hint.text())
chk("自动探测不动清单", d.cfg["providers"]["local"]["models"] == before)

d._on_auto_checked(True, ["a", "b"], "local")
chk("齐了就报对齐", "已对齐" in d.models_hint.text(), d.models_hint.text())

d._on_auto_checked(False, "connection refused", "local")
chk("问不到时明说清单可能有失效项",
    "问不到服务端" in d.models_hint.text() and "失效" in d.models_hint.text(),
    d.models_hint.text())

d._on_auto_checked(True, [], "local")
chk("服务端报空也算问不到内容", "一个模型都没报" in d.models_hint.text(),
    d.models_hint.text())

d2 = _dlg(["a"], "a")
d2._on_auto_checked(True, ["x", "y"], "别的服务商")
chk("中途换服务商，旧结果作废", "x" not in d2.models_hint.text(), d2.models_hint.text())

print("— 手动同步：以服务端为准 —")
d = _dlg(["old1", "old2"], "old1")
d._on_synced(True, ["old1", "brand-new", "another"], "local", "http://x/v1")
got = d.cfg["providers"]["local"]["models"]
chk("失效的从候选里拿掉", "old2" not in got, got)
chk("线上新出的补进来", "brand-new" in got and "another" in got, got)
chk("正在用的保住", "old1" in got, got)
chk("清单顺序跟服务端走", got[0] == "old1" and got.index("brand-new") < got.index("another"), got)
chk("确认前给人看过差在哪", any("old2" in t and "brand-new" in t for t in _asked),
    _asked[-1:] or "")

print("— 当前用的那个已下线 —")
d = _dlg(["ghost", "b"], "ghost")
d._on_synced(True, ["m1", "m2"], "local", "http://x/v1")
p = d.cfg["providers"]["local"]
chk("清单换成服务端那份", p["models"] == ["m1", "m2"], p["models"])
chk("当前模型跟着切到第一个", p["model"] == "m1", p["model"])
chk("界面也换过去了", d._model_value() == "m1", d._model_value())
chk("提示里警告了要换", any("不在服务端清单里" in t for t in _asked))

print("— 改名搬家：旧名下线，按档记录跟着新名走 —")
d = _dlg(["qwen4"], "qwen4")
P = d.cfg["providers"]["local"]
P["model_steps"] = {"qwen4": 999}
P["model_ctx"] = {"qwen4": {"max_tokens": 65536, "reserve": 8192}}
P["model_caps"] = {"qwen4": {"tools": True, "json": True, "vision": True}}
NEW = "Qwen4-35B-A3B-Uncensored-AD-IQ2_XS"
d._on_synced(True, [NEW], "local", "http://x/v1")
P = d.cfg["providers"]["local"]
chk("新名接到步数", P["model_steps"].get(NEW) == 999, P["model_steps"])
chk("新名接到窗口",
    (P["model_ctx"].get(NEW) or {}).get("max_tokens") == 65536, P["model_ctx"])
chk("新名接到能力位",
    (P["model_caps"].get(NEW) or {}).get("vision") is True, P["model_caps"])
chk("当前模型换成新名", P["model"] == NEW, P["model"])
chk("界面也换成新名", d._model_value() == NEW, d._model_value())

print("— 新名自己已有记录时，不许被旧名盖掉 —")
d = _dlg(["old"], "old")
P = d.cfg["providers"]["local"]
P["model_ctx"] = {"old": {"max_tokens": 1024, "reserve": 512},
                  "new": {"max_tokens": 128000, "reserve": 8000}}
P["model_steps"] = {"old": 30, "new": 999}
d._on_synced(True, ["new"], "local", "http://x/v1")
P = d.cfg["providers"]["local"]
chk("新名原有窗口没被冲掉",
    P["model_ctx"]["new"]["max_tokens"] == 128000, P["model_ctx"])
chk("新名原有步数没被冲掉", P["model_steps"]["new"] == 999, P["model_steps"])

print("— 失败 / 空清单：一个字节都别动 —")
d = _dlg(["a", "b"], "a")
orig = copy.deepcopy(d.cfg["providers"]["local"])
d._on_synced(False, "HTTP Error 401", "local", "http://x/v1")
chk("连不上不动清单", d.cfg["providers"]["local"] == orig)
d._on_synced(True, [], "local", "http://x/v1")
chk("空清单不动", d.cfg["providers"]["local"] == orig)

print("— 已经一样就不弹确认 —")
d = _dlg(["a", "b"], "a")
n_before = len(_asked)
d._on_synced(True, ["a", "b"], "local", "http://x/v1")
chk("没差异只报「已经是最新」", len(_asked) == n_before, len(_asked))

print("— 保住按档记录：拿掉模型不等于删配置 —")
d = _dlg(["a", "b"], "a")
d.cfg["providers"]["local"]["model_steps"] = {"b": 999}
d.cfg["providers"]["local"]["model_ctx"] = {"b": {"max_tokens": 128000, "reserve": 8192}}
d._on_synced(True, ["a"], "local", "http://x/v1")
p = d.cfg["providers"]["local"]
chk("b 不在候选了", "b" not in p["models"], p["models"])
chk("b 的步数还留着", p["model_steps"].get("b") == 999, p["model_steps"])
chk("b 的窗口还留着", p["model_ctx"]["b"]["max_tokens"] == 128000, p["model_ctx"])

print("— llama.cpp 的路径型 id 也能同步 —")
gp = "D:\\AI-Models\\x\\Qwen4-UD-Q4_K_M-00001-of-00002.gguf"
d = _dlg([], "")
d._on_synced(True, [gp], "local", "http://x/v1")
p = d.cfg["providers"]["local"]
chk("路径 id 原样存（服务端只认这个）", p["models"] == [gp], p["models"])
chk("下拉显示短名", d.model.itemText(0) == config.short_model(gp),
    d.model.itemText(0))

print("— 自治每轮步数：界面能调，且不冲掉自治的其他阈值 —")
AUT = {"max_seconds": 0, "max_tokens": 0, "max_total_steps": 0,
       "max_rework": 5, "max_stuck": 3, "max_empty": 2, "max_stall": 3,
       "max_steps": 20, "round_pause": 3}
d = _dlg(["a"], "a", aut=AUT)
chk("读进来是配置里的 20", d.auto_steps.value() == 20, d.auto_steps.value())
d.auto_steps.setValue(999)
chk("灰字跟着变", "999" in d.auto_hint.text(), d.auto_hint.text())
v = d.values()["autonomous"]
chk("保存写进去的是 999", v.get("max_steps") == 999, v)
chk("回炉阈值没被冲掉", v.get("max_rework") == 5, v)
chk("死循环阈值没被冲掉", v.get("max_stuck") == 3, v)
chk("轮间停顿没被冲掉", v.get("round_pause") == 3, v)
chk("三道总闸仍是 0（不判）",
    v.get("max_seconds") == 0 and v.get("max_tokens") == 0
    and v.get("max_total_steps") == 0, v)

d = _dlg(["a"], "a", aut={"max_steps": 0})
chk("配成 0 时给起步 100（0 步跑不动）", d.auto_steps.value() == 100,
    d.auto_steps.value())

print()
if bad:
    print(f"{ok} 通过 / {len(bad)} 失败")
    for b in bad:
        print("  -", b)
    sys.exit(1)
print(f"{ok} 通过 / 0 失败")
