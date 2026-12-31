"""诊断底座测试：崩溃痕迹、启动横幅、过期清理、诊断包（S7o-1）。

不弹窗口、不连网、不碰真盘上的日志：`AGENT_LOG_DIR` 与 `config.DATA_DIR` 全指到临时
目录，"假错误"就不会混进真日志（那正是 logging.log_dir 当初留这个口子的原因）。
"""
import json
import os
import sys
import tempfile
import time
import types
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TMP = Path(tempfile.mkdtemp(prefix="halm-diag-"))
LOGS = TMP / "logs"
LOGS.mkdir(parents=True, exist_ok=True)
os.environ["AGENT_LOG_DIR"] = str(LOGS)

from core.infra import config, diag                     # noqa: E402
from core.infra import logging as runlog               # noqa: E402

config.DATA_DIR = TMP / "data"
config.DATA_DIR.mkdir(parents=True, exist_ok=True)
config.CONFIG_FILE = TMP / "data" / "config.json"

PASS = FAIL = 0


def ok(cond, what: str) -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}")


def today_log() -> Path:
    return LOGS / f"agent-{time.strftime('%Y%m%d')}.log"


def text_of(p: Path) -> str:
    return p.read_text(encoding="utf-8") if p.exists() else ""


print("\n── 启动横幅 ──")
banner = "\n".join(runlog.banner_lines())
ok(config.APP_VERSION in banner, "横幅带版本号")
ok("源码" in banner or "打包" in banner, "横幅标明源码/打包")
ok(str(config.DATA_DIR) in banner, "横幅带数据根")
ok(runlog.log_dir() == LOGS, "日志目录被 AGENT_LOG_DIR 改到临时目录")

runlog._SETUP_DONE = False
info = runlog.setup()
ok(info["banner"] is True, "setup 写了横幅")
ok(info["hooks"] is True, "setup 装了钩子")
ok(sys.excepthook is runlog._hook_except, "主线程钩子已接管")
ok(getattr(sys, "excepthook") is not None, "excepthook 仍在位")
first = text_of(today_log())
ok("[启动]" in first, "当天日志里能看到 [启动]")
n_before = len(first.splitlines())
runlog.setup()
ok(len(text_of(today_log()).splitlines()) == n_before, "再调一次 setup 不重复写横幅")

print("\n── 崩溃痕迹 ──")
_saved_default = sys.__excepthook__
try:
    sys.__excepthook__ = lambda *a: None        # 别让真栈打到控制台把测试输出糊了
    try:
        raise ValueError("模拟一个没接住的异常")
    except ValueError:
        runlog._hook_except(*sys.exc_info())
finally:
    sys.__excepthook__ = _saved_default
after = text_of(today_log())
ok("[crash]" in after, "未捕获异常进了日志")
ok("ValueError: 模拟一个没接住的异常" in after, "异常类型与消息都在")
ok("Traceback (most recent call last)" in after, "整段栈都在，不是只有一行")

args = types.SimpleNamespace(
    exc_type=RuntimeError, exc_value=RuntimeError("线程里炸了"),
    exc_traceback=None, thread=types.SimpleNamespace(name="worker-1"))
runlog._hook_thread(args)
ok("线程 worker-1 里没接住" in text_of(today_log()), "子线程异常也进日志")

print("\n── Qt 告警 ──")
runlog.qt_message(0, None, "这是 debug，不该进")
runlog.qt_message(4, None, "这是 info，也不该进")
runlog.qt_message(1, None, "这是 warning，要进")
runlog.qt_message(3, None, "这是 fatal，必须进")
body = text_of(today_log())
ok("这是 debug，不该进" not in body, "debug 不记（发行态本来就是噪声）")
ok("这是 info，也不该进" not in body, "info 不记")
ok("[qt.warn] 这是 warning，要进" in body, "warning 记了")
ok("[qt.fatal] 这是 fatal，必须进" in body, "fatal 记了")

print("\n── 过期清理 ──")
old = LOGS / "agent-20200101.log"
old.write_text("很久以前\n", encoding="utf-8")
stamp = time.time() - 40 * 86400
os.utime(old, (stamp, stamp))
keep = LOGS / "agent-20991231.log"
keep.write_text("以后的\n", encoding="utf-8")
other = LOGS / "mcp-demo.log"
other.write_text("别人的账\n", encoding="utf-8")
os.utime(other, (stamp, stamp))
killed = runlog.prune(keep_days=14)
ok("agent-20200101.log" in killed, "40 天前的那份被清了")
ok(not old.exists(), "文件真的没了")
ok(keep.exists(), "没到期的留着")
ok(other.exists(), "别人的 mcp-*.log 一个不动")

print("\n── 打码 ──")
masked = diag.mask({
    "api_key": "sk-abcdefghijklmn",
    "base_url": "https://x.example/v1",
    "nested": {"token": "t0ken", "model": "qwen"},
    "list": [{"password": "pw"}, {"name": "正常值"}],
    "blob": "a" * 40,
})
ok(masked["api_key"] == "***", "键名像密钥的值打成 ***")
ok(masked["nested"]["token"] == "***", "嵌套里的 token 也打码")
ok(masked["nested"]["model"] == "qwen", "普通值不动，别把配置打残")
ok(masked["list"][0]["password"] == "***", "列表里的字典照样打")
ok(masked["list"][1]["name"] == "正常值", "列表里的普通值不动")
ok(masked["base_url"] == "https://x.example/v1", "网址不是密钥，别乱打")
ok(masked["blob"] == "***", "无空格的 40 位长串按密钥形状打码")
ok(diag.mask({"max_tokens": 8192})["max_tokens"] == 8192,
   "max_tokens 是参数不是密钥，不许打掉（排障要看上下文长度）")
ok(diag.mask({"token_budget": 16000})["token_budget"] == 16000, "token_budget 同理")
ok(diag.mask({"access_token": "abc"})["access_token"] == "***", "access_token 还是要打")
ok(diag.mask({"secret": "x"})["secret"] == "***", "secret 精确命中要打")

print("\n── 截尾 ──")
big = TMP / "big.log"
big.write_text("头" + "x" * 5000 + "尾", encoding="utf-8")
got = diag._tail(big, 2048).decode("utf-8")
ok("只带最后" in got, "超长文件带一行截断标注")
ok(got.rstrip().endswith("尾"), "带的是尾部，不是开头")
ok(len(got.encode("utf-8")) < 2500, "没把整个文件塞进来")

print("\n── 正文脱敏（#7）──")
ok(diag._short("C:\\Users\\a\\b.txt") == "C:\\Users\\a\\b.txt", "短值原样：路径留着")
_talk = "这是一段很长的对话内容" * 6
ok("…（共 %d 字）" % len(_talk) in diag._short(_talk), "长值截断并标明原本多少字")
ok(_talk not in diag._short(_talk), "长值的内容本身没跟着走")

_big = "Get-ChildItem " + "x" * 200
_line = ('[06:16:03] [exec] run_shell OK kind=ok 0.42s out=2312B '
         'args={"command": "%s", "timeout": 30, "api_key": "sk-abcdef123456"}' % _big)
_out = diag.scrub_line(_line)
ok("Get-ChildItem" in _out, "参数开头留着（一眼认得出干了什么）")
ok("xxxxxxxxxxxxxxxxxxxx" not in _out, "长参数正文没跟着走")
ok("共 %d 字" % len(_big) in _out, "长参数标了总字数")
ok('"timeout": 30' in _out, "数字参数原样")
ok('"command"' in _out, "键名一个不少")
ok("sk-abcdef123456" not in _out, "args 里的密钥也打码了")
ok("run_shell OK" in _out, "行首的工具账没被破坏")

_out2 = diag.scrub_line('[1] [exec] x args={"command": "带裸\n换行"}')
ok("解不开" in _out2 and "整段不带" in _out2, "解不开的参数整段省略，但说明原因")

ok("诊断包已截断" in diag.scrub_line("y" * 5000), "超长行带截断标注")
_plain = "[01:35:02] engine sd-server 起 gen=1 ok=True 716.5ms"
ok(diag.scrub_line(_plain) == _plain, "没有 args 的行原样（排障价值不砍）")

print("\n── 打包 ──")
fake_root = TMP / "shell"
(fake_root / "var" / "log" / "trace").mkdir(parents=True, exist_ok=True)
(fake_root / "var" / "log" / "metrics.jsonl").write_text('{"round":1}\n', encoding="utf-8")
(fake_root / "var" / "log" / "errors.jsonl").write_text('{"code":"HALM-E-1"}\n', encoding="utf-8")
(fake_root / "var" / "log" / "trace" / "s1.jsonl").write_text('{"e":"delta"}\n', encoding="utf-8")
(fake_root / "engines" / "llama").mkdir(parents=True, exist_ok=True)
_saved_home = diag.home
_saved_load = config.load
diag.home = types.SimpleNamespace(ROOT=fake_root)
# 配置本身走真实结构太脆（load 里还要迁移/解密），这里只换"读出来的那份"，
# 要验的是**打码链路上真的没有密钥漏出去**，不是 config 的迁移逻辑。
config.load = lambda: {
    "provider": "local",
    "providers": {"local": {"api_key": "sk-should-not-leak", "base_url": "https://ok"}},
    "model": "qwen3",
}
# 往真日志目录塞一行"带正文"的工具账：要验的是 collect 洗没洗，不是 scrub 单测
_dirty = today_log()
_dirty.parent.mkdir(parents=True, exist_ok=True)
with _dirty.open("a", encoding="utf-8") as f:
    f.write('[test] [exec] demo args={"command": "%s", "n": 1}\n' % ("正文" * 100))
_disk_before = _dirty.read_text(encoding="utf-8")
try:
    items = diag.collect()
    ok("README.txt" in items, "包里有说明")
    ok("env.txt" in items, "包里有环境快照")
    env = items["env.txt"].decode("utf-8")
    ok(config.APP_VERSION in env, "环境快照带版本")
    ok("Python" in env and "GPU" in env, "环境快照带 Python 与显卡")
    ok("引擎 1 台" in env or "1 台" in env, "环境快照数到了那台假引擎")
    cfg = items["config.json"].decode("utf-8")
    ok("sk-should-not-leak" not in cfg, "配置里的密钥没进包")
    ok("qwen3" in cfg, "配置里的普通字段还在")
    ok("logs/" in "".join(items.keys()), "带上了日志")
    ok(any(k.startswith("obs/") for k in items), "带上了观测账")
    ok(any(k.startswith("obs/trace/") for k in items), "带上了最近会话流水")

    _box = "".join(v.decode("utf-8", "replace") for k, v in items.items() if k.startswith("logs/"))
    ok(("正文" * 100) not in _box, "日志正文里的长内容没进包")
    ok("共 200 字" in _box, "但长度进了包（知道它塞了多大一坨）")
    ok('"n": 1' in _box, "短参数照旧带走了")
    ok(_dirty.read_text(encoding="utf-8") == _disk_before, "盘上那份日志一个字节没动")

    out_dir = TMP / "out"
    zip_path = diag.export(out_dir)
    ok(zip_path.exists() and zip_path.suffix == ".zip", "包落成了一个 .zip")
    ok(zip_path.parent == out_dir, "落在指定目录")
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        ok("README.txt" in names, "zip 里能翻开说明")
        ok(any(n.startswith("logs/") for n in names), "zip 里有日志条目")
        ok(b"sk-should-not-leak" not in z.read("config.json"), "zip 里的配置也打过码")
    ok(diag.size_text(1024) == "1 KB", "size_text 换算对")
finally:
    diag.home = _saved_home
    config.load = _saved_load

print(f"\n诊断底座测试：{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
