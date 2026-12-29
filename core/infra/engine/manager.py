"""引擎管理器：激活指针 + 切版 / 回滚 / 删旧版（S7m-2c-2 文件层）。

只碰 `engines/` 目录里的文件与指针，**不起进程、不杀进程**——进程的起停由
`core.infra.supervisor` 接管（S7m-2c-2 的后半）。这一层管的是「装了几版、当前
激活哪一版、怎么切」，也就是 LocModel 里那份 `engine.json` 指针干的事。

目录约定（方案 §二）：
    engines/<name>/
      engine.json            ← 激活指针（本文件读写它）
      <tag>-<variant>/       ← 一版引擎（解压出来的整包，名字形如 b13735-cuda-12.4）
      downloads/             ← 续传暂存（本文件不碰，只认它是「不是版本目录」）

「切版 / 回滚」是同一件事：把指针的 tag+variant 改成目标目录。老版本目录不删，
所以回滚就是把 tag 指回旧版（版本目录还在）。删旧版只动没被指针引用的目录。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

DOWNLOAD_DIR = "downloads"     # 引擎目录下这个名是「续传暂存」，不是一版引擎
PARAMS_FILE = "params.json"    # 这一台「调过的参数」；没有就用 manifest 里的默认


class EngineManagerError(ValueError):
    """引擎目录/指针写坏了、或操作不该做的（如删当前激活版）。"""


class EngineManager:
    def __init__(self, root=None):
        self.root = Path(root) if root else Path(__file__).resolve().parents[3] / "engines"

    # ---------- 路径 ----------

    def engine_dir(self, name) -> Path:
        return self.root / str(name or "")

    def pointer_path(self, name) -> Path:
        return self.engine_dir(name) / "engine.json"

    def downloads_dir(self, name) -> Path:
        return self.engine_dir(name) / DOWNLOAD_DIR

    def version_dir(self, name, tag, variant) -> Path:
        return self.engine_dir(name) / f"{tag}-{variant}"

    def resolve_server_path(self, name, tag, variant, binary):
        """由 tag-variant 目录 + 包里可执行名推导真实 server_path（不校验存在与否）。"""
        if not binary:
            return None
        return self.version_dir(name, tag, variant) / str(binary)

    # ---------- 指针 ----------

    def activate(self, name, tag, variant, binary) -> Path:
        """切到某一版：原子写指针，server_path 一并算好写进去。返回 server_path。

        「切版」和「回滚」都走这里——回滚就是 activate 到一个还留在磁盘上的旧 tag。
        """
        if not str(tag or "").strip() or not str(variant or "").strip():
            raise EngineManagerError(f"{name}：tag 和 variant 都不能空")
        server_path = self.resolve_server_path(name, tag, variant, binary)
        if server_path is None:
            raise EngineManagerError(f"{name}：没给 binary，推不出 server_path")
        data = {"tag": str(tag), "variant": str(variant),
                "server_path": str(server_path).replace("\\", "/")}
        self._write_atomic(self.pointer_path(name), data)
        return server_path

    def current(self, name):
        """读激活指针。没有/坏了都给 None（等于「还没装 / 还没激活」）。"""
        p = self.pointer_path(name)
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None            # silent-ok: 指针损坏按「没激活」处理，由上层提示重装/重切
        return data if isinstance(data, dict) else None

    def current_version(self, name):
        """当前激活的 (tag, variant)；没激活返回 None。"""
        d = self.current(name)
        if not d or not d.get("tag") or not d.get("variant"):
            return None
        return (str(d["tag"]), str(d["variant"]))

    # ---------- 调过的参数 ----------

    def params_path(self, name) -> Path:
        return self.engine_dir(name) / PARAMS_FILE

    def load_params(self, name) -> dict:
        """这一台调过的参数。没有/读坏了给空 dict（＝全用 manifest 的默认）。

        存在引擎目录里而不是 config.json：参数的默认值在 manifest 里，用户改的是
        「这一台的这一版怎么跑」，跟引擎目录一起删掉才干净。
        """
        p = self.params_path(name)
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}           # silent-ok: 没调过/文件坏了都按「全默认」跑
        return data if isinstance(data, dict) else {}

    def save_params(self, name, values) -> None:
        """存调过的参数（原子写，别在起引擎前留半截文件）。"""
        self._write_atomic(self.params_path(name), dict(values or {}))

    # ---------- 版本目录 ----------

    def versions(self, name) -> list:
        """列出已装的版本目录，按 mtime 新→旧。排除 downloads 与非 `<tag>-<variant>` 形状。"""
        d = self.engine_dir(name)
        if not d.is_dir():
            return []
        out = []
        for child in d.iterdir():
            if not child.is_dir() or child.name == DOWNLOAD_DIR:
                continue
            if "-" not in child.name:
                continue            # silent-ok: 不是 <tag>-<variant> 形状的目录不是一版引擎
            try:
                mtime = child.stat().st_mtime
            except OSError:
                mtime = 0.0         # silent-ok: 目录刚被并发删掉，按最旧排，不拖垮整张表
            out.append({"dir": child.name, "path": str(child), "mtime": mtime})
        out.sort(key=lambda x: x["mtime"], reverse=True)
        return out

    def remove_version(self, name, tag, variant) -> bool:
        """删一版目录。当前激活的那版不删（先切走再删）。返回删没删。"""
        cur = self.current_version(name)
        if cur and (str(tag), str(variant)) == cur:
            raise EngineManagerError(f"{name}：{tag}-{variant} 是当前激活版，先切走再删")
        d = self.version_dir(name, tag, variant)
        if not d.is_dir():
            return False
        shutil.rmtree(d, ignore_errors=True)
        return not d.exists()

    def prune(self, name, keep: int = 2) -> list:
        """删旧版只留最近 N 版（按 mtime）。当前激活的那版永远保留。返回删掉的目录名。"""
        cur = self.current_version(name)
        cur_dir = f"{cur[0]}-{cur[1]}" if cur else None
        removed = []
        for v in self.versions(name)[int(keep or 0):]:
            if v["dir"] == cur_dir:
                continue
            shutil.rmtree(v["path"], ignore_errors=True)
            removed.append(v["dir"])
        return removed

    # ---------- 小工具 ----------

    @staticmethod
    def _write_atomic(path: Path, data: dict) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
