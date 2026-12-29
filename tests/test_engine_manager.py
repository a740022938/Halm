"""引擎管理器测试（S7m-2c-2 文件层）：激活指针 + 切版 / 回滚 / 删旧版。

验六件事：
    1. server_path 由 tag-variant 目录 + binary 推导，不手写；
    2. activate 原子写指针，current 读回 tag/variant/server_path；
    3. 写坏了要指名道姓地拒：缺 tag/variant、缺 binary；
    4. versions 只认 `<tag>-<variant>` 目录，downloads 不算，按 mtime 新→旧；
    5. remove_version 删非激活版、拒删当前激活版；
    6. prune 只留最近 N 版，当前激活版永远保留；指针损坏按「没激活」处理；
    7. uninstall 整台卸干净（版本 + 下载暂存 + 指针），调过的参数默认留下，`keep_params=False` 连参数一起清；没装过的不报错。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine.manager import EngineManager, EngineManagerError  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


tmp = Path(tempfile.mkdtemp(prefix="engmgr-"))
mgr = EngineManager(root=tmp)
NAME = "llama"
BIN = "llama-server.exe"


def make_version(tag, variant, mtime):
    """造一版引擎目录，并把它（目录本身）的 mtime 设成给定值。

    注意得先造文件、最后再设目录 mtime——往目录里 touch 文件会改目录 mtime，
    versions() 按目录 mtime 排「最近装的」，所以要把目录 mtime 覆盖回给定值。
    """
    d = tmp / NAME / f"{tag}-{variant}"
    d.mkdir(parents=True, exist_ok=True)
    (d / BIN).touch()
    os.utime(d, (mtime, mtime))
    return d


# ---------- 1. server_path 推导 ----------
p = mgr.resolve_server_path(NAME, "b13735", "cuda-12.4", BIN)
chk("server_path 由 tag-variant+binary 推导",
    p == tmp / "llama" / "b13735-cuda-12.4" / "llama-server.exe", str(p))
chk("没 binary 推不出来", mgr.resolve_server_path(NAME, "b13735", "cuda-12.4", "") is None)

# ---------- 2. activate / current ----------
sp = mgr.activate(NAME, "b13735", "cuda-12.4", BIN)
chk("activate 返回推导出的 server_path", sp == p, str(sp))
d = mgr.current(NAME)
chk("current 读回 tag/variant",
    d and d["tag"] == "b13735" and d["variant"] == "cuda-12.4", str(d))
chk("指针里 server_path 也写进去了", d and d["server_path"].endswith("llama-server.exe"),
    str(d and d.get("server_path")))
chk("current_version 给 (tag, variant)",
    mgr.current_version(NAME) == ("b13735", "cuda-12.4"), str(mgr.current_version(NAME)))
chk("activate 不落 .tmp 残留", not (tmp / "llama" / "engine.json.tmp").exists())

# ---------- 3. 写坏要拒 ----------
for bad, why in (
    (("llama", "", "cuda-12.4", BIN), "缺 tag"),
    (("llama", "b13735", "", BIN), "缺 variant"),
    (("llama", "b13735", "cuda-12.4", ""), "缺 binary"),
):
    try:
        mgr.activate(*bad)
        ok = False
        msg = "没报错"
    except EngineManagerError as e:
        ok = True
        msg = str(e)
    chk(f"拒收：{why}", ok, msg[:40])

# ---------- 4. versions ----------
make_version("b13721", "cuda-12.4", 1000)
make_version("b13735", "cuda-12.4", 3000)
make_version("b13580", "cuda-12.4", 500)
(tmp / "llama" / "downloads").mkdir(parents=True, exist_ok=True)
(tmp / "llama" / "README.txt").touch()          # 文件不是目录，也不算版本
(tmp / "llama" / "noversion").mkdir()            # 没 '-' 的目录也不算版本
vers = mgr.versions(NAME)
chk("versions 只认 tag-variant 目录",
    [v["dir"] for v in vers] == ["b13735-cuda-12.4", "b13721-cuda-12.4", "b13580-cuda-12.4"],
    str([v["dir"] for v in vers]))

# ---------- 5. remove_version ----------
chk("删非激活版成功", mgr.remove_version(NAME, "b13580", "cuda-12.4") is True)
chk("删完目录真没了", not (tmp / "llama" / "b13580-cuda-12.4").exists())
chk("删不存在的版返回 False（不算失败）", mgr.remove_version(NAME, "b99999", "cpu") is False)
try:
    mgr.remove_version(NAME, "b13735", "cuda-12.4")
    ok = False
    msg = "没报错"
except EngineManagerError as e:
    ok = "当前激活版" in str(e)
    msg = str(e)
chk("拒删当前激活版", ok, msg[:40])

# ---------- 6. prune ----------
# 当前激活 b13735（最新），prune keep=1 应只删 b13721，b13735 保留
removed = mgr.prune(NAME, keep=1)
chk("prune 只留最近 1 版", removed == ["b13721-cuda-12.4"], str(removed))
chk("激活版没被 prune 掉", (tmp / "llama" / "b13735-cuda-12.4").is_dir())
chk("旧版被删干净", not (tmp / "llama" / "b13721-cuda-12.4").exists())

# ---------- 7. 指针损坏 / 缺失 ----------
# 先激活一版，再把指针写坏，current 按「没激活」处理（返回 None）
mgr.activate(NAME, "b13735", "cuda-12.4", BIN)
(tmp / "llama" / "engine.json").write_text("{ 这不是 json", encoding="utf-8")
chk("指针写坏按没激活处理", mgr.current(NAME) is None)
(tmp / "llama" / "engine.json").unlink()
chk("没指针也是没激活", mgr.current(NAME) is None and mgr.current_version(NAME) is None)

# ---------- 8. 整台卸载 / 可重装（2c-8） ----------
# 造一版 + 一份下载暂存 + 存过的参数，卸载后：版本没了、暂存没了、参数还在
mgr.activate(NAME, "b13735", "cuda-12.4", BIN)
mgr.save_params(NAME, {"ctx": 8192, "ngl": 60})
dl = tmp / "llama" / "downloads"
dl.mkdir(parents=True, exist_ok=True)
(dl / "big.part").write_bytes(b"z" * 2048)
size_before = mgr.size_of(NAME)
chk("卸载前算得出占用", size_before > 2048, size_before)
chk("卸载前有一版", len(mgr.versions(NAME)) == 1, mgr.versions(NAME))

got = mgr.uninstall(NAME)
chk("卸载：报删干净了", got["gone"] is True and got["left"] == [], str(got))
chk("卸载：版本目录没了", mgr.versions(NAME) == [], mgr.versions(NAME))
chk("卸载：下载暂存也清了", not dl.exists())
chk("卸载：激活指针没了", mgr.current(NAME) is None, mgr.current(NAME))
chk("卸载：腾出的等于原占用", got["freed"] == size_before, (got["freed"], size_before))
chk("卸载：调过的参数留着（重装不用再调）", mgr.load_params(NAME) == {"ctx": 8192, "ngl": 60},
    mgr.load_params(NAME))

# 没装过的那台：不报错、不动盘
got2 = mgr.uninstall("never-installed")
chk("卸没装过的：什么都没干也不报错", got2["dry"] is True and got2["freed"] == 0, str(got2))

# 连参数一起清（keep_params=False）
mgr.save_params(NAME, {"ctx": 4096})
got3 = mgr.uninstall(NAME, keep_params=False)
chk("连参数一起清", got3["gone"] is True and mgr.load_params(NAME) == {}, mgr.load_params(NAME))

ok = all(checks)
print(f"\n引擎管理器测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
sys.exit(0 if ok else 1)


