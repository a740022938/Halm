"""两份内容比对 + 编码转换的回归。

比对的判据是「像不像给人看的 diff」：一致时不许打一堆空行、改了要带上下文、
超长要截断并说清「还有多少」。
编码转换的判据是「原件一定安全」：默认另存、原地改必须先备份、二进制不许碰。

跑法：venv\\Scripts\\python.exe tests\\test_diffcodec.py
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.tools._framework import registry                       # noqa: E402
from core.tools._framework.loader import load_builtin           # noqa: E402

PASS = FAIL = 0
OLD_WORK = None


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {what}")
    else:
        FAIL += 1
        print(f"  FAIL  {what}")


def main() -> int:
    global OLD_WORK
    load_builtin()
    OLD_WORK = registry.WORK_DIR
    tmp = Path(tempfile.mkdtemp(prefix="halm_diff_"))
    try:
        registry.configure({"work_dir": str(tmp)})
        w = lambda n, s, enc="utf-8": (tmp / n).write_text(s, encoding=enc)   # noqa: E731

        # ── text_diff ───────────────────────────────────────────────
        w("a.txt", "第一行\n第二行\n第三行\n")
        w("same.txt", "第一行\n第二行\n第三行\n")
        out = registry.call("text_diff", {"path_a": "a.txt", "path_b": "same.txt"})
        ok("一致" in out, "内容一样时说一致，不硬凑 diff")

        w("b.txt", "第一行\n第二行改了\n第三行\n")
        out = registry.call("text_diff", {"path_a": "a.txt", "path_b": "b.txt"})
        ok("+1 / -1" in out, "一处改动统计得对")
        ok("-第二行" in out and "+第二行改了" in out, "diff 里看得见删了什么加了什么")
        ok("第一行" in out, "带上了上下文行")

        w("ind_a.txt", "abc\n  def\n")
        w("ind_b.txt", "abc\ndef\n")
        out = registry.call("text_diff", {"path_a": "ind_a.txt", "path_b": "ind_b.txt"})
        ok("+1" in out or "-1" in out, "不忽略空白时缩进差算改动")
        out = registry.call("text_diff", {"path_a": "ind_a.txt", "path_b": "ind_b.txt",
                                         "ignore_space": True})
        ok("一致" in out, "ignore_space=true 时缩进差不算改动")

        la = "\n".join(f"第{i}行" for i in range(1, 61))
        lb = "\n".join(f"第{i}行改" for i in range(1, 61))
        w("many_a.txt", la)
        w("many_b.txt", lb)
        out = registry.call("text_diff", {"path_a": "many_a.txt", "path_b": "many_b.txt",
                                         "max_lines": 10, "context": 0})
        ok("还有" in out, "超长 diff 会截断并说明还剩多少")

        out = registry.call("text_diff", {"path_a": "a.txt", "path_b": "不存在.txt"})
        ok("文件不在" in out, "缺文件时说人话，不抛异常")

        # ── PPT 读得出来（read_file 路由）─────────────────────────────
        try:
            from pptx import Presentation
            prs = Presentation()
            s1 = prs.slides.add_slide(prs.slide_layouts[1])
            s1.shapes.title.text = "季度汇报"
            s1.placeholders[1].text = "第一页正文"
            prs.save(str(tmp / "p1.pptx"))
            prs2 = Presentation()
            s2 = prs2.slides.add_slide(prs2.slide_layouts[1])
            s2.shapes.title.text = "季度汇报（改）"
            s2.placeholders[1].text = "第一页正文"
            prs2.save(str(tmp / "p2.pptx"))

            out = registry.call("read_file", {"path": "p1.pptx"})
            ok("PPT 1 页" in out and "季度汇报" in out, "read_file 现在能读 PPT 文字")
            out = registry.call("text_diff", {"path_a": "p1.pptx", "path_b": "p2.pptx"})
            ok("季度汇报（改）" in out, "两份 PPT 也能按文字比")
        except ImportError:
            print("  SKIP  python-pptx 没装，跳过 PPT 两条")

        # ── encoding_fix ────────────────────────────────────────────
        orig = "中文乱码测试\n第二行\n".encode("gbk")
        (tmp / "gbk.txt").write_bytes(orig)
        out = registry.call("encoding_fix", {"path": "gbk.txt"})
        ok("gb18030" in out, "认出 GBK/GB18030")
        new = tmp / "gbk.utf-8.txt"
        ok(new.is_file(), "默认另存成 gbk.utf-8.txt")
        ok(new.read_text(encoding="utf-8").startswith("中文乱码"), "转出来的内容对得上")
        ok((tmp / "gbk.txt").read_bytes() == orig, "原件一个字节没动")

        (tmp / "inplace.txt").write_bytes("原地改\n".encode("gbk"))
        out = registry.call("encoding_fix", {"path": "inplace.txt", "in_place": True})
        ok("已原地改写" in out and "备份" in out, "原地改先备份，并在回话里说出来")
        ok((tmp / "inplace.txt").read_text(encoding="utf-8").strip() == "原地改", "原地改后是新编码")

        (tmp / "bin.dat").write_bytes(b"\x00\x01\x02abc")
        out = registry.call("encoding_fix", {"path": "bin.dat"})
        ok("二进制" in out, "二进制文件直接拒，不硬转")

        (tmp / "utf.txt").write_text("本来就是 utf-8\n", encoding="utf-8")
        out = registry.call("encoding_fix", {"path": "utf.txt"})
        ok("不用转" in out, "已经是目标编码就不多事")

    finally:
        registry.configure({"work_dir": str(OLD_WORK)})
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 46)
    print(f"  PASS {PASS}   FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())


