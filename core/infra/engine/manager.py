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
PRESET_FILE = "preset.txt"     # 这一台现在用的是哪个预设（一行名字）


class EngineManagerError(ValueError):
    """引擎目录/指针写坏了、或操作不该做的（如删当前激活版）。"""


class EngineManager:
    def __init__(self, root=None):
        # 壳根走 home（打包态是 exe 目录，不是 _internal）：拿 `本文件上三层` 判，
        # 打包后引擎会被找去 `_internal/engines`，人明明装在 exe 旁边也显示「没装」
        # （S7m-2c-13n 真踩）。
        from core.infra import home
        self.root = Path(root) if root else home.ENGINES_DIR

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

    # ---------- 预设（S7m-2c-10） ----------

    def preset_path(self, name) -> Path:
        """这一台现在用的是哪个预设。单独一个文件，不塞进 params.json——
        params.json 里全是参数值，塞个字符串进去会被 normalize 当脏值丢掉。"""
        return self.engine_dir(name) / PRESET_FILE

    def load_preset(self, name) -> str:
        """上次选的预设名。没有/读坏了给空串（＝按 params.json 里存的那套跑）。"""
        try:
            return self.preset_path(name).read_text(encoding="utf-8").strip()
        except OSError:
            return ""           # silent-ok: 没选过预设就是常态

    def save_preset(self, name, key: str) -> None:
        """记下选的预设名；空串等于「不认任何预设」。"""
        p = self.preset_path(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(str(key or ""), encoding="utf-8")
        os.replace(tmp, p)

    def apply_preset(self, manifest, name: str, key: str) -> dict:
        """把某个预设摊成一份值表存下来，并记住是它。没有这个预设返回空表。"""
        vals = manifest.preset(key)
        if not vals:
            return {}
        self.save_params(name, vals)
        self.save_preset(name, key)
        return vals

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

    def size_of(self, name) -> int:
        """这一台在盘上占多少字节（版本目录 + 下载暂存，指针与参数算 0）。"""
        d = self.engine_dir(name)
        if not d.is_dir():
            return 0
        total = 0
        for p in d.rglob("*"):
            try:
                if p.is_file():
                    total += p.stat().st_size
            except OSError:            # silent-ok: 并发删掉的文件当作 0，别让算大小把卸载卡住
                continue
        return total

    def uninstall(self, name, keep_params: bool = True) -> dict:
        """整台卸载：版本目录 + 下载暂存 + 激活指针一起清掉，腾出磁盘。

        **调用方负责先停进程**——这一层不碰进程（见文件头）。Windows 上进程还握着
        exe/dll 时删不掉，所以删完要复查一遍，把没删掉的名字报回去，让人知道是
        「文件在占用」而不是「卸载没生效」。

        `keep_params=True`：调过的参数（上下文、GPU 层数…）留在 `params.json` 里，
        重装同一台之后不用再调一遍。要连参数一起清就给 False。

        **模型仓不在卸载范围内**（S7m-2c-13h）。引擎是可随时重装的几百兆，
        模型是下回来要几小时的一堆 G——不是一回事。万一哪天清单把 model_root
        指进了引擎目录、或者有人把 models_dir 配到 engines 下面，这一刀会把
        几十 G 权重跟着带走，所以删之前先核一遍，撞上就拒绝并说明。
        """
        d = self.engine_dir(name)
        if not d.is_dir():
            return {"gone": False, "freed": 0, "left": [], "dry": True}
        overlap = self.model_overlap(d)
        if overlap:
            return {"gone": False, "freed": 0, "left": [], "dry": False,
                    "refused": "待删目录和模型仓重叠：%s。模型不跟引擎一起卸——"
                               "先改模型目录（设置里的模型根），或只卸版本不删目录" % overlap}
        params = self.load_params(name) if keep_params else {}
        freed = self.size_of(name)
        for child in list(d.iterdir()):
            if child.name in (PARAMS_FILE, PRESET_FILE) and keep_params:
                continue              # 参数与「用的哪个预设」要留：跳过，别的照删
            try:
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink()
            except OSError:            # silent-ok: 单只文件删不掉会在下面 left 里点名，不用抛
                pass
        left = []
        if d.is_dir():
            left = sorted(p.name for p in d.iterdir()
                          if p.name not in (PARAMS_FILE, PRESET_FILE) or not keep_params)
        if params and d.is_dir():
            self.save_params(name, params)
        return {"gone": not left, "freed": freed, "left": left, "dry": False}
    # ---------- 小工具 ----------

    def model_overlap(self, target, roots=None) -> str:
        """target 和模型根有没有重叠（互相包含都算），撞上就返回那个根。

        「互相包含」两种都危险：模型根在 target 里面（删目录会连模型一起删），
        或者 target 在模型根里面（它本身就躺在模型仓里）。两种都拦。
        roots 给了就用给的（测试用），不给就读真配置。
        """
        if roots is None:
            try:
                from core.infra.engine import models as _models
                roots = _models.roots()
            except Exception:        # silent-ok: 认不出模型根就按「没冲突」走，别把卸载卡死
                return ""
        try:
            t = Path(str(target)).resolve()
        except OSError:              # silent-ok: 路径本身就不合法，交给后面的删除逻辑去报
            return ""
        for r in roots:
            try:
                rp = Path(str(r)).resolve()
            except OSError:          # silent-ok: 盘不在（没插的移动盘）跳过
                continue
            if t == rp or rp in t.parents or t in rp.parents:
                return str(rp)
        return ""

    @staticmethod
    def _write_atomic(path: Path, data: dict) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        tmp = str(path) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
