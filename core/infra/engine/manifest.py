"""侧车引擎的 manifest：一台引擎怎么起、听哪个口、健康怎么判、怎么停。

**为什么是数据不是代码**：现在每加一台侧车（llama-server、sd-server、以后换 vLLM）
都得改 `launchers.py` 或 `supervisor.py` 里的分支。写成 manifest 后：
加一台＝往 `manifests/` 扔一份 json；改路径/端口＝改 json，不动 Python。

**字段（只留必需与常用，别造大而全的 schema）**：

    name     唯一名（文件名即名，可不填）
    label    人看的名字
    kind     llm / image / audio / other（只用于分组与图标，不参与逻辑）
    exe      可执行文件（可以是 .bat/.exe；支持 ${ROOT} ${MODELS} 占位）
    binary   引擎包里那个可执行文件名（如 llama-server.exe）；S7m-2c 起，真实
             server_path 由「激活指针的 tag-variant 目录 + binary」推导，不再手写
    args     参数列表（支持同样的占位）
    params   可调参数：一段 [{key,label,type,arg,default,...}]，界面上照它长表单，
             改完的值由 `params.build_args()` 拼到 args 后面（S7m-2c-3）
    release  发布源：{repo, tag_re, variant, assets[], mirrors[]}，界面据此问「最新
             是哪版」并一键装（S7m-2c-4a）；不写就只能手工把包放进 engines/
    port     监听端口（健康探测按它拼 url）
    host     监听地址，默认 127.0.0.1（S8-3b；远端引擎要写自己的 host）
    health   健康路径，默认 /health
    transport 协议：openai-compat（讲 /v1/chat/completions 那一套）/ native（自家端点）/
             空（没有协议，纯进程）。S8-3b 起 registry 靠它选适配器，加引擎才真的
             「只写一份 manifest」
    capabilities 这台引擎协议上支持哪些能力（chat / embed / image_gen / …）；
             不写按 kind 推（llm→chat，image→image_gen，audio→asr）
    timeout  探活超时秒数，默认 30
    cwd      工作目录（可选，支持占位）
    deps     起它之前要先起谁（名字列表；supervisor 逆序关）
    env      额外环境变量（可选）
    stop     怎么停：ctrl_c（默认，先发 Ctrl+Break 请它自己收尾）/ kill（不试，直接硬杀）/
             manual（只能人手动关，壳不碰）。S7m-2c-13p 起 ctrl_c 是真的会执行了
    note     一句话说明（给界面 tooltip）

**占位**只认两个：`${ROOT}`＝仓库根，`${MODELS}`＝模型目录（默认 `D:\\AI-Models`，
读配置 `models_dir` 可覆盖）。**不做任意表达式**——manifest 是数据，
不许在里面写能执行的东西（这台机器上跑的是用户自己的盘，不给它这个口）。
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from core.infra.engine import params as pm
from core.infra.engine import release as rl

KINDS = ("llm", "image", "audio", "other")
STOPS = ("kill", "ctrl_c", "manual")
# 引擎能力标签（S8-3b，方案 §12.4）：只用于「选引擎 + UI 分组」，与授权令牌是两套命名空间。
# 与 `kind` 的分工：kind 是「这台是干什么的」粗分类，capabilities 是「协议上支持哪些调用」。
CAPS = ("chat", "reason", "embed", "rerank", "vision",
        "image_gen", "image_edit", "asr", "tts")
# kind → 缺省能力（manifest 不写 capabilities 时按它推）
KIND_CAPS = {"llm": ("chat",), "image": ("image_gen",), "audio": ("asr",), "other": ()}
# 讲什么协议；空串 = 没协议（纯进程，只探活）
TRANSPORTS = ("openai-compat", "native", "")
_PLACE = re.compile(r"\$\{(ROOT|MODELS)\}")


class ManifestError(ValueError):
    """manifest 写错了。带上文件名与原因，别只说「格式不对」。"""


RUNTIME_KINDS = ("venv",)


@dataclass
class Runtime:
    """这台引擎要的 Python 环境（S7m-2c-13，`core.infra.engine.runtime_env` 消费）。

    不写这段就是 `native`（单 exe，llama-server / sd-server 都这样）。
    """
    kind: str = "venv"
    python: str = ""            # 空 = 用壳自己的解释器
    entry: str = ""             # 相对环境根目录的入口脚本（如 ComfyUI/main.py）
    pip: tuple = ()             # 逐条 pip install：str，或 {"args": [...], "index": [...]}
    index: str = ""             # 整段共用的 pip 镜像
    patches: str = ""           # 装完要打的源码补丁模块名（core/infra/engine/patches/<名>.py）
    model_root: str = ""        # 本机模型目录，注入引擎的额外搜索路径

    def brief(self) -> dict:
        return {"kind": self.kind, "python": self.python, "entry": self.entry,
                "pip": [pip_text(x) for x in self.pip], "index": self.index,
                "patches": self.patches, "model_root": self.model_root}


def pip_text(item) -> str:
    """一条 pip 步骤的人话（界面、日志都用它）。"""
    if isinstance(item, dict):
        return " ".join(str(a) for a in (item.get("args") or ()))
    return str(item)


def parse_pip_one(raw, owner: str, i: int):
    """str → 整条原样；{args, index} → 规整成 dict。index 可以是 str 或 list。"""
    if isinstance(raw, str):
        if not raw.strip():
            raise ManifestError(f"{owner}：runtime.pip 第 {i + 1} 条是空的")
        return raw.strip()
    if not isinstance(raw, dict):
        raise ManifestError(f"{owner}：runtime.pip 第 {i + 1} 条只能是字符串或对象")
    args = raw.get("args") or []
    if isinstance(args, str):
        args = [args]
    args = [str(a) for a in args if str(a).strip()]
    if not args:
        raise ManifestError(f"{owner}：runtime.pip 第 {i + 1} 条没写 args")
    idx = raw.get("index") or []
    if isinstance(idx, str):
        idx = [idx]
    if not isinstance(idx, list):
        raise ManifestError(f"{owner}：runtime.pip 第 {i + 1} 条的 index 只能是字符串或列表")
    return {"args": args, "index": [str(u).strip() for u in idx if str(u).strip()]}


def parse_runtime(raw, owner: str = "") -> Runtime:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ManifestError(f"{owner}：runtime 必须是对象")
    kind = str(raw.get("kind") or "venv").strip()
    if kind not in RUNTIME_KINDS:
        raise ManifestError(f"{owner}：runtime.kind 只能是 {'/'.join(RUNTIME_KINDS)}，给的是 {kind!r}")
    pip = raw.get("pip") or []
    if isinstance(pip, str):
        pip = [pip]
    if not isinstance(pip, list):
        raise ManifestError(f"{owner}：runtime.pip 必须是列表")
    return Runtime(kind=kind,
                   python=str(raw.get("python") or "").strip(),
                   entry=str(raw.get("entry") or "").strip(),
                   pip=tuple(parse_pip_one(x, owner, i) for i, x in enumerate(pip)),
                   index=str(raw.get("index") or "").strip(),
                   patches=str(raw.get("patches") or "").strip(),
                   model_root=str(raw.get("model_root") or "").strip())



def _expand(text: str, root: Path, models: Path) -> str:
    if not isinstance(text, str):
        return text
    return _PLACE.sub(lambda m: str(root if m.group(1) == "ROOT" else models), text)


def expand(text: str, root=None, models=None) -> str:
    """把 `${ROOT}` / `${MODELS}` 展开成真路径（#52）。

    清单里以前写死 `D:\\AI-Models\\image` 这种作者机的绝对路径 —— 装到别人
    机器上就是一串不存在的目录。现在清单写 `${MODELS}/image`，由这一层按
    「壳根 + 配置里的模型第一根」现算：作者机 models_dir 还是 D 盘，行为不变；
    新用户的机器则落到他自己的模型目录。

    `root` / `models` 都不传时按 `config` 现取。
    """
    from core.infra import config as _cfg
    r = Path(root or _cfg.ROOT)
    m = models
    if not m:
        try:
            m = (_cfg.load() or {}).get("models_dir") or _cfg.DEFAULTS["models_dir"]
        except Exception:                # silent-ok: 配置读不出来就按默认第一根算
            m = _cfg.DEFAULTS["models_dir"]
    # 展两次：`${MODELS}` 本身可能还是占位形态（新默认值就是 `${ROOT}/models`），
    # 换完再展一遍才落到真路径。幂等，多展不会坏事。
    out = _expand(text, r, Path(str(m)))
    return _expand(out, r, Path(str(m)))


def _presets(raw, params, owner) -> dict:
    """manifest 的 presets 段：同一台引擎的几套参数组合（S7m-2c-10）。

    "presets": {
      "qwen4u":   {"label": "Q4_K_M（看图）", "note": "26 tok/s · 显存 10.9G",
                   "values": {"model": "…Q4_K_M…-00001-of-00002.gguf", "ctx": 65536}}
    }

    `values` 那层可以省掉，键值直接写在预设里也行。键必须是 params 里有的——
    预设是拿来一键切换的，留个错的在里面比没有更糟，所以这里直接报错。
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ManifestError(f"{owner}：presets 必须是对象（key -> 预设）")
    keys = {p.key: p for p in params or ()}
    out = {}
    for k, v in raw.items():
        name = str(k or "").strip()
        if not name or name.startswith("_"):
            continue                    # _comment 之类，留给人看
        if not isinstance(v, dict):
            raise ManifestError(f"{owner}.presets.{name}：必须是对象")
        vals = v.get("values")
        if vals is None:
            vals = {kk: vv for kk, vv in v.items()
                    if kk not in ("label", "note", "values")}
        if not isinstance(vals, dict):
            raise ManifestError(f"{owner}.presets.{name}：values 必须是对象")
        clean = {}
        for kk, vv in vals.items():
            p = keys.get(str(kk))
            if p is None:
                raise ManifestError(f"{owner}.presets.{name}：params 里没有 {kk!r}")
            clean[p.key] = pm.coerce(p, vv)
        out[name] = {"label": str(v.get("label") or name),
                     "note": str(v.get("note") or ""), "values": clean}
    return out


@dataclass(frozen=True)
class Manifest:
    name: str
    label: str = ""
    kind: str = "other"
    exe: str = ""
    binary: str = ""
    args: tuple = ()
    params: tuple = ()      # 可调参数（core.infra.engine.params.Param），空＝这台不开放
    release: object = None  # 发布源（core.infra.engine.release.Release），空＝只能手工放包
    port: int = 0
    health: str = "/health"
    cwd: str = ""
    deps: tuple = ()
    env: dict = field(default_factory=dict)
    stop: str = "ctrl_c"
    note: str = ""
    path: str = ""          # 这份 manifest 自己的路径（排障用）
    presets: dict = field(default_factory=dict)   # 预设：{key: {"label","note","values"}}
    runtime: object = None  # 要 Python 环境就写（Runtime），单 exe 不写
    # ── 协议与能力（S8-3b）：加一台引擎靠这两段才真的不用改 Python ──────────
    host: str = "127.0.0.1"
    transport: str = ""
    capabilities: tuple = ()
    timeout: float = 30.0

    # ---------- 读 ----------

    @classmethod
    def loads(cls, raw: dict, path: str = "", root=None, models=None) -> "Manifest":
        if not isinstance(raw, dict):
            raise ManifestError(f"{path or 'manifest'}：顶层必须是对象")
        # 壳根走 home：源码态是项目根，打包态是 **exe 所在目录**。以前这里用
        # `本文件上三层`，打包后指到 `_internal`——引擎、模型全在那儿找，全找不到
        # （S7m-2c-13n 真踩：引擎中心三台全显示「还没装」）。
        from core.infra import home
        root = Path(root or home.ROOT)
        models = Path(models or home.MODELS_DIR)
        name = str(raw.get("name") or Path(path).stem or "").strip()
        if not name:
            raise ManifestError(f"{path or 'manifest'}：缺 name（也没法从文件名推）")
        kind = str(raw.get("kind") or "other").strip()
        if kind not in KINDS:
            raise ManifestError(f"{name}：kind 只能是 {'/'.join(KINDS)}，给的是 {kind!r}")
        stop = str(raw.get("stop") or "ctrl_c").strip()
        if stop not in STOPS:
            raise ManifestError(f"{name}：stop 只能是 {'/'.join(STOPS)}，给的是 {stop!r}")
        port = raw.get("port") or 0
        try:
            port = int(port)
        except (TypeError, ValueError):
            raise ManifestError(f"{name}：port 不是整数：{port!r}") from None
        if port and not (1 <= port <= 65535):
            raise ManifestError(f"{name}：port 越界：{port}")
        args = raw.get("args") or []
        if not isinstance(args, list):
            raise ManifestError(f"{name}：args 必须是列表")
        deps = raw.get("deps") or []
        if not isinstance(deps, list):
            raise ManifestError(f"{name}：deps 必须是列表")
        try:
            params = pm.parse(raw.get("params"), owner=name)
        except pm.ParamError as e:
            raise ManifestError(str(e)) from None
        try:
            rel = rl.parse(raw.get("release"), owner=name)
        except rl.ReleaseError as e:
            raise ManifestError(str(e)) from None
        env = raw.get("env") or {}
        if not isinstance(env, dict):
            raise ManifestError(f"{name}：env 必须是对象")
        presets = _presets(raw.get("presets"), params, name)
        try:
            runtime = parse_runtime(raw.get("runtime"), owner=name)
        except ManifestError:
            raise
        # ── 协议与能力（S8-3b）：写错就报错，别静默降级成「没协议」
        transport = str(raw.get("transport") or "").strip()
        if transport not in TRANSPORTS:
            raise ManifestError(
                f"{name}：transport 只能是 {'/'.join(t or '空' for t in TRANSPORTS)}，"
                f"给的是 {transport!r}")
        caps_raw = raw.get("capabilities")
        if caps_raw is None:
            caps = tuple(KIND_CAPS.get(kind, ()))
        else:
            if isinstance(caps_raw, str):
                caps_raw = [caps_raw]
            if not isinstance(caps_raw, list):
                raise ManifestError(f"{name}：capabilities 必须是列表")
            caps = tuple(str(c).strip() for c in caps_raw if str(c).strip())
            bad = [c for c in caps if c not in CAPS]
            if bad:
                raise ManifestError(f"{name}：capabilities 里有不认识的能力 {bad}"
                                    f"（只认 {'/'.join(CAPS)}）")
        # 注意别写成 `raw.get("timeout") or 30`：那样写 `"timeout": 0` 会被当成
        # 没写而悄悄变 30，写错的人永远发现不了自己写的那行没生效。
        raw_to = raw.get("timeout")
        if raw_to is None:
            timeout = 30.0
        else:
            try:
                timeout = float(raw_to)
            except (TypeError, ValueError):
                raise ManifestError(f"{name}：timeout 不是数字：{raw_to!r}") from None
        if timeout <= 0:
            raise ManifestError(f"{name}：timeout 必须大于 0，给的是 {timeout:g}")
        host = str(raw.get("host") or "127.0.0.1").strip() or "127.0.0.1"
        return cls(
            name=name,
            label=str(raw.get("label") or name),
            kind=kind,
            exe=_expand(str(raw.get("exe") or ""), root, models),
            binary=str(raw.get("binary") or "").strip(),
            args=tuple(_expand(str(a), root, models) for a in args),
            params=params,
            release=rel,
            port=port,
            health=str(raw.get("health") or "/health"),
            cwd=_expand(str(raw.get("cwd") or ""), root, models),
            deps=tuple(str(d) for d in deps),
            env={str(k): _expand(str(v), root, models) for k, v in env.items()},
            stop=stop,
            note=str(raw.get("note") or ""),
            path=str(path),
            presets=presets,
            runtime=runtime,
            host=host,
            transport=transport,
            capabilities=caps,
            timeout=timeout,
        )

    # ---------- 问 ----------

    def url(self, host: str = "") -> str:
        """健康探测用的地址。没写端口就返回空串（没口可探，别瞎猜 8080）。"""
        h = str(host or self.host or "127.0.0.1")
        return f"http://{h}:{self.port}" if self.port else ""

    def can(self, capability: str) -> bool:
        """这台引擎协议上支不支持某种能力（`chat` / `image_gen` / …）。"""
        return str(capability or "").strip() in self.capabilities

    def command(self) -> list:
        """起它要跑的命令行（exe + args）。exe 为空说明它归别人起（如桌面启动器）。"""
        if not self.exe:
            return []
        return [self.exe, *self.args]

    def command_with(self, values: dict = None) -> list:
        """带上可调参数的命令行：`params` 的值拼在 `args` 后面（后写的压住先写的）。"""
        if not self.exe:
            return []
        return [self.exe, *pm.build_args(self.params, values, self.args)]

    def brief(self) -> dict:
        return {"name": self.name, "label": self.label, "kind": self.kind,
                "port": self.port, "health": self.health, "deps": list(self.deps),
                "stop": self.stop, "note": self.note, "managed": bool(self.exe),
                "binary": self.binary,
                "host": self.host, "transport": self.transport,
                "capabilities": list(self.capabilities), "timeout": self.timeout,
                "params": [p.brief() for p in self.params],
                "presets": [{"key": k, "label": v["label"], "note": v["note"]}
                            for k, v in self.presets.items()],
                "runtime": self.runtime.brief() if self.runtime else None,
                "release": self.release.brief() if self.release else None}

    def preset(self, key: str) -> dict:
        """某个预设展开后的整份值表（默认值打底、预设覆盖）。没有这个预设给空表。"""
        got = (self.presets or {}).get(str(key or ""))
        if not got:
            return {}
        vals = dict(pm.defaults(self.params))
        vals.update(got["values"])
        return pm.normalize(self.params, vals)


def load(path, root=None, models=None) -> Manifest:
    """读一份 json。坏 json 也包成 ManifestError（带文件名），别抛 JSONDecodeError。"""
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise ManifestError(f"{p.name}：读不到（{e}）") from None
    except ValueError as e:
        raise ManifestError(f"{p.name}：不是合法 JSON（{e}）") from None
    return Manifest.loads(raw, path=str(p), root=root, models=models)
