"""会话存取测试：落盘、列历史、重新载入、删除。用独立 data 目录。"""
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config, store
from core.session import Session  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(ok)
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    tmp = ROOT / "data" / "test-sessions"
    shutil.rmtree(tmp, ignore_errors=True)
    config.DATA_DIR = tmp                        # 隔离，不碰真实会话
    store._dir()
    a = Session()
    a.add_user("帮我看看 D:\\agent-work 里有什么文件，顺便统计行数")
    a.add_assistant("目录里有两个文件。")
    p = store.save(a)
    check("会话落盘（目录）", p.is_dir() and (p / "transcript.jsonl").is_file(), p.name)
    check("标题取自首条提问", a.title.startswith("帮我看看"), a.title)

    b = Session()
    b.add_user("第二个会话")
    time.sleep(0.01)
    store.save(b)

    metas = store.list_meta()
    check("历史按最近更新排序", [m["id"] for m in metas] == [b.id, a.id],
          [m["title"] for m in metas])

    loaded = store.load(a.id)
    check("重新载入内容一致", loaded.messages == a.messages)
    check("重新载入保留标题", loaded.title == a.title)
    check("摘要取自最后一句答复", a.gist.startswith("目录里有两个文件"), a.gist)
    check("重新载入保留摘要", loaded.gist == a.gist, loaded.gist)
    check("列表项带摘要字段", "gist" in store.list_meta()[0], str(store.list_meta()[0]))
    check("只有提问没有答复时摘要是空", (b.gist or "") == "", b.gist)

    store.delete(a.id)
    check("删除后不在列表里", a.id not in [m["id"] for m in store.list_meta()])
    check("文件真的删了", not store.path_of(a.id).exists())

    # ---------------- 导出 .md ----------------
    print("\n[导出] 一场会话摊平成 Markdown")
    ex = Session()
    ex.add_user("帮我把 D:\\agent-work 里的图压一下")
    ex.add_assistant("压好了，尺寸没变、体积降了 62%。")
    store.save(ex)
    folder = tmp / "导出"
    dst = store.export_md(ex.id, folder)
    check("文件落盘", dst.is_file(), str(dst))
    check("文件名带标题", dst.name.startswith("对话-帮我把"), dst.name)
    check("文件名带时间", dst.name.endswith(".md") and len(dst.stem.split("-")) >= 3, dst.name)

    md = dst.read_text(encoding="utf-8")
    check("一级标题是会话标题", md.startswith("# 帮我把"), md[:40])
    check("两个角色都写进去了", "## 你" in md and "## Halm" in md)
    check("原话没被改写", "体积降了 62%" in md)
    check("正文顺序是「先你后它」",
          md.index("压一下") < md.index("压好了"), "顺序反了会读成自问自答")
    check("元信息那行报了条数", "共 2 条消息" in md)

    print("\n[导出] 边界")
    weird = Session()
    weird.add_user("标题里带 / : * ? 这些不能进文件名")
    store.save(weird)
    w = store.export_md(weird.id, folder)
    check("非法字符被换掉", not any(c in w.name for c in '/:*?"<>|'), w.name)
    empty_s = Session()
    empty_s.add_user("只有提问")
    store.save(empty_s)
    e = store.export_md(empty_s.id, folder)
    emd = e.read_text(encoding="utf-8")
    check("没有答复也照常导出", e.is_file() and "## 你" in emd, e.name)
    check("空会话导出不炸", store.to_markdown(Session()).startswith("# "), "")

    empty = Session()
    check("空会话标题是占位", empty.make_title() == "新会话")
    check("空会话未存盘则不列表", not store.path_of(empty.id).exists())

    ok = all(checks)
    print(f"\n会话测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
