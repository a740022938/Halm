# -*- coding: utf-8 -*-
"""下载前的三问（#40）与「目录用不了要说话」（#50）。

这两条的共同点：**失败得很安静**。`mkdir` 抛在 Qt 槽里被吞掉、`startfile`
静默失败、`mkdir` 写在 try 外面 —— 界面上一个字都没有，用户只能得出
「这个按钮是装饰」的结论。所以钉成断言，别再退回去。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import diskeval  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok  " if ok else "  FAIL") + f" {name}" + (f"   [{detail}]" if detail else ""))


print("— 字节数说人话 —")
chk("小数字带单位", diskeval.human(900) == "900 B", diskeval.human(900))
chk("MB 一位小数", diskeval.human(405372608) == "386.6 MB", diskeval.human(405372608))
chk("垃圾输入不炸", diskeval.human("abc") == "?", diskeval.human("abc"))

print("\n— 第一问：盘在不在 —")
chk("C 盘在", diskeval.drive_exists(r"C:\Users"))
if sys.platform.startswith("win"):
    chk("Q 盘不存在", not diskeval.drive_exists(r"Q:\nope"))
    chk("没有任何库的盘也判得出来", not diskeval.drive_exists(r"R:\a\b"))
chk("UNC 没盘符就不拦", diskeval.drive_exists(r"\\NAS\share\models"))
chk("空目录直接不通过", not diskeval.drive_exists(""))

print("\n— 第二问：够不够 —")
tmp = Path(tempfile.mkdtemp(prefix="diskeval-"))
chk("需求未知时跳过第二问", diskeval.precheck(str(tmp / "new"))["ok"] is True)
huge = diskeval.precheck(str(tmp), need_bytes=1024 ** 5)      # 要 1 PB
chk("空间不够要报出来", huge["reason"] == "no_space", huge["detail"])
chk("差多少也算出来了", huge["short"] > 0, str(huge["short"]))
small = diskeval.precheck(str(tmp), need_bytes=1024)
chk("需求很小就放过", small["ok"] is True, str(small))

print("\n— 第三问：能不能写 —")
d = tmp / "深" / "一点" / "的"
got = diskeval.precheck(str(d))
chk("深层目录能建出来", d.is_dir(), str(d))
chk("建完还留了个能写的结论", got["ok"] is True and got["reason"] == "")
chk("探针文件没留在目录里", not (d / ".wtest").exists())

if sys.platform.startswith("win"):
    bad = diskeval.precheck(r"Q:\AI-Models")
    chk("不存在的盘给的是 no_drive 而不是 no_write", bad["reason"] == "no_drive", bad["detail"])
    chk("no_drive 时不给剩余空间", bad["free"] is None)

print("\n— #50：目录操作不许在 try 外面 —")
src = (ROOT / "ui" / "dialogs" / "engine_downloads.py").read_text(encoding="utf-8")
chk("_open_dir 里的 mkdir 缩在 try 内",
    "            Path(d).mkdir(parents=True, exist_ok=True)" in src)
chk("没有 4 空格缩进的裸 mkdir",
    "\n        Path(d).mkdir(parents=True, exist_ok=True)" not in src)
chk("失败会弹窗、不是只写一行小字", "_dir_failed" in src and "QMessageBox.Warning" in src)
chk("给了「改到壳内 downloads」这条退路",
    "改到壳内 downloads" in src and 'DATA_DIR) / "downloads"' in src)

ec = (ROOT / "ui" / "dialogs" / "engine_center.py").read_text(encoding="utf-8")
chk("引擎中心 _open_dir 的 mkdir 也在 try 内",
    "            d.mkdir(parents=True, exist_ok=True)\n            os.startfile(str(d))" in ec)
chk("引擎中心 _open_src 的 mkdir 也在 try 内",
    "            d.mkdir(parents=True, exist_ok=True)\n            os.startfile(str(d))" in ec)

for f, tag in (("imagegen.py", "图库"), ("videogen.py", "视频")):
    s = (ROOT / "ui" / "views" / f).read_text(encoding="utf-8")
    chk(f"{tag}页开目录前先建目录", "d.mkdir(parents=True, exist_ok=True)" in s)

print("\n— #40：预检必须排在「下载中」之前 —")
chk("_run_next 里先 gate 再改状态",
    src.index("self._gate(") < src.index('it["state"] = "下载中"'))
chk("加任务那一刻也预检", "if not self._gate(str(Path(v[\"dest\"]).parent)):" in src)
chk("过不了不进「下载中」而是落一条失败",
    'state="失败"' in src and "落不了盘" in src)

print()
passed = sum(checks)
print(f"下载预检：{passed}/{len(checks)} 通过" + ("" if passed == len(checks) else "  ← 有硬伤"))
sys.exit(0 if passed == len(checks) else 1)
