"""#55：新机器上「装了引擎、没有模型」这条路，界面得说话、得有出口。

三件事必须成立：
1. 清单里没有这台引擎的模型条目（#52 之后的常态）时，卡片**不许整段消失**——
   摆「还没检测到」+ 一颗「填仓库下模型」；
2. 那颗按钮的去向随形态走：没条目 → `models_pull`（手填仓库），有条目 → `models_install`；
3. 对话框自己：空输入只说话不起线程、示例能填进框、查回来的行按条数与体积摆出来、
   下成/没下成两句人话对得上。

不联网：`hub.list_files` / `hub.pull` 在这一支里都不碰网络，走的是喂进来的数据。
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QLabel                 # noqa: E402

from core.infra import config                                      # noqa: E402

_tmp = Path(tempfile.mkdtemp(prefix="agent-pull-"))
config.CONFIG_FILE = _tmp / "config.json"
config.DATA_DIR = _tmp / "data"

from core.infra.engine import hub                                   # noqa: E402
from ui.dialogs.model_pull import ModelPullDialog                   # noqa: E402
from ui.widgets.engine_card import EngineCard                       # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)

PASS = FAIL = 0


def ok(cond, what, extra=None):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}" + ("" if extra is None else f"  → {extra!r}"))


_LLM = {
    "name": "llama-server", "label": "本地大模型", "installed": True,
    "params": [
        {"key": "model", "label": "模型", "type": "model", "arg": "-m"},
        {"key": "ctx", "label": "上下文", "type": "int", "arg": "-c"},
    ],
}

_ENVONLY = {
    "name": "comfy", "label": "ComfyUI", "installed": True,
    "runtime": {"entry": "main.py", "pip": []},
    "params": [{"key": "port", "label": "端口", "type": "int", "arg": "--port"}],
}

print("\n[1] 卡片：要模型、可清单里没条目 → 不许躲起来")
calls = []
c1 = EngineCard(_LLM, {"models_pull": lambda: calls.append("pull"),
                       "models_install": lambda: calls.append("install")})
c1.set_models({"items": [], "need": [], "ok_all": True})
ok(not c1.mdl.isHidden(), "模型那一行露出来")
ok(c1.mdl_text.text() == "还没检测到", "说「还没检测到」", c1.mdl_text.text())
ok(c1.mdl_btn.text() == "填仓库下模型", "按钮是「填仓库下模型」", c1.mdl_btn.text())
ok(c1.mdl_btn.isEnabled(), "按钮按得动（有出口）")
ok(c1.mdl_bar.isHidden(), "不摆进度条")
c1.mdl_btn.click()
ok(calls == ["pull"], "点了走手填仓库那条腿", calls)

print("\n[2] 卡片：真有条目时，按钮回到「下载」那条腿")
calls.clear()
c1.set_models({"items": [{"name": "x.gguf", "ok": False}], "need": [{"name": "x.gguf"}],
               "size_text": "1 GB", "need_size_text": "1 GB"})
ok(c1.mdl_btn.text() == "下载模型", "按钮改回「下载模型」", c1.mdl_btn.text())
c1.mdl_btn.click()
ok(calls == ["install"], "点了走批量补那条腿", calls)

print("\n[3] 卡片：环境型引擎（要解释器不要 gguf）依旧整段不出现")
c2 = EngineCard(_ENVONLY, {})
c2.set_models({"items": []})
ok(c2.mdl.isHidden(), "没有模型那一行")

print("\n[4] 对话框：空输入只说话，不起线程")
d = ModelPullDialog({}, None)
ok(d.windowTitle() == "从 HF 仓库下一份模型", "标题在位", d.windowTitle())
d.input.setText("   ")
d._ask_repo()
ok(d._ask is None, "没起线程")
ok("作者/仓库" in d.say.text(), "说清写法", d.say.text())
ok(hub.clean_repo("https://huggingface.co/unsloth/Qwen3-8B-GGUF") == "unsloth/Qwen3-8B-GGUF",
   "完整的地址也能收成 作者/仓库")

print("\n[5] 对话框：示例能填进框")
d._use_example("unsloth/Qwen3-8B-GGUF")
ok(d.input.text() == "unsloth/Qwen3-8B-GGUF", "框里就是那一条", d.input.text())

print("\n[6] 对话框：查回来的行按条数摆出来，体积照抄仓库真值")
d._on_asked([
    {"name": "Qwen3-8B-Q4_K_M.gguf", "size": 5 * 1024 ** 3, "size_text": "5.0 GB", "sha256": "a" * 64},
    {"name": "Qwen3-8B-IQ2_XS.gguf", "size": 3 * 1024 ** 3, "size_text": "3.0 GB", "sha256": "b" * 64},
], "")
ok(d.box.count() == 3, "两行都在（外加一个撑高）", d.box.count())
ok("查到 2 份" in d.say.text(), "说查到几份", d.say.text())
_txts = [w.text() for w in d.findChildren(QLabel)]
ok("5.0 GB" in _txts and "3.0 GB" in _txts, "体积原样摆着", _txts[:8])

print("\n[7] 对话框：问仓库失败时，两条腿的原因都留着")
d._on_asked([], "hf-mirror：404 Not Found；huggingface：401 Unauthorized")
ok("404" in d.say.text() and "401" in d.say.text(), "错误原文整段摆出来", d.say.text())

print("\n[8] 对话框：下成 / 没下成两句人话")
d._pull = type("P", (), {"file": "Qwen3-8B-IQ2_XS.gguf"})()
d._on_done(True, "sha256 对上")
ok("下好了" in d.say.text() and "llm" in d.say.text(), "说下好了、说了落点", d.say.text())
d._on_done(False, "两次都断了")
ok("没下成" in d.say.text() and "两次都断了" in d.say.text(), "没下成也说原因", d.say.text())

print("\n[9] 收工：没线程时 shutdown 不炸（假对象也别让它崩）")
t0 = time.time()
d.shutdown()
ok(time.time() - t0 < 1.0, "shutdown 立刻回来")

print(f"\n{PASS} 项通过，{FAIL} 项失败")
sys.exit(1 if FAIL else 0)
