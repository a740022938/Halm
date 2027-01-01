# -*- coding: utf-8 -*-
"""引擎运行环境（S7m-2c-13）：给需要 Python 的引擎自建一套独立 venv。

**为什么单独一层**
    llama-server / sd-server 是单 exe，起就完了。ComfyUI 这类是 Python 工程：
    要有解释器、要有 torch、要有它自己那份 requirements。把 torch 装进壳的
    `D:/Halm/venv`（1.06GB，只有 PySide6/pillow/requests/numpy）会把它撑到
    4~5GB，更糟的是 ComfyUI 的 requirements 会动 numpy/pillow 这类**两边共用**
    的包——壳的界面能开、点功能才报错，这种坏法最难查。

    所以环境跟引擎一样，一台一份、装在 `engines/<name>/runtime/`，卸载 = 删目录。
    这和「各链路物理隔离、不共用依赖」是同一条规矩。

**manifest 怎么写**（只在这台引擎需要环境时写）
    "runtime": {
      "kind":  "venv",
      "python": "3.12",                       // 空 = 用壳自己的解释器
      "entry": "ComfyUI/main.py",             // 相对环境根目录的入口脚本
      "pip":   ["-r ComfyUI/requirements.txt"],  // 逐条 pip install 的参数
      "index": "https://pypi.tuna.tsinghua.edu.cn/simple"
    }

**落盘**
    engines/<name>/runtime/        venv 本体（Scripts/python.exe）
    engines/<name>/runtime.json    装了什么：python 版本、命令、时间、结果
    runtime/ 与运行时目录并列，`uninstall` 只删版本目录，环境要单独删——
    所以卸载环境是这里自己的 `remove()`。

**pip 为什么不走 fetch 门面**
    pip 不是「下一个文件」，它是「解依赖树 + 装包」：要读 index 的 JSON、
    选 wheel、校验 hash、写 dist-info。接管它的传输层等于写一个 PEP 503 代理，
    太重且没收益。这里只做两件事：镜像可配（`index`）+ 失败自动换一个镜像
    重试一次，剩下的交给 pip。
"""
from __future__ import annotations

import json
import hashlib
import importlib
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

_NO_WINDOW = 0
if os.name == "nt":
    _NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# 国内常用镜像，按顺序试（第一个就是 manifest 里写的那个）
FALLBACK_INDEX = (
    "https://pypi.tuna.tsinghua.edu.cn/simple",
    "https://mirrors.aliyun.com/pypi/simple",
    "https://pypi.org/simple",
)


class EnvError(RuntimeError):
    """装环境失败。消息是给人看的一句话。"""


def root_of(manager, name: str) -> Path:
    """这台引擎的环境根目录：engines/<name>/runtime/"""
    return Path(manager.engine_dir(name)) / "runtime"


def state_path(manager, name: str) -> Path:
    return Path(manager.engine_dir(name)) / "runtime.json"


def python_of(manager, name: str) -> Path:
    """环境里的解释器（Windows 是 Scripts/python.exe）。"""
    return root_of(manager, name) / "Scripts" / "python.exe"


def state(manager, name: str) -> dict:
    """环境现状：装了没、哪个版本、装的什么。

    以 runtime.json 为准，但要同时确认 python.exe 还在——用户手删过目录时，
    记录还在文件却没了，界面不能还显示「已装」。
    """
    py = python_of(manager, name)
    out = {"installed": False, "path": str(root_of(manager, name)),
           "python": "", "created": "", "commands": [], "stamps": {}, "patches": {}, "error": ""}
    sp = state_path(manager, name)
    try:
        with open(sp, "r", encoding="utf-8") as f:
            rec = json.load(f)
        if isinstance(rec, dict):
            out.update({k: rec.get(k, out[k]) for k in out})
    except (OSError, ValueError):        # silent-ok: 没有记录就当没装过
        rec = {}
    out["installed"] = bool(py.is_file() and rec)
    return out


def _write_state(manager, name: str, rec: dict) -> None:
    p = state_path(manager, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = str(p) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def own_python() -> str:
    """壳自己的解释器——**打包态不能拿 `sys.executable`**。

    源码树下 `sys.executable` 是 `venv\\Scripts\\python.exe`，能 `-m venv`；
    打包后它是 `Halm.exe`，`Halm.exe -m venv <dir>` 会**又拉起一个壳实例**
    （app.py 只认「第一个参数是 .py」的 runpy 分支，`-m` 落到正常启动），
    进程就一直挂着等超时——2026-12-31 在 dist 里点「安装浏览器」现场撞过：
    `[1/4] 建环境` 卡死 20 分钟，父进程下多出一个 Halm.exe 子壳。
    所以打包版自带一份母本解释器在 `<壳根>\\python\\`（build.ps1 从
    `venv\\_base\\python313` 拷），这里只认它；少了就报错，不许退回 Halm.exe。
    """
    if getattr(sys, "frozen", False):
        cand = Path(sys.executable).resolve().parent / "python" / "python.exe"
        if cand.is_file():
            return str(cand)
        raise EnvError(
            "打包版缺「建环境用的 Python」：壳根下的 python\\python.exe 不在。"
            "重装壳；或把源码树的 venv\\_base\\python313 整目录拷成 <壳根>\\python。")
    return sys.executable


def _base_python(want: str) -> str:
    """拿一个用来建 venv 的基础解释器。

    want 为空 → 壳自己的（源码树下 `sys.executable` 是 venv 里的 python，
    `-m venv` 会顺着它的 base 建，套一层没有意义但无害；打包态见 own_python()）。
    want 给了版本 → Windows 上先试 `py -3.12`，再试 PATH 里的 `python3.12`。
    """
    want = str(want or "").strip()
    if not want:
        return own_python()
    ver = want if re.fullmatch(r"\d+\.\d+", want) else ""
    if os.name == "nt":
        try:
            r = subprocess.run(["py", "-" + ver, "-c", "import sys;print(sys.executable)"],
                               capture_output=True, text=True, timeout=20,
                               creationflags=_NO_WINDOW)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except (OSError, subprocess.SubprocessError):   # silent-ok: 没有 py 启动器就继续找
            pass
    for cand in ("python" + ver, "python" + ver.replace(".", "")):
        p = shutil.which(cand)
        if p:
            return p
    raise EnvError(f"这台机器上找不到 Python {want}：装一个，或把 manifest 里 "
                   f"runtime.python 留空改用壳自己的解释器")


def _run(cmd, log, stop_event=None, cwd=None, timeout=None) -> int:
    """跑一条命令，逐行喂给 log(text)。返回退出码。

    **两点必须留**：
    1. 超时用独立看门狗线程，不在主循环里判——主循环的 `for line in p.stdout`
       会一直阻塞在「等下一条输出」上，pip 卡在解析依赖时一句都不吐，
       靠循环里判时间根本走不到。
    2. stop 也在这里认：用户点「停止」时立刻杀，不留半装的环境。
    """
    p = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                         errors="replace", bufsize=1, creationflags=_NO_WINDOW)

    if timeout:
        def _watch():
            try:
                p.wait(timeout)
            except subprocess.TimeoutExpired:
                try:
                    p.kill()
                except OSError:          # silent-ok: 已经退出就没什么可杀
                    return
                log("（超过 %d 秒没动静，已中断）" % timeout)

        threading.Thread(target=_watch, daemon=True).start()

    try:
        for line in p.stdout:
            if stop_event is not None and stop_event.is_set():
                try:
                    p.kill()
                except OSError:          # silent-ok: 已退出就没什么可杀
                    pass
                break
            log(line.rstrip())
    finally:
        try:
            p.stdout.close()
        except Exception:                # silent-ok: 管道关闭失败不改变结果
            pass
        p.wait()
    return p.returncode


def install(manager, name: str, runtime, log=None, stop_event=None,
            on_stage=None) -> dict:
    """照着 manifest 的 runtime 段把环境装起来。返回最新的 state()。

    runtime 是 `manifest.Runtime`（或同等字段的 dict）。`log(text)` 收实时输出，
    `on_stage(step, total, label)` 报阶段（建环境 / 升 pip / 装依赖）。
    """
    rt = runtime
    kind = str(getattr(rt, "kind", "") or (rt.get("kind") if isinstance(rt, dict) else "") or "venv")
    if kind != "venv":
        raise EnvError(f"不认识的环境类型：{kind}")
    get = (lambda k, d="": rt.get(k, d)) if isinstance(rt, dict) else \
        (lambda k, d="": getattr(rt, k, d))

    log = log or (lambda s: None)
    on_stage = on_stage or (lambda step, total, label: None)
    root = root_of(manager, name)
    py = python_of(manager, name)
    cmds = list(get("pip", []) or [])
    fresh = not py.is_file()

    # 环境已经在的时候不是直接返回，而是**只补清单里还没装过的那几条**：
    # 加了插件、引擎升版要求新依赖，都是「环境已装、清单多一条」的场景，
    # 让用户为此卸掉 2.5GB 的 torch 重装一遍说不过去。
    #
    # 判断不只是看命令字符串，还看 `-r` 指的那个文件变了没：引擎升版时
    # `-r requirements.txt` 一个字都没改，内容却多了一堆包（v0.50 多了前端包、
    # 工作流模板、SQLAlchemy、alembic、av…），只比字符串就会「全都装过了」跳过。
    done_before = {}
    if not fresh:
        rec0 = state(manager, name)
        old_stamps = rec0.get("stamps") or {}
        for line in (rec0.get("commands") or []):
            done_before[str(line)] = str(old_stamps.get(str(line)) or "")
        engine_home0 = str(Path(manager.engine_dir(name)))
        todo0 = []
        for c in cmds:
            line = _text(c)
            if line not in done_before:
                todo0.append(line)
            elif (done_before[line] or "") != _stamp(engine_home0, _args_of(c)):
                todo0.append(line)          # 文件变了（升级了源码），得再跑一遍
        if not todo0:
            log("环境就绪，清单里的 %d 条依赖都装过了：%s" % (len(cmds), root))
            patched = _apply_patches(engine_home0, get, log)
            if patched:
                rec0 = dict(rec0)
                rec0["patches"] = patched
                _write_state(manager, name, rec0)
            return rec0
        log("环境已在：%s。清单里有 %d 条要装/要刷：" % (root, len(todo0)))
        for t in todo0:
            log("  + %s" % t)
        index0 = str(get("index", "") or "")
        indexes = ([index0] if index0 else []) + [i for i in FALLBACK_INDEX if i != index0]
    else:
        root.parent.mkdir(parents=True, exist_ok=True)
        if root.exists():
            shutil.rmtree(root, ignore_errors=True)
        indexes = []

    base = "" if not fresh else _base_python(get("python", ""))
    if fresh:
        log("基础解释器：%s" % base)
        # 1/3 建 venv
        on_stage(1, 3, "建环境")
        rc = _run([base, "-m", "venv", str(root)], log, stop_event, timeout=600)
        if rc != 0 or not py.is_file():
            raise EnvError(f"建 venv 失败（退出码 {rc}）")
        log("环境建好：%s" % py)

        index = str(get("index", "") or "")
        indexes = ([index] if index else []) + \
            [i for i in FALLBACK_INDEX if i != index]

        # 2/3 升 pip（老 pip 认不出新 wheel 的标签，会白装一遍）
        on_stage(2, 3, "升级 pip")
        _run([str(py), "-m", "pip", "install", "--upgrade", "pip", "--disable-pip-version-check"],
             log, stop_event, timeout=900)

    # 3/3 装依赖：逐条 pip 参数；每条失败就换个镜像重试一次
    #   cwd 用**引擎目录**（不是 venv 根）：manifest 里写的是
    #   `src/ComfyUI/requirements.txt` 这种相对引擎目录的路径。真装时踩过这一脚：
    #   cwd 指到 runtime/ 里，pip 报 "Could not open requirements file"。
    engine_home = str(Path(manager.engine_dir(name)))
    todo = [_text(c) for c in cmds if fresh or
            _text(c) not in done_before or
            (done_before.get(_text(c)) or "") != _stamp(engine_home, _args_of(c))]
    on_stage(3, 3, "装依赖" if todo else "收尾")
    done_cmds = list(done_before)
    stamps = dict(done_before)
    for i, item in enumerate(cmds):
        # 每条可以是 "参数串"，也可以是 {"args": [...], "index": [...]}。
        # 自带源的就是自带源，**失败了也不退到通用镜像**：cu126 的 torch 换到
        # pypi 会静默装回 CPU 版——假成功比失败更难查。
        if isinstance(item, dict):
            args, own = list(item.get("args") or []), list(item.get("index") or [])
        else:
            args, own = _split(item), []
        if not args:
            continue
        line = " ".join(str(a) for a in args)
        if not fresh and line in done_before and \
                (done_before[line] or "") == _stamp(engine_home, args):
            continue                      # 上一轮装过、文件也没变，这轮不动它
        pool = own if own else list(indexes)
        ok = False
        last = ""
        for idx in pool:
            # 通用条目一次就把其余镜像都挂成 extra-index：清华缺的包（比如
            # comfyui-workflow-templates-media-assets）能从 pypi 补上，不用整条
            # 换源重来一遍——真踩过：整条换到阿里源后，某个 whl 的 CDN 卡死，
            # 五分钟一个字不输出。自带索引的条目不许挂 extra（cu126 混进 pypi
            # 的 CPU 版就白装了）。
            head = [str(py), "-m", "pip", "install", "--disable-pip-version-check",
                    "-i", idx]
            if not own:
                for extra in FALLBACK_INDEX:
                    if extra != idx:
                        head += ["--extra-index-url", extra]
            log("── pip %s（源 %s）" % (line, idx))
            rc = _run(head + [str(a) for a in args], log, stop_event,
                      cwd=engine_home, timeout=7200)
            if rc == 0:
                ok = True
                break
            last = f"退出码 {rc}"
            if stop_event is not None and stop_event.is_set():
                break
            log("（这条失败：%s，换下一个源）" % last)
        if not ok:
            raise EnvError(f"装依赖失败：pip {line}（{last}）")
        done_cmds.append(line)
        stamps[line] = _stamp(engine_home, args)

    rec = {"python": _version_of(py), "base": base, "entry": str(get("entry", "")),
           "commands": done_cmds, "stamps": stamps,
           "patches": _apply_patches(engine_home, get, log),
           "created": time.strftime("%Y-%m-%d %H:%M:%S"),
           "index": indexes[0] if indexes else ""}
    _write_state(manager, name, rec)
    log("环境就绪：Python %s" % rec["python"])
    return state(manager, name)


def _apply_patches(engine_home: str, get, log) -> dict:
    """装完依赖把引擎源码补丁重打一遍，返回每处的结果。

    **为什么每次都重打**：补丁改的是 `engines/<name>/src/...` 里的源码，而
    engines/ 不入版本库——重装环境、把源码 git pull 升版，补丁就没了。补丁
    一丢，ComfyUI 就是「服务能起、点出图报错」，而且报的是很难懂的张量维度错。
    manifest 的 runtime.patches 写模块名（如 "comfyui"），模块放
    `core/infra/engine/patches/` 下，入版本库。

    补丁失败不抛错、不阻断安装：环境本身是好的，装完能起服务。但结果要写进
    state 的 patches 字段并在日志里明说，免得又变成没人知道的静默降级。
    """
    name = str(get("patches", "") or "")
    if not name:
        return {}
    try:
        mod = importlib.import_module("core.infra.engine.patches." + name)
        # 壳自己的模型正式仓一并交给补丁：老盘走清单的 model_root，新盘走这里。
        # 两处都挂，谁都不搬——搬几十 G 只为整齐不值得。
        from core.infra import config as _shellcfg
        shell_models = str(_shellcfg.ROOT / "models")
        # #52：`model_root` 现在可以写 `${MODELS}/image` 这类占位（清单里不再写死
        # 作者机的 D:\AI-Models）。展开用 manifest 那一套，作者机行为不变。
        from core.infra.engine import manifest as _mani
        root_text = _mani.expand(str(get("model_root", "") or ""))
        out = mod.apply(engine_home, root_text,
                        log=log, extra_roots=[shell_models]) or {}
        if out:
            log("源码补丁：%s" % "、".join("%s=%s" % (k, v) for k, v in out.items()))
        return out
    except Exception as e:                                  # 补丁不该拖垮装环境
        err = "%s: %s" % (type(e).__name__, e)
        log("源码补丁没打上（环境本身可用）：%s" % err)
        return {"error": err}


def _split(args: str) -> list:
    """把 "-r req.txt" 这类字符串拆成参数。只按空白拆，够用且不引 shell。"""
    return [x for x in re.split(r"\s+", str(args).strip()) if x]


def _text(item) -> str:
    """一条 pip 步骤的人话（字符串原样，对象摊成参数串）。"""
    if isinstance(item, dict):
        return " ".join(str(a) for a in (item.get("args") or ()))
    return str(item)


def _args_of(item) -> list:
    """取一条 pip 步骤的参数列表（字符串按空白拆，对象取 args）。"""
    if isinstance(item, dict):
        return [str(a) for a in (item.get("args") or [])]
    return _split(item)


def _stamp(engine_home: str, args) -> str:
    """这条 pip 参数里 `-r` 指向的文件的「大小+修改时间」，短哈希。

    用来回答「requirements 变了没」：引擎升版时命令字符串一个字不改，
    文件内容却会多出一堆包。只比命令串就会当成「装过了」直接跳过。
    """
    parts = []
    args = [str(a) for a in (args or [])]
    for i, a in enumerate(args):
        p = ""
        if a in ("-r", "--requirement") and i + 1 < len(args):
            p = args[i + 1]
        elif a.startswith("--requirement="):
            p = a.split("=", 1)[1]
        elif a.startswith("-r") and len(a) > 2:
            p = a[2:]
        if not p:
            continue
        fp = Path(engine_home) / p
        try:
            st = fp.stat()
            # 用纳秒：同一秒内改两次文件，秒级精度看不出变化，会误判成「没变」
            parts.append("%s:%d:%d" % (fp.name, st.st_size, st.st_mtime_ns))
        except OSError:                   # silent-ok: 文件不在就记一条，下次还会重跑
            parts.append("%s:missing" % fp.name)
    if not parts:
        return ""
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]


def _version_of(py: Path) -> str:
    try:
        r = subprocess.run([str(py), "-c", "import platform;print(platform.python_version())"],
                           capture_output=True, text=True, timeout=30,
                           creationflags=_NO_WINDOW)
        return (r.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):   # silent-ok: 拿不到版本不影响装没装
        return ""


def remove(manager, name: str) -> bool:
    """卸掉这套环境（引擎本体不动）。返回是否真的删了什么。"""
    root = root_of(manager, name)
    sp = state_path(manager, name)
    hit = False
    if root.exists():
        shutil.rmtree(root, ignore_errors=True)
        hit = True
    if sp.exists():
        try:
            os.remove(sp)
            hit = True
        except OSError:                  # silent-ok: 记录删不掉，下次 state() 会按 python 不在判未装
            pass
    return hit


def check(manager, name: str, runtime) -> str:
    """起引擎前的体检：返回空串 = 可以起；否则是提示给人看的那句话。"""
    rt = runtime
    kind = str(getattr(rt, "kind", "") or (rt.get("kind") if isinstance(rt, dict) else "") or "")
    if kind != "venv":
        return ""
    get = (lambda k, d="": rt.get(k, d)) if isinstance(rt, dict) else \
        (lambda k, d="": getattr(rt, k, d))
    if not python_of(manager, name).is_file():
        return "这台引擎要 Python 环境，还没装（参数页「安装环境」）"
    entry = str(get("entry", "") or "")
    if entry:
        path = Path(manager.engine_dir(name)) / entry
        if not path.is_file():
            return f"环境在，但入口脚本不在：{path}"
    return ""
