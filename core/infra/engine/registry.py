"""把 `manifests/*.json` 读成一张表（S7m）。

规矩三条：

1. **坏一份不拖垮一桌**：某份 json 写错了，其余照常加载，错的那份记进 `errors()`
   并在界面/日志里说出来——一个笔误不该让整机没引擎可用；
2. **重名当场拒**：两份 manifest 同名会让「起哪一台」变成猜谜，直接报错；
3. **表是快照**：`load()` 重读一遍目录，改完 json 不用重启程序（`reload()` 是个别名，
   故意留着，让「刷新」这个动作有名字）。
"""
from pathlib import Path

from core.infra.engine import manifest as mf

HERE = Path(__file__).resolve().parent
DEFAULT_DIR = HERE / "manifests"


class Engine:
    """一台引擎 = 一份 manifest + 它现在的运行态（S7m 只存「有没有登记」，不起进程）。"""

    def __init__(self, manifest: mf.Manifest, state: str = "declared"):
        self.manifest = manifest
        self.state = state          # declared / up / down（S7m-2 由 supervisor 回填）

    @property
    def name(self) -> str:
        return self.manifest.name

    def brief(self) -> dict:
        d = self.manifest.brief()
        d["state"] = self.state
        return d


class Registry:
    def __init__(self, folder=None):
        self.folder = Path(folder) if folder else DEFAULT_DIR
        self._items: dict[str, Engine] = {}
        self._errors: list[str] = []

    # ---------- 读 ----------

    def load(self, root=None, models=None) -> "Registry":
        self._items.clear()
        self._errors = []
        files = sorted(self.folder.glob("*.json")) if self.folder.is_dir() else []
        for f in files:
            try:
                m = mf.load(f, root=root, models=models)
            except mf.ManifestError as e:
                msg = str(e)
                # 说清是哪份文件：manifest 里的 name 可能是写错的、也可能压根没写，
                # 排障时人先看的是文件名
                self._errors.append(msg if f.name in msg else f"{f.name}：{msg}")
                continue
            if m.name in self._items:
                self._errors.append(f"{f.name}：名字 {m.name!r} 和另一份重了，这份没收")
                continue
            self._items[m.name] = Engine(m)
        return self

    reload = load

    # ---------- 问 ----------

    def get(self, name: str):
        return self._items.get(str(name or ""))

    def names(self) -> list:
        return sorted(self._items)

    def all(self, kind: str = "") -> list:
        items = [e for e in self._items.values() if not kind or e.manifest.kind == kind]
        return sorted(items, key=lambda e: e.name)

    def brief(self) -> list:
        return [e.brief() for e in self.all()]

    def errors(self) -> list:
        return list(self._errors)

    # ---------- 协议面（S8-3b） ----------

    def provider(self, name: str, cfg=None, host: str = ""):
        """按 manifest 的 `transport` 造一台引擎的协议面。

        讲 openai-compat 的给 `OpenAICompatChat`（能 `chat_stream`），其余给基类
        （只有探活 + 能力声明）——「这台引擎不会聊天」不该是异常，是它的能力表。

        延迟 import adapters：registry 是这张表的入口，不该在 import 期就把
        适配器那一坨（连带 core.client）拖进来。
        """
        e = self.get(name)
        if e is None:
            raise KeyError(f"没有这台引擎：{name}")
        from core.infra.engine import adapters
        from core.infra.engine.provider import EngineProvider
        cls = adapters.TRANSPORTS.get(e.manifest.transport, EngineProvider)
        return cls(e.manifest, cfg=cfg, host=host)

    def providers(self, cfg=None, kind: str = "") -> list:
        """一次造一批（界面「哪些引擎现在能聊天 / 能出图」）。空的 transport 也给，
        探活归探活，能力归能力。"""
        return [self.provider(e.name, cfg=cfg) for e in self.all(kind)]

    # ---------- 依赖顺序 ----------

    def order(self, names=None) -> list:
        """按 deps 排一个「先起谁」的顺序（拓扑序）。有环就抛，指出来环在哪。"""
        names = list(names or self.names())
        want = set(names)
        out, seen, stack = [], set(), []

        def visit(n, chain):
            if n in seen:
                return
            if n in chain:
                raise ValueError("依赖成环：" + " → ".join(chain[chain.index(n):] + [n]))
            e = self.get(n)
            if e is None:
                raise KeyError(f"没有这台引擎：{n}")
            for d in e.manifest.deps:
                if d not in want:
                    raise KeyError(f"{n} 依赖 {d}，但 {d} 不在这次要起的名单里")
                visit(d, chain + [n])
            seen.add(n)
            out.append(n)

        for n in names:
            visit(n, [])
        return out


REGISTRY = Registry()


def load(folder=None, root=None, models=None) -> Registry:
    """读目录（默认 manifests/）。返回同一个 REGISTRY，方便 `load().brief()`。"""
    REGISTRY.folder = Path(folder) if folder else DEFAULT_DIR
    return REGISTRY.load(root=root, models=models)
