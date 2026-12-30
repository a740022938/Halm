# -*- coding: utf-8 -*-
"""浏览器包（S7m-2c-13l）：状态机 / 路径 / 卸载边界 / 地址归一。

**不真装 662 MB**。这里只测「不碰网络也能判对错」的部分：
- `state()` 的三态（没装 / 装到一半 / 装好）：界面靠它说话，判错就会
  「显示装好、点开报错」或者「已经不在了还让你点卸载」；
- `uninstall()` 只删包、默认不删浏览数据（登录态是用户的，不是程序的）；
- `norm_url()` 的四条分支（纯 stdlib，能离线跑）。
真跑浏览器窗口的链路由 `scripts/shots/shot_browser.py` 负责（它会真开真站点）。
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import browser_pack as bp                      # noqa: E402
from core.browser_url import norm_url                    # noqa: E402
from core.infra import home                              # noqa: E402
from core.infra.engine import runtime_env as rtenv       # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def main():
    work = ROOT / "data" / "browser-pack-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    old_root = home.ROOT
    home.ROOT = work                                 # 所有路径都跟着这个走

    try:
        # ---- 1. 没装
        st = bp.state()
        check("没装：absent 且体积 0", st["status"] == "absent" and st["size_mb"] == 0.0, str(st))

        # ---- 2. 目录在、没版本戳 = 装到一半
        d = bp.dirs()
        d["root"].mkdir(parents=True, exist_ok=True)
        st = bp.state()
        check("半截：目录在无版本戳 → broken", st["status"] == "broken", str(st))
        check("半截：能说出为什么", bool(st["why"]), st.get("why", ""))

        # ---- 3. 版本戳在、但 runtime 里的 python 不在
        d["meta"].write_text(json.dumps({"version": bp.PIN}), "utf-8")
        st = bp.state()
        check("缺解释器 → broken", st["status"] == "broken" and "python" in st["why"], str(st))

        # ---- 4. 补齐 = installed（两个入口脚本按 install 的原名落盘）
        bp.python().parent.mkdir(parents=True, exist_ok=True)
        bp.python().write_bytes(b"")
        for _n in bp._HOST_FILES:
            (d["root"] / _n).write_text("# 假入口\n", "utf-8")
        d["meta"].write_text(json.dumps({"version": bp.PIN,
                                        "installed_at": "2026-12-30 00:00:00"}), "utf-8")
        st = bp.state()
        check("齐了 → installed", st["status"] == "installed", str(st))
        check("installed 报出版本与装好时刻",
              st["version"] == bp.PIN and bool(st.get("installed_at")), str(st))
        # 这条是 2026-12-31 dist 里踩的坑：state 查 host.py，install 拷的是
        # browser_host.py → 装好了也永远报「装坏了」。
        check("state 查的入口名就是 install 拷的那个", d["host"].name in bp._HOST_FILES,
              d["host"].name)
        (d["root"] / "browser_url.py").unlink()
        check("缺地址栏脚本 → broken（入口 import 不到它）",
              bp.state()["status"] == "broken", str(bp.state()))
        (d["root"] / "browser_url.py").write_text("# 假入口\n", "utf-8")

        # ---- 5. 卸载：只删包，浏览数据留着
        d["profile"].mkdir(parents=True, exist_ok=True)
        (d["profile"] / "Cookies").write_text("x", "utf-8")
        bp.uninstall()
        check("卸载后回到 absent", bp.state()["status"] == "absent", str(bp.state()))
        check("卸载后浏览数据还在", (d["profile"] / "Cookies").is_file(), "")
        check("卸载后包目录没了", not d["root"].exists(), "")

        # ---- 6. 明说「连数据一起清」才清
        d["root"].mkdir(parents=True, exist_ok=True)
        (d["profile"] / "Cookies").write_text("x", "utf-8")
        bp.uninstall(keep_profile=False)
        check("keep_profile=False 才删数据", not d["profile"].exists(), "")

        # ---- 7. 体积统计（真写 1 MB）
        big = d["root"] / "blob.bin"
        d["root"].mkdir(parents=True, exist_ok=True)
        big.write_bytes(b"\0" * (1024 * 1024))
        check("体积算得出来（≈1 MB）", abs(bp._size_mb(d["root"]) - 1.0) <= 0.2,
              f"{bp._size_mb(d['root'])}")

        # ---- 8. 入口文件清单：漏一个 host 就起不来
        check("入口清单里 host 与 url 两个都在", set(bp._HOST_FILES) == {"browser_host.py", "browser_url.py"},
              str(bp._HOST_FILES))
        src = bp._host_source().parent
        check("这两个文件在壳里真存在（打包 datas 的依据）",
              all((src / n).is_file() for n in bp._HOST_FILES),
              str([n for n in bp._HOST_FILES if not (src / n).is_file()]))

        # ---- 9. 地址归一
        cases = [
            ("", "about:blank"),
            ("  ", "about:blank"),
            ("https://example.com", "https://example.com"),
            ("http://localhost:8189/", "http://localhost:8189/"),
            ("example.com", "https://example.com"),
            ("localhost:8080", "http://localhost:8080"),
            ("127.0.0.1:8189/queue", "http://127.0.0.1:8189/queue"),
            ("怎么修马桶", "https://www.bing.com/search?q=%E6%80%8E%E4%B9%88%E4%BF%AE%E9%A9%AC%E6%A1%B6"),
            ("张三 微博", "https://www.bing.com/search?q=%E5%BC%A0%E4%B8%89%20%E5%BE%AE%E5%8D%9A"),
        ]
        for raw, want in cases:
            got = norm_url(raw)
            check(f"归一：{raw!r} → {want[:44]}", got == want, f"得到 {got}")

        # ---- 10. 建 venv 的解释器：源码树用自己，打包态只认壳根的 python
        #    打包后 sys.executable 是 Halm.exe，拿它 `-m venv` 会**再拉起一个壳**
        #    并挂到超时（2026-12-31 dist 里点「安装浏览器」现场撞的坑）。
        check("源码态：建 venv 用当前解释器", Path(rtenv.own_python()) == Path(sys.executable),
              rtenv.own_python())
        shell = work / "shell"
        (shell / "python").mkdir(parents=True, exist_ok=True)
        fake_py = shell / "python" / "python.exe"
        fake_py.write_bytes(b"")
        old_exe = sys.executable
        had_frozen = hasattr(sys, "frozen")
        old_frozen = getattr(sys, "frozen", None)
        try:
            sys.executable = str(shell / "Halm.exe")
            sys.frozen = True
            got = rtenv.own_python()
            check("打包态：建 venv 用 <壳根>\\python\\python.exe", Path(got) == fake_py, got)
            check("打包态：绝不退回 Halm.exe", Path(got).name != "Halm.exe", got)
            fake_py.unlink()
            raised = ""
            try:
                rtenv.own_python()
            except rtenv.EnvError as e:
                raised = str(e)
            check("打包态：没带 python 就报错，不闷头用 Halm.exe", "python" in raised.lower(), raised)
        finally:
            sys.executable = old_exe
            if had_frozen:
                sys.frozen = old_frozen
            else:
                del sys.frozen
    finally:
        home.ROOT = old_root
        shutil.rmtree(work, ignore_errors=True)

    total, ok_n = len(checks), sum(1 for c in checks if c)
    print(f"\n全绿：{ok_n}/{total}" if ok_n == total else f"\n有红：{total - ok_n}/{total} 失败")
    return 0 if ok_n == total else 1


if __name__ == "__main__":
    sys.exit(main())
