"""单实例锁测试（S8-4）。

验六件事：

    1. 锁名带仓库根哈希：同目录同名、换目录换名（两套程序不互相挡），
       并且是 `Local\\` 不是 `Global\\`（同一台机器两个用户各开一份是合理的）；
    2. 同一进程里重复抢锁是幂等的（不许第二次把自己判成「已经在跑」）；
    3. **真的跨进程**：先在本进程抢到，另一个进程去抢必须失败——这是这个模块
       存在的唯一理由，只用本进程自测等于没测；
    4. 本进程 `release()` 之后，别的进程能抢到（锁真的会放）；
    5. `HALM_ALLOW_MULTI=1` 时照样能抢（并排跑两版、离线截图要用）；
    6. `activate_existing()` 找不到窗口时老老实实返回 False，不假装成功。
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import single  # noqa: E402

checks = []
APP = "HalmSingleTest"


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _try_in_child(root: str, allow_multi=False) -> str:
    """另起一个解释器抢锁，返回 OK / BUSY / ERR。"""
    env = dict(os.environ)
    env.pop("HALM_ALLOW_MULTI", None)
    if allow_multi:
        env["HALM_ALLOW_MULTI"] = "1"
    script = ("import sys; sys.path.insert(0, r'%s');"
              "from core.infra import single;"
              "print('OK' if single.acquire(r'%s', root=r'%s') else 'BUSY')"
              % (ROOT, APP, root))
    try:
        out = subprocess.run([sys.executable, "-X", "utf8", "-c", script],
                             capture_output=True, text=True, timeout=60, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        return f"ERR:{e}"
    return (out.stdout or "").strip() or f"ERR:{out.stderr.strip()[:120]}"


# ---------- 1. 锁名 ----------

a = single.lock_name(APP, str(ROOT))
b = single.lock_name(APP, str(ROOT))
c = single.lock_name(APP, str(ROOT) + "_另一份")
check("同一个目录 → 同一个锁名（幂等）", a == b, a)
check("换一个安装目录 → 换一个锁名（两套程序不互相挡）", a != c, c)
check("锁名在 Local\\ 命名空间（同机两个用户各开一份是合理的）", a.startswith("Local\\"), a)
check("锁名里带 app 名（不同程序互不干扰）", APP in a, a)
check("大小写不影响锁名（Windows 路径不分大小写）",
      single.lock_name(APP, str(ROOT).upper()) == a, single.lock_name(APP, str(ROOT).upper()))

# ---------- 5. 绕过开关（没拿锁时先测，免得跟后面的状态搅在一起） ----------

check("HALM_ALLOW_MULTI=1 时 acquire 直接放行",
      (lambda: (os.environ.__setitem__("HALM_ALLOW_MULTI", "1"),
                single.acquire(APP, root=str(ROOT)),
                os.environ.pop("HALM_ALLOW_MULTI", None))[1])() is True)
check("绕过开关不留下「已持锁」的假状态（它压根没抢锁）", single.held() is False)

# ---------- 2/3/4. 本进程抢到 → 别的进程抢不到 → 放锁后别的进程能抢 ----------

check("本进程第一次抢锁成功", single.acquire(APP, root=str(ROOT)) is True)
check("持锁状态如实反映", single.held() is True)
check("同一进程再抢一次是幂等的（不许把自己判成重复开）",
      single.acquire(APP, root=str(ROOT)) is True)

got = _try_in_child(str(ROOT))
check("另一个进程来抢 → BUSY（同一目录只许一份）", got == "BUSY", got)

multi = _try_in_child(str(ROOT), allow_multi=True)
check("另一个进程带 HALM_ALLOW_MULTI=1 → OK（并排跑两版用）", multi == "OK", multi)

other = _try_in_child(str(ROOT) + "_另一份")
check("另一个进程抢**另一个目录**的锁 → OK（两套安装互不干扰）", other == "OK", other)

single.release()
check("release() 之后持锁状态为假", single.held() is False)
after = _try_in_child(str(ROOT))
check("放锁后别的进程能抢到（锁真的会放）", after == "OK", after)

# ---------- 6. 提前台 ----------

check("activate_existing 找不到窗口时返回 False（不假装成功）",
      single.activate_existing("绝不可能存在的窗口标题-HalmTest") is False)

print()
if all(checks):
    print(f"单实例锁 {len(checks)}/{len(checks)} 通过")
else:
    print(f"失败 {checks.count(False)} 项 / 共 {len(checks)}")
    sys.exit(1)
