"""能力域契约测试（S7g / D08 + D10）。

验五件事：
    1. 现有 8 个域（desktop/dev/flow/fs/media/office/system/web）声明齐全，name 与目录一致；
    2. **加一个域只要「建目录 + 写一行 DOMAIN」**：临时树里造一个假域，loader 能发现；
    3. 声明写坏了（caps 不认识 / 缺 label / name 与目录不一致）要进错误清单，不静默吞；
    4. 装载后每个内置工具都能按**模块路径**归到某个已声明域（不许有无主工具）；
    5. 域声明的 caps 必须覆盖它名下每个工具的 mode（office/system 的 exec 就是这么揪出来的）。
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.tools._framework import domains as dom_mod  # noqa: E402
from core.tools._framework import loader, registry  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


EXPECTED = ("desktop", "dev", "flow", "fs", "media", "office", "system", "web")

INIT = '''"""假域。"""
DOMAIN = {body}
'''


def main():
    # ---------- 1. 真实 8 域 ----------
    doms, errs = dom_mod.load()
    check("8 个域全在", sorted(doms) == sorted(EXPECTED), str(sorted(doms)))
    check("真实域声明无错", errs == [], str(errs[:3]))
    check("name 与目录一致",
          all(d.path.name == d.name for d in doms.values()),
          str([(d.name, d.path.name) for d in doms.values() if d.path.name != d.name]))
    check("label 都是中文名", all(any("\u4e00" <= ch <= "\u9fff" for ch in d.label)
                                 for d in doms.values()),
          str([d.name for d in doms.values()
               if not any("\u4e00" <= ch <= "\u9fff" for ch in d.label)]))
    check("caps 都是已知能力", all(set(d.caps) <= set(dom_mod.CAPS) for d in doms.values()),
          str([(d.name, d.caps) for d in doms.values() if not set(d.caps) <= set(dom_mod.CAPS)]))
    check("每个域都含 read（不然界面列不出它）",
          all("read" in d.caps for d in doms.values()),
          str([d.name for d in doms.values() if "read" not in d.caps]))
    check("brief() 一行行能力表", [b["name"] for b in dom_mod.brief()] == sorted(EXPECTED),
          str([b["name"] for b in dom_mod.brief()]))

    # ---------- 2/3. 临时树：加域与坏声明 ----------
    # 注意：下面不写「根别名 / 分段字面量」形态的路径——tests/test_source_paths.py 会把
    # 那种写法当成「仓库里的源码路径」去查活性，临时目录当然查不到。这里用拼接的包名。
    init_name = "__init__" + ".py"

    def make_pkg(base, name, body):
        d = base / name
        d.mkdir()
        (d / init_name).write_text(INIT.format(body=body), encoding="utf-8")
        return d

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        # 一个正常假域：只给目录和一行声明
        make_pkg(base, "demo",
                 '{"name": "demo", "label": "演示", "caps": ("read",), "desc": "假的"}')
        # 一个既没 __init__ 也没声明的目录：不该被当成域
        (base / "loose").mkdir()
        # 坏：caps 写了不认识的能力
        make_pkg(base, "badcap", '{"name": "badcap", "label": "坏", "caps": ("read", "teleport")}')
        # 坏：缺 label
        make_pkg(base, "nolabel", '{"name": "nolabel", "caps": ("read",)}')
        # 坏：name 和目录不一致
        make_pkg(base, "wrongname", '{"name": "other", "label": "错名", "caps": ("read",)}')
        # 坏：DOMAIN 不是字面量（拼出来的）
        make_pkg(base, "computed", '{"name": ("c" + "omputed"), "label": "拼的", "caps": ("read",)}')

        found, bad = dom_mod.load(base)
        check("只加目录+声明就能被发现", list(found) == ["demo"], str(list(found)))
        check("假域字段读全",
              found["demo"].label == "演示" and found["demo"].caps == ("read",),
              str(found["demo"].brief()))
        check("没有声明的目录不算域", "loose" not in found, str(list(found)))
        text = "\n".join(bad)
        check("坏 caps 报错", "teleport" in text, text)
        check("缺 label 报错", "nolabel" in text, text)
        check("name 与目录不一致报错", "wrongname" in text, text)
        check("拼出来的 DOMAIN 报错", "computed" in text, text)
        check("坏域不污染好域", len(found) == 1 and len(bad) == 4, f"{len(found)}/{len(bad)}")

    # ---------- 4/5. 真装载：无主工具与 caps 覆盖 ----------
    load_errs = loader.load_builtin()
    check("内置装载零错误（含 caps 覆盖校验）", load_errs == [], str(load_errs[:3]))
    groups = {}
    for t in registry.REGISTRY.values():
        groups.setdefault(loader.domain_of(t) or "(无主)", []).append(t)
    check("没有无主工具", "(无主)" not in groups, str(len(groups.get("(无主)", []))))
    check("每个域都装着工具",
          all(d in groups for d in EXPECTED),
          str([d for d in EXPECTED if d not in groups]))
    gaps = []
    for dom, tools in groups.items():
        if dom not in doms:
            gaps.append(f"{dom}: 未声明")
            continue
        for t in tools:
            if t.mode not in doms[dom].caps:
                gaps.append(f"{dom}/{t.name}:{t.mode}")
    check("工具 mode 都被本域 caps 覆盖", gaps == [], str(gaps[:5]))
    # 目录归属和 group 是两件事：域内可以有多个 group（这正是设计意图）
    multi = [d for d in EXPECTED if len({t.group for t in groups.get(d, [])}) > 1]
    check("一个域可有多个 group（group 只管细标签）", len(multi) >= 3, str(multi))

    ok = all(checks)
    print(f"\n能力域测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
