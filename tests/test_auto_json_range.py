"""数值区间判据（json_range）：产物里的数落不落在约定区间内。

为什么钉这个：2027-01-02 那次自治实测交上 `anomalies 1570`（题面期望约 5%，约 94 条，
差 16 倍）却照样判完成——因为四类判据只能核「文件在、退出码 0」，核不了数值。
这一支把「约 N%」这类模糊话落成「读产物 json 的一个数，判它是否落在闭区间」。

跑法：venv\\Scripts\\python.exe -X utf8 tests\\test_auto_json_range.py
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.autonomous import critic                                   # noqa: E402
from core.tools._framework import registry                          # noqa: E402

PASS = FAIL = 0


def ok(cond, what, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  !!   {what}   {extra}")


def ev(acc, **kw):
    return critic.evaluate([acc], **kw)


tmp = Path(tempfile.mkdtemp(prefix="halm_jr_")).resolve()
os.chdir(tmp)
# 判据里的相对路径按围栏工作目录解析（与执行轮同口径），测试把它指到临时目录
registry.set_perm(registry.perm().with_work_dir(tmp))

DOC = {
    "summary": {"total_valid_after_dedup": 1880, "bad_lines": 60,
                "anomalies": 1570},
    "anomaly_events": [{"device": "devA", "value": 25.49},
                       {"device": "devB", "value": 0.05}],
}
(tmp / "output.json").write_text(json.dumps(DOC, ensure_ascii=False), encoding="utf-8")

print("— 区间内 / 越界 —")
r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary.anomalies", "min": 90, "max": 110})
ok(not r["ok"], "1570 落在 [90,110] 外 → 不通过", r.get("bad"))
ok("高于上限" in (r["bad"][0] if r["bad"] else ""), "说清是超上限，不是「失败」两个字",
   r.get("bad"))
ok("1570" in r["results"][0]["evidence"] and "90" in r["results"][0]["evidence"],
   "证据里写出实测值与要求区间", r["results"][0]["evidence"])

r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary.bad_lines", "min": 50, "max": 70})
ok(r["ok"], "60 落在 [50,70] 内 → 通过", r)

r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary.bad_lines", "min": 61, "max": 100})
ok(not r["ok"] and "低于下限" in r["bad"][0], "低于下限说得明明白白", r.get("bad"))

print("— 闭区间两端都算过 —")
(tmp / "edge.json").write_text(json.dumps({"lo": 50, "hi": 70}), encoding="utf-8")
r = ev({"kind": "json_range", "path": "edge.json", "key": "lo", "min": 50, "max": 70})
ok(r["ok"], "正好等于下限算通过", r)
r = ev({"kind": "json_range", "path": "edge.json", "key": "hi", "min": 50, "max": 70})
ok(r["ok"], "正好等于上限算通过", r)
r = ev({"kind": "json_range", "path": "edge.json", "key": "lo", "min": 51, "max": 70})
ok(not r["ok"], "差一就挂（50 < 51）", r.get("bad"))
r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary.total_valid_after_dedup", "min": 1880, "max": 1880})
ok(r["ok"], "区间退化成一点、值正好等于它 → 通过", r)

print("— 单边区间、浮点、嵌套数组下标 —")
r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary.anomalies", "max": 2000})
ok(r["ok"], "只给 max 也算判据", r)
r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary.anomalies", "min": 2000})
ok(not r["ok"], "只给 min 也照样拦", r)
r = ev({"kind": "json_range", "path": "output.json",
        "key": "anomaly_events[0].value", "min": 20, "max": 30})
ok(r["ok"], "数组下标 [0] 取得到 25.49", r)
r = ev({"kind": "json_range", "path": "output.json",
        "key": "anomaly_events[1].value", "min": 1, "max": 2})
ok(not r["ok"], "[1] 的 0.05 不在 [1,2] 内 → 不通过", r)
r = ev({"kind": "json_range", "path": "output.json",
        "key": " $.summary.anomalies ", "min": 1000, "max": 2000})
ok(r["ok"], "`$` 前缀与前后空格都容忍", r)

print("— 取不到 / 类型不对：明说原因，不当成通过 —")
r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary.nothere", "min": 0, "max": 10})
ok(not r["ok"] and "找不到" in r["bad"][0], "缺键明说找不到哪一段", r.get("bad"))
r = ev({"kind": "json_range", "path": "output.json",
        "key": "anomaly_events[9].value", "min": 0, "max": 10})
ok(not r["ok"] and "只有 2 项" in r["bad"][0], "下标越界说明有几项", r.get("bad"))
r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary", "min": 0, "max": 10})
ok(not r["ok"] and "不是数字" in r["bad"][0], "取到对象不是数字 → 明说", r.get("bad"))
r = ev({"kind": "json_range", "path": "output.json",
        "key": "summary.bad_lines.nope", "min": 0, "max": 10})
ok(not r["ok"], "拿数字当对象继续往下钻 → 不通过", r.get("bad"))

print("— 文件层面：不存在 / 坏 json / 不是文件 —")
r = ev({"kind": "json_range", "path": "nope.json",
        "key": "summary.anomalies", "min": 0, "max": 10})
ok(not r["ok"] and "文件不存在" in r["bad"][0], "文件不存在明说", r.get("bad"))
(tmp / "bad.json").write_text("{oops", encoding="utf-8")
r = ev({"kind": "json_range", "path": "bad.json",
        "key": "a", "min": 0, "max": 10})
ok(not r["ok"] and "读不出合法 json" in r["bad"][0], "坏 json 明说，不静默过", r.get("bad"))
(tmp / "sub").mkdir(exist_ok=True)
r = ev({"kind": "json_range", "path": "sub",
        "key": "a", "min": 0, "max": 10})
ok(not r["ok"] and "不是文件" in r["bad"][0], "给目录也拦", r.get("bad"))

print("— 字段写错在执行前就该点出来（validate）—")
cases = [
    ({"kind": "json_range", "key": "a", "min": 0}, "缺 path"),
    ({"kind": "json_range", "path": "output.json", "min": 0}, "缺 key"),
    ({"kind": "json_range", "path": "output.json", "key": "a",
      "min": 10, "max": 5}, "min 大于 max"),
    ({"kind": "json_range", "path": "output.json", "key": "a"}, "min/max 一个都没给"),
    ({"kind": "json_range", "path": "output.json", "key": "a", "min": "abc"}, "min 不是数字"),
    ({"kind": "json_range", "path": "output.json", "key": "a",
      "max": True}, "max 给 true 也要拦（bool 是 int 子类）"),
]
for acc, tag in cases:
    v = critic.validate([acc])
    ok(not v["valid"], f"validate 点名：{tag}", v.get("issues"))
ok(critic.validate([{"kind": "json_range", "path": "output.json",
                     "key": "summary.anomalies", "min": 90, "max": 110}])["valid"],
   "写对了就 valid")
ok("json_range" in critic.VALID_KINDS, "第五类判据已注册进 VALID_KINDS")

print("— 混在一组里：一条不过就整轮不过 —")
r = critic.evaluate([
    {"kind": "json_range", "path": "output.json", "key": "summary.bad_lines",
     "min": 50, "max": 70},
    {"kind": "json_range", "path": "output.json", "key": "summary.anomalies",
     "min": 90, "max": 110},
])
ok(not r["ok"] and len(r["results"]) == 2 and r["results"][0]["ok"]
   and not r["results"][1]["ok"], "过一条、挂一条 → 整体不通过", r.get("bad"))

print("— 分类：数值越界要能归对人 —")
cat = critic.classify_fail("json_range", "summary.anomalies = 1570 高于上限 110")
ok(cat != critic.CAT_MISSING, "越界不误判成「产物缺失」", cat)
cat2 = critic.classify_fail("json_range", "文件不存在：x.json")
ok(cat2 == critic.CAT_MISSING, "真缺文件仍归「产物缺失」", cat2)

print()
print(f"数值判据测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
