"""验收草稿与手填解析（#61）：空判据不许直接甩给人。

为什么钉这个：
  规划轮从来只产「步骤 + 一句怎样算做成」，那句说明没落地成 `acceptance`。
  于是任务进 awaiting 时判据是空的，手机上点「接受验收」必然撞 ValueError——
  整条路是死的。这里钉两件事：
    ① 草稿能从目标里抽出来，且每一条都带「草稿，可改」、能过体检；
    ② 手填文本能被同一套规则解析回来（手机 / 桌面共用），错的行要明说。

跑法：venv\\Scripts\\python.exe -X utf8 tests\\test_auto_draft.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.autonomous import critic, draft                          # noqa: E402

PASS = FAIL = 0


def ok(cond, what, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  !!   {what}   {extra}")


print("— 从目标里抽草稿：只认写明白的文件名与命令 —")
GOAL = ("写一条设备传感数据清洗与异常检测流水线，落到 auto_pipeline/ 下："
        "auto_pipeline/generator.py、auto_pipeline/processor.py、auto_pipeline/verify.py、"
        "auto_pipeline/output.json、auto_pipeline/report.md；"
        "自检跑 python verify.py，跑通才算完成。")
got = draft.draft_acceptance(GOAL)
kinds = [a["kind"] for a in got]
paths = [a.get("path") for a in got if a["kind"] == "file"]
cmds = [a.get("cmd") for a in got if a["kind"] == "exit_code"]
ok(len(got) >= 5, "抽出好几条草稿", got)
ok("auto_pipeline/generator.py" in paths, "带目录的相对路径整条留住", paths)
ok(any(x.endswith("report.md") for x in paths), "带目录的那条留住", paths)
bases = [x.replace("\\", "/").rsplit("/", 1)[-1].lower() for x in paths]
ok(len(bases) == len(set(bases)), "同名不重复登记（命令里再提一次也不再记一条）", paths)
ok(draft.draft_acceptance("只写 report.md 就行") ==
   [{"kind": "file", "path": "report.md",
     "note": draft.DRAFT_NOTE + "：目标里点名了这个文件"}], "裸文件名也认")
ok(all(a["note"].startswith(draft.DRAFT_NOTE) for a in got), "每条都标「草稿，可改」")
ok(any("python verify.py" == c for c in cmds), "点名的命令抽成 exit_code", cmds)
ok(critic.validate(got)["valid"], "草稿本身能过体检", critic.validate(got))

print("— 不猜：版本号/端口不当文件，没写就不编 —")
junk = draft.draft_acceptance("升级到 1.1.8，手机走 8765 端口，微信 8.0.81 也提一句")
ok(junk == [], "满篇数字没有文件名 → 一条草稿都不许编", junk)
ok(draft.draft_acceptance("") == [], "空目标 → 空草稿")
ok(draft.draft_acceptance("跑一下") == [], "只说「跑一下」抽不出命令 → 空草稿")

print("— 手填解析：格式对得上、错的行要点名 —")
text = ("file: auto_pipeline/verify.py\n"
        "cmd: python verify.py\n"
        "tests: python -m pytest -q | 5 passed\n"
        "json: output.json summary.anomalies 90 110\n"
        "# 这行是注释\n"
        "\n")
got = draft.parse_lines(text)
ok(not got["issues"], "四行全认，没报错", got["issues"])
ok(len(got["acceptance"]) == 4, "解析成 4 条", got["acceptance"])
types = [a["kind"] for a in got["acceptance"]]
ok(types == ["file", "exit_code", "tests", "json_range"], "四类各归各位", types)
jr = got["acceptance"][3]
ok(jr.get("path") == "output.json" and jr.get("key") == "summary.anomalies"
   and jr.get("min") == 90 and jr.get("max") == 110, "数值区间四截都对上", jr)
ok(got["acceptance"][2].get("expect") == "5 passed", "tests 的期望字样留在 expect")

print("— 写错的行不许被吞 —")
bad = draft.parse_lines("随便写点什么\nfile:\njson: output.json\njson: a.json k 10 5")
ok(len(bad["issues"]) >= 3, "四行坏的全点名", bad["issues"])
ok(any("认不出" in s for s in bad["issues"]), "认不出类型要说清", bad["issues"])
ok(any("没写路径" in s for s in bad["issues"]), "空路径要点名", bad["issues"])
ok(any("至少要" in s for s in bad["issues"]), "json 少了键要点名", bad["issues"])
ok(any("min 大于 max" in s for s in bad["issues"]), "区间反向要点名", bad["issues"])

print("— 往返：判据 → 行 → 判据 不丢东西 —")
orig = [{"kind": "file", "path": "a/b.py"},
        {"kind": "exit_code", "cmd": "python -m pytest -q"},
        {"kind": "tests", "cmd": "python t.py", "expect": "ok"},
        {"kind": "json_range", "path": "o.json", "key": "s.n", "min": 1, "max": 9}]
lines = draft.to_lines(orig)
back = draft.parse_lines(lines)
ok(len(back["acceptance"]) == 4 and not back["issues"], "四类都能往返", back)
r3 = back["acceptance"][3]
ok(r3.get("kind") == "json_range" and r3.get("path") == "o.json"
   and r3.get("key") == "s.n" and r3.get("min") == 1 and r3.get("max") == 9,
   "数值判据往返后字段一致", r3)
ok(back["acceptance"][2].get("expect") == "ok", "tests 的期望字样往返不丢")

print("— 单边区间与 `-` 占位 —")
one = draft.parse_lines("json: o.json s.n - 110")
ok(not one["issues"] and one["acceptance"][0].get("max") == 110
   and "min" not in one["acceptance"][0], "`-` 是「这一头不设限」", one)

print("— 抽不出草稿时的那句话说得清 —")
msg = draft.explain_empty("随便写点什么")
ok("没有点名" in msg and "file:" in msg, "说明白为什么、能填哪几种", msg)

print()
print(f"验收草稿测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
