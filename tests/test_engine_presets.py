"""预设 / 来源合并 / 下载账本 / 握句柄 —— S7m-2c-10 那四件事的底账。

四组断言，除了最后那组要真起一个进程（起完自己杀掉），其余都不碰网络：

    1. `manifest._presets()`：`values` 那层可省、`_comment` 跳过、键不在
       `params` 里要报错（留个错的预设比没有更糟）；`Manifest.preset()`
       是「默认值打底 + 预设覆盖」再 normalize，假键给空表；
    2. `params.Param.skip_zero`：0 不许拼进命令行（`--n-cpu-moe 0` 对稠密
       模型是直接崩），非 0 照拼；`EngineManager` 的 preset 三件套
       load/save/apply，卸载时 `preset.txt` 与 `params.json` 一起留下；
    3. `sources.collect()`：引擎 / 启动器 / 别家端点三类各一行、合计对得上、
       `rows()` 摊平；`tasks` 账本的增删改与原子写；
    4. `launchers`：`.bat/.ps1/.exe` 的记账进程名说得对，`fire_tracked`
       握得住句柄就**不再 sleep + 做进程表差分**（settle=0 也照样拿到 pid）。

跑法：& .\\venv\\Scripts\\python.exe tests\\test_engine_presets.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import launchers                                  # noqa: E402
from core.infra import sources                              # noqa: E402
from core.infra.engine import params as pm                  # noqa: E402
from core.infra.engine import tasks as tk                   # noqa: E402
from core.infra.engine.manager import EngineManager         # noqa: E402
from core.infra.engine.manifest import Manifest, ManifestError  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


TMP = Path(tempfile.mkdtemp(prefix="halm_presets_"))


def _mf(presets=None, params=None, args=None) -> dict:
    raw = {"name": "demo", "label": "演示", "kind": "llm", "exe": "demo.exe",
           "args": list(args or []), "params": params if params is not None else [
               {"key": "ctx", "label": "上下文", "type": "int", "arg": "-c", "default": 4096},
               {"key": "ngl", "label": "GPU 层", "type": "int", "arg": "-ngl", "default": 99},
               {"key": "ncm", "label": "MoE 到 CPU", "type": "int", "arg": "--n-cpu-moe",
                "default": 0, "skip_zero": True},
               {"key": "threads", "label": "线程", "type": "int", "arg": "-t", "default": 8},
           ]}
    if presets is not None:
        raw["presets"] = presets
    return raw


print("— 清单里的预设 —")
m = Manifest.loads(_mf({"big": {"label": "大档", "note": "26 tok/s",
                       "values": {"ctx": 65536, "ncm": 40}},
               "small": {"label": "小档", "ngl": 11, "ctx": 65536},
               "_comment": "留给人看的"}))
chk("两条预设 + _comment 跳过", sorted(m.presets) == ["big", "small"], sorted(m.presets))
chk("预设值被 coerce 成 int", m.presets["big"]["values"]["ctx"] == 65536
    and m.presets["big"]["values"]["ncm"] == 40, m.presets["big"]["values"])
chk("values 省掉时键值直接读（小档）", m.presets["small"]["values"]["ngl"] == 11,
    m.presets["small"]["values"])
chk("brief 把预设带出去（只有 key/label/note）",
    [x["key"] for x in m.brief()["presets"]] == ["big", "small"]
    and "values" not in m.brief()["presets"][0], m.brief()["presets"])

_v = m.preset("big")
chk("preset() 默认打底 + 预设覆盖", _v["ctx"] == 65536 and _v["ncm"] == 40
    and _v["threads"] == 8, _v)
chk("preset() 出来的是整份值表（4 项）", set(_v) == {"ctx", "ngl", "ncm", "threads"}, set(_v))
chk("preset() 假键给空表", m.preset("nope") == {} and m.preset("") == {})

try:
    Manifest.loads(_mf({"bad": {"values": {"nope": 1}}}))
except ManifestError as e:
    chk("预设里写了 params 没有的键 → 报错", "nope" in str(e), str(e))
else:
    chk("预设里写了 params 没有的键 → 报错", False)

try:
    Manifest.loads(_mf({"bad": 5}))
except ManifestError as e:
    chk("预设不是对象 → 报错", "bad" in str(e), str(e))
else:
    chk("预设不是对象 → 报错", False)

print()
print("— skip_zero：0 不许进命令行 —")
_cmd = m.command_with(m.preset("big"))
chk("ncm=40 照拼", "--n-cpu-moe" in _cmd and _cmd[_cmd.index("--n-cpu-moe") + 1] == "40", _cmd)
_cmd2 = m.command_with(m.preset("small"))
chk("ncm 走默认 0 → 整项不出现", "--n-cpu-moe" not in _cmd2, _cmd2)
_cmd3 = m.command_with({"ncm": 0, "ngl": 0})
chk("显式填 0 也不出现", "--n-cpu-moe" not in _cmd3 and "-ngl" in _cmd3, _cmd3)
chk("skip_zero 随 brief 带出去", pm.Param.skip_zero is not None
    and any(p.brief()["skip_zero"] for p in m.params))
_nz = [p.brief() for p in m.params if p.brief()["skip_zero"]]
chk("只有那一项标了 skip_zero", len(_nz) == 1 and _nz[0]["key"] == "ncm", _nz)

print()
print("— 谁在用哪一档：manager 的 preset 三件套 —")
mgr = EngineManager(root=TMP / "engines")
mgr.save_params("demo", {"ctx": 2048})
chk("没选过预设 → 空串", mgr.load_preset("demo") == "")
mgr.save_preset("demo", "big")
chk("preset.txt 落盘了", mgr.preset_path("demo").name == "preset.txt"
    and mgr.load_preset("demo") == "big", mgr.preset_path("demo"))
chk("preset.txt 内容没有换行垃圾", mgr.preset_path("demo").read_text(encoding="utf-8") == "big")

_got = mgr.apply_preset(m, "demo", "small")
chk("apply_preset 写了参数", _got["ctx"] == 65536 and mgr.load_params("demo")["ngl"] == 11,
    mgr.load_params("demo"))
chk("apply_preset 记住是哪一档", mgr.load_preset("demo") == "small")
chk("假键 apply 给空表、不动盘",
    mgr.apply_preset(m, "demo", "nope") == {} and mgr.load_params("demo")["ngl"] == 11)

(mgr.engine_dir("demo") / "b1-cuda" / "nested").mkdir(parents=True, exist_ok=True)
(mgr.engine_dir("demo") / "b1-cuda" / "nested" / "x.bin").write_bytes(b"z" * 32)
_res = mgr.uninstall("demo", keep_params=True)
chk("卸载后 params.json 与 preset.txt 都留着",
    mgr.params_path("demo").exists() and mgr.preset_path("demo").exists(),
    sorted(p.name for p in mgr.engine_dir("demo").iterdir()))
chk("卸载不算「没删干净」", _res["gone"] and not _res["left"], _res)
chk("保留的参数还在", mgr.load_params("demo")["ngl"] == 11)
(mgr.engine_dir("demo") / "b2-cuda").mkdir(parents=True, exist_ok=True)
_res2 = mgr.uninstall("demo", keep_params=False)
chk("要连参数一起清就真清",
    not mgr.params_path("demo").exists() and not mgr.preset_path("demo").exists(), _res2)

print()
print("— 本机来源合并 —")
w_cfg = {"launchers": [
    {"label": "别人的启动器", "path": "D:\\x\\run.bat", "probe": "http://127.0.0.1:9999/v1"},
], "providers": {
    "local": {"base_url": "http://127.0.0.1:8686/v1"},
    "strata": {"label": "Strata", "base_url": "http://127.0.0.1:8080/v1"},
    "remote": {"label": "远端", "base_url": "https://api.example.com/v1"},
}}


class _Eng:
    """一台假引擎：只带 manifest，够 overview.describe 画一行用。"""
    manifest = Manifest.loads(_mf())


class _Reg:
    def names(self):
        return ["demo"]

    def all(self):
        return [_Eng()]

    def get(self, n):
        return _Eng() if n == "demo" else None


class _Mgr:
    def load_params(self, n):
        return {}

    def load_preset(self, n):
        return ""

    def current_version(self, n):
        return None

    def current(self, n):
        return None

    def versions(self, n):
        return []

    def resolve_server_path(self, *a, **k):
        return ""

    def size_of(self, n):
        return 0


_got = sources.collect(_Reg(), _Mgr(), w_cfg)
chk("三类来源都在", [len(_got[k]) for k in sources.KINDS] == [1, 1, 1],
    [len(_got[k]) for k in sources.KINDS])
chk("合计 = 三类之和", _got["totals"]["sources"] == 3 and _got["totals"]["engines"] == 1,
    _got["totals"])
chk("引擎行标了 source=engine", _got["engines"][0]["source"] == "engine")
chk("启动器行带端口与备注", _got["launchers"][0]["port"] == 9999
    and "探活" in _got["launchers"][0]["note"], _got["launchers"][0])
chk("远端那家不算本机来源", [r["name"] for r in _got["providers"]] == ["strata"],
    [r["name"] for r in _got["providers"]])
chk("providers 行认出端口", _got["providers"][0]["port"] == 8080, _got["providers"][0])
chk("rows() 摊平 3 行且保留 source",
    [r["source"] for r in sources.rows(_got)] == ["engine", "launcher", "provider"],
    [r["source"] for r in sources.rows(_got)])
chk("空配置也给四个零", sources.collect(_Reg(), _Mgr(), {})["totals"]["launchers"] == 0)

print()
print("— 下载账本 —")
db = TMP / "downloads.json"
_t = []
_a = tk.add(_t, "Qwen4 IQ2_XS", "http://x/a.gguf", "D:\\m\\a.gguf", sha256="ab")
chk("add 落了一条排队", len(_t) == 1 and _t[0]["state"] == "排队" and _t[0]["id"] == _a["id"])
chk("名字空就用文件名", tk.add(_t, "", "http://x/b.bin", "D:\\m\\b.bin")["name"] == "b.bin")
chk("update 改进度", tk.update(_t, _a["id"], state="下载中", done=10, size=100)
    and tk.find(_t, _a["id"])["state"] == "下载中")
chk("update 不认识的键不写进去", tk.update(_t, _a["id"], evil=1)
    and "evil" not in tk.find(_t, _a["id"]))
chk("pending 只算排队/下载中", len(tk.pending(_t)) == 2, [x["state"] for x in tk.pending(_t)])
tk.update(_t, _a["id"], state="完成")
chk("clear_done 只清完成的", tk.clear_done(_t) == 1 and len(_t) == 1, len(_t))
chk("drop 删掉那条", tk.drop(_t, _t[0]["id"]) and not _t)

_keep = []
tk.add(_keep, "留一条", "http://x/c", "D:\\m\\c")
tk.save(_keep, db)
chk("save 落成 {tasks:[...]}", json.loads(db.read_text(encoding="utf-8"))["tasks"][0]["name"] == "留一条")
chk("没有 .tmp 残留", not (db.with_suffix(".json.tmp")).exists(), db.parent.name)
chk("load 读得回来", [x["name"] for x in tk.load(db)] == ["留一条"])
db.write_text("{坏 json", encoding="utf-8")
chk("坏账本当空的（页面照样开得起）", tk.load(db) == [])
chk("没有账本也给空的", tk.load(TMP / "nope.json") == [])
chk("脏 state 归成排队", tk._clean({"state": "瞎写"})["state"] == "排队")
chk("fmt_size 到 GB", tk.fmt_size(0) == "0 B" and tk.fmt_size(1536) == "1.5 KB"
    and tk.fmt_size(5 * 1024 ** 3) == "5.0 GB", tk.fmt_size(5 * 1024 ** 3))
chk("fmt_speed 没数给破折号", tk.fmt_speed(0) == "—" and tk.fmt_speed(1024) == "1.0 KB/s")

print()
print("— 起进程：握得住句柄就别猜 —")
chk(".bat 记 cmd.exe", launchers._proc_name("D:\\x\\run.bat", object()) == "cmd.exe")
chk(".cmd 也记 cmd.exe", launchers._proc_name("run.CMD", object()) == "cmd.exe")
chk(".ps1 记 powershell.exe", launchers._proc_name("D:\\x\\start.ps1", object()) == "powershell.exe")
chk(".exe 记文件名", launchers._proc_name("D:\\x\\llama-server.exe", object()) == "llama-server.exe")
chk("没句柄时进程名给空", launchers._proc_name("D:\\x\\a.lnk", None) == "")

_sp = TMP / "sleepy.ps1"
_sp.write_text("Start-Sleep -Seconds 12\n", encoding="utf-8")
_cfg = {}
_t0 = time.time()
_ok, _msg, _pids = launchers.fire_tracked(_cfg, str(_sp), settle=0)
_wall = time.time() - _t0
chk("ps1 起得来", _ok and len(_pids) == 1 and _pids[0] > 0, (_ok, _msg, _pids))
chk("握句柄就不 sleep（settle=0 也不等进程表那 1.5s）", _wall < 1.2, round(_wall, 2))
chk("账上记了这个 pid + 进程名",
    _cfg.get(launchers.PID_KEY, {}).get(launchers.launch_key(str(_sp)))
    == [{"pid": _pids[0], "name": "powershell.exe"}], _cfg.get(launchers.PID_KEY))
chk("spawned_pid 取得到", launchers.spawned_pid(_cfg, str(_sp)) == _pids[0])
chk("Popen 起来的 ps1 真的在跑",
    subprocess.run(["tasklist", "/FI", f"PID eq {_pids[0]}"], capture_output=True,
                   text=True).stdout.count(str(_pids[0])) == 1, _pids[0])
subprocess.run(["taskkill", "/PID", str(_pids[0]), "/F"], capture_output=True)

_ok2, _m2, _p2 = launchers.fire_tracked({}, str(TMP / "没有这个.bat"), settle=0)
chk("路径不存在就不记账", not _ok2 and _p2 == [] and "找不到" in _m2, _m2)
_ok3, _m3, _p3 = launchers.fire_tracked({}, "  ", settle=0)
chk("空路径说得清", not _ok3 and "没填路径" in _m3, _m3)

print()
print("— 真清单：两档预设能摊成两条不同命令行 —")
_real = ROOT / "core" / "infra" / "engine" / "manifests" / "llama-server.json"
rm = __import__("core.infra.engine.manifest", fromlist=["load"]).load(
    _real, root=ROOT, models=r"D:\AI-Models")
chk("真清单有 qwen4u / qwen4iq2 两档", sorted(rm.presets) == ["qwen4iq2", "qwen4u"],
    sorted(rm.presets))
_a1 = rm.command_with(rm.preset("qwen4u"))
_a2 = rm.command_with(rm.preset("qwen4iq2"))
chk("qwen4u：缓存 5632 + MoE 40 层到 CPU",
    "--moe-cache-mib" in _a1 and _a1[_a1.index("--moe-cache-mib") + 1] == "5632"
    and _a1[_a1.index("--n-cpu-moe") + 1] == "40", _a1)
chk("qwen4iq2：MoE 11 层、没有缓存那一项",
    _a1 != _a2 and _a2[_a2.index("--n-cpu-moe") + 1] == "11"
    and "--moe-cache-mib" not in _a2, _a2)
chk("两档都 64K 上下文", _a1[_a1.index("-c") + 1] == "65536"
    and _a2[_a2.index("-c") + 1] == "65536")
chk("两档都带 mmproj", "--mmproj" in _a1 and "--mmproj" in _a2)
chk("brief 里两档都有 label 和 note",
    all(x["label"] and x["note"] for x in rm.brief()["presets"]), rm.brief()["presets"])

shutil.rmtree(TMP, ignore_errors=True)
print()
if not all(checks):
    print(f"有失败（{checks.count(False)} 个）")
    raise SystemExit(1)
print(f"全绿：{len(checks)} 项")
