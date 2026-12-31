"""设计 token 的护栏：颜色只有一个来源，字阶不许野长。

用户要的是「以后想改方便」。方便不等于嘴上说，得有人拦着：
任何一个文件里偷偷写个 `#3b82f6`，或者控件里写死 `font-size:14px`，
三个月后这套系统就又散成两套了。所以这里钉四件事：

1. 除 `core/tokens.py` 外，`ui/` 里不许出现十六进制颜色字面量；
   手机端两张页面（老 `page.py` / 新 `static/v2/`）同样算「壳的皮肤」，
   一起守这条规矩——老页有一笔只许降的额度，原因见 `PHONE_LEGACY_BUDGET`；
2. `theme.qss()` 生成出来的样式表里也不许有——有就说明有人绕过了 token；
3. 深浅两套的键必须完全一致（少一个键，切浅色就露底）；
4. 字阶 / 间距 / 圆角 / 动效时长都是固定档位，且动效有总开关。

跑法：venv\\Scripts\\python.exe tests\\test_tokens.py
"""
from __future__ import annotations

import ast
import os
import re
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core import palette, tokens                            # noqa: E402
from ui.theme import motion, theme                         # noqa: E402

PASS = FAIL = 0
HEX = re.compile(r"#[0-9a-fA-F]{3,8}\b")
# 唯一允许写颜色值的地方。列表要短——每多一个，这条护栏就少一分意义。
ALLOW = {ROOT / "core" / "tokens.py"}
# 手机端老页的只许降额度（详见 scan_phone 的说明）。改一处减一处，涨了就红。
PHONE_LEGACY_BUDGET = 31
BLOCK = re.compile(r"/\*.*?\*/", re.S)


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def _doc_lines(path: Path) -> set:
    """docstring 占用的行号。

    这些行里出现的 `#248` 是在引「文档第 248 节」，不是颜色——
    护栏要拦的是「偷偷写死一个颜色」，不是拦人写注释。
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except SyntaxError:
        return set()
    out = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
            continue
        body = getattr(node, "body", None) or []
        if body and isinstance(body[0], ast.Expr) \
                and isinstance(body[0].value, ast.Constant) \
                and isinstance(body[0].value.value, str):
            out.update(range(body[0].lineno, (body[0].end_lineno or 0) + 1))
    return out


def scan() -> list:
    """只扫界面层。

    为什么不管 `core/` 别处：那里有另一类颜色——手机端登录页的 HTML、图表配色、
    Excel 单元格底色。它们不是「壳的皮肤」，是**产物/页面的内容**，
    收进 token 只会让 token 变成大杂烩。界面层（`ui/`）才是这条护栏要守的地方。
    """
    bad = []
    for base in (ROOT / "ui",):
        for f in base.rglob("*.py"):
            if f in ALLOW:
                continue
            skip = _doc_lines(f)
            for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                if i in skip or line.lstrip().startswith("#"):
                    continue
                if HEX.search(line):
                    bad.append(f"{f.relative_to(ROOT)}:{i}  {line.strip()[:70]}")
    return bad


def scan_phone() -> tuple:
    """手机端：老页按额度只许降，新页（v2）一处都不许。

    `scan()` 只管 `ui/`，理由是 `core/` 里有「产物内容」的颜色（图表配色、
    Excel 底色），不属于壳的皮肤。但手机端这两张页面**是**壳的皮肤——
    `core/phone/static/page.py` 手写着 30 处颜色 + 1 个恰好长得像颜色的
    id 选择器 `#feed`（待修 #19）。一步拆不完，先给一笔只许降的额度：
    今天 31，改掉一处减一处，谁新写一处这里当场红。
    """
    bad: list = []
    legacy = ROOT / "core" / "phone" / "static" / "page.py"
    n = 0
    if legacy.is_file():
        skip = _doc_lines(legacy)
        for i, line in enumerate(legacy.read_text(encoding="utf-8").splitlines(), 1):
            if i in skip or line.lstrip().startswith("#"):
                continue
            n = n + len(HEX.findall(line))
        if n > PHONE_LEGACY_BUDGET:
            bad.append(f"{legacy.relative_to(ROOT)}  手写颜色 {n} 处，"
                       f"超过额度 {PHONE_LEGACY_BUDGET}")
    v2 = ROOT / "core" / "phone" / "static" / "v2"
    for f in (v2 / "index.html", v2 / "css" / "app.css", v2 / "js" / "app.js",
              v2 / "js" / "api.js"):
        if not f.is_file():
            continue
        text = BLOCK.sub("", f.read_text(encoding="utf-8"))
        for m in HEX.finditer(text):
            bad.append(f"{f.relative_to(ROOT)}  手写颜色 {m.group(0)}")
    return bad, n


def main() -> int:
    print("— 颜色只有一个来源 —")
    bad = scan()
    ok(not bad, "ui/ 里没有十六进制颜色字面量"
       + ("" if not bad else "\n        " + "\n        ".join(bad[:6])))
    pal_src = (ROOT / "core" / "palette.py").read_text(encoding="utf-8")
    ok(not HEX.search(pal_src), "core/palette.py 自己不存颜色，只读 token")

    print("— 手机端两张页面也在护栏里 —")
    phone_bad, legacy_n = scan_phone()
    ok(not phone_bad,
       f"手机端没多写颜色（老页 {legacy_n}/{PHONE_LEGACY_BUDGET} 处额度，只许降）"
       + ("" if not phone_bad else "\n        " + "\n        ".join(phone_bad[:6])))

    theme.force("dark")
    q = theme.qss()
    allowed = {v.lower() for v in theme.colors().values() if isinstance(v, str)}
    hits = sorted({m.group(0).lower() for m in HEX.finditer(q)} - allowed)
    ok(not hits, "生成的 QSS 里每个颜色都能在 token 里找到出处"
       + (f"（来路不明：{hits[:6]}）" if hits else ""))

    print("— QSS 里引的图片都得真的在盘上 —")
    # 这条是补一次真坑：图标放在 assets/brand/，而主题按 assets/ 拼路径，
    # `image:url()` 加载失败是静默的——下拉框没有箭头、勾选框没有对勾，
    # 界面上只表现为「一个没有箭头的普通输入框」，谁也不会怀疑到路径。
    urls = re.findall(r'image:\s*url\("([^"]+)"\)', q)
    missing = [u for u in urls if not Path(u).exists()]
    ok(urls and not missing, f"QSS 引了 {len(urls)} 张图，全部存在"
       + (f"（缺：{missing}）" if missing else ""))
    ok(any("brand" in u for u in urls), "图标确实从 assets/brand/ 取（不是仓库根）")

    print("— 深浅两套键必须一样 —")
    ok(set(tokens.LIGHT) == set(tokens.DARK),
       f"键数一致（各 {len(tokens.DARK)} 个）"
       + ("" if set(tokens.LIGHT) == set(tokens.DARK) else
          f"，差 {set(tokens.LIGHT) ^ set(tokens.DARK)}"))
    ok(palette.get("dark")["bg"] == tokens.DARK["bg"],
       "palette 只是 token 的一份拷贝，不是第二份真值")

    print("— 档位：宁少不多 —")
    ok(len(tokens.TYPE) == 5 and sorted(tokens.TYPE.values()) == sorted(tokens.TYPE.values()),
       f"字阶 5 档 {sorted(tokens.TYPE.values())}")
    ok(len(tokens.SPACE) == 6, f"间距 6 档 {sorted(tokens.SPACE.values())}")
    ok(len(tokens.RADIUS) == 4, f"圆角 4 档 {sorted(tokens.RADIUS.values())}")
    ok(len(tokens.MS) == 6, f"动效 6 档 {sorted(tokens.MS.values())}")
    ok(all(isinstance(v, int) and v > 0 for v in list(tokens.TYPE.values())
           + list(tokens.SPACE.values()) + list(tokens.RADIUS.values())),
       "档位值都是正整数（没有 0 或负数混进来）")

    print("— 字阶不许野长：只许 5 档 —")
    # 这条是补 S7o-11：QSS 里长期混着 9/10/14/16/18/21 这些「随手写的数」，
    # 每一处单看都合理，放在一起就是没节奏。护栏只看生成后的整张样式表——
    # 以后谁再写一个 14px，这里当场红，不用等到肉眼觉得"哪儿不对"。
    ICON = {28, 40}          # 预览/空态的大字形：是图标尺寸，不是字号，不进 5 档
    sizes = sorted({int(n) for n in re.findall(r"font-size:(\d+)px", q)})
    allowed_px = sorted(set(tokens.TYPE.values()))
    extra = [s for s in sizes if s not in allowed_px and s not in ICON]
    ok(not extra, f"QSS 字号全在 5 档 {allowed_px} 内（图标例外 {sorted(ICON)}）"
       + (f"，野值：{extra}" if extra else ""))
    # 对话区两处字号写死在 Python 里（要按字宽算气泡宽度），也必须同档
    md_src = (ROOT / "core" / "markdown.py").read_text(encoding="utf-8")
    body = int(re.search(r"^BODY_PX = (\d+)", md_src, re.M).group(1))
    code = int(re.search(r"^CODE_PX = (\d+)", md_src, re.M).group(1))
    ok(body in allowed_px and code in allowed_px,
       f"对话正文 {body}px / 代码块 {code}px 也在 5 档里")
    chat_src = (ROOT / "ui" / "widgets" / "chat_view.py").read_text(encoding="utf-8")
    user = int(re.search(r"^USER_FONT_PX = (\d+)", chat_src, re.M).group(1))
    ok(user in allowed_px, f"用户气泡 {user}px 同档")
    # 渲染出来的 markdown 里也不许有野值（标题、引用、表格都走这里）
    md = (ROOT / "core" / "markdown.py").read_text(encoding="utf-8")
    ok("{1: 21" not in md and "BODY_PX - 1" not in md and "BODY_PX - 2" not in md,
       "markdown 不再用 21/18/16 或 BODY_PX-1/-2 这类推导出来的野值")

    print("— 动效总开关 —")
    motion.MOTION.on()
    ok(motion.MOTION.ms("enter") == tokens.MS["enter"],
       f"开着的时候按 token 给时长（enter={tokens.MS['enter']}）")
    motion.MOTION.off()
    ok(all(motion.MOTION.ms(k) == 0 for k in tokens.MS),
       "关掉之后全部返 0：直接到终态，不是「不播但等」")
    ok(motion.MOTION.ms("flash") == 0 and motion.MOTION.enabled() is False,
       "enabled() 也说 false（视图层按这个决定要不要建动画对象）")
    motion.MOTION.on()
    ok(motion.MOTION.ms("flash") == tokens.MS["flash"], "再打开就恢复")

    print(f"\n设计 token 测试 {PASS + FAIL}/{PASS + FAIL}，通过 {PASS}，失败 {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
