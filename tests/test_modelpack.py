# -*- coding: utf-8 -*-
"""模型按需装：清单与判断这一层（S7m-2c-13r）。

**为什么单独验。** 引擎装好、exe 在、端口也通，却因为缺一个 18G 的文本编码器出不了图，
这是新机器上最常见的一堵墙。这一层的活儿是两件看起来朴素、出错却很贵的事：

    1. **清单写得对不对**——地址拼错就是 404，size 写错就是「下完校验不过」白等半小时，
       本机真踩过：`unsloth` 那份 Q4_K_M 是 12.7G，真正对的是 `Hearthscale` 11.4G；
    2. **在不在位怎么算**——大小对不上也得算「缺」，不然半截文件会让引擎起得来看不了。

所以这里守住：

    * 清单每条字段齐、size > 0、sha256 是 64 位十六进制；
    * 地址是「镜像在前、官方兜底」，仓库里带子目录的文件（`vae/xxx`）也拼得对；
    * 落点永远在 `models_dir` 下，缺省配置也对；
    * 大小对 = 在位，大小不对 = 缺（且说得清差在哪）；
    * 清单与引擎清单不脱节：`ready` 从 params 推出来的那几个文件名，清单里都得认得；
    * 分片连带：主模型缺了，第二片一起进「要下的单」；
    * **不给用户清盘**：落点上已有文件、大小不符时，`install` 只把它挪到 `.bad-<时间戳>`，
      绝不删——那份可能是几十 G 的权重。

全程不联网、不下载（`install` 那条把 `fetch.get` 打了桩）。
跑法：& .\\venv\\Scripts\\python.exe -X utf8 tests\\test_modelpack.py
"""
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import fetch                                         # noqa: E402
from core.infra.engine import modelpack as mp                        # noqa: E402
from core.infra.engine import ready as rdy                           # noqa: E402
from core.infra.engine.registry import REGISTRY                      # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


print("== 出厂清单 ==")
# #52 之后出厂清单的 files 就是空的：新装机器不替用户预设任何权重。
# 这份测试守的是解析/拼地址/落点/install 保守性这一层，所以拿清空前那份当夹具，
# 把 PACK 指过去；出厂态本身单独断言一条。
chk("出厂清单不带任何预设条目（#52）", mp.items() == [], str(len(mp.items())))
FIXTURE = ROOT / "tests" / "fixtures" / "model_packs_full.json"
mp.PACK = FIXTURE

print("\n== 清单 ==")
its = mp.items()
chk("清单读得出来", len(its) >= 6, f"{len(its)} 条")
bad = []
for it in its:
    for k in ("name", "repo", "file", "path", "label"):
        if not str(it.get(k) or "").strip():
            bad.append(f"{it.get('name') or '?'}:{k}")
    if int(it.get("size") or 0) <= 0:
        bad.append(f"{it['name']}:size")
    if not re.fullmatch(r"[0-9a-f]{64}", str(it.get("sha256") or "")):
        bad.append(f"{it['name']}:sha256")
    if not it.get("app"):
        bad.append(f"{it['name']}:app")
chk("每条字段齐全（name/repo/file/path/label/size/sha256/app）", not bad, "、".join(bad[:4]))

print("\n== 地址与落点 ==")
it = mp.by_name("minimax_h3_image_vae_fp16.safetensors")
us = mp.urls(it)
chk("两个源，镜像在前", len(us) == 2 and us[0].startswith("https://hf-mirror.com/")
    and us[1].startswith("https://huggingface.co/"), us[0])
chk("仓库里带子目录的文件也拼得对", us[0].endswith("/resolve/main/vae/minimax_h3_image_vae_fp16.safetensors"))
chk("地址里带 repo", "/Comfy-Org/MiniMax-H3-Image/" in us[0])

print("\n== 换源（以后接魔搭/Civitai，不该改代码） ==")
import json as _json                                                 # noqa: E402
alt_dir = Path(tempfile.mkdtemp(prefix="mp-alt-"))
alt = alt_dir / "pack.json"
alt.write_text(_json.dumps({"mirrors": ["https://modelscope.example/{repo}/x/{file}"],
                            "files": [it]}, ensure_ascii=False), encoding="utf-8")
want_alt = f"https://modelscope.example/{it['repo']}/x/{it['file']}"
chk("清单自己写的模板真被用上（不是白写）", mp.urls(it, path=alt) == [want_alt],
    str(mp.urls(it, path=alt)))
chk("坏模板（缺占位符）跳过，不拖垮别的",
    mp.urls(it, mirrors=["坏模板", "https://ok/{repo}/{file}"])
    == [f"https://ok/{it['repo']}/{it['file']}"])
chk("清单没写 mirrors 就按默认两条", mp.templates() == list(mp.MIRROR_TEMPLATES),
    str(mp.templates()))
chk("task() 下发的地址也走清单模板",
    mp.task(it, {"models_dir": str(alt_dir)}, mirrors=["https://m/{repo}/{file}"])["urls"]
    == [f"https://m/{it['repo']}/{it['file']}"])
import shutil as _sh                                                # noqa: E402
_sh.rmtree(alt_dir, ignore_errors=True)

cfg = {"models_dir": r"D:\AI-Models", "model_roots": []}
chk("落点 = models_dir/子目录/文件名",
    str(mp.dest(it, cfg)) == str(Path(r"D:\AI-Models\image\common") / it["name"]),
    str(mp.dest(it, cfg)))
from core.infra import config as cfgmod                              # noqa: E402
chk("没给 cfg 时按现役 models_dir 落（本机 config.json 里那份，不是内置默认）",
    str(mp.dest(it)).startswith(str(mp.models_dir())), str(mp.dest(it)))

print("\n== 在位判断 ==")
tmp = Path(tempfile.mkdtemp(prefix="mp-"))
tcfg = {"models_dir": str(tmp), "model_roots": []}
item = mp.by_name("mmproj-Qwen4-35B-A3B-F16.gguf")
d = mp.dest(item, tcfg)
chk("文件不在 = 缺", not mp.state(item, tcfg)["ok"])
d.parent.mkdir(parents=True, exist_ok=True)
d.write_bytes(b"x" * 16)
st = mp.state(item, tcfg)
chk("文件在但大小不对 = 缺，且说得清", not st["ok"] and "大小不对" in st["where"], st["where"])
with open(d, "wb") as f:
    f.seek(item["size"] - 1)
    f.write(b"\0")
st = mp.state(item, tcfg)
chk("大小对上 = 在位，且认「壳的目录」", st["ok"] and st["where"] == "壳的目录"
    and st["size"] == item["size"], str(st)[:80])

print("\n== 状态汇总与分片连带 ==")
allm = mp.status("llama-server", tcfg)
names = [i["name"] for i in allm["need"]]
mm = mp.by_name("mmproj-Qwen4-35B-A3B-F16.gguf")
chk("mmproj 在位的不算缺", mm["name"] not in names, "、".join(n[:20] for n in names))
chk("主模型缺 → 第一片进名单",
    any(n.endswith("-00001-of-00002.gguf") for n in names))
chk("主模型缺 → 第二片也一起进名单（不然 llama 起来仍读不了）",
    any(n.endswith("-00002-of-00002.gguf") for n in names))
chk("要下的总量算得对",
    allm["need_size"] == sum(int(i["size"]) for i in allm["need"]), allm["need_size_text"])
chk("只有 llama-server 的条目进它的单",
    all(i["app"] == ["llama-server"] for i in allm["items"]), str([i["app"] for i in allm["items"]]))

sd = mp.status("sd-server", {"models_dir": str(tmp / "空"), "model_roots": []})
chk("空目录下 sd-server 缺 3 条", len(sd["need"]) == 3, str(len(sd["need"])))
chk("ok_all=False", sd["ok_all"] is False)
chk("不指定引擎 = 全部条目", len(mp.status("", tcfg)["items"]) == len(its))

print("\n== 与引擎清单不脱节 ==")
REGISTRY.load(models=str(cfgmod.DEFAULTS["models_dir"]))
for name in ("sd-server", "llama-server"):
    eng = REGISTRY.get(name)
    want = [Path(w["value"]).name for w in rdy.wanted(eng.manifest)] if eng else []
    miss = [w for w in want if not mp.by_name(w)]
    # #52 之后 manifest 里的 params.model 默认是空的，理论上推不出文件名（want 可为 0 个）；
    # 一旦有人把模型名填回去，清单就必须认得，否则「补齐」会漏下。
    chk(f"{name} 从 params 推出来的文件清单里都认得（推不出也算过）", not miss,
        "、".join(miss) or f"{len(want)} 个")

print("\n== install 的保守性（不删用户文件） ==")
orig = fetch.get
calls = []


def fake_get(urls, dest, sha256=None, **kw):
    calls.append({"urls": list(urls or []), "dest": dest, "sha256": sha256,
                  "expect": kw.get("expect_size")})
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    Path(dest).write_bytes(b"new")
    return True, "fake"


fetch.get = fake_get
try:
    victim = tmp / "坏的那份"
    victim.parent.mkdir(parents=True, exist_ok=True)
    victim.write_bytes(b"x" * 5)
    item2 = dict(item)
    item2["path"] = ""
    item2["name"] = "坏的那份"
    ok, why = mp.install(item2, {"models_dir": str(victim.parent)}, force=False)
    chk("大小不符时也照下（这条要补齐）", ok, why)
    left = list(victim.parent.glob("坏的那份.bad-*"))
    chk("但先把旧的那份挪到 .bad-<时间戳>，不直接删", len(left) == 1, str([p.name for p in left]))
    chk("挪走那份的内容没变", left and left[0].read_bytes() == b"x" * 5)
    chk("下的时候把清单里的 sha256 与 size 都传下去了",
        calls and calls[-1]["sha256"] == item2["sha256"] and calls[-1]["expect"] == item2["size"])

    calls.clear()
    ok, why = mp.install(item, tcfg)
    chk("已经在位的不重下", ok and why == "已有且大小相符" and not calls, why)
    ok, why = mp.install(item, tcfg, force=True)
    chk("force=True 才重下", ok and why == "fake" and len(calls) == 1, why)
finally:
    fetch.get = orig

print("\n== install_many 的进度口径 ==")
fetch.get = fake_get
try:
    calls.clear()
    seen = []
    out = mp.install_many([dict(item, size=100), dict(item, size=300)],
                          {"models_dir": str(tmp / "many")},
                          on_progress=lambda d_, t_, s_, l_: seen.append((d_, t_)))
    chk("两条都跑完", len(out) == 2 and all(o[0] for o in out))
    chk("总进度按清单 size 加权（100+300）", seen and max(s[1] for s in seen) == 400,
        str(seen[-3:]))
    chk("进度不回退", all(seen[i][0] <= seen[i + 1][0] for i in range(len(seen) - 1)))
finally:
    fetch.get = orig

import shutil                                                        # noqa: E402
shutil.rmtree(tmp, ignore_errors=True)

print("\n== 引擎卡与总线的接法（源码级） ==")
card = (ROOT / "ui" / "widgets" / "engine_card.py").read_text(encoding="utf-8")
center = (ROOT / "ui" / "dialogs" / "engine_center.py").read_text(encoding="utf-8")
chk("卡片上有「模型」段与补齐按钮", "mdl_btn" in card and "set_models" in card)
chk("补齐按钮接到 models_install", 'self._call("models_install")' in card)
chk("引擎中心把 models 填进 brief", 'd["models"] = mp.status' in center)
chk("引擎中心有 models_install 的入口", '"models_install":' in center)
chk("补完广播 engine.changed", '_notify_changed(name, "models")' in center)
chk("线程登记进 shutdown（不然关页会把进程带走）", "_mdl" in center and "self._mdl, self._after" in center)
chk("下载线程不硬 kill，只发 stop", "_ModelInstall" in center and "stop_event=self.stop" in center)

print("\n== 页面接法（offscreen 真建一遍引擎中心） ==")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication                          # noqa: E402
qapp = QApplication.instance() or QApplication([])
from core.infra.engine.manager import EngineManager                  # noqa: E402
from core.infra.engine import modelpack as _mp                      # noqa: E402
from ui.dialogs.engine_center import EngineCenter                   # noqa: E402

empty = Path(tempfile.mkdtemp(prefix="mp-ui-"))
center_dlg = None
try:
    # manager 的根也指向这个空目录：默认根是**本机真的** `engines\`（装过 llama+sd，
    # 几万个 CUDA 包小文件），`_rebuild` 里 `overview.describe` 会同步 walk 整棵树
    # 算目录大小，本机实测能挂十几分钟——测试不该扫真盘，也不该受"这台装了几版"影响。
    center_dlg = EngineCenter({"models_dir": str(empty), "model_roots": []},
                              manager=EngineManager(str(empty)))
    rows = {d["name"]: d.get("models") or {} for d in center_dlg._items}
    chk("brief 里带上了每台的模型账", bool(rows) and all("items" in r for r in rows.values()),
        "、".join(f"{k}:{len((v or {}).get('items') or [])}" for k, v in rows.items()))
    sd_need = (rows.get("sd-server") or {}).get("need") or []
    chk("sd-server 在空模型目录下缺 3 条", len(sd_need) == 3, str(len(sd_need)))

    card = center_dlg.cards.get("sd-server")
    chk("卡上「模型」段说得出在位几张", "0/3" in card.mdl_text.text(), card.mdl_text.text())
    chk("卡上「模型」段的提示写着缺几个", "缺 3 个" in card.mdl_hint.text(), card.mdl_hint.text())
    chk("补齐按钮可点", card.mdl_btn.isEnabled())

    # 点「补齐」：真跑会下 28G，这里把 install_many 打桩——验的是页面这条线通不通
    real_many = _mp.install_many
    seen = []

    def fake_many(items, cfg, on_progress=None, stop_event=None, **kw):
        names = [i["name"] for i in items]
        seen.append(names)
        if callable(on_progress):
            total = sum(int(i.get("size") or 0) for i in items)
            on_progress(total // 2, total, 10.0, "")
            on_progress(total, total, 0.0, "")
        return [(True, n, "") for n in names]

    _mp.install_many = fake_many
    try:
        card.mdl_btn.click()
        th = center_dlg._mdl
        chk("点了就起线程（不是当场同步下）", th is not None and th.isRunning() or th is not None,
            str(th))
        chk("下载中按钮变灰、那一行改说「下载」", not card.mdl_btn.isEnabled()
            and card.mdl_kv.text() == "下载" and "%" in card.mdl_text.text(),
            f"{card.mdl_kv.text()} / {card.mdl_text.text()}")
        for _ in range(60):
            qapp.processEvents()
            if th is not None and not th.isRunning():
                break
            th.wait(100)
        qapp.processEvents()
        chk("线程自己收尾（不硬 kill）", th is not None and not th.isRunning())
        chk("三条一起进单", len(seen) == 1 and len(seen[0]) == 3, str(seen)[:90])
        chk("下完把话说清了（补了几个、还差什么）", "补齐" in center_dlg.say.text()
            or "补模型" in center_dlg.say.text(), center_dlg.say.text()[:70])
    finally:
        _mp.install_many = real_many
finally:
    if center_dlg is not None:
        center_dlg.shutdown(2000)
        center_dlg.deleteLater()
    qapp.processEvents()
    shutil.rmtree(empty, ignore_errors=True)

fails = checks.count(False)
print(f"\n{'全绿' if not fails else '有红'}：{len(checks) - fails}/{len(checks)}")
sys.exit(1 if fails else 0)
