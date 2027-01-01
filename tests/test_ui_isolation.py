"""UI 隔离守卫（S8-3c / 方案 §11.1 硬约束①，DoD8）。

**这个测试是干什么的**：`ui/` 里除了组装根 `ui/shell/`，谁都不许直接碰「改配置 /
写会话 / 订阅总线 / 起进程 / 发请求」这几件事。判据不是数 import 行数，而是**功能
边界**——一个内容页（出图、出视频、观察窗）拿到 `config.save`，迟早会自己长出
一套「顺手帮你改一下」。

所以这里扫的是**危险 import 目标**，不是「所有 core import」：

    纯数据纯函数（`tokens` / `artifacts` / `palette` / `toolnames` / `attach` /
    `markdown`）照旧直用 —— 把它们也塞进门面，只会得到一个什么都 re-export 的
    上帝门面，多一层跳转、零收益（这是 S8 骨架收口时定的口径，见
    `docs/architecture/方案-现状差异-2026-12-31.md` §7.4）。

**四段**：

    1. 扫 `ui/`（`ui/shell/` 除外）的危险 import，逐文件与白名单**精确**比对：
       多一个文件就失败（提示「要么改走门面，要么登记理由」）；
    2. 白名单**防腐化**：登记了却已经不再用危险模块的文件，同样失败——
       账本里留着过期的条目，下一任看账的人就会以为那里真需要特权；
    3. 点名三个内容页（出图 / 出视频 / 观察窗）现在是零危险 import（这一刀的战果）；
    4. `KERNELS` 的读端口真能用，且**没有写口**（写是管理台的活）。
"""
import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


# ---------- 危险 import 目标（模块级精确匹配） ----------

DANGER = {
    "core.infra.config",             # 配置：读写
    "core.infra.store",              # 会话库：读写
    "core.infra.journal",            # 断点账：写
    "core.runtime",                  # 总线 / BROKER / 命令口
    "core.client",                   # 发一次模型请求
    "core.launchers",                # 起停外部程序
    "core.infra.engine.host",        # 起停侧车引擎
    "core.infra.engine.runtime_env", # 装 / 删独立运行环境
    "core.infra.engine.downloader",  # 下引擎包
    "core.infra.engine.manager",     # 切版 / 回滚 / 删旧版
    "core.phone",                    # 手机服务端（起 HTTP 服务）
}

# 白名单：谁有特权、凭什么。**每一条都要能一句话说清它为什么非碰内核不可。**
ALLOW = {
    "dialogs/engine_center.py": "引擎控制台：起停、安装升级、换档、改引擎配置",
    "dialogs/engine_downloads.py": "引擎包下载页：入队、暂停、取消下载",
    "dialogs/engine_params.py": "引擎参数页：改参数、装/删独立运行环境",
    "dialogs/env_install.py": "独立环境安装：跑 pip、看进度",
    "dialogs/mcp_manage.py": "插头管理：增删改插头配置",
    "dialogs/new_provider.py": "新增服务商：写配置",
    "dialogs/phone.py": "手机接入：起 HTTP 服务、读网络配置",
    "dialogs/settings.py": "设置页：改配置 + 探测通道会不会调工具",
    "dialogs/update_page.py": "更新页：读版本号、写 update.auto / last_check、下载并静默装新版",
    "views/storage.py": "存储页：清数据、导出诊断包",
    "widgets/launch_bar.py": "启动器面板：起停外部程序",
}


def scan(root: Path) -> dict:
    """扫出 {相对 ui/ 的路径: [(行号, 命中模块), ...]}，跳过 shell/（组装根本来就能直连）。"""
    out = {}
    for p in sorted(root.rglob("*.py")):
        rel = p.relative_to(root).as_posix()
        if rel.startswith("shell/"):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                cands = [node.module] + [f"{node.module}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                cands = [a.name for a in node.names]
            else:
                continue
            hit = [c for c in cands if c in DANGER]
            if hit:
                out.setdefault(rel, []).append((node.lineno, hit[0]))
    return out


found = scan(ROOT / "ui")

# ---------- 1. 逐文件精确比对 ----------

extra = sorted(set(found) - set(ALLOW))
check("白名单外没有新的危险 import（内容页长不出改配置/起进程的手）", not extra,
      "; ".join(f"{f}（{len(found[f])} 处）" for f in extra))
check("`ui/shell/` 本身不在扫描范围（组装根允许直连内核）",
      all(not f.startswith("shell/") for f in found))
check("危险面文件数与账本一致（%d 个）" % len(ALLOW),
      len(found) == len(ALLOW), f"实测 {len(found)} / 账本 {len(ALLOW)}")

# ---------- 2. 白名单防腐化 ----------

stale = sorted(set(ALLOW) - set(found))
check("账本里没有过期的条目（登记了却不用危险模块 → 该移除）", not stale, "; ".join(stale))

for rel, why in sorted(ALLOW.items()):
    if rel not in found:
        continue
    mods = sorted({m for _ln, m in found[rel]})
    check(f"  {rel} → {why}", bool(mods), ", ".join(mods))

# ---------- 3. 三个内容页零危险 import（这一刀的战果） ----------

for rel in ("views/imagegen.py", "views/videogen.py", "widgets/observer.py"):
    check(f"内容页干净：{rel}", rel not in found,
          str([m for _l, m in found.get(rel, [])]))

# ---------- 4. 门面读端口能用、写口不存在 ----------

from ui.shell.adapter import Kernels  # noqa: E402

K = Kernels()
try:
    cfg = K.cfg()
    check("KERNELS.cfg() 给出配置快照（dict，含 provider/providers）",
          isinstance(cfg, dict) and ("providers" in cfg or "provider" in cfg),
          f"键 {len(cfg)} 个")
    check("cfg() 每次都是新拷贝（改它不影响下一次读）",
          K.cfg() is not cfg)
    check("KERNELS.data_dir() 给出数据根目录",
          bool(str(K.data_dir())) and str(K.data_dir()) == str(K.data_dir()))
    check("KERNELS.short_model() 把 gguf 全路径掐成短名",
          len(K.short_model("D:\\AI-Models\\x\\Qwen4-35B-A3B-Uncensored-AD-IQ2_XS-00001-of-00002.gguf"))
          < len("D:\\AI-Models\\x\\Qwen4-35B-A3B-Uncensored-AD-IQ2_XS-00001-of-00002.gguf"),
          K.short_model("D:\\AI-Models\\x\\Qwen4-35B-A3B-Uncensored-AD-IQ2_XS-00001-of-00002.gguf"))
    check("short_model() 空值不炸", K.short_model("") == "")
except Exception as e:                       # noqa: BLE001
    check("门面读端口可用", False, f"{type(e).__name__}: {e}")

got = []
tok = K.watch(lambda ev: got.append(ev))
check("KERNELS.watch() 返回订阅令牌", bool(tok), str(tok))
check("KERNELS.unwatch() 能摘订阅", K.unwatch(tok) is True)

for bad in ("save_cfg", "save_config", "write_cfg", "set_cfg", "save_session"):
    check(f"门面没有写口 {bad}()（写是管理台的活）", not hasattr(K, bad))
check("门面接口清单里没有名字带 save/write 的（人工一眼能看出它只读）",
      not [n for n in dir(K) if not n.startswith("_")
           and ("save" in n or "write" in n)],
      str([n for n in dir(K) if not n.startswith("_") and ("save" in n or "write" in n)]))

print()
if all(checks):
    print(f"UI 隔离守卫 {len(checks)}/{len(checks)} 通过（危险面 {len(found)} 个文件、"
          f"{sum(len(v) for v in found.values())} 处，全部登记在册）")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
