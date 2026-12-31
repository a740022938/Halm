"""本机负载读数：CPU / 内存 / 显卡（显存、利用率、功耗、温度）。零第三方依赖。

**为什么不用 psutil**：整个壳的既定做法就是纯 ctypes 直调 Win32（见 `core/probes.py`
开头那段），一个几百 KB 的轮子换十来行系统调用，不值，也让「壳的 venv 只有 Python 标准库」
这条底线破口。

**为什么显卡走 nvml.dll 而不是 nvidia-smi**：

- `nvidia-smi` 每次起一个进程（实测 60～100ms，还会把卡从低功耗状态叫醒），
  1.5 秒轮一次等于常驻一个进程泵，风扇和电都跟着白花；
- `nvml.dll` 随驱动装在 `System32`，ctypes 直接载，读一次是微秒级；
- 真没有 nvml（不是 N 卡 / 驱动没装）就退回 `nvidia-smi` 一次，再读不到就**把原因说出来**——
  面板上不许出现编出来的数字。

**CPU 占用是差分**：`GetSystemTimes` 给的是开机以来的累计 tick，两次相减才是这一段的使用率。
所以读数器是对象（`Sampler`）而不是函数：第一次调用只建基线、返回 None（面板显示「—」），
第二次起才有百分比。所有读数一律「读不到就给 None + why」，绝不返回 0 冒充空闲。
"""
import ctypes
import ctypes.wintypes as wt
import subprocess
import time


# ---------- Win32 结构 ----------

class _FILETIME(ctypes.Structure):
    _fields_ = [("lo", wt.DWORD), ("hi", wt.DWORD)]

    @property
    def tick(self) -> int:
        return (self.hi << 32) | self.lo


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


_NVML_OK = 0


class _NVML_MEM(ctypes.Structure):
    # nvmlMemory_t 的字段顺序是 total / free / used，**不是** used 在前。
    # 按（total, free）去读会把「已用」当成「剩余」打印出来，数字看着还挺像真的。
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                ("used", ctypes.c_ulonglong)]


class _NVML_UTIL(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Nvml:
    """NVML 的惰性句柄。第一次用到才载 dll、才 init；失败原因留着给面板说话。"""

    def __init__(self):
        self.tried = False
        self.dll = None
        self.err = ""
        # nvmlInit_v2 的返回码（-1 = 连 dll 都没载上）。`driver_state()` 靠它说话，
        # 不拿 err 的中文去凑——返回码才是驱动自己给的判词（待修 #2）。
        self.code = None

    def get(self):
        if self.tried:
            return self.dll
        self.tried = True
        try:
            dll = ctypes.WinDLL(r"C:\Windows\System32\nvml.dll")
        except OSError:
            try:
                dll = ctypes.WinDLL("nvml.dll")      # 驱动把 System32 放进 PATH 时也能这样载
            except OSError as e:      # silent-ok: 原因记进 _NVML.err，面板照原话显示
                self.code = -1
                self.err = f"系统里没有 nvml.dll（没装 NVIDIA 驱动？）：{e}"
                return None
        try:
            r = dll.nvmlInit_v2()
        except AttributeError as e:   # silent-ok: 同上，落 _NVML.err
            self.code = -1
            self.err = f"nvml.dll 里没有 nvmlInit_v2：{e}"
            return None
        self.code = int(r)
        if r != 0:
            self.err = f"nvmlInit_v2 失败（返回 {r}）"
            return None
        self.dll = dll
        self.err = ""
        return dll


_NVML = _Nvml()


def nvml_reason() -> str:
    """显卡读不到时的原因（空字符串 = 读得到）。给面板和 tooltip 用，不静默。"""
    _NVML.get()
    return _NVML.err


# ---------- 显卡「起来了没有」：给顶栏那句提示做判据（待修 #2）----------
#
# 背景：显卡掉到 CM_PROB_FAILED_POST_START（设备管理器里的 code 10）时，壳里只会
# 看到 CUDA 报 "no CUDA-capable device is detected"，看不出是**设备根本没起来**。
# 根因多半是快速启动（HiberbootEnabled=1）+ 贴边 OOM / 硬杀引擎叠加——重启一次
# 机器就好。这种时候最费时间的是人在那儿猜「是驱动坏了还是我代码写错了」。
#
# 判据只取 NVML 自己的返回码，不解析中文、不起子进程（起 nvidia-smi 要 60～100ms，
# 还会把卡从低功耗叫醒，起壳时不该干这事）。

NVML_ERROR_DRIVER_NOT_LOADED = 9        # 驱动装好了，但没加载——code 10 的现场
NVML_ERROR_GPU_IS_LOST = 15             # 卡中途掉了（贴边 OOM / 硬杀引擎之后常见）


def driver_state() -> str:
    """显卡卡在哪一步。只认五档：

    ``ok``          读得到卡
    ``not_loaded``  nvml.dll 在，nvmlInit 返回 9（驱动没加载）
    ``lost``        nvmlInit 返回 15（GPU is lost）
    ``no_driver``   nvml.dll 都不在（不是 N 卡，或驱动没装）
    ``unknown``     其它返回码

    **只有 not_loaded / lost 才值得说「重启一次机器」**——no_driver 的机器重启
    一百次也还是没有 N 卡，那种情况提示反而是噪音。
    """
    dll = _NVML.get()
    if dll is not None:
        return "ok"
    code = _NVML.code
    if code == -1:
        return "no_driver"
    if code == NVML_ERROR_DRIVER_NOT_LOADED:
        return "not_loaded"
    if code == NVML_ERROR_GPU_IS_LOST:
        return "lost"
    return "unknown"


# 「该干什么」一句话 + 「为什么」一段话。文案就两档，别在这上面发散。
_GPU_ADVICE = {
    "not_loaded": (
        "显卡没起来 · 重启一次机器",
        "N 卡驱动已经装在系统里（nvml.dll 在），但设备这次开机没起来"
        "（设备管理器里的 code 10 / CM_PROB_FAILED_POST_START）。"
        "多半是「快速启动」把上一次关机时的坏状态带过来了——重启一次机器就好，"
        "重启后仍这样再查驱动。期间本地模型（llama-server / sd-server / comfyui）"
        "一律会报 no CUDA-capable device，跟你自己写的代码无关。",
    ),
    "lost": (
        "显卡掉了 · 重启一次机器",
        "驱动中途把卡丢了（NVML_ERROR_GPU_IS_LOST）。常见于显存贴边时被系统"
        "硬杀引擎进程——关掉占显存的东西，重启一次机器即可恢复。",
    ),
}


def gpu_advice() -> dict | None:
    """该不该在顶栏提一句。返回 ``{"state", "short", "detail"}``，健康/无关的情况给 None。

    ``short`` 是顶栏那一行字（≤ 14 字，放得下），``detail`` 进 tooltip。
    """
    state = driver_state()
    pair = _GPU_ADVICE.get(state)
    if not pair:
        return None
    return {"state": state, "short": pair[0], "detail": pair[1]}


# ---------- 显卡：nvml 优先，nvidia-smi 兜底 ----------

def _gpu_nvml() -> dict | None:
    dll = _NVML.get()
    if dll is None:
        return None
    try:
        cnt = ctypes.c_uint()
        if dll.nvmlDeviceGetCount_v2(ctypes.byref(cnt)) != 0 or cnt.value == 0:
            return None
        h = ctypes.c_void_p()
        if dll.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(h)) != 0:
            return None

        name = ctypes.create_string_buffer(96)
        dll.nvmlDeviceGetName(h, name, ctypes.c_uint(96))

        mem = _NVML_MEM()
        dll.nvmlDeviceGetMemoryInfo(h, ctypes.byref(mem))

        util = _NVML_UTIL()
        dll.nvmlDeviceGetUtilizationRates(h, ctypes.byref(util))

        out = {"name": name.value.decode("utf-8", "replace").strip(),
               "count": int(cnt.value),
               "vram_total_mb": mem.total / 1024 ** 2,
               "vram_used_mb": mem.used / 1024 ** 2,
               "util": float(util.gpu),
               "power_w": None, "power_limit_w": None, "temp_c": None,
               "source": "nvml"}

        mw = ctypes.c_uint()
        if dll.nvmlDeviceGetPowerUsage(h, ctypes.byref(mw)) == _NVML_OK:
            out["power_w"] = mw.value / 1000.0                    # 接口单位是毫瓦
        lim = ctypes.c_uint()
        if dll.nvmlDeviceGetEnforcedPowerLimit(h, ctypes.byref(lim)) == _NVML_OK:
            out["power_limit_w"] = lim.value / 1000.0
        deg = ctypes.c_uint()
        # 0 = NVML_TEMPERATURE_GPU
        if dll.nvmlDeviceGetTemperature(h, 0, ctypes.byref(deg)) == _NVML_OK:
            out["temp_c"] = int(deg.value)
        return out
    except Exception as e:      # noqa: BLE001  silent-ok: 落 _NVML.err，面板显示原因
        _NVML.err = f"nvml 读卡时出错：{type(e).__name__}: {e}"
        return None


def _gpu_smi() -> dict | None:
    """兜底：起一次 nvidia-smi。慢，所以只在 nvml 不可用时走。"""
    try:
        p = subprocess.run(
            ["nvidia-smi",
             "--query-gpu=name,memory.total,memory.used,utilization.gpu,power.draw,power.limit",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError) as e:   # silent-ok: 落 _NVML.err
        if not _NVML.err:
            _NVML.err = f"nvidia-smi 也起不来：{e}"
        return None
    if p.returncode != 0 or not (p.stdout or "").strip():
        return None
    try:
        parts = [x.strip() for x in p.stdout.strip().splitlines()[0].split(",")]
        out = {"name": parts[0], "count": 1,
               "vram_total_mb": float(parts[1]), "vram_used_mb": float(parts[2]),
               "util": float(parts[3]), "power_w": None, "power_limit_w": None,
               "temp_c": None, "source": "nvidia-smi"}
        try:
            out["power_w"] = float(parts[4])
            out["power_limit_w"] = float(parts[5])
        except (IndexError, ValueError):   # silent-ok: 显卡不报功耗就留 None，面板写「这张卡不报功耗」
            pass
        return out
    except (IndexError, ValueError):   # silent-ok: 解析不出来就当没卡，面板显示「—」+原因
        return None


def gpu() -> dict:
    """显卡那几项。读不到就 `{"ok": False, "why": 原因}`，不返回零值冒充。"""
    g = _gpu_nvml() or _gpu_smi()
    if not g:
        return {"ok": False, "why": nvml_reason() or "读不到显卡（nvml 和 nvidia-smi 都没给数据）"}
    g["ok"] = True
    return g


# ---------- 内存 ----------

def mem() -> dict:
    m = _MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
        return {"ok": False, "why": "GlobalMemoryStatusEx 调用失败"}
    total = m.ullTotalPhys / 1024 ** 3
    avail = m.ullAvailPhys / 1024 ** 3
    return {"ok": True, "total_gb": total, "avail_gb": avail,
            "used_gb": total - avail, "percent": float(m.dwMemoryLoad)}


# ---------- 读数器 ----------

def _sys_times():
    idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
    ok = ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user))
    return ok, idle.tick, kern.tick, user.tick


class Sampler:
    """一次采样器。CPU 是差分，所以它得记着上一次的累计 tick。

    `gpu_reader` / `mem_reader` 可注入，测试就不必真有 N 卡。
    """

    def __init__(self, gpu_reader=None, mem_reader=None, clock=None):
        self._gpu = gpu_reader or gpu
        self._mem = mem_reader or mem
        self._clock = clock or time.monotonic
        self._prev = None
        self._last_cpu = None

    def cpu(self):
        ok, idle, kern, user = _sys_times()
        if not ok:
            return None
        cur = (idle, kern, user, self._clock())
        prev, self._prev = self._prev, cur
        if prev is None:
            return None                     # 第一次只建基线
        d_idle = cur[0] - prev[0]
        d_all = (cur[1] - prev[1]) + (cur[2] - prev[2])   # kernel 里已经含 idle
        if d_all <= 0:                      # 同一毫秒内连调两次：沿用上一次的数
            return self._last_cpu
        busy = d_all - d_idle
        self._last_cpu = max(0.0, min(100.0, 100.0 * busy / d_all))
        return self._last_cpu

    def snapshot(self) -> dict:
        return {"cpu": self.cpu(), "mem": self._mem(), "gpu": self._gpu(),
                "at": time.time()}
