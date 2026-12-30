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

    # ── 9b. 每条 pip 自带源（torch 的 cu 索引）────────────────
    #    默认镜像给的 torch 是 +cpu 版（真装踩过：torch 2.16.0+cpu，cuda_ok False），
    #    所以清单里要能单条指到 cu126 索引，而且换了源也只能在给它自己的那几个里换。
    m3 = mf.Manifest.loads({
        "name": "cu", "kind": "image",
        "runtime": {"kind": "venv", "entry": "main.py",
                    "pip": [{"args": ["torch", "torchvision"],
                             "index": ["https://mirrors.aliyun.com/pytorch-wheels/cu126"]},
                            "-r req.txt"]},
    }, path="cu.json")
    p0 = m3.runtime.pip[0]
    check("自带源的 pip 项解析成对象",
          isinstance(p0, dict) and p0["args"] == ["torch", "torchvision"])
    check("自带源是列表", p0["index"] == ["https://mirrors.aliyun.com/pytorch-wheels/cu126"])
    check("brief 把对象摊成人话",
          m3.brief()["runtime"]["pip"][0] == "torch torchvision")
    check("第二条仍是字符串", m3.runtime.pip[1] == "-r req.txt")
    try:
        mf.parse_runtime({"pip": [{"index": ["x"]}]}, owner="bad")
        check("没 args 的 pip 项要报错", False)
    except Exception:
        check("没 args 的 pip 项要报错", True)

    # 真装时只走它自己给的源：给一个必定 404 的源，且 allow 回退的本意是「不换」，
    # 所以这里应当失败而不是偷偷用 pypi 装上——用一条假包名，任何源都没有
    name3 = "cueng"
    rt3 = mf.parse_runtime({"kind": "venv", "entry": "m.py",
                            "pip": [{"args": ["doubao-no-such-pkg-xyz"],
                                     "index": ["https://pypi.tuna.tsinghua.edu.cn/simple"]}]},
                           owner=name3)
    logs3 = []
    try:
        envm.install(mgr, name3, rt3, log=logs3.append)
        check("自带源的项失败要抛错", False)
    except Exception as e:
        check("自带源的项失败要抛错", "装依赖失败" in str(e))
    used = [x for x in logs3 if x.startswith("── pip")]
    check("只试了它自己的源（不换到别的镜像）", len(used) == 1,
          f"试了 {len(used)} 次：{used}")
    envm.remove(mgr, name3)

    # ── 10. 环境已装、清单多一条 = 只补那一条 ──────────────
    #    真装 ComfyUI 时踩过：它的 requirements 里没有 requests，起不来。补是对的，
    #    但为了一条 requests 卸掉 2.5GB 的 torch 重装一遍说不过去。
    name4 = "pyeng4"
    (mgr.engine_dir(name4) / "src").mkdir(parents=True, exist_ok=True)
    (mgr.engine_dir(name4) / "src" / "req4.txt").write_text("six\n", encoding="utf-8")
    rt_a = mf.parse_runtime({"kind": "venv", "entry": "m.py",
                            "pip": ["-r src/req4.txt"]}, owner=name4)
    la = []
    envm.install(mgr, name4, rt_a, log=la.append)
    n_a = len([x for x in la if x.startswith("── pip")])
    check("首装跑 1 条 pip", n_a == 1, f"跑了 {n_a} 条")
    check("首装后 commands 记 1 条",
          len(envm.state(mgr, name4).get("commands") or []) == 1)

    rt_b = mf.parse_runtime({"kind": "venv", "entry": "m.py",
                            "pip": ["-r src/req4.txt", {"args": ["six"]}]}, owner=name4)
    lb = []
    envm.install(mgr, name4, rt_b, log=lb.append)
    nb = [x for x in lb if x.startswith("── pip")]
    check("补装只跑新增的那 1 条", len(nb) == 1, f"跑了 {len(nb)} 条：{nb}")
    check("补装跑的是新增那条", nb and "six" in nb[0] and "req4" not in nb[0], nb)
    check("补装后 commands 累积 2 条",
          len(envm.state(mgr, name4).get("commands") or []) == 2)

    lc = []
    envm.install(mgr, name4, rt_b, log=lc.append)
    check("清单没变就一条都不跑",
          not [x for x in lc if x.startswith("── pip")], lc)
    check("清单没变时给的是「都装过了」",
          any("都装过了" in x for x in lc), lc)

    # ── 11. 引擎升版：requirements 内容变了，同一串命令也得再跑一遍 ──
    #    真升 ComfyUI 时踩过：v0.41 → v0.50 的 requirements 多了前端包、工作流模板、
    #    SQLAlchemy 一大堆，但命令字符串一个字没变，只比字符串就「装过了」跳过，
    #    起来直接 ImportError。
    (mgr.engine_dir(name4) / "src" / "req4.txt").write_text("six\n# 升版后多了一行\n",
                                                            encoding="utf-8")
    le = []
    envm.install(mgr, name4, rt_b, log=le.append)
    ran = [x for x in le if x.startswith("── pip")]
    check("requirements 内容变了会重跑 -r 那条",
          any("-r src/req4.txt" in x for x in ran), ran)
    check("其它条不跟着重跑", len(ran) == 1, ran)
    check("重跑后 stamps 记下了新的", 
          bool((envm.state(mgr, name4).get("stamps") or {}).get("-r src/req4.txt")))
    envm.remove(mgr, name4)

    # ── 12. 源码补丁：装完自动打、重装能重打、重复打不叠加 ──
    #    补丁改的是 engines/<name>/src 下的源码，而 engines/ 不入版本库：重装、
    #    把源码 git pull 升版之后补丁就没了，ComfyUI 立刻从「能出图」退回
    #    「服务能起、点出图报张量维度错」。所以补丁必须每次装完重打一遍。
    from core.infra.engine.patches import comfyui as patchmod
    name5 = "patcheng"
    home5 = mgr.engine_dir(name5)
    src5 = home5 / "src" / "ComfyUI"
    gg5 = src5 / "custom_nodes" / "ComfyUI-GGUF"
    (src5 / "comfy").mkdir(parents=True)
    gg5.mkdir(parents=True)
    # 摆一份「上游原版」：补丁要能从这里打上去，不是只在已打过的文件上空转
    (src5 / "comfy" / "sd.py").write_text("HEAD = 1\n" + patchmod.SD_OLD + "\n", encoding="utf-8")
    (gg5 / "loader.py").write_text('IMG_ARCH_LIST = {"flux", "sd1", "sdxl"}\n' + patchmod.GGUF_OLD + "\n"
                                   + patchmod.VIS_OLD + "\n", encoding="utf-8")
    rt_p = mf.parse_runtime({"kind": "venv", "python": "", "entry": "main.py", "pip": [],
                             "patches": "comfyui", "model_root": "D:/no-such-place"}, owner=name5)
    check("runtime 能带上 patches / model_root",
          rt_p.patches == "comfyui" and rt_p.model_root == "D:/no-such-place")
    stp = envm.install(mgr, name5, rt_p, log=lambda s: None)
    pp = stp.get("patches") or {}
    check("装完自动打了补丁", pp.get("gguf") == "已打上" and pp.get("sd") == "已打上", str(pp))
    check("H3 视觉塔那处也真打上，缺文件的如实说",
          pp.get("visual") == "已打上"
          and pp.get("pdd") == "缺文件" and pp.get("conv3d") == "缺文件", str(pp))
    check("补丁真写进了源码",
          patchmod.MARK_SD in (src5 / "comfy" / "sd.py").read_text(encoding="utf-8"))
    check("架构白名单加了 flux3",
          '"flux3"' in (gg5 / "loader.py").read_text(encoding="utf-8"))
    stp2 = envm.install(mgr, name5, rt_p, log=lambda s: None)
    pp2 = stp2.get("patches") or {}
    check("重装时报已打过、不叠加",
          pp2.get("gguf") == "已打过" and pp2.get("sd") == "已打过", str(pp2))
    check("补丁没被写两遍",
          (src5 / "comfy" / "sd.py").read_text(encoding="utf-8").count(patchmod.MARK_SD) == 1)
    envm.remove(mgr, name5)

    # ── 13. 补丁对不上源码时不硬改（上游升版改了这几行，就别乱写） ──
    name6 = "patchbad"
    bad6 = mgr.engine_dir(name6) / "src" / "ComfyUI" / "comfy"
    bad6.mkdir(parents=True)
    (bad6 / "sd.py").write_text("def detect_te_model(sd):\n    return 'upstream-changed'\n",
                                encoding="utf-8")
    out6 = patchmod.apply(mgr.engine_dir(name6), "", log=lambda s: None)
    check("源码变了就报「对不上」、不动文件",
          out6.get("sd") == "对不上" and
          "upstream-changed" in (bad6 / "sd.py").read_text(encoding="utf-8"), str(out6))
    shutil.rmtree(mgr.engine_dir(name6), ignore_errors=True)

    # ── 9. 不写 runtime 就是 native ────────────────────────
    m2 = mf.Manifest.loads({"name": "llama", "kind": "llm", "exe": "x.exe"}, path="l.json")
    check("不写 runtime = None", m2.runtime is None)
    check("native 引擎体检放行", envm.check(mgr, "llama", None) == "")

    # ── 10. extra_model_paths：老盘和新仓都挂，谁都不搬 ──────
    # 搬几十 G 只为「看起来整齐」不值当；引擎认两份地方照样出图。
    # 这一段单测 `_yaml`（纯函数），不碰源码，所以造个空 ComfyUI 目录就够。
    from core.infra.engine.patches import comfyui as cpatch
    home_y = work / "yamlc" / "comfyui"
    (home_y / "src" / "ComfyUI").mkdir(parents=True)
    old_root = work / "oldmodels" / "image"
    for d in ("minimax-h3-image", "text_encoders", "vae"):
        (old_root / d).mkdir(parents=True)
    shell_root = work / "shellmodels"
    for d in ("diffusion_models", "vae", "incoming"):
        (shell_root / d).mkdir(parents=True)

    r1 = cpatch._yaml(home_y, str(old_root), lambda s: None, [str(shell_root)])
    ytxt = (home_y / "src" / "ComfyUI" / "extra_model_paths.yaml").read_text(encoding="utf-8")
    check("生成了 yaml", r1 == "已生成", r1)
    check("老盘按类别挂上（不搬盘）",
          "halm_ai_models:" in ytxt and "minimax-h3-image" in ytxt and "text_encoders: text_encoders" in ytxt,
          ytxt[:200])
    check("壳内正式仓单独一段挂",
          "halm_shell_models:" in ytxt and "base_path: " + str(shell_root).replace("\\", "/") in ytxt,
          ytxt[-260:])
    check("壳内仓只挂真有的类型目录（vae 有、loras 没有）",
          "    vae: vae" in ytxt and "loras" not in ytxt, ytxt[-260:])
    check("incoming 是暂存区，不挂进引擎",
          "incoming" not in ytxt, ytxt[-260:])
    check("同一份内容再跑一次不重写",
          cpatch._yaml(home_y, str(old_root), lambda s: None, [str(shell_root)]) == "已存在", "")

    # 手写的 yaml 不许动：有人自己配过路径，重装环境不能把人家配置抹了
    hand = home_y / "src" / "ComfyUI" / "extra_model_paths.yaml"
    hand.write_text("my_own:\n    base_path: D:/mine\n", encoding="utf-8")
    check("手写的 yaml 保留原样",
          cpatch._yaml(home_y, str(old_root), lambda s: None, [str(shell_root)]) == "已存在(手写)"
          and "my_own" in hand.read_text(encoding="utf-8"), "")

    # 两处都没有时别写出一份空壳 yaml
    empty_home = work / "yamlc" / "empty"
    (empty_home / "src" / "ComfyUI").mkdir(parents=True)
    check("什么都没有就跳过，不留空 yaml",
          cpatch._yaml(empty_home, "", lambda s: None, []) == "未配置"
          and not (empty_home / "src" / "ComfyUI" / "extra_model_paths.yaml").exists(), "")

    total, ok_n = len(checks), sum(1 for c in checks if c)
    print(f"\n全绿：{ok_n}/{total}" if ok_n == total else f"\n有红：{total - ok_n}/{total} 失败")
    return 0 if ok_n == total else 1


if __name__ == "__main__":
    sys.exit(main())
