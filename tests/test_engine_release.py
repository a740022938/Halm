# -*- coding: utf-8 -*-
"""引擎发布源（S7m-2c-4a）：挑版本 / 排镜像 / 多资产合并装一版。

全部用本机假 GitHub（真 Range 服务）测，不碰外网：
    1. `parse` 把 manifest 的 release 段读成对象，坏段指名道姓地拒；
    2. 资产名模板 `${TAG}` 换整串、`${TAIL}` 换尾巴（sd.cpp 的包用 tag 尾段）；
    3. `latest` 跳过「draft / 不认的 tag / 资产不齐」，认第一个齐全的；直连不通走镜像；
    4. `urls_for` 的顺序是「镜像在前、原生垫底」（实测原生 23KB/s、镜像 3MB/s）；
    5. `install` 下多个资产 → **合并解压**到一版（第二个包不能把第一个包解出来的删掉），
       装完删下载包、校验 exe 在、不动激活指针。
"""
import hashlib
import http.server
import io
import json
import re
import shutil
import sys
import tempfile
import threading
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra.engine import release as rl
from core.infra.engine.manager import EngineManager

checks = []


def chk(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _raises(fn) -> bool:
    try:
        fn()
    except rl.ReleaseError:
        return True
    return False


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


BIN_ZIP = _zip({"llama-server.exe": b"MZ fake exe", "lib.txt": b"from-bin"})
CUDART_ZIP = _zip({"cudart64_12.dll": b"DLL bytes", "lib.txt": b"from-cudart"})
SHA_BIN = hashlib.sha256(BIN_ZIP).hexdigest()
SHA_CU = hashlib.sha256(CUDART_ZIP).hexdigest()

PORT = 8797
BASE = f"http://127.0.0.1:{PORT}"
PAYLOADS = {"/dl/bin.zip": BIN_ZIP, "/dl/cudart.zip": CUDART_ZIP}


def _asset(name, path, size, sha):
    return {"name": name, "browser_download_url": BASE + path,
            "size": size, "digest": "sha256:" + sha}


RELEASES = [
    # llama.cpp 的日常 build 在 GitHub 上全标着 prerelease——默认要认它，不然一个都不剩
    {"tag_name": "b102", "draft": False, "prerelease": True,
     "assets": [_asset("llama-b102-bin-win-cuda-12.4-x64.zip", "/dl/bin.zip",
                       len(BIN_ZIP), SHA_BIN),
                _asset("cudart-llama-bin-win-cuda-12.4-x64.zip", "/dl/cudart.zip",
                       len(CUDART_ZIP), SHA_CU)]},
    {"tag_name": "b101", "draft": False, "prerelease": False,      # 缺 cudart，必须跳过
     "assets": [_asset("llama-b101-bin-win-cuda-12.4-x64.zip", "/dl/bin.zip",
                       len(BIN_ZIP), SHA_BIN)]},
    {"tag_name": "cuda-9.9", "draft": False, "prerelease": False,   # tag 不认
     "assets": [_asset("llama-cuda-9.9-bin-win-cuda-12.4-x64.zip", "/dl/bin.zip",
                       len(BIN_ZIP), SHA_BIN)]},
    {"tag_name": "b100", "draft": False, "prerelease": False,
     "assets": [_asset("llama-b100-bin-win-cuda-12.4-x64.zip", "/dl/bin.zip",
                       len(BIN_ZIP), SHA_BIN),
                _asset("cudart-llama-bin-win-cuda-12.4-x64.zip", "/dl/cudart.zip",
                       len(CUDART_ZIP), SHA_CU)]},
    {"tag_name": "b099", "draft": True, "prerelease": False,        # draft 不算
     "assets": [_asset("llama-b099-bin-win-cuda-12.4-x64.zip", "/dl/bin.zip",
                       len(BIN_ZIP), SHA_BIN),
                _asset("cudart-llama-bin-win-cuda-12.4-x64.zip", "/dl/cudart.zip",
                       len(CUDART_ZIP), SHA_CU)]},
]


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):                       # noqa: N802
        path = self.path
        if path.startswith("/proxy/"):
            path = path[len("/proxy"):]
        if "/releases" in path:
            body = json.dumps(RELEASES).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        data = PAYLOADS.get(path)
        if data is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        rng = self.headers.get("Range") or ""
        if rng:
            m = re.match(r"bytes=(\d+)-(\d+)?", rng)
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else len(data) - 1
            end = min(end, len(data) - 1)
            self.send_response(206)
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, len(data)))
            body = data[start:end + 1]
        else:
            self.send_response(200)
            body = data
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):              # 测试别刷屏
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), _H)
threading.Thread(target=srv.serve_forever, daemon=True).start()

print("— 读 release 段 —")
good = {"repo": "ggml-org/llama.cpp", "tag_re": r"^b\d+$", "variant": "cuda-12.4",
        "assets": ["llama-${TAG}-bin-win-cuda-12.4-x64.zip",
                   "cudart-llama-bin-win-cuda-12.4-x64.zip"],
        "mirrors": ["https://gh-proxy.com/"]}
rel = rl.parse(good, owner="llama-server")
chk("读出来了", rel is not None and rel.repo == "ggml-org/llama.cpp")
chk("没写 release 给 None", rl.parse(None) is None)
chk("镜像读成元组", rel.mirrors == ("https://gh-proxy.com/",), rel.mirrors)

bad_cases = [
    ({"repo": "llama.cpp", "variant": "x", "assets": ["a"]}, "owner/name"),
    ({"repo": "a/b", "variant": "", "assets": ["a"]}, "variant 不能空"),
    ({"repo": "a/b", "variant": "x", "assets": []}, "assets 不能空"),
    ({"repo": "a/b", "variant": "x", "assets": ["a"], "tag_re": "(("}, "不是合法正则"),
    (["x"], "必须是对象"),
]
for raw, want in bad_cases:
    try:
        rl.parse(raw, owner="demo")
        ok, got = False, "没报错"
    except rl.ReleaseError as e:
        ok, got = want in str(e), str(e)
    chk(f"坏段要拒：{want}", ok, got)

print("\n— 资产名模板 —")
chk("${TAG} 换整串",
    rel.asset_names("b13806")[0] == "llama-b13806-bin-win-cuda-12.4-x64.zip",
    rel.asset_names("b13806")[0])
chk("不带占位符的名字原样留着",
    rel.asset_names("b13806")[1] == "cudart-llama-bin-win-cuda-12.4-x64.zip")
sd = rl.parse({"repo": "leejet/stable-diffusion.cpp", "variant": "cuda12",
               "assets": ["sd-${TAIL}-bin-win-cuda12-x64.zip"]})
chk("${TAIL} 只取 tag 最后一段",
    sd.asset_names("master-1352-400a530") == ["sd-400a530-bin-win-cuda12-x64.zip"],
    sd.asset_names("master-1352-400a530"))
chk("版本目录名是 <tag>-<variant>", rel.version_dir_name("b100") == "b100-cuda-12.4")

print("\n— 下载顺序 —")
urls = rl.urls_for(rel, "https://github.com/x/y.zip")
chk("镜像在前、原生垫底", urls == ["https://gh-proxy.com/https://github.com/x/y.zip",
                                  "https://github.com/x/y.zip"], urls)
chk("没配镜像就只给原生", rl.urls_for(rl.parse({"repo": "a/b", "variant": "v",
                                               "assets": ["a"]}), "u") == ["u"])

print("\n— 谁更新 —")
chk("b13806 比 b13735 新", rl.newer("b13806", "b13735"))
chk("b13735 不比 b13806 新", not rl.newer("b13735", "b13806"))
chk("同版不算新", not rl.newer("b13806", "b13806"))
chk("还没装过就算新", rl.newer("b13806", None))
chk("认不出数字一律不算新", not rl.newer("nightly", "b13806"))

print("\n— 问上游 —")
_old_api = rl.API
rl.API = BASE
info = rl.latest(rel, timeout=5)
chk("默认认 prerelease（llama 的日常 build 都这么标）", info["tag"] == "b102", info["tag"])
chk("说不要预发布就退到第一个正式版",
    rl.latest(rel, timeout=5, allow_pre=False)["tag"] == "b100")
info = rl.latest(rel, timeout=5, allow_pre=False)
chk("挑到第一个资产齐全的（跳过缺资产的 b101 与 draft b099）",
    info["tag"] == "b100", info["tag"])
chk("两个资产都带上了", [a["name"] for a in info["assets"]] ==
    ["llama-b100-bin-win-cuda-12.4-x64.zip", "cudart-llama-bin-win-cuda-12.4-x64.zip"],
    [a["name"] for a in info["assets"]])
chk("digest 剥成 sha256", info["assets"][0]["sha256"] == SHA_BIN,
    info["assets"][0]["sha256"])
chk("总大小算对", info["total"] == len(BIN_ZIP) + len(CUDART_ZIP), info["total"])

# 直连不通 → 走镜像
rl.API = "http://127.0.0.1:1"
_old_mirror = rl.API_MIRROR
rl.API_MIRROR = BASE + "/proxy/"
chk("直连不通时走镜像", rl.latest(rel, timeout=3)["tag"] == "b102")
rl.API = "http://127.0.0.1:1"
rl.API_MIRROR = "http://127.0.0.1:1/"
try:
    rl.latest(rel, timeout=2)
    ok, got = False, "没报错"
except rl.ReleaseError as e:
    ok, got = "问不到" in str(e), str(e)[:60]
chk("两头都不通要说「问不到」", ok, got)
rl.API, rl.API_MIRROR = BASE, _old_mirror

try:
    rl.latest(rl.parse({"repo": "a/b", "variant": "v", "tag_re": "^zzz$",
                        "assets": ["a"]}), timeout=5)
    ok = False
except rl.ReleaseError as e:
    ok = "没有资产齐全" in str(e)
chk("一个都对不上时说清「没有资产齐全的版本」", ok)

print("\n— 装一版（多资产合并）—")
tmp = Path(tempfile.mkdtemp(prefix="engrel-"))
mgr = EngineManager(root=tmp / "engines")
seen = []


def on_prog(done, total, speed, name=""):
    seen.append((done, total, name))


got = rl.install(rel, mgr, "llama-server", info, binary="llama-server.exe",
                 on_progress=on_prog, threads=4, timeout=10)
vdir = tmp / "engines" / "llama-server" / "b100-cuda-12.4"
chk("装到 <tag>-<variant> 目录", got["dir"] == "b100-cuda-12.4" and vdir.is_dir(), got)
chk("第一个包的文件在", (vdir / "llama-server.exe").is_file())
chk("第二个包的文件也进来了（合并解压）", (vdir / "cudart64_12.dll").is_file())
chk("同名文件被第二个包覆盖",
    (vdir / "lib.txt").read_bytes() == b"from-cudart", (vdir / "lib.txt").read_bytes())
chk("下载包装完就删了（省盘）",
    not list((tmp / "engines" / "llama-server" / "downloads").glob("*.zip")),
    list((tmp / "engines" / "llama-server" / "downloads").iterdir()))
chk("进度回调报到总大小", seen and seen[-1][1] == info["total"], seen[-1] if seen else None)
chk("进度回调带资产名", seen and seen[-1][2] == "cudart-llama-bin-win-cuda-12.4-x64.zip",
    seen[-1][2] if seen else None)
chk("装完不自己切指针", mgr.current_version("llama-server") is None,
    mgr.current_version("llama-server"))
mgr.activate("llama-server", "b100", "cuda-12.4", "llama-server.exe")
chk("切过去之后 server_path 就在这版里",
    (mgr.current("llama-server") or {}).get("server_path", "").endswith(
        "b100-cuda-12.4/llama-server.exe"))

print("\n— 装的时候会踩的三种情况 —")
try:
    rl.install(rel, mgr, "llama-server", info, binary="不存在的.exe", threads=2, timeout=10)
    ok = False
except rl.ReleaseError as e:
    ok = "里面没有" in str(e)
chk("包里没有那个 exe 要说清（不是默默装上）", ok)

stopped = threading.Event()
stopped.set()
try:
    rl.install(rel, mgr, "llama-server", info, stop_event=stopped, threads=2, timeout=5)
    ok = False
except rl.ReleaseError as e:
    ok = "已停止" in str(e)
chk("按了停就当场退出", ok)

chk("没资产清单就拒", _raises(lambda: rl.install(rel, mgr, "x", {})))

print("\n— 进度回调：多线程心跳的第 4 个参数不许把「已下基数」顶掉 —")
# downloader 的心跳是 on_tick(done, size, speed, segs)（见 downloader.py segment_fractions）。
# release.install 里回顾把第 4 位写成 `_b=base`，segs 一顶上来 `_b + int(done)` 就是
# dict/list + int → TypeError，又被 except 吞掉：包明明在下（.part 一路长大），
# 界面进度永远停在 0%。1.1.3 真机实测踩到，所以这里直接打桩喂 4 参。
# 上面那条「报到总大小」抓不到它——total 走的是 _t、name 走的是 _n，只有 done 会烂。
from core.infra.engine import downloader as dl_mod       # noqa: E402

_orig_dl = dl_mod.download_engine
_tick_done = []
try:
    def _fake_dl(urls, dest, sha256=None, threads=8, on_tick=None,
                 stop_event=None, timeout=30, proxy=None):
        on_tick(0, 1000, 0)                    # 3 参：install 自己的起点那一发
        on_tick(400, 1000, 1024.0, {0.0: 0.4})  # 4 参，dict 形态的 segs
        on_tick(1000, 1000, 2048.0, [1.0])      # 4 参，list 形态的 segs
        Path(dest).write_bytes(b"not-a-zip")
        return False, "打桩：不真下"

    dl_mod.download_engine = _fake_dl
    one = {"tag": "b100", "assets": [{"name": "pak.zip", "size": 1000,
                                      "url": "http://x.invalid/pak.zip"}]}
    try:
        rl.install(rel, mgr, "llama-server", one, binary="", threads=2, timeout=5,
                   on_progress=lambda d, t, s, n: _tick_done.append(d))
    except rl.ReleaseError:
        pass                                   # 打桩返回失败，预期内
finally:
    dl_mod.download_engine = _orig_dl

chk("4 参心跳被接住、done 真的往前走", 400 in _tick_done and 1000 in _tick_done, _tick_done)

print("\n— manifest 把 release 带出来 —")
from core.infra.engine.registry import Registry      # noqa: E402
reg = Registry().load(root=ROOT, models=ROOT / "models")
lm = reg.get("llama-server").manifest
chk("llama 有发布源", lm.release is not None and lm.release.repo == "ggml-org/llama.cpp")
chk("llama 要装两个包", len(lm.release.assets) == 2)
chk("brief 带得出 release", lm.brief()["release"]["variant"] == "cuda-12.4")
sd_m = reg.get("sd-server").manifest
chk("sd 的发布源也写了", sd_m.release.repo == "leejet/stable-diffusion.cpp")
chk("sd 的资产用 ${TAIL}（真名带 master- 前缀，不含完整 tag）",
    sd_m.release.asset_names("master-1352-400a530")[0]
    == "sd-master-400a530-bin-win-cuda12-x64.zip",
    sd_m.release.asset_names("master-1352-400a530")[0])


srv.shutdown()
shutil.rmtree(tmp, ignore_errors=True)

print()
if not all(checks):
    print(f"有失败（{checks.count(False)} 个）")
    raise SystemExit(1)
print(f"全绿：{len(checks)} 项")
