"""打包护栏（#34 / #36）：两条写错就**静默失效**的东西，钉成断言。

1. 安装器 `.onInit` 里的确认框：`IfSilent` 必须紧贴在每个 `MessageBox` 之前。
   顺序写反，静默安装（`/S`）会卡在框上等人按键 —— 1.1.1 在虚拟机里白等 420 s
   被 VBoxManage 掐掉（exit=20），注册表还停在旧版本号上，而全新安装不弹这个框，
   所以这条错了很久都没暴露。

2. 托盘图标路径必须走 `home.asset()`。打包后 `assets/` 被 PyInstaller 收进
   `_internal`，壳根下没有；按壳根拼必然落空，日志只留一句
   `QSystemTrayIcon::setVisible: No Icon set` —— 不报错、不崩，就是没图标。
   （`ui/theme/theme.py` 走 `__file__` 上跳，打包后正好落在 `_internal`，所以它一直是对的。）
"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import home  # noqa: E402

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


# ---------- 1. 安装器：IfSilent 必须在 MessageBox 之前 ----------
print("安装器静默守卫（#34）")
nsi = ROOT / "packaging" / "installer.nsi"
chk("安装器脚本在", nsi.is_file(), str(nsi))
text = nsi.read_text(encoding="utf-8-sig")
lines = text.splitlines()

chk("引了 WordFunc（静默要比版本号）", '!include "WordFunc.nsh"' in text)

start = next((i for i, s in enumerate(lines) if s.strip().startswith("Function .onInit")), -1)
end = next((i for i, s in enumerate(lines[start:], start)
            if i > start and s.strip().startswith("FunctionEnd")), -1)
chk(".onInit 段找得到", start >= 0 and end > start, f"{start + 1}..{end + 1}")

body = list(range(start, end))
if_silent = [i for i in body if lines[i].strip().startswith("IfSilent")]
boxes = [i for i in body if lines[i].strip().startswith("MessageBox")]
chk("有 IfSilent 分支", len(if_silent) >= 2, f"{len(if_silent)} 处")
chk("两个确认框都还在（同版修复 + 异版升级）", len(boxes) >= 2, f"{len(boxes)} 处")

# 每个确认框往上第一个「有效行」必须是 IfSilent —— 中间只允许注释与空行
unguarded = []
for i in boxes:
    j = i - 1
    while j > start:
        s = lines[j].strip()
        if s and not s.startswith(";"):
            break
        j -= 1
    if not lines[j].strip().startswith("IfSilent"):
        unguarded.append(f"第 {i + 1} 行（上面第 {j + 1} 行是 {lines[j].strip()[:40]}）")
chk("每个确认框前都有 IfSilent 守卫", not unguarded, "；".join(unguarded))

chk("静默降级要拒装（有非 0 退出码）",
    "VersionCompare" in text and "SetErrorLevel" in text)

# ---------- 2. 图标路径：必须走 home.asset() ----------
print("\n图标资源解析（#36）")
tray = (ROOT / "ui" / "shell" / "tray.py").read_text(encoding="utf-8")
chk("托盘走 asset()", 'asset("assets/icons/app.ico")' in tray)
chk("托盘不再按壳根拼 assets", 'ROOT / "assets"' not in tray and "config.ROOT" not in tray)

mw = (ROOT / "ui" / "shell" / "main_window.py").read_text(encoding="utf-8")
chk("主窗图标走 asset()", 'asset("assets/icons/app.ico")' in mw)
chk("主窗不再按壳根拼 assets", 'ROOT / "assets" / "icons"' not in mw)

ico = home.asset("assets/icons/app.ico")
chk("源码态定位得到图标", ico.is_file(), str(ico))
ghost = home.asset("assets/__no_such_dir__/x.png")
chk("找不到时返回壳根那份、不抛异常",
    ghost == home.ROOT / "assets/__no_such_dir__/x.png" and not ghost.exists(), str(ghost))

# 模拟打包态：壳根没有 assets、_MEIPASS 里有 —— 必须取 _MEIPASS 那份
empty = Path(tempfile.mkdtemp(prefix="shellroot-"))
packed = Path(tempfile.mkdtemp(prefix="meipass-"))
(packed / "assets" / "icons").mkdir(parents=True)
(packed / "assets" / "icons" / "app.ico").write_bytes(ico.read_bytes() if ico.is_file() else b"\0")

old_root = home.ROOT
old_meipass = getattr(sys, "_MEIPASS", None)
try:
    home.ROOT = empty
    sys._MEIPASS = str(packed)
    got = home.asset("assets/icons/app.ico")
finally:
    home.ROOT = old_root
    if old_meipass is None:
        del sys._MEIPASS
    else:
        sys._MEIPASS = old_meipass
chk("壳根没有时落到 _MEIPASS 下那份", str(got).startswith(str(packed)), str(got))

# ---------- 3. 发行包不许带开发者私有配置（#51） ----------
# 这一条错了不会报错：安装器照装、壳照跑，只是用户机器里凭空多出一份
# 「D:\agent-work + 十条作者机路径 + 作者那把 api key 密文」。1.1.3 就是这条。
print("\n发行包不带私有配置（#51）")
nsi = (ROOT / "packaging" / "installer.nsi").read_text(encoding="utf-8")
chk("安装器不再兜底拷贝 config\\config.json",
    'File "${SRC}\\config\\config.json"' not in nsi)
chk("三个配置模板照旧要带",
    all(f'File "${{SRC}}\\config\\{n}"' in nsi
        for n in ("defaults.json", "models.manifest.json", "components.manifest.json")))

from core.infra import config as _cfg  # noqa: E402

default_models = str(_cfg.DEFAULTS["models_dir"])
chk("默认模型目录不是写死盘符", not any(default_models.startswith(d) for d in ("C:", "D:", "E:", "F:")),
    default_models)
chk("默认模型目录用 ${ROOT} 占位", default_models.replace("\\", "/").startswith("${ROOT}/"),
    default_models)
chk("默认工作目录不收整个家目录",
    Path(_cfg.DEFAULTS["work_dir"]) != Path.home(), _cfg.DEFAULTS["work_dir"])
chk("默认工作目录不含开发者名（源码里没硬编码）",
    "卷王" not in (ROOT / "core" / "infra" / "config.py").read_text(encoding="utf-8"),
    "运行时按 Path.home() 现算，作者机上当然是他自己那一层")
chk("内置可访问目录只有壳自己",
    [r for r in _cfg._builtin_local_roots() if "Strata" in r or "llama.cpp" in r] == [])

# ---------- 4. 打包脚本不许把下载器变成「没核心 / 带私货」（S10-4） ----------
# 用户 2027-01-02 在虚拟机里撞的两次都是这一支：
#   a) 上一版把下载内核留成 junction → 打进包里只剩一个指不到的链接，界面上点下载就失败；
#   b) 下载器配置直接借作者那份 → `C:\Users\卷王\Desktop`、`D:\Halm\...\cookies`、
#      迅雷 `xl_cookie` / `xl_captcha` 全跟着产物走。两条都不会报错，只会在别人机器上出事。
print("\n打包脚本带下载内核（S10-4）")
build = (ROOT / "packaging" / "build.ps1").read_text(encoding="utf-8-sig")
chk("build.ps1 有「带下载内核」这一步", "带下载内核" in build)
chk("内核缺件会抛错（yt-dlp + ffmpeg 两条必检）",
    '"yt-dlp.exe"' in build and r'"ffmpeg\bin\ffmpeg.exe"' in build)
chk("内核是真拷贝，不是 junction",
    "robocopy @coreArgs" in build or "robocopy $CoreSrc $CoreDst" in build)
chk("接引擎（junction）时跳过内核复制，不往作者仓库里写",
    '$Engines -eq "link"' in build)
chk("默认不带 YouTube 那套（pot/deno 140 MB，按需补）",
    '$YouTubeCore' in build and '/XD", "pot", "deno' in build)
chk("带不带 YouTube 内核都能选（-YouTubeCore 开关）",
    "[switch]$YouTubeCore" in build)
chk("不再借现役下载器配置",
    "$FdCfg" not in build and "hf_dir ->" not in build)
chk("出厂下载器配置从 DEFAULT_CFG 现拼",
    "job.DEFAULT_CFG" in build)
chk("出厂配置把 download_dir / hf_dir 留空（首启动现算）",
    'cfg["download_dir"] = ""' in build and 'cfg["hf_dir"] = ""' in build)

sys.path.insert(0, str(ROOT / "mcp" / "freedl" / "app"))
import job as _fdjob  # noqa: E402

_fd_src = (ROOT / "mcp" / "freedl" / "app" / "job.py").read_text(encoding="utf-8")
chk("下载器默认值里没硬编码作者路径",
    "卷王" not in _fd_src and "D:\\Halm" not in _fd_src,
    "download_dir 是 expanduser(~) 现算，作者机上当然带自己那层")
_dirty = [k for k, v in _fdjob.DEFAULT_CFG.items()
          if isinstance(v, str) and ("D:\\Halm" in v or "卷王" in v) and k != "download_dir"]
chk("除现算的 download_dir 外没有别的机器相关键", not _dirty, str(_dirty or "干净"))
chk("下载器默认端口与壳兜底一致（18787）",
    int(_fdjob.DEFAULT_CFG.get("port") or 0) != 0 and "18787" in build)

print()
passed = sum(checks)
print(f"打包护栏：{passed}/{len(checks)} 通过" + ("" if passed == len(checks) else "  ← 有硬伤"))
sys.exit(0 if passed == len(checks) else 1)
