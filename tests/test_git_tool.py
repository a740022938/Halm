"""Git 工具：看仓库、看历史、看改动、提交。

为什么值得单独测：这两个工具是模型直接"动手"的入口，错了不是显示不好看，
是真的把东西提交进历史，或者对着一个不是仓库的目录空转三圈。

守这些：
1. 不是仓库 → 说清楚，不装懂
2. status / log / diff / show / branch 各给一段能读的东西
3. 提交默认只带**已有文件**的改动（git add -u），新文件要显式给 paths
4. 没东西可交时说「没有要提交的改动」，不当成失败
5. 目录围栏：仓库在工作目录之外一律拒绝（和别的文件工具同一道闸）

跑法：venv\\Scripts\\python.exe tests\\test_git_tool.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.tools._framework import registry                               # noqa: E402
from core.tools.dev import git as gtool  # noqa: E402

PASS = FAIL = 0


def ok(cond, what: str, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}  {extra}")


if not gtool._exe():
    print("这台机器没有 git，跳过。")
    sys.exit(0)

TMP = Path(tempfile.mkdtemp(prefix="git-tool-test-"))
REPO = TMP / "repo"
REPO.mkdir()
registry.set_perm(registry.perm().with_work_dir(TMP))   # 目录围栏：TMP 之外一律拒（S7b-5 换快照）


def git(*args, cwd=REPO):
    subprocess.run([gtool._exe()] + list(args), cwd=str(cwd), check=True,
                   capture_output=True)


git("init", "-q")
git("config", "user.name", "测试")
git("config", "user.email", "t@example.com")
(REPO / "a.txt").write_text("第一行\n", encoding="utf-8")
git("add", "a.txt")
git("commit", "-q", "-m", "第一条")

print("[1] 不是仓库就说清楚")
plain = TMP / "plain"
plain.mkdir()
out = gtool.git_info("status", str(plain))
ok("不是 git 仓库" in out, "对着普通目录不装懂", out[:70])

print("\n[2] status：干净时说干净")
out = gtool.git_info("status", str(REPO))
ok("干净的" in out, "没改动就说干净", out[:80])
ok("分支" in out, "顺带报分支名", out[:80])

print("\n[3] log / branch")
out = gtool.git_info("log", str(REPO), count=5)
ok("第一条" in out, "历史里有那条提交", out[:90])
out = gtool.git_info("branch", str(REPO))
ok("master" in out or "main" in out, "branch 报得出当前分支", out[:80])

print("\n[4] 改了之后：status 与 diff")
(REPO / "a.txt").write_text("第一行\n第二行\n", encoding="utf-8")
out = gtool.git_info("status", str(REPO))
ok("a.txt" in out, "status 看见改动", out[:120])
out = gtool.git_info("diff", str(REPO))
ok("+第二行" in out.replace(" ", ""), "diff 看得见加了哪一行", out[:160])
out = gtool.git_info("show", str(REPO))
ok("第一条" in out, "show HEAD 看得见提交说明", out[:90])

print("\n[5] 提交：默认只带已有文件的改动，不卷新文件")
(REPO / "new.txt").write_text("新东西\n", encoding="utf-8")
out = gtool.git_commit("改一行", path=str(REPO))
ok("提交好了" in out, "提交成了", out[:80])
files = subprocess.run([gtool._exe(), "show", "--name-only", "--pretty=format:", "HEAD"],
                       cwd=str(REPO), capture_output=True).stdout.decode("utf-8", "replace")
ok("a.txt" in files, "已有文件的改动进去了", files)
ok("new.txt" not in files, "新文件没被一把梭卷进来（要显式给 paths）", files)
out = gtool.git_info("status", str(REPO))
ok("new.txt" in out, "新文件还留在工作区等着", out[:120])

print("\n[6] 显式给 paths 才带新文件")
out = gtool.git_commit("加个新文件", paths=["new.txt"], path=str(REPO))
ok("提交好了" in out, "带 paths 提交成了", out[:80])
files = subprocess.run([gtool._exe(), "show", "--name-only", "--pretty=format:", "HEAD"],
                       cwd=str(REPO), capture_output=True).stdout.decode("utf-8", "replace")
ok("new.txt" in files, "新文件这次进去了", files)

print("\n[7] 没东西可交：说清楚，不算失败")
out = gtool.git_commit("再交一次", path=str(REPO))
ok("没有要提交的改动" in out, "干净工作区提交 → 老实说没改动", out[:90])

print("\n[8] 两个兜底")
out = gtool.git_commit("  ", path=str(REPO))
ok("提交说明不能空" in out, "空消息不提交", out[:60])
outside = ROOT                              # 工作目录之外
out = gtool.git_info("status", str(outside))
ok("越界" in out, "工作目录之外一律拒（和别的文件工具同一道闸）", out[:80])

shutil.rmtree(TMP, ignore_errors=True)
print(f"\nGit 工具测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
sys.exit(1 if FAIL else 0)
