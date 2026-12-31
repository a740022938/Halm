"""把 `core/tokens.py` 翻成手机端能吃的一份 CSS 变量表。

**为什么要有这一步**：手机页面是浏览器在跑，不认 Python 的 dict。以前 `page.py`
手写了 33 处十六进制色（待修 #19），桌面换一次皮手机不会跟着变，也没有测试会红。
现在颜色仍然只有一个来源：改 `core/tokens.py` → 重跑这个脚本 → `tokens.css` 跟着变。
谁在页面里手写 `#xxxxxx`，`tests/test_phone_v2.py` 直接红。

三档配色写在 CSS 里（对应设置里「跟随系统 / 暗色 / 浅色」）：

* `:root` —— 浅色兜底，什么都没设时就是它；
* `html[data-theme="auto"]` + `prefers-color-scheme: dark` —— 跟随系统，只有系统是
  深色时才覆盖；
* `html[data-theme="dark"]` —— 手动定死，不受系统影响。

用法：
    venv\\Scripts\\python.exe -X utf8 scripts\\dev\\gen_phone_tokens.py           # 写盘
    venv\\Scripts\\python.exe -X utf8 scripts\\dev\\gen_phone_tokens.py --check   # 只比对
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core import tokens                                   # noqa: E402

OUT = ROOT / "core" / "phone" / "static" / "v2" / "css" / "tokens.css"

HEAD = (
    "/* 由 scripts/dev/gen_phone_tokens.py 从 core/tokens.py 生成，勿手改。\n"
    "   改颜色请改 core/tokens.py 再重跑：\n"
    "   venv\\Scripts\\python.exe -X utf8 scripts\\dev\\gen_phone_tokens.py */\n"
)


def _colors(pal: dict) -> str:
    return "".join(f"  --c-{k.replace('_', '-')}: {v};\n" for k, v in pal.items())


def _scale(prefix: str, table: dict, unit: str) -> str:
    return "".join(f"  --{prefix}-{k}: {v}{unit};\n" for k, v in table.items())


def _fonts(f: dict) -> str:
    ui = (f'"{f["ui"]}", "{f["latin"]}", -apple-system, "PingFang SC", sans-serif')
    mono = f'"{f["mono"]}", "{f["mono_fallback"]}", monospace'
    return f"  --font-ui: {ui};\n  --font-mono: {mono};\n"


def render() -> str:
    light, dark = tokens.LIGHT, tokens.DARK
    out = [HEAD]
    out.append("\n/* 浅色兜底：没设 data-theme、或脚本来不及跑时，就是这一套 */\n")
    out.append(":root {\n  --scheme: light;\n")
    out.append(_colors(light))
    out.append(_scale("fs", tokens.TYPE, "px"))
    out.append(_scale("sp", tokens.SPACE, "px"))
    out.append(_scale("r", tokens.RADIUS, "px"))
    out.append(_scale("ms", tokens.MS, "ms"))
    out.append(_fonts(tokens.FONT))
    out.append("}\n")

    dark_body = "  --scheme: dark;\n" + _colors(dark)
    out.append("\n/* auto：跟随系统，只在系统深色时覆盖 */\n")
    out.append('@media (prefers-color-scheme: dark) {\n  html[data-theme="auto"] {\n')
    out.append(dark_body)
    out.append("  }\n}\n")
    out.append("\n/* dark：手动定死 */\n")
    out.append('html[data-theme="dark"] {\n')
    out.append(dark_body)
    out.append("}\n")
    return "".join(out)


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        old = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
        if old == text:
            print("tokens.css 与 core/tokens.py 一致")
            return 0
        print("tokens.css 与 core/tokens.py 不一致，重跑本脚本")
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    # 固定 LF：这份是给浏览器读的，跟仓库里 ui/ 那批保持一致
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"已写入 {OUT.relative_to(ROOT)}（{len(text)} 字符）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
