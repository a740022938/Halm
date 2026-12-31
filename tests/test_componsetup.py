# -*- coding: utf-8 -*-
"""componsetup：安装器勾选 → 待装清单的翻译层。

钉的几件事：
1. NSIS 的 WriteINIStr 在 Unicode 版写 UTF-16LE，这一层必须读得出来
   （读不出来 = 安装器勾了、应用说没勾，用户看不出来哪儿错了）；
2. 空 ini / 缺段 / 坏 JSON 一律不抛，返回空——这是提示用的表，不是数据；
3. 壳内 freedl 在源码态必须判「已就位」，否则每次开都提示缺件。
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import componsetup as cs  # noqa: E402

FAILS = []


def t(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name}   {detail}")


work = Path(tempfile.mkdtemp(prefix="halm-cs-"))

# ---- 1. NSIS 风格 ini：UTF-16LE + BOM ----
ini16 = work / "sel16.ini"
ini16.write_bytes("[selected]\r\nwebview=1\r\ncomfyui=1\r\nllama=0\r\n".encode("utf-16"))
t("UTF-16LE ini 读出勾选项、0 值排除",
  cs.selected(ini16) == ["webview", "comfyui"], str(cs.selected(ini16)))

# ---- 2. UTF-8 ini ----
ini8 = work / "sel8.ini"
ini8.write_text("[selected]\nwebview=1\n", encoding="utf-8")
t("UTF-8 ini 能读", cs.selected(ini8) == ["webview"], str(cs.selected(ini8)))

# ---- 3. 空文件 / 缺 [selected] 段 ----
ini0 = work / "empty.ini"
ini0.write_text("", encoding="utf-8")
t("空 ini 返回空表", cs.selected(ini0) == [], str(cs.selected(ini0)))

ini1 = work / "nosec.ini"
ini1.write_text("[other]\nx=1\n", encoding="utf-8")
t("没有 selected 段返回空表", cs.selected(ini1) == [], str(cs.selected(ini1)))

# ---- 4. 字典读与坏 JSON ----
good = work / "dict.json"
good.write_text(json.dumps({"components": {"a": {"label": "甲", "handled_by": "inner"}}}),
                encoding="utf-8")
t("字典能读", cs.dictionary(good).get("a", {}).get("label") == "甲", str(cs.dictionary(good)))

bad = work / "bad.json"
bad.write_text("{not json", encoding="utf-8")
t("坏 JSON 返回空表且不抛", cs.dictionary(bad) == {}, str(cs.dictionary(bad)))

# ---- 5. 真机：壳内 freedl 必须判已就位 ----
st = cs.status_of("freedl")
t("freedl（壳内）判为已就位", st["installed"] is True, str(st))

# ---- 6. 未知组件不抛、给得出 why ----
st2 = cs.status_of("no-such-thing")
t("未知组件：installed=False 且 why 非空",
  st2["installed"] is False and bool(st2["why"]), str(st2))

# ---- 7. summary 结构 ----
s = cs.summary()
t("summary 字段齐全",
  {"selected", "rows", "missing", "size_mb"} <= set(s), str(sorted(s)))

# ---- 8. 提醒记账：同一批只响一次，但不清旧账 ----
# 拿临时字典/ini/账本覆盖模块常量，绝不碰真机的 data/.components-notified.json。
notify_dir = work / "notify"
notify_dir.mkdir()
cs.DICT = notify_dir / "d.json"
cs.INI = notify_dir / "s.ini"
cs.NOTIFIED = notify_dir / "n.json"
cs.DICT.write_text(json.dumps({"components": {
    "a": {"label": "甲", "size_mb": 100, "handled_by": "nobody-here"},
    "b": {"label": "乙", "size_mb": 50, "handled_by": "nobody-here"},
}}), encoding="utf-8")
cs.INI.write_text("[selected]\na=1\nb=1\n", encoding="utf-8")

first = cs.should_notify()
t("首次：两个都算新缺件", [m["id"] for m in first] == ["a", "b"], str([m["id"] for m in first]))

cs.mark_notified([m["id"] for m in first])
t("记账后同一批不再提醒", cs.should_notify() == [], str(cs.should_notify()))

cs.NOTIFIED.unlink()
cs.mark_notified(["a"])
cs.mark_notified(["b"])
t("合并写：新账不冲掉旧账", cs._notified() == {"a", "b"}, str(cs._notified()))

# a 已提醒、c 是新勾的 → 只响 c（这就是「装了 webview 后来又勾 comfyui」的场景）
cs.DICT.write_text(json.dumps({"components": {
    "a": {"label": "甲", "size_mb": 100, "handled_by": "nobody-here"},
    "c": {"label": "丙", "size_mb": 10, "handled_by": "nobody-here"},
}}), encoding="utf-8")
cs.INI.write_text("[selected]\na=1\nc=1\n", encoding="utf-8")
t("只有新出现的缺件才再响", [m["id"] for m in cs.should_notify()] == ["c"],
  str([m["id"] for m in cs.should_notify()]))

print()
print("componsetup 测试：" + ("全过" if not FAILS else f"失败 {len(FAILS)} 项"))
sys.exit(0 if not FAILS else 1)
