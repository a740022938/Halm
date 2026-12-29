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
    health   健康路径，默认 /health
    cwd      工作目录（可选，支持占位）
    deps     起它之前要先起谁（名字列表；supervisor 逆序关）
    env      额外环境变量（可选）
    stop     怎么停：kill（默认）/ ctrl_c / 自定义说明（只作注释，不执行）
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
_PLACE = re.compile(r"\$\{(ROOT|MODELS)\}")


class ManifestError(ValueError):
    """manifest 写错了。带上文件名与原因，别只说「格式不对」。"""


def _expand(text: str, root: Path, models: Path) -> str:
    if not isinstance(text, str):
        return text
    return _PLACE.sub(lambda m: str(root if m.group(1) == "ROOT" else models), text)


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
    stop: str = "kill"
    note: str = ""
    path: str = ""          # 这份 manifest 自己的路径（排障用）

    # ---------- 读 ----------

    @classmethod
    def loads(cls, raw: dict, path: str = "", root=None, models=None) -> "Manifest":
        if not isinstance(raw, dict):
            raise ManifestError(f"{path or 'manifest'}：顶层必须是对象")
        root = Path(root or Path(__file__).resolve().parents[3])
        models = Path(models or (root / "models"))
        name = str(raw.get("name") or Path(path).stem or "").strip()
        if not name:
            raise ManifestError(f"{path or 'manifest'}：缺 name（也没法从文件名推）")
        kind = str(raw.get("kind") or "other").strip()
        if kind not in KINDS:
            raise ManifestError(f"{name}：kind 只能是 {'/'.join(KINDS)}，给的是 {kind!r}")
        stop = str(raw.get("stop") or "kill").strip()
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
        )

    # ---------- 问 ----------

    def url(self, host: str = "127.0.0.1") -> str:
        """健康探测用的地址。没写端口就返回空串（没口可探，别瞎猜 8080）。"""
        return f"http://{host}:{self.port}" if self.port else ""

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
                "params": [p.brief() for p in self.params],
                "release": self.release.brief() if self.release else None}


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
