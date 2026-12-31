"""出厂态 / 默认态两档（S8-7 / 待修 #29）。

要害不是「删得干净」，是**两档别混**，以及**什么时候删**：

* 默认态只动 `config.json` —— 会话、附件、浏览器登录态一个字节不碰；
* 出厂态当场**不删**，只备份 + 在 `var/factory-reset.pending` 挂号；
  真删发生在下次启动、界面之前（`app.py`，拿到单实例锁之后、日志开文件之前）。

为什么非要分两步：壳此刻正开着 `data/` 里的会话库、日志、浏览器档案，
Windows 上删不掉自己占着的文件；清到一半崩掉还会剩个半拉子——比不清更糟。

钉六件事：
1. `plan("settings")` 只列 config 那几份，data/var 一个不进来；
2. `plan("all")` 含 data / var / config/archive，且**不含** KEEP 里的任何东西；
3. `reset_settings()` 真删 config.json，`data/sessions` 还在；
4. `reset_all()` 一个字节都没删（data 还在），只写了 pending + 备份；
5. `apply_pending()` 才真清，且 defaults.json / models / tools 必须留着；
6. 清完 `config.load()` 回到出厂值 —— 这条是「删掉 config.json 就够」的前提。
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import home            # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


# ---------- 造一棵假壳根 ----------
TMP = Path(tempfile.mkdtemp(prefix="halm-factory-"))
BACKUP_DIR = TMP.parent / (TMP.name + "-factory-backup")
FILES = {
    "config/defaults.json": '{"provider": "local"}',
    "config/models.manifest.json": "{}",
    "config/config.json": '{"provider": "deepseek"}',
    "config/config.json.autobak-0": '{"provider": "x"}',
    "config/archive/old-config.json": "{}",
    "data/sessions/s1.json": '{"id": "s1"}',
    "data/memory.md": "# 记着的东西",
    "data/browser-profile/Cookies": "cookie",
    "var/tmp/junk.log": "x",
    "tools/_example.py": "#",
    "engines/freedl/tools/yt-dlp.exe": "MZ",
}
for rel, body in FILES.items():
    p = TMP / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
(TMP / "models" / "loras").mkdir(parents=True, exist_ok=True)

home.ROOT = TMP                          # factory 每次现读，改这个就够
from core import factory                 # noqa: E402

print("壳根：%s\n" % TMP)

# ---------- 1：默认态的范围 ----------
p_set = factory.plan("settings")
rels = [i["rel"] for i in p_set["items"]]
print("settings 要动：", rels)
check("只列 config 那几份", all(r.startswith("config/") for r in rels), str(rels))
check("config.json 在列", "config/config.json" in rels)
check("autobak 按前缀扫到了", "config/config.json.autobak-0" in rels)
check("archive 不在默认态范围内", "config/archive" not in rels)

# ---------- 2：出厂态的范围 + 谁不许进来 ----------
p_all = factory.plan("all")
rels_all = [i["rel"] for i in p_all["items"]]
print("all 要动：", rels_all)
check("含 data", "data" in rels_all)
check("含 var", "var" in rels_all)
check("含 config/archive", "config/archive" in rels_all)
for k in ("config/defaults.json", "config/models.manifest.json", "models", "tools", "engines"):
    check(f"KEEP 的 {k} 没被列进清除项",
          not any(r == k or r.startswith(k + "/") for r in rels_all))

# ---------- 3：默认态真删，但只删设置 ----------
r = factory.reset_settings()
check("默认态报成功", r.get("ok"), r.get("why") or "")
check("config.json 没了", not (TMP / "config/config.json").exists())
check("autobak 也没了", not (TMP / "config/config.json.autobak-0").exists())
check("data/sessions 还在", (TMP / "data/sessions/s1.json").exists())
check("浏览器 profile 还在", (TMP / "data/browser-profile/Cookies").exists())
check("备份 zip 落盘了", Path(r["backup"]).is_file() if r.get("backup") else False,
      r.get("backup") or "")
check("备份在壳根外面", Path(r["backup"]).parent.parent != TMP,
      str(Path(r["backup"]).parent) if r.get("backup") else "")

# ---------- 4：出厂态当场不删 ----------
before = sorted(p.relative_to(TMP).as_posix() for p in TMP.rglob("*") if p.is_file())
r2 = factory.reset_all()
check("出厂态报成功", r2.get("ok"), r2.get("why") or "")
after = sorted(p.relative_to(TMP).as_posix() for p in TMP.rglob("*") if p.is_file())
missing = set(before) - set(after)
# 只许**多**出一个 pending 标记，不许少任何一个：少了的那个就是「当场删了」
check("reset_all 当场一个文件都没删", not missing, f"少了 {missing}")
check("reset_all 只多了 pending 这一份",
      set(after) - set(before) == {"var/factory-reset.pending"},
      str(set(after) - set(before)))
check("挂了号", factory.pending() is not None)
check("pending 带备份路径", bool((factory.pending() or {}).get("backup")))
check("data/sessions 这时还在", (TMP / "data/sessions/s1.json").exists())

# ---------- 5：真删的那一步 ----------
r3 = factory.apply_pending()
print("\nsummary:", r3.get("summary"))
check("apply 报成功", r3.get("ok"), str(r3.get("failed")))
check("data/sessions 真没了", not (TMP / "data/sessions/s1.json").exists())
check("data/memory.md 真没了", not (TMP / "data/memory.md").exists())
check("var/tmp 真没了", not (TMP / "var/tmp/junk.log").exists())
check("config.json 真没了", not (TMP / "config/config.json").exists())
check("defaults.json 留着", (TMP / "config/defaults.json").is_file())
check("models 骨架留着", (TMP / "models/loras").is_dir())
check("tools 留着", (TMP / "tools/_example.py").is_file())
check("engines 一根头发没动", (TMP / "engines/freedl/tools/yt-dlp.exe").is_file())
check("data 目录本身还在（留壳）", (TMP / "data").is_dir())
check("var 目录本身还在（留壳）", (TMP / "var").is_dir())
check("pending 自己删掉了", factory.pending() is None,
      str(((TMP / "var" / "factory-reset.pending").exists())))

# ---------- 6：清完 load() 就是出厂值 ----------
from core.infra import config as C            # noqa: E402
C.CONFIG_DIR = TMP / "config"
C.CONFIG_FILE = C.CONFIG_DIR / "config.json"
C.DEFAULTS_FILE = C.CONFIG_DIR / "defaults.json"
try:
    cfg = C.load()
    got = cfg.get("provider")
except Exception as e:                        # noqa: BLE001
    got = f"{type(e).__name__}: {e}"
check("config.load() 回到出厂 provider=local", got == "local", str(got))

# ---------- 7：空转也要安全 ----------
r4 = factory.apply_pending()
check("没有 pending 时 apply 是空转", r4.get("ok") and not r4.get("cleared"),
      str(r4.get("summary")))
check("空转不动任何东西", (TMP / "config/defaults.json").is_file())
r5 = factory.reset_settings()
check("没有 config.json 时 reset_settings 也说清楚",
      r5.get("ok") and "已经" in (r5.get("why") or ""), r5.get("why") or "")

# ---------- 8：坏掉的 pending 也照清 ----------
(TMP / "var").mkdir(exist_ok=True)
(TMP / "var" / "factory-reset.pending").write_text("{这不是 json", encoding="utf-8")
(TMP / "data" / "sessions").mkdir(parents=True, exist_ok=True)
(TMP / "data" / "sessions" / "s2.json").write_text("{}", encoding="utf-8")
check("坏标记也当「有」", factory.pending() is not None)
r6 = factory.apply_pending()
check("坏标记照样清掉", r6.get("ok") and not (TMP / "data/sessions/s2.json").exists(),
      str(r6.get("failed")))

# ---------- 收摊 ----------
shutil.rmtree(TMP, ignore_errors=True)
shutil.rmtree(BACKUP_DIR, ignore_errors=True)

print()
if all(checks):
    print(f"出厂/默认两档 {len(checks)}/{len(checks)} 通过")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
