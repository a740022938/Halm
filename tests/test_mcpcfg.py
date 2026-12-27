"""MCP 配置层测试：校验 / 规范化 / 增删改名 / 权限表 / 探测。

界面只是壳，真正怕出错的是这一层——写错一个键，整台 server 就静默不加载。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import mcpcfg  # noqa: E402

ok = fail = 0
fails = []


def chk(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print("  ok  " + name)
    else:
        fail += 1
        fails.append(name)
        print("  FAIL " + name + (f"  {extra}" if extra else ""))


print("— 校验 —")
good = {"command": "python.exe", "args": ["a.py"], "mode": "read", "timeout": 60}
chk("正常配置通过", mcpcfg.validate("demo", good) == "", mcpcfg.validate("demo", good))
chk("名字不能空", "名字不能为空" in mcpcfg.validate("", good))
chk("名字不能带空格", "只能" in mcpcfg.validate("my server", good))
chk("名字不能带斜杠", "只能" in mcpcfg.validate("a/b", good))
chk("名字太长也不行", "只能" in mcpcfg.validate("x" * 40, good))
chk("点横杠下划线都行", mcpcfg.validate("my.srv-1_a", good) == "")
chk("命令不能空", "命令不能为空" in mcpcfg.validate("d", {"command": "  "}))
chk("默认权限要合法", "默认权限" in mcpcfg.validate("d", dict(good, mode="admin")))
chk("超时得是数字", "数字" in mcpcfg.validate("d", dict(good, timeout="好久")))
chk("超时不能太大", "1～3600" in mcpcfg.validate("d", dict(good, timeout=99999)))
chk("超时不能是负数", "1～3600" in mcpcfg.validate("d", dict(good, timeout=-5)))
chk("工具权限写错要报",
    "权限写错了" in mcpcfg.validate("d", dict(good, tool_modes={"x": "跑"})))
chk("工具权限对就行",
    mcpcfg.validate("d", dict(good, tool_modes={"x": "write"})) == "")
chk("参数得是列表", "一行一个" in mcpcfg.validate("d", dict(good, args="a.py")))
chk("allow 得是列表", "allow" in mcpcfg.validate("d", dict(good, allow="t1")))

print("— 规范化 —")
c = mcpcfg.clean({"command": " p.exe ", "args": [" a ", "", "  ", "b"],
                  "mode": "乱写", "timeout": "90", "enabled": 0,
                  "tool_modes": {"x": "write", "y": "错的"}, "desc": "  说 明  "})
chk("命令去空白", c["command"] == "p.exe", c)
chk("参数去空行", c["args"] == ["a", "b"], c)
chk("非法权限回落只读", c["mode"] == "read", c)
chk("超时转成整数", c["timeout"] == 90, c)
chk("enabled 转 bool", c["enabled"] is False, c)
chk("坏的工具权限被丢掉", c["tool_modes"] == {"x": "write"}, c)
chk("说明去空白", c["desc"] == "说 明", c)
chk("空的可选字段不写进去", "cwd" not in c and "env" not in c, c)
chk("超时溢出会被夹住",
    mcpcfg.clean({"command": "x", "timeout": 99999})["timeout"] == 3600)
chk("扩展字段原样保留",
    mcpcfg.clean({"command": "x", "custom": 1}).get("custom") == 1)

print("— 增删改名 —")
cfg = {"mcp": {"servers": {"a": {"command": "x"}, "b": {"command": "y"}}}}
mcpcfg.put(cfg, "a", {"command": "z", "mode": "write"})
chk("put 覆盖同名", cfg["mcp"]["servers"]["a"]["command"] == "z")
chk("put 会顺手规范化", cfg["mcp"]["servers"]["a"]["mode"] == "write")
mcpcfg.put(cfg, "c", {"command": "w"})
chk("put 新增", "c" in cfg["mcp"]["servers"])
mcpcfg.drop(cfg, "b")
chk("drop 删掉", "b" not in cfg["mcp"]["servers"])
chk("drop 成功回空串", mcpcfg.drop(cfg, "b") == "")
mcpcfg.rename(cfg, "a", "aa")
chk("rename 换键", "aa" in cfg["mcp"]["servers"] and "a" not in cfg["mcp"]["servers"])
chk("rename 内容跟着走", cfg["mcp"]["servers"]["aa"]["command"] == "z")
mcpcfg.rename(cfg, "不存在", "x")
chk("rename 不存在不动", "不存在" not in cfg["mcp"]["servers"])
chk("servers_of 空配置也给 dict", mcpcfg.servers_of({}) == {})
chk("servers_of 坏值也不炸", mcpcfg.servers_of({"mcp": {"servers": "xx"}}) == {})
chk("new_name 避开重名", mcpcfg.new_name(["server", "server2"]) == "server3",
    mcpcfg.new_name(["server", "server2"]))

print("— owner：谁提供的 —")
chk("缺 owner 按我装的算",
    mcpcfg.clean({"command": "x"})["owner"] == "user", mcpcfg.clean({"command": "x"}))
chk("shell 认得",
    mcpcfg.clean({"command": "x", "owner": "shell"})["owner"] == "shell")
chk("乱写的 owner 退回 user",
    mcpcfg.clean({"command": "x", "owner": "我们"})["owner"] == "user")
chk("owner 非法要被拦",
    "owner 只能是" in mcpcfg.validate("d", dict(good, owner="自家")))
chk("owner 合法放行", mcpcfg.validate("d", dict(good, owner="shell")) == "")
cfg_shell = {"mcp": {"servers": {"browser": {"command": "x", "owner": "shell"},
                                 "mine": {"command": "y", "owner": "user"}}}}
reason = mcpcfg.drop(cfg_shell, "browser")
chk("壳自带的拔不掉", "壳自带" in reason and "browser" in cfg_shell["mcp"]["servers"], reason)
chk("壳自带的 force 才拔得掉",
    mcpcfg.drop(cfg_shell, "browser", force=True) == ""
    and "browser" not in cfg_shell["mcp"]["servers"])
chk("我装的照旧能拔", mcpcfg.drop({"mcp": {"servers": {"m": {"command": "y",
                                                            "owner": "user"}}}}, "m") == "")

print("— deps：它靠什么活着 —")
rows = mcpcfg.clean_deps(["E:\\Apps\\Tool", {"kind": "service", "url": "http://127.0.0.1:1/x",
                                             "label": "下载器"},
                          {"kind": "service"}, {"kind": "乱写", "path": "x"}])
chk("字符串当 app 路径", rows[0]["kind"] == "app" and rows[0]["path"] == "E:\\Apps\\Tool", rows)
chk("service 只留合法的", [r["kind"] for r in rows] == ["app", "service"], rows)
chk("没 url 的 service 丢掉", all(r.get("url") for r in rows if r["kind"] == "service"), rows)
chk("没 label 给默认", rows[0]["label"] == "依赖", rows[0])
chk("clean 会收敛 deps",
    mcpcfg.clean({"command": "x",
                  "deps": ["C:\\a", {"kind": "service", "url": "http://h"}]})["deps"][1]["url"]
    == "http://h")
chk("health 当一条 service 读",
    mcpcfg.deps_of({"health": {"url": "http://127.0.0.1:9/p", "label": "下载器"}})
    == [{"kind": "service", "url": "http://127.0.0.1:9/p", "label": "下载器"}])
chk("deps 优先于 health",
    [d["label"] for d in mcpcfg.deps_of({"deps": [{"kind": "app", "path": "C:\\x"}],
                                          "health": {"url": "http://h"}})] == ["依赖"])
chk("没有依赖就是空表", mcpcfg.deps_of({}) == [])
probe_rows = mcpcfg.probe_deps({"deps": [{"kind": "app", "path": str(ROOT), "label": "壳"},
                                         {"kind": "app", "path": str(ROOT / "没有这东西"),
                                          "label": "缺的"}]})
chk("app 依赖：在的算在", probe_rows[0][1] is True, probe_rows)
chk("app 依赖：不在的要说出路径",
    probe_rows[1][1] is False and "不在" in probe_rows[1][2], probe_rows)

print("— 占位符 —")
r = mcpcfg.render({"command": "{py}",
                   "args": ["{shell}/mcp/demo_server.py", "--x", "{data}/logs"],
                   "cwd": "{shell}",
                   "deps": [{"kind": "app", "path": "{shell}/venv"}]})
chk("command 换成当前解释器", r["command"] == sys.executable, r["command"])
# 路径类的按 Path 比：配置里习惯写正斜杠，Windows 上拼完可能混分隔符，能跑就行
chk("args 逐条换",
    Path(r["args"][0]).resolve() == (ROOT / "mcp" / "demo_server.py").resolve(), r["args"])
chk("args 里没占位的原样",
    r["args"][1] == "--x"
    and Path(r["args"][2]).resolve() == (ROOT / "data" / "logs").resolve(), r["args"])
chk("cwd 也换", Path(r["cwd"]).resolve() == ROOT.resolve(), r["cwd"])
chk("deps 的 path 也换",
    Path(r["deps"][0]["path"]).resolve() == (ROOT / "venv").resolve(), r["deps"])
chk("render 不改原件",
    (lambda spec: (mcpcfg.render(spec), spec)[1]["command"])({"command": "{py}"}) == "{py}")
chk("host：{py} 就是壳自带环境", mcpcfg.host_of({"command": "{py}"}) == "壳自带环境")
chk("host：外部 venv 认得出是谁的",
    "工具箱Pro" in mcpcfg.host_of({"command": r"E:\AI\工具箱Pro\venv\Scripts\python.exe"}),
    mcpcfg.host_of({"command": r"E:\AI\工具箱Pro\venv\Scripts\python.exe"}))
chk("host：系统解释器算外部",
    mcpcfg.host_of({"command": r"C:\Python313\python.exe"}) == "外部解释器")
chk("host：没命令给横杠", mcpcfg.host_of({}) == "—")

print("— 出厂与迁移 —")
chk("出厂的命令用占位符", mcpcfg.factory("browser")["command"] == "{py}")
chk("出厂的参数指向仓库 mcp/", "{shell}/mcp/browser_server.py" in mcpcfg.factory("browser")["args"])
chk("没有这台就空 dict", mcpcfg.factory("media") == {})
built = {"command": sys.executable, "args": [str(ROOT / "mcp" / "browser_server.py")]}
chk("两条都成立才算壳自带", mcpcfg.looks_builtin("browser", built) is True)
chk("命令换了就不算",
    mcpcfg.looks_builtin("browser", dict(built, command=r"E:\AI\工具箱Pro\venv\Scripts\python.exe"))
    is False)
chk("参数不在 mcp/ 下也不算",
    mcpcfg.looks_builtin("browser", dict(built, args=[r"E:\别处\b.py"])) is False)
chk("不在出厂表里的名字不算", mcpcfg.looks_builtin("media", built) is False)

old = {"mcp": {"servers": {
    "browser": {"command": sys.executable,
                "args": [str(ROOT / "mcp" / "browser_server.py")], "mode": "read"},
    "media": {"command": r"E:\AI\工具箱Pro\venv\Scripts\python.exe",
              "args": [r"D:\agent-shell\mcp\media_server.py"], "mode": "write"},
    "freedl": {"command": sys.executable, "args": [str(ROOT / "mcp" / "freedl_server.py")],
               "health": {"url": "http://127.0.0.1:{port}/api/ping",
                          "port_of": "C:\\a\\config.json", "label": "下载器"}},
    "demo": {"command": "x"},
}}}
chk("迁移说动过", mcpcfg.migrate(old) is True)
chk("迁移：壳自带的认出来", old["mcp"]["servers"]["browser"]["owner"] == "shell",
    old["mcp"]["servers"]["browser"].get("owner"))
chk("迁移：外部 venv 那台算我装的", old["mcp"]["servers"]["media"]["owner"] == "user")
chk("迁移：health 折成 deps",
    old["mcp"]["servers"]["freedl"]["deps"][0]["url"].startswith("http://127.0.0.1:"),
    old["mcp"]["servers"]["freedl"])
chk("迁移：health 不留着", "health" not in old["mcp"]["servers"]["freedl"])
chk("迁移：demo 标成示例", old["mcp"]["servers"]["demo"].get("sample") is True)
snap = repr(old)
chk("迁移幂等（跑第二遍不再动）", mcpcfg.migrate(old) is False and repr(old) == snap)
chk("迁移：写死的解释器折成 {py}",
    old["mcp"]["servers"]["browser"]["command"] == "{py}",
    old["mcp"]["servers"]["browser"].get("command"))
chk("迁移：仓库里的脚本折成 {shell}/",
    old["mcp"]["servers"]["browser"]["args"] == ["{shell}/mcp/browser_server.py"],
    old["mcp"]["servers"]["browser"].get("args"))
chk("迁移：外部 venv 的命令不折（那不是随仓库搬的东西）",
    old["mcp"]["servers"]["media"]["command"] == r"E:\AI\工具箱Pro\venv\Scripts\python.exe",
    old["mcp"]["servers"]["media"].get("command"))

print("— 折占位符（只碰绝对路径）—")
ph = {"command": sys.executable,
      "args": [str(ROOT / "mcp" / "browser_server.py"), "--port", "9222"],
      "cwd": str(ROOT)}
chk("折过一遍", mcpcfg.placeholders(ph) is True)
chk("参数里的开关原样留着（别把 --port 算成仓库子目录）",
    ph["args"] == ["{shell}/mcp/browser_server.py", "--port", "9222"], ph["args"])
chk("工作目录就是仓库根", ph["cwd"] == "{shell}", ph.get("cwd"))
chk("第二遍一个字节都不动", mcpcfg.placeholders(ph) is False)
chk("渲染回来还是原样",
    Path(mcpcfg.render(ph)["args"][0]).resolve()
    == (ROOT / "mcp" / "browser_server.py").resolve(), mcpcfg.render(ph)["args"])
out = {"command": r"E:\AI\工具箱Pro\venv\Scripts\python.exe", "args": [r"D:\别的盘\x.py"]}
chk("仓库外的一条都不碰", mcpcfg.placeholders(out) is False, out)

cwdy = {"mcp": {"servers": {"toolbox": {"command": "x", "cwd": r"E:\AI\工具箱Pro"}}}}
mcpcfg.migrate(cwdy)
chk("有工作目录就顺手记成一条依赖",
    cwdy["mcp"]["servers"]["toolbox"]["deps"][0]["path"] == r"E:\AI\工具箱Pro"
    and cwdy["mcp"]["servers"]["toolbox"]["deps"][0]["label"] == "工具箱Pro",
    cwdy["mcp"]["servers"]["toolbox"].get("deps"))
chk("记过依赖就不再重复记", mcpcfg.migrate(cwdy) is False)

print("— 列表摘要 —")
s = mcpcfg.summary({"command": "D:\\a\\python.exe", "mode": "write",
                    "tool_modes": {"x": "write", "y": "read"}})
chk("摘要显示程序名", "python.exe" in s, s)
chk("摘要显示档位", "标准" in s, s)
chk("摘要显示单独提权数", "2 个" in s, s)
chk("停用的会说停用", "已停用" in mcpcfg.summary({"enabled": False}), )
chk("没命令也说得清", "没配命令" in mcpcfg.summary({}), mcpcfg.summary({}))

print("— 权限表 —")
spec = {"mode": "read", "tool_modes": {"click": "write"}}
tools = [{"name": "open", "description": "打开"}, {"name": "click", "description": "点"}]
rows = mcpcfg.tool_modes_table(spec, tools)
chk("按默认档填", dict((n, m) for n, m, _ in rows)["open"] == "read")
chk("个别提权保住", dict((n, m) for n, m, _ in rows)["click"] == "write")
chk("说明带出来", rows[0][2] == "打开")
rows2 = mcpcfg.tool_modes_table(spec, None)
chk("没探测时只列配过的", [n for n, _, _ in rows2] == ["click"], rows2)

spec2 = {"mode": "read"}
mcpcfg.apply_tool_modes(spec2, [("a", "read", ""), ("b", "write", "")])
chk("和默认一样的就不记", spec2["tool_modes"] == {"b": "write"}, spec2)
mcpcfg.apply_tool_modes(spec2, [("b", "read", "")])
chk("改回默认就把记录删掉", spec2["tool_modes"] == {}, spec2)

print("— 探测 —")
spec = {"command": sys.executable,
        "args": [str(ROOT / "mcp" / "demo_server.py")], "timeout": 30}
tools, err = mcpcfg.discover("demo", spec, ROOT / "data" / "logs")
chk("能探测到 demo 工具", not err and len(tools) >= 1, (err, tools))
chk("探测结果带名字", tools and tools[0].get("name"), tools[:1])
bad_tools, bad_err = mcpcfg.discover("nope", {"command": str(ROOT / "nope.exe")},
                                     ROOT / "data" / "logs")
chk("起不来的不抛异常", bad_tools == [] and bad_err, bad_err)

print()
print(f"MCP 配置测试 {ok}/{ok + fail}" + ("" if not fail else f"，失败：{fails}"))
sys.exit(0 if not fail else 1)
