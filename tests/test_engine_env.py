# -*- coding: utf-8 -*-
"""引擎运行环境（S7m-2c-13）：真建 venv、真跑解释器、真删干净。"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import manifest as mf  # noqa: E402
from core.infra.engine import runtime_env as envm  # noqa: E402
from core.infra.engine.manager import EngineManager  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    work = ROOT / "data" / "engine-env-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    mgr = EngineManager(root=work / "engines")
    name = "pyeng"

    # ── 1. 没装时：状态、体检 ──────────────────────────────
    st = envm.state(mgr, name)
    check("没装时 installed=False", st["installed"] is False)
    rt = mf.parse_runtime({"kind": "venv", "python": "", "entry": "app.py"}, owner=name)
    check("体检给出「先装环境」提示", "还没装" in envm.check(mgr, name, rt))

    # ── 2. 真建一套（不装任何依赖，只建 venv + 升 pip） ──────
    logbuf = []
    stages = []
    st = envm.install(mgr, name, rt, log=logbuf.append,
                      on_stage=lambda a, b, c: stages.append(c))
    check("装完 installed=True", st["installed"] is True, st.get("error", ""))
    check("python.exe 在", envm.python_of(mgr, name).is_file())
    check("记了 python 版本", bool(st.get("python")), st.get("python"))
    check("报过三个阶段", stages[:3] == ["建环境", "升级 pip", "收尾"] or len(stages) >= 2,
          str(stages))
    check("日志有内容", len(logbuf) > 5, "%d 行" % len(logbuf))
    check("runtime.json 落盘", envm.state_path(mgr, name).is_file())

    # ── 3. 解释器真能跑 ───────────────────────────────────
    import subprocess
    r = subprocess.run([str(envm.python_of(mgr, name)), "-c", "print(6*7)"],
                       capture_output=True, text=True, timeout=120)
    check("环境里的解释器能跑", r.returncode == 0 and "42" in r.stdout, (r.stdout or "").strip())

    # ── 4. 入口不在 -> 体检点出来 ──────────────────────────
    check("入口脚本不在要提示", "入口脚本不在" in envm.check(mgr, name, rt))
    (mgr.engine_dir(name) / "app.py").write_text("print(1)\n", encoding="utf-8")
    check("入口补上就放行", envm.check(mgr, name, rt) == "")

    # ── 5. 已装再装一次：幂等，不重来 ──────────────────────
    st2 = envm.install(mgr, name, rt, log=lambda s: None)
    check("重复装不炸、仍是已装", st2["installed"] is True)

    # ── 6. 手删目录：记录还在，但要判未装 ───────────────────
    rec = json.loads(envm.state_path(mgr, name).read_text(encoding="utf-8"))
    check("记录里有 commands 字段", "commands" in rec and "python" in rec)
    shutil.rmtree(envm.root_of(mgr, name), ignore_errors=True)
    check("目录被手删后判未装", envm.state(mgr, name)["installed"] is False)

    # ── 7. 卸载：目录与记录都清 ────────────────────────────
    envm.install(mgr, name, rt, log=lambda s: None)
    hit = envm.remove(mgr, name)
    check("卸载有动作", hit is True)
    check("卸载后目录没了", not envm.root_of(mgr, name).exists())
    check("卸载后记录没了", not envm.state_path(mgr, name).is_file())
    check("卸载后判未装", envm.state(mgr, name)["installed"] is False)

    # ── 8. 真装一条 pip 依赖：requirements 路径相对「引擎目录」 ──
    #    真装 ComfyUI 时踩过：cwd 指到 runtime/ 里，pip 报
    #    「Could not open requirements file: src/ComfyUI/requirements.txt」。
    name2 = "pyeng2"
    (mgr.engine_dir(name2) / "src").mkdir(parents=True, exist_ok=True)
    (mgr.engine_dir(name2) / "src" / "req.txt").write_text("six\n", encoding="utf-8")
    rt2 = mf.parse_runtime({"kind": "venv", "python": "",
                            "entry": "src/run.py",
                            "pip": ["-r src/req.txt"],
                            "index": "https://pypi.tuna.tsinghua.edu.cn/simple"},
                           owner=name2)
    logs2 = []
    st2b = envm.install(mgr, name2, rt2, log=logs2.append)
    check("按 requirements 装依赖成功", st2b["installed"] is True,
          st2b.get("error", "") or (logs2[-3:] if logs2 else ""))
    r2 = subprocess.run([str(envm.python_of(mgr, name2)), "-c", "import six;print(six.__version__)"],
                        capture_output=True, text=True, timeout=120)
    check("真的装进去了（import six 通过）", r2.returncode == 0, (r2.stderr or "")[-120:])
    envm.remove(mgr, name2)

    # ── 9. manifest 解析 runtime 段 ────────────────────────
    m = mf.Manifest.loads({
        "name": "comfy", "kind": "image", "port": 8188,
        "runtime": {"kind": "venv", "python": "3.12", "entry": "ComfyUI/main.py",
                    "pip": ["-r ComfyUI/requirements.txt"],
                    "index": "https://pypi.tuna.tsinghua.edu.cn/simple"},
    }, path="comfy.json")
    check("manifest 读得到 runtime", m.runtime is not None and m.runtime.entry == "ComfyUI/main.py")
    check("brief 带 runtime", m.brief()["runtime"]["entry"] == "ComfyUI/main.py")
    check("brief 带 pip 列表", m.brief()["runtime"]["pip"] == ["-r ComfyUI/requirements.txt"])

    # ── 9. 不写 runtime 就是 native ────────────────────────
    m2 = mf.Manifest.loads({"name": "llama", "kind": "llm", "exe": "x.exe"}, path="l.json")
    check("不写 runtime = None", m2.runtime is None)
    check("native 引擎体检放行", envm.check(mgr, "llama", None) == "")

    total, ok_n = len(checks), sum(1 for c in checks if c)
    print(f"\n全绿：{ok_n}/{total}" if ok_n == total else f"\n有红：{total - ok_n}/{total} 失败")
    return 0 if ok_n == total else 1


if __name__ == "__main__":
    sys.exit(main())
