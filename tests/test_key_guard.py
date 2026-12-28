"""API Key 不许被静默吞掉：空输入框 ≠ 删掉密钥。

跑法：& .\venv\Scripts\python.exe tests\test_key_guard.py
"""
import copy
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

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
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)

REAL = "sk-" + "a1b2c3d4e5f6g7h8" * 2 + "ijkl"


def _dlg(key, models=None, model="m1", name="deepseek"):
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["providers"] = {name: {
        "label": name, "base_url": "https://api.deepseek.com/v1",
        "api_key": key, "model": model, "models": list(models or [model]),
        "model_ctx": {}, "model_caps": {}, "model_steps": {},
    }}
    cfg["provider"] = name
    d = S.SettingsDialog(cfg)
    return d


print("— 空输入框不许吞掉已存的 Key —")
d = _dlg(REAL)
chk("载入时输入框里有 Key", d.key.text() == REAL)
d.key.clear()                              # 模拟「框里空着」：切服务商/点测试都会走到保存
d.temp.setValue(0.9)                       # 顺手改个别的东西，触发一次保存
d._store_provider()
chk("空框保存后 Key 还在", d.cfg["providers"]["deepseek"]["api_key"] == REAL,
    d.cfg["providers"]["deepseek"]["api_key"])
chk("空框不会被写成空串", d.cfg["providers"]["deepseek"].get("api_key") != "")

print("— 真敲了新 Key 就覆盖 —")
d = _dlg(REAL)
NEW = "sk-" + "z9y8x7w6v5u4" * 2 + "tsrq"
d.key.setText(NEW)
d._store_provider()
chk("新 Key 写进去", d.cfg["providers"]["deepseek"]["api_key"] == NEW,
    d.cfg["providers"]["deepseek"]["api_key"])

print("— 想真删，走「清除已存」 —")
d = _dlg(REAL)
d._clear_key()
chk("清除后 cfg 里空了", d.cfg["providers"]["deepseek"]["api_key"] == "")
chk("清除后输入框空了", d.key.text() == "")
d._store_provider()                        # 这一步以前会把值又写回去
chk("清除后再保存仍是空", d.cfg["providers"]["deepseek"]["api_key"] == "")

print("— 灰字说清 Key 从哪来 —")
d = _dlg(REAL)
chk("有真 Key：说用配置里这把", "用配置里这把" in d.key_hint.text(), d.key_hint.text())
chk("带位数和前 6 位", f"{len(REAL)} 位" in d.key_hint.text(), d.key_hint.text())

d = _dlg("sk-local")
chk("占位符：明说云端不认、会 401",
    "占位符" in d.key_hint.text() and "401" in d.key_hint.text(), d.key_hint.text())

d = _dlg("")
chk("没配：说云端会 401", "没配 Key" in d.key_hint.text(), d.key_hint.text())

print("— 走环境变量时也要说清 —")
os.environ["DEEPSEEK_API_KEY"] = "sk-" + "e" * 30
d = _dlg("")
chk("空 Key + 有环境变量：指向环境变量",
    "DEEPSEEK_API_KEY" in d.key_hint.text() and "环境变量" in d.key_hint.text(),
    d.key_hint.text())
del os.environ["DEEPSEEK_API_KEY"]

print("— 只有 local 预设该带 sk-local —")
chk("local 预设就是 sk-local", config.PRESETS["local"]["api_key"] == "sk-local")
chk("云端预设不带占位 Key",
    config.PRESETS["deepseek"]["api_key"] == "" and config.PRESETS["openai"]["api_key"] == "",
    (config.PRESETS["deepseek"]["api_key"], config.PRESETS["openai"]["api_key"]))

print()
if bad:
    print(f"{ok} 通过 / {len(bad)} 失败")
    for b in bad:
        print("  -", b)
    sys.exit(1)
print(f"{ok} 通过 / 0 失败")
