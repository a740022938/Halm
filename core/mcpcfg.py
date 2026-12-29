"""MCP server 配置的读写与校验（纯逻辑，不碰界面）。

界面只是壳：加/删/改 server、探测工具、配权限，最终都落成这里的
dict 结构写回 config.json。放独立文件是为了能脱离 Qt 测。

插头分两类（`owner`）：
- `shell` 随壳发行（代码在仓库 `mcp/` 下、跑在壳自己的解释器）——界面只可停用，
  名字与命令不可改，配「重置为出厂」；
- `user` 用户自己装的（外部 venv / 外部服务转发）——随便增删改。

「跑在哪」不存字段（它是 command 的派生事实，见 docs/架构.md #248），
要看就 `host_of()` 现算。路径里的 `{py}` `{shell}` `{data}` 在 `render()` 里
换成真路径，配置里永远存占位——仓库搬家、venv 重建不用改配置。
"""
import copy
import json
import os
import re
import sys
from pathlib import Path

MODES = ("read", "write", "exec")
MODE_LABELS = {"read": "只读", "write": "标准", "exec": "执行"}

# 谁提供的：随壳发行 / 我自己装的
OWNERS = ("shell", "user")
OWNER_LABELS = {"shell": "壳自带", "user": "我装的"}

# 名字会被拿去做工具前缀（mcp__<name>__<tool>），所以只允许安分字符
NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")

# 认得的字段，其余原样保留（别把用户手写的冷门字段吃掉）
KNOWN = ("command", "args", "env", "cwd", "enabled", "mode",
         "tool_modes", "timeout", "allow", "deny", "desc",
         "owner", "deps", "sample")

# 出厂默认只放「仓库搬家 / venv 重建会坏掉」的那几个字段（命令、参数、工作目录、依赖）。
# 权限档、超时、说明是用户的选择，「重置为出厂」不碰——重置不该顺手改人的权限。
#
# 权威来源是**代码旁边的侧车 manifest**：`mcp/manifests/<name>.json`，一个 server 一份，
# 身份（怎么拉起、默认权限、一句说明）跟着 server 代码走。下面这张 FALLBACK 表是快照兜底：
# manifest 目录被裁掉、或某份被写成坏 JSON 时，壳仍然知道自己带哪几台、怎么把它们拉起来。
# **加一台壳自带插头 = 写 server 代码 + 放一份 manifest**，不用回来改这个文件。
RESET_KEYS = ("command", "args", "env", "cwd", "owner", "deps", "sample")
MANIFEST_DIR = Path(__file__).resolve().parent.parent / "mcp" / "manifests"
MANIFEST_ERRORS = []            # 读坏的原因（测试断言这里为空；运行时只兜底不阻断）

FALLBACK = {
    "browser": {
        "command": "{py}",
        "args": ["{shell}/mcp/browser_server.py", "--port", "9222"],
        "cwd": "{shell}",
        "owner": "shell",
    },
    "disk": {
        "command": "{py}",
        "args": ["{shell}/mcp/disk_server.py"],
        "cwd": "{shell}",
        "owner": "shell",
    },
    "beer": {
        "command": "{py}",
        "args": ["{shell}/mcp/beer_server.py"],
        "cwd": "{shell}",
        "owner": "shell",
    },
    "demo": {
        "command": "{py}",
        "args": ["{shell}/mcp/demo_server.py"],
        "cwd": "{shell}",
        "owner": "shell",
        "sample": True,
    },
    "freedl": {
        # 下载器已经内置：代码 mcp/freedl/app、数据 data/freedl、内核 engines/freedl
        "command": "{py}",
        "args": ["{shell}/mcp/freedl_server.py"],
        "cwd": "{shell}",
        "owner": "shell",
    },
}

BUILTIN = FALLBACK              # 老名字，外部脚本还在读它；新代码请用 builtin_specs()


def manifest_of(name: str) -> dict:
    """读一台 server 的侧车 manifest（`mcp/manifests/<name>.json`），没有/坏了给空 dict。"""
    p = MANIFEST_DIR / f"{name}.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):        # silent-ok: 读不到就当没有，坏文件由 manifests() 记账
        return {}
    return data if isinstance(data, dict) else {}


def manifests() -> dict:
    """目录里全部 manifest：`{name: 全文}`，顺便把读坏的原因记进 MANIFEST_ERRORS。"""
    rows = {}
    del MANIFEST_ERRORS[:]
    if MANIFEST_DIR.is_dir():
        for p in sorted(MANIFEST_DIR.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                MANIFEST_ERRORS.append(f"{p.name}: {e}")
                continue
            if not isinstance(data, dict) or not str(data.get("name") or "").strip():
                MANIFEST_ERRORS.append(f"{p.name}: 缺 name")
                continue
            if not str(data.get("name")).strip().endswith(p.stem) or p.stem != str(data["name"]).strip():
                MANIFEST_ERRORS.append(f"{p.name}: name 与文件名不一致（{data['name']}）")
                continue
            rows[str(data["name"]).strip()] = data
    return rows


def builtin_specs() -> dict:
    """出厂表：manifest 优先，缺一台就退回 FALLBACK 那一台。

    只取「重置为出厂」该管的字段（RESET_KEYS）——manifest 里的说明、默认权限、
    超时是给人看的默认值，不属于重置范围。
    """
    rows = manifests()
    out = {}
    for name in list(FALLBACK) + [n for n in rows if n not in FALLBACK]:
        src = rows.get(name) or FALLBACK.get(name) or {}
        spec = {k: copy.deepcopy(src[k]) for k in RESET_KEYS if k in src}
        if spec:
            out[name] = spec
    return out


TEMPLATE = {
    "command": "",
    "args": [],
    "enabled": True,
    "owner": "user",
    "mode": "read",
    "tool_modes": {},
    "timeout": 120,
    "desc": "",
}


def servers_of(cfg: dict) -> dict:
    """配置里的 server 表（永远返回 dict，别让上层到处判空）。"""
    m = (cfg or {}).get("mcp") or {}
    s = m.get("servers")
    return s if isinstance(s, dict) else {}


def default() -> dict:
    return copy.deepcopy(TEMPLATE)


def new_name(taken) -> str:
    """给个不重名的默认名。"""
    taken = set(taken or ())
    for i in range(1, 100):
        n = f"server{i}" if i > 1 else "server"
        if n not in taken:
            return n
    return "server"


def validate(name: str, spec: dict) -> str:
    """返回错误说明，没问题返回空串。"""
    name = (name or "").strip()
    if not name:
        return "名字不能为空"
    if not NAME_RE.match(name):
        return "名字只能是字母、数字、下划线、点、横杠（最多 32 个字符）——它会变成工具名的前缀"
    if not isinstance(spec, dict):
        return "配置格式不对"
    if not str(spec.get("command") or "").strip():
        return "命令不能为空（要启动 server 的那个程序，比如 python.exe）"
    mode = spec.get("mode") or "read"
    if mode not in MODES:
        return f"默认权限只能是 {'/'.join(MODES)}"
    owner = str(spec.get("owner") or "").strip().lower()
    if owner and owner not in OWNERS:
        return f"owner 只能是 {'/'.join(OWNERS)}（谁提供的）"
    try:
        t = float(spec.get("timeout") or 120)
        if t <= 0 or t > 3600:
            return "超时要在 1～3600 秒之间"
    except (TypeError, ValueError):
        return "超时得是数字"
    bad = [k for k, v in (spec.get("tool_modes") or {}).items() if v not in MODES]
    if bad:
        return f"这些工具的权限写错了：{', '.join(map(str, bad))}"
    args = spec.get("args")
    if args is not None and not isinstance(args, (list, tuple)):
        return "参数得是一行一个（列表）"
    for k in ("allow", "deny"):
        v = spec.get(k)
        if v is not None and not isinstance(v, (list, tuple)):
            return f"{k} 得是列表"
    return ""


def clean(spec: dict) -> dict:
    """规范化：去掉空值、补默认、参数去空白行。

    结果对「语义相同的配置」是稳定的——没写 enabled/mode/timeout 的和写了默认值的
    归一成同一形态，这样「改没改过」才比得出来（不然点个保存就无脑重连一次）。
    """
    # 手写 json 里 enabled 可能是 0 / "false" / "no"，都算停用
    raw = spec.get("enabled", True)
    if isinstance(raw, str):
        on = raw.strip().lower() not in ("0", "false", "no", "off", "")
    else:
        on = bool(raw)
    owner = str(spec.get("owner") or "").strip().lower()
    out = {"enabled": on,
           "owner": owner if owner in OWNERS else "user",
           "mode": spec.get("mode") if spec.get("mode") in MODES else "read"}
    try:
        out["timeout"] = max(1, min(3600, int(float(spec.get("timeout") or 120))))
    except (TypeError, ValueError):
        out["timeout"] = 120
    if str(spec.get("command") or "").strip():
        out["command"] = str(spec["command"]).strip()
    for k in KNOWN:
        if k not in spec or k in ("enabled", "mode", "timeout", "command", "owner"):
            continue
        v = spec[k]
        if k == "deps":
            rows = clean_deps(v)
            if rows:
                out["deps"] = rows
            continue
        if k == "sample":
            if v:
                out["sample"] = True
            continue
        if k == "args":
            rows = [str(x).strip() for x in (v or []) if str(x).strip()]
            if rows:
                out["args"] = rows
            continue
        if k in ("allow", "deny"):
            rows = [str(x).strip() for x in (v or []) if str(x).strip()]
            if rows:
                out[k] = rows
            continue
        if k == "tool_modes":
            tm = {str(a): str(b) for a, b in (v or {}).items() if a and b in MODES}
            if tm:
                out["tool_modes"] = tm
            continue
        if k in ("env",):
            if v:
                out[k] = dict(v)
            continue
        s = str(v or "").strip()
        if s:
            out[k] = s
    # 其余字段原样带着，别把扩展字段丢了
    for k, v in spec.items():
        if k not in out and k not in KNOWN:
            out[k] = v
    return out


def put(cfg: dict, name: str, spec: dict) -> dict:
    """把一台 server 写进 cfg（就地改，返回 cfg）。"""
    cfg.setdefault("mcp", {}).setdefault("servers", {})
    cfg["mcp"]["servers"][name] = clean(spec)
    return cfg


def drop(cfg: dict, name: str, force: bool = False) -> str:
    """拔掉一台。壳自带的拒绝（不想要就停用），返回拒绝理由；成功返回空串。

    返回值从 cfg 改成「一句话理由」：界面要能把为什么拔不掉原样念给用户听，
    而原来的调用方（界面、测试）都是丢掉返回值用的，改了不伤谁。
    """
    s = servers_of(cfg)
    spec = s.get(name)
    if spec is None:
        return ""
    if not force and str(spec.get("owner") or "") == "shell":
        return f"「{name}」是壳自带的插头，不能拔——不想要就停用它"
    s.pop(name, None)
    return ""


def rename(cfg: dict, old: str, new: str) -> dict:
    """改名：工具前缀跟着变，工具级权限照旧带着。"""
    s = servers_of(cfg)
    if old == new or old not in s:
        return cfg
    s[new] = s.pop(old)
    return cfg


def summary(spec: dict) -> str:
    """列表里那一行小字：命令 + 工具数/权限。"""
    cmd = str(spec.get("command") or "")
    cmd = cmd.replace("\\", "/").split("/")[-1] or cmd
    bits = [cmd or "（没配命令）"]
    if spec.get("enabled") is False:
        bits.append("已停用")
    else:
        bits.append(MODE_LABELS.get(spec.get("mode") or "read", "只读"))
        n = len(spec.get("tool_modes") or {})
        if n:
            bits.append(f"{n} 个单独提权")
    return " · ".join(bits)


def tool_modes_table(spec: dict, tools) -> list:
    """给界面用的权限表：[(工具名, 当前档, 说明)]。
    tools 是探测出来的 [{"name","description"}]，没探测就只列已配过的。"""
    cur = spec.get("tool_modes") or {}
    base = spec.get("mode") or "read"
    rows, seen = [], set()
    for t in tools or []:
        n = t.get("name")
        if not n:
            continue
        seen.add(n)
        rows.append((n, cur.get(n) or base, (t.get("description") or "")[:120]))
    for n, m in cur.items():                 # 配过但这轮没探测到的，也留着
        if n not in seen:
            rows.append((n, m, ""))
    return rows


def apply_tool_modes(spec: dict, rows) -> dict:
    """把权限表写回 spec：和默认档一样的就不单独记（配置干净点）。"""
    base = spec.get("mode") or "read"
    tm = {}
    for n, m, *_ in rows:
        if not n:
            continue
        if m != base:
            tm[str(n)] = str(m)
    spec["tool_modes"] = tm
    return spec


def discover(name: str, spec: dict, log_dir=None):
    """连一次问它有哪些工具。返回 (tools, error)。连不上不抛。"""
    from core import mcp
    srv = mcp.Server(name or "probe", spec, log_dir)
    try:
        srv.handshake()
        srv.list_tools()
        out = []
        for t in srv.tools:
            n = t.get("name")
            if n:
                out.append({"name": n,
                            "description": (t.get("description") or "").strip()})
        return out, ""
    except Exception as e:                   # noqa: BLE001
        return [], f"{type(e).__name__}: {e}"
    finally:
        try:
            srv.close()
        except Exception:                    # noqa: BLE001
            pass


def _port_of_file(path: str) -> str:
    """从别人家的配置文件里读 `port`，读不到就返回空串。

    health 里可以写占位：

        "health": {"url": "http://127.0.0.1:{port}/api/ping",
                   "port_of": "C:\\path\\to\\app\\config.json"}

    对方改了端口，这盏灯自己跟过去，不用两边各存一份数字——2026-12-26 就是
    两边各记一份、改了一边没改另一边，插头静默错位探不通。
    """
    if not path:
        return ""
    import json
    import os
    try:
        with open(os.path.expanduser(path), encoding="utf-8-sig") as f:
            p = json.load(f).get("port")
    except Exception:                        # noqa: BLE001 读不到就当没配
        return ""
    if isinstance(p, int) and 0 < p < 65536:
        return str(p)
    if isinstance(p, str) and p.strip().isdigit():
        return str(int(p.strip()))
    return ""


def probe_health(spec: dict, timeout: float = 2.5) -> str:
    """插头背后的那个东西在不在。

    有些插头只是个转发层（比如 FreeDL 下载器），插头进程永远连得上，
    但真正干活的服务可能还没起——光看「插着 ●」看不出来。
    这类 server 在配置里写一行：

        "health": {"url": "http://127.0.0.1:8765/api/ping", "label": "下载器"}

    没写就返回空串，界面什么也不显示（不写的插头照旧）。
    """
    h = spec.get("health")
    if not h:
        # 迁移把 health 折进了 deps：灯不能因此熄掉，退到第一条 service 读懂同一件事
        for d in deps_of(spec):
            if d.get("kind") == "service":
                h = d
                break
    if isinstance(h, str):
        h = {"url": h}
    if not isinstance(h, dict):
        return ""
    url = str(h.get("url") or "").strip()
    if not url:
        return ""
    if "{port}" in url:
        got = _port_of_file(str(h.get("port_of") or ""))
        if not got:
            return ""
        url = url.replace("{port}", got)
    label = str(h.get("label") or "服务").strip() or "服务"
    import urllib.error
    import urllib.request
    from core import httpopener
    try:
        with httpopener.open(url, urllib.request.Request(url), timeout) as r:
            good = 200 <= getattr(r, "status", 200) < 300
    except urllib.error.HTTPError as e:
        # 有应答就算活着：401/404 说明那个端口上确实有东西在听
        return f"{label}在线（回的 {e.code}）"
    except Exception:                        # noqa: BLE001 连不上是常态，不是错误
        return f"{label}没起"
    return f"{label}{'在线' if good else '应答不对'}"


# ---------- 占位符：配置里存占位，开进程之前才换真路径 ----------

def _py() -> str:
    """当前壳的解释器。pythonw 起的界面要换成同目录的 python.exe——
    用 pythonw 拉子进程没有可用的 stdio，MCP 握手会直接哑掉。"""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        alt = exe.with_name("python.exe")
        if alt.exists():
            return str(alt)
    return str(exe)


def roots() -> dict:
    """占位符对照表。`config` 延迟导入，免得 mcpcfg 一进来就把配置系统拖醒。

    同时登记 `{shell}/`、`{shell}\\` 两种写法（换成「根目录 + 分隔符」）：
    配置里习惯写正斜杠，但 Windows 上拼出来是 `D:\\Halm/mcp/x.py` 这种
    混分隔符——能跑，可日志、报错、界面上看着别扭，且和 `str(Path)` 比不相等。
    """
    from core.infra import config
    base = {"{py}": _py(),
            "{shell}": str(config.ROOT),
            "{data}": str(config.DATA_DIR)}
    table = {}
    for k, v in base.items():
        table[k] = v
        table[k + "/"] = v + os.sep
        table[k + "\\"] = v + os.sep
    return table


def _fill(text, table: dict) -> str:
    s = str(text or "")
    # 长的先换：`{shell}/` 换完再换 `{shell}`，否则分隔符那一步永远轮不上
    for k in sorted(table, key=len, reverse=True):
        s = s.replace(k, table[k])
    return s


def render(spec: dict) -> dict:
    """把 `{py}` / `{shell}` / `{data}` 换成真路径。**开进程之前必须过一次**。

    全仓只有这一份实现：`mcp.Server.start()` 与 `discover()` 都调它，
    各写一份就会出现「探测看到的是 A，真跑起来是 B」。
    """
    table = roots()
    out = copy.deepcopy(spec or {})
    if out.get("command"):
        out["command"] = _fill(out["command"], table)
    if out.get("args"):
        out["args"] = [_fill(a, table) for a in out["args"]]
    if out.get("cwd"):
        out["cwd"] = _fill(out["cwd"], table)
    if out.get("deps"):
        out["deps"] = [dict(d, path=_fill(d["path"], table)) if d.get("path") else d
                       for d in out["deps"]]
    return out


def host_of(spec: dict) -> str:
    """跑在哪——派生自 command，不单独存字段（docs/架构.md #248）。"""
    raw = str((spec or {}).get("command") or "").strip()
    if not raw:
        return "—"
    if raw == "{py}":
        return "壳自带环境"
    real = _fill(raw, roots())
    if os.path.normcase(os.path.abspath(real)) == os.path.normcase(os.path.abspath(_py())):
        return "壳自带环境"
    for parent in Path(real).parents:
        if parent.name.lower() in ("venv", ".venv", "env"):
            return f"{parent.parent.name or parent.parent} 的环境"
    return "外部解释器"


# ---------- 依赖：它靠什么活着 ----------

def clean_deps(v) -> list:
    """依赖清单规范化：`[{kind: app|service, label, path|url, port_of}]`。

    允许直接写字符串（当 app 路径用）；占位符原样留着，渲染是开进程前那一步的事。
    """
    rows = []
    for d in (v or []):
        if isinstance(d, str):
            d = {"kind": "app", "path": d}
        if not isinstance(d, dict):
            continue
        kind = str(d.get("kind") or "app").strip().lower()
        if kind not in ("app", "service"):
            continue
        row = {"kind": kind}
        for k in ("label", "path", "url", "port_of"):
            s = str(d.get(k) or "").strip()
            if s:
                row[k] = s
        if kind == "app" and not row.get("path"):
            continue
        if kind == "service" and not row.get("url"):
            continue
        row.setdefault("label", "依赖" if kind == "app" else "服务")
        rows.append(row)
    return rows


def deps_of(spec: dict) -> list:
    """这台插头靠什么活着：`deps` 优先，老配置的 `health` 当一条 service 读。"""
    rows = clean_deps((spec or {}).get("deps"))
    if rows:
        return rows
    h = (spec or {}).get("health")
    if isinstance(h, str):
        h = {"url": h}
    if isinstance(h, dict) and str(h.get("url") or "").strip():
        return clean_deps([{"kind": "service", "url": h.get("url"),
                            "port_of": h.get("port_of"),
                            "label": h.get("label") or "服务"}])
    return []


def probe_deps(spec: dict, timeout: float = 2.5) -> list:
    """逐条看依赖在不在，返回 `[(label, ok, 一句说明)]`。不抛。

    缺依赖不拦挂载：工具照旧进工具表，这里只负责把「缺哪一项」说清楚。
    """
    out = []
    for d in deps_of(spec):
        label = d.get("label") or "依赖"
        if d["kind"] == "app":
            path = _fill(d.get("path") or "", roots())
            ok = bool(path) and os.path.exists(os.path.expanduser(path))
            out.append((label, ok, "" if ok else f"不在 {path}"))
            continue
        text = probe_health({"health": {"url": d.get("url"),
                                        "port_of": d.get("port_of"),
                                        "label": label}}, timeout)
        out.append((label, bool(text) and "没起" not in text, text))
    return out


# ---------- 出厂 / 迁移 ----------

def factory(name: str) -> dict:
    """出厂那台的路径类字段（带占位符）。没有就空 dict。"""
    return copy.deepcopy(builtin_specs().get(name) or {})


def looks_builtin(name: str, spec: dict) -> bool:
    """两条同时成立才算壳自带：命令是壳的解释器 **且** 参数首项落在仓库 mcp/ 下。

    只判一条会把「用户把 browser 换成了外部解释器」误判成壳自带，从此那台改不动。
    判不准时宁可算 user——用户随时能在界面上改判回来。
    """
    if name not in builtin_specs():
        return False
    cmd = str((spec or {}).get("command") or "").strip()
    if not cmd:
        return False
    table = roots()
    same = (os.path.normcase(os.path.abspath(_fill(cmd, table)))
            == os.path.normcase(os.path.abspath(_py())))
    if not same:
        return False
    args = [str(a) for a in ((spec or {}).get("args") or [])]
    if not args:
        return False
    first = Path(os.path.abspath(_fill(args[0], table)))
    mdir = Path(table["{shell}"]) / "mcp"
    return first.parent == mdir or mdir in first.parents


def placeholders(spec: dict) -> bool:
    """把「写死的本机路径」折回占位符写法，就地改，返回动过没有。

    只管仓库自己的两样：解释器正好是壳这只 python → `{py}`；命令/参数/工作目录
    落在仓库目录里 → `{shell}/...`。别人的 venv（工具箱那种）**不动**——那不是
    随仓库搬的东西，硬折成占位符反而会让一台本来能用的插头起不来。
    """
    base = os.path.abspath(str(roots()["{shell}"]))
    root = os.path.normcase(base)
    me = os.path.normcase(os.path.abspath(_py()))

    def one(text) -> str:
        raw = str(text or "").strip()
        # 只碰绝对路径：`--port` / `9222` 这种参数相对 abspath 一算就成了
        # 仓库里的一个子目录，折完直接变成 `{shell}/--port`（真踩过）
        if not raw or "{" in raw or not os.path.isabs(raw):
            return str(text or "")
        full = os.path.abspath(raw)
        key = os.path.normcase(full)
        if key == me:
            return "{py}"
        if key == root:
            return "{shell}"
        if key.startswith(root + os.sep):
            return "{shell}/" + full[len(base) + 1:].replace("\\", "/")
        return str(text)

    changed = False
    for key in ("command",):
        old = str(spec.get(key) or "")
        new = one(old)
        if new != old:
            spec[key] = new
            changed = True
    for key in ("args",):
        old = [str(a) for a in (spec.get(key) or [])]
        new = [one(a) for a in old]
        if new != old:
            spec[key] = new
            changed = True
    for key in ("cwd",):
        old = str(spec.get(key) or "")
        new = one(old)
        if new != old:
            if new:
                spec[key] = new
            else:
                spec.pop(key, None)
            changed = True
    return changed


def migrate(cfg: dict) -> bool:
    """老配置升级一次：补 `owner` / `sample`，`health` 折成 `deps`，写死的路径换占位符。

    就地改，返回「动过没有」。**幂等**——同样的配置跑第二遍一个字节都不动
    （回归里钉着这条，否则每次开机都重写一遍 config.json）。
    只补缺的字段、不删东西；`health` 折进 `deps` 后删掉：一条事实不存两处（#248）。
    """
    changed = False
    for name, spec in servers_of(cfg).items():
        if not isinstance(spec, dict):
            continue
        if not spec.get("owner"):
            spec["owner"] = "shell" if looks_builtin(name, spec) else "user"
            changed = True
        if spec.get("health") is not None:
            rows = deps_of(spec)
            if rows and not spec.get("deps"):
                spec["deps"] = rows
            spec.pop("health", None)
            changed = True
        if not spec.get("deps") and str(spec.get("cwd") or "").strip():
            # 工作目录本来就是「跑起来必须在那儿」的东西：目录没了插头也起不来。
            # 顺手把它记成一条 app 依赖，界面上就有一盏灯，不用再写一遍路径。
            spec["deps"] = [{"kind": "app",
                             "path": str(spec["cwd"]).strip(),
                             "label": Path(str(spec["cwd"]).strip()).name or "工作目录"}]
            changed = True
        if name == "demo" and not spec.get("sample"):
            spec["sample"] = True
            changed = True
        if placeholders(spec):
            changed = True
    return changed
