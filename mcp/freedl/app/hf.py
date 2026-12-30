# -*- coding: utf-8 -*-
"""模型仓库解析模块（HuggingFace + ModelScope）。

为什么需要它：
  HF / ModelScope 网页上的仓库首页、blob、file/view 链接都不是文件本体，
  直接丢给下载器只会拿到一段 HTML。真正的文件必须走 /resolve/<rev>/<path>。

  重要：同样一个文件，两个源的实测速度差很多（hf-mirror 对 Range 分段限速
  ~23 MB/s，与连接数无关；ModelScope 单连接 22 MB/s、8 连接可到 160 MB/s），
  所以支持双源并把 ModelScope 作为优先源。

本模块做五件事：
  1. parse_url()    解析 huggingface.co / hf-mirror.com / modelscope.cn 链接
  2. list_tree()    列出仓库文件，带大小和 sha256
  3. resolve_url()  生成可直连的下载地址
  4. prefer_ms()    HF 链接自动改投 ModelScope（同仓库同名文件存在时）
  5. verify_file()  下完后按 sha256 校验完整性

不改变 FreeDL 原有的任务/队列模型：解析结果由 download.native_download 使用。
"""
import hashlib
import json
import os
import re
import shutil
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HF_HOSTS = {
    "huggingface.co", "www.huggingface.co", "hf.co", "hf-mirror.com",
}
MS_HOSTS = {"modelscope.cn", "www.modelscope.cn"}
ALL_HOSTS = HF_HOSTS | MS_HOSTS

DEFAULT_MIRROR = "https://hf-mirror.com"
DEFAULT_MS = "https://modelscope.cn"
API_TIMEOUT = 25
UA = "FreeDL/1.0 (hub-adapter)"
FILE_KINDS = ("resolve", "blob", "raw", "tree")
MS_FILE_KINDS = ("resolve", "file")

# 两个源的脾气都写在上面那张表里，别再散在各处当魔数。
# 实测依据：hf-mirror 对 Range 按文件限速（4 条以上白占、块再大也只有 23MB/s）；
#           ModelScope 的连接数会叠加（8 条 160MB/s），且每次请求有固定开销，
#           请求块小会被拖慢（1MB→41MB/s，16MB→110MB/s）。
HUB_PROFILE = {
    "huggingface": {
        "branch": "main",           # 默认分支名
        "max_conn": 4,              # 多连接上限
        "read_size": 0,             # 0 = 用 dlfile 里的小读块
        "min_chunk": 0,             # 分块下限
        "url_prefix": "",           # 直链前缀：<base>/<repo>/resolve/...
        "download_query": True,     # 直链是否要带 ?download=true
    },
    "modelscope": {
        "branch": "master",
        "max_conn": 8,
        "read_size": 16 * 1024 * 1024,
        "min_chunk": 64 * 1024 * 1024,
        "url_prefix": "models/",    # 直链前缀：<base>/models/<repo>/resolve/...
        "download_query": False,
    },
}


def profile(hub_or_url="huggingface"):
    """按 hub 名（huggingface/modelscope/ms）或镜像地址取参数表。"""
    s = str(hub_or_url or "").lower()
    if s in ("ms", "modelscope") or is_modelscope(s):
        return HUB_PROFILE["modelscope"]
    return HUB_PROFILE["huggingface"]


def branch_for(hub_or_url="huggingface"):
    return profile(hub_or_url)["branch"]


def _cfg():
    try:
        import job
        return job.load_cfg()
    except Exception:
        return {}


def _cfg_mirror():
    m = (_cfg().get("hf_mirror") or "").strip()
    return (m.rstrip("/") if m else DEFAULT_MIRROR)


def _cfg_ms():
    m = (_cfg().get("ms_mirror") or "").strip()
    return (m.rstrip("/") if m else DEFAULT_MS)


def is_modelscope(base):
    return ".modelscope.cn" in ("." + str(base or "")) or "modelscope.cn" in str(base or "")


def _auth_header():
    """配了 hf_token 就带上（gated 仓库匿名访问会 401）。"""
    tok = (_cfg().get("hf_token") or "").strip()
    return {"Authorization": "Bearer %s" % tok} if tok else {}


def _http_json(url, timeout=API_TIMEOUT):
    headers = {"User-Agent": UA, "Accept": "application/json"}
    headers.update(_auth_header())
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


_CACHE = {}
_CACHE_LOCK = threading.Lock()
CACHE_TTL = 300


def _cached(key, fn, ttl=CACHE_TTL):
    """5 分钟内同一请求直接复用，免得点几下就被上游 429 限流。"""
    now = time.time()
    with _CACHE_LOCK:
        ent = _CACHE.get(key)
        if ent and now - ent[0] <= ttl:
            return ent[1]
    val = fn()
    with _CACHE_LOCK:
        if len(_CACHE) > 300:
            _CACHE.clear()
        _CACHE[key] = (now, val)
    return val


def _cached_json(url, timeout=API_TIMEOUT):
    return _cached(("json", url), lambda: _http_json(url, timeout))


def parse_url(url, mirror=None, ms_mirror=None):
    """把 HF / ModelScope 链接解析成 dict；其它链接返回 None。

    返回 {repo, revision, path, mirror, hub, kind}
      path 为空表示粘的是仓库首页（需要 list_tree 再选文件）
    """
    try:
        p = urllib.parse.urlsplit((url or "").strip())
    except Exception:
        return None
    host = (p.hostname or "").lower()
    if host not in ALL_HOSTS:
        return None
    parts = [x for x in p.path.split("/") if x]

    if host in MS_HOSTS:
        return _parse_ms(host, parts, ms_mirror)

    if len(parts) < 2:
        return None
    repo = parts[0] + "/" + parts[1]
    revision, path = "main", ""
    kind = parts[2].lower() if len(parts) >= 3 else ""
    if kind in FILE_KINDS and len(parts) >= 3:
        revision = parts[3] if len(parts) >= 4 else "main"
        path = "/".join(parts[4:]) if len(parts) >= 5 else ""
    m = (mirror or "").strip().rstrip("/")
    if not m:
        # 粘的是镜像链接就沿用它的主机，否则用配置里的镜像
        m = ("https://" + host) if host == "hf-mirror.com" else _cfg_mirror()
    return {
        "repo": repo,
        "revision": revision or "main",
        "path": path,
        "mirror": m,
        "hub": "huggingface",
        "kind": kind or "repo",
    }


def _parse_ms(host, parts, ms_mirror=None):
    """ModelScope 链接：
       /models/{owner}/{name}
       /models/{owner}/{name}/resolve/{rev}/{path}
       /models/{owner}/{name}/file/view/{rev}/{path}?...
       /models/{owner}/{name}/tree/{rev}/{dir}
    默认分支是 master（ModelScope 的主分支名）。
    """
    if len(parts) < 3:
        return None
    if parts[0] not in ("models", "datasets", "studios"):
        return None
    repo = parts[1] + "/" + parts[2]
    revision, path, kind = "master", "", "repo"
    rest = parts[3:]
    if rest:
        k = rest[0].lower()
        if k == "resolve" and len(rest) >= 2:
            kind = "resolve"
            revision = rest[1]
            path = "/".join(rest[2:])
        elif k == "file" and len(rest) >= 3:
            # /file/view/{rev}/{path}
            kind = "file"
            revision = rest[2] if rest[1].lower() == "view" else rest[1]
            path = "/".join(rest[3:] if rest[1].lower() == "view" else rest[2:])
        elif k == "tree" and len(rest) >= 2:
            kind = "tree"
            revision = rest[1]
            path = "/".join(rest[2:])
    m = (ms_mirror or "").strip().rstrip("/") or _cfg_ms()
    return {
        "repo": repo,
        "revision": revision or "master",
        "path": path,
        "mirror": m,
        "hub": "modelscope",
        "kind": kind,
    }


def resolve_url(repo, revision, path, mirror=None):
    """拼出可直连的下载地址；path 里的斜杠保留，其余字符编码。"""
    base = (mirror or _cfg_mirror()).rstrip("/")
    prof = profile(base)
    rev = urllib.parse.quote(str(revision or prof["branch"]), safe="")
    p = urllib.parse.quote(str(path or "").lstrip("/"), safe="/")
    url = "%s/%s%s/resolve/%s/%s" % (base, prof["url_prefix"], repo, rev, p)
    return url + "?download=true" if prof["download_query"] else url


def sub_dir_name(repo):
    """与 LocModel 的模型目录命名保持一致：作者__仓库。"""
    return str(repo or "").replace("/", "__")


def _safe_rel(path):
    """仓库内路径转相对路径，挡住 ../ 之类的越界。"""
    return str(path or "").replace("..", "_").lstrip("/")


# 能落的类型目录。名字直接用引擎认的那一套（ComfyUI 的 folder_paths、llama 的 models），
# 不自己发明——发明出来的目录名引擎扫不到，下载器就成了往空气里放文件。
KINDS = ("diffusion_models", "text_encoders", "vae", "loras", "checkpoints",
         "upscale_models", "controlnet", "clip_vision", "embeddings", "llm")
INCOMING = "incoming"


def manifest_path(cfg=None):
    """模型清单在哪：`<宿主>/config/models.manifest.json`。

    清单进库（小、不含密钥），模型文件不进库——重装之后照这份清单重下就是同一批，
    连「哪个文件归哪个目录」也一起复现，不用再靠人记。
    """
    cfg = cfg if isinstance(cfg, dict) else _cfg()
    hit = str(cfg.get("models_manifest") or "").strip()
    if hit:
        return hit
    try:
        import job
        host = getattr(job, "HOST", "") or ""
    except Exception:                    # silent-ok: 独立版没有宿主概念，就当没有清单
        host = ""
    return os.path.join(host, "config", "models.manifest.json") if host else ""


_manifest_cache = {}


def load_manifest(cfg=None):
    """读清单（按 mtime 缓存）。读不到就当空清单，于是全部进 incoming——不猜。"""
    p = manifest_path(cfg)
    if not p:
        return []
    try:
        mt = os.path.getmtime(p)
        hit = _manifest_cache.get(p)
        if hit and hit[0] == mt:
            return hit[1]
        with open(p, "r", encoding="utf-8") as f:
            raw = json.load(f) or {}
        rows = []
        for row in (raw.get("models") or []):
            if not isinstance(row, dict):
                continue
            match = str(row.get("match") or row.get("repo") or "").strip().lower()
            kind = str(row.get("kind") or "").strip()
            if not match or kind not in KINDS:
                continue                 # silent-ok: 清单某条写歪只跳过这条，不拖累下载
            rows.append({"match": match, "kind": kind,
                         "note": str(row.get("note") or "")})
        _manifest_cache[p] = (mt, rows)
        return rows
    except (OSError, ValueError):         # silent-ok: 清单坏了按「没有清单」走，比乱落地方好
        return []


def kind_of(cfg, repo, path=""):
    """这份文件该落哪个类型目录。

    **不猜。** 归类的权威来源是引擎缺件报错 / 官方模板节点类型，人确认后写进清单；
    清单没登记的进 `incoming/` 暂存等归位。宁可多一步人工，也不要下载器自以为懂——
    把 vae 塞进 diffusion_models 这种错，得等引擎报错才看得见，比不知道更难查。
    """
    hay = ("%s/%s" % (repo or "", path or "")).lower()
    for row in load_manifest(cfg):
        if row["match"] in hay:
            return row["kind"]
    return INCOMING


def local_dest(cfg, repo, path, override=None, kind=None):
    """模型文件在本机的落点。

    download.native_download 决定写哪、api 判断「是否已下载」都调这里，
    规则只留一份，免得两边漂移成「下好了却显示未下载」。
    override 是任务级 opts["dir"]（界面上改了保存目录时用）。
    形状：`<模型根>/<类型>/<作者__仓库>/<仓库内路径>`——多出的一层「类型」是给
    引擎看的，ComfyUI 只扫它认的那几个子目录名。
    """
    cfg = cfg or {}
    rel = _safe_rel(path)
    if cfg.get("hf_auto_dir", True):
        root = override or cfg.get("hf_dir") or cfg.get("download_dir") or ""
        k = kind or kind_of(cfg, repo, rel)
        return os.path.join(root, k, sub_dir_name(repo), rel)
    # 开关关闭：按普通直链处理，平铺进下载目录
    return os.path.join(override or cfg.get("download_dir") or "", os.path.basename(rel))


def probe_dests(cfg, repo, names, override=None):
    """判「本机有没有」时要看的所有位置（只读，不用于写盘）。

    为啥要全看一遍：落点规则改过两次（平铺 → 作者__仓库 → 类型/作者__仓库），
    而这个类型还不是下载器说了算的——人会手工把 incoming 里的东西挪到对的目录。
    要是这一层只按清单认一个位置，人挪完文件反而显示「未下载」，等于劝人别整理。
    所以写盘只认清单，判存在把每个类型目录都看一眼，谁更全用谁。
    """
    cfg = cfg or {}
    if not cfg.get("hf_auto_dir", True):
        return []
    root = override or cfg.get("hf_dir") or cfg.get("download_dir") or ""
    out = [[os.path.join(root, k, sub_dir_name(repo), _safe_rel(p)) for p in names]
           for k in KINDS + (INCOMING,)]
    # 上一版形状（没有类型那一层）
    out.append([os.path.join(root, sub_dir_name(repo), _safe_rel(p)) for p in names])
    return out


def local_state(cfg, repo, entry, override=None, flat_root=""):
    """这份仓库文件在本机到底有没有、齐不齐。

    分片仓库（GGUF 常见 3~12 片）真正落盘的是 part 名，而仓库页给的 path 是
    合并后的基名——照基名去 isfile 永远找不到，于是「下完了界面还显示未下载」。
    这里按 part 逐个查，用总字节数对仓库声明的大小判齐：少一片、少一截都算没齐。

    flat_root 传下载目录时，顺带认一下老版本（回退 yt-dlp）平铺在哪的情况。
    """
    names = [p for p in (entry.get("parts") or []) if p] or [entry.get("path") or ""]

    def scan(paths):
        got, missing = 0, 0
        for p in paths:
            try:
                got += os.path.getsize(p)
            except OSError:
                missing += 1
        return got, missing

    paths = [local_dest(cfg, repo, p, override) for p in names]
    got, missing = scan(paths)
    used = paths
    cands = list(probe_dests(cfg, repo, names, override))
    if flat_root:
        # 老版本回退 yt-dlp 时会把文件平铺进下载目录。几处都可能有一份残缺，
        # 判据不是「这边有没有」，而是「谁更接近满额」——否则归档处留半截、
        # 平铺处是完整的，照样会被判成没下完。
        cands.append([os.path.join(flat_root, os.path.basename(p)) for p in names])
    for group in cands:
        ggot, gmissing = scan(group)
        if gmissing < missing or (gmissing == missing and ggot > got):
            got, missing, used = ggot, gmissing, group

    expect = int(entry.get("size") or 0)
    exists = missing == 0
    return {
        "exists": exists,
        "size": got,
        "done": bool(exists and expect and got >= expect),
        "path": os.path.dirname(used[0]) if len(used) > 1 else used[0],
        "paths": used,
        "parts": len(entry.get("parts") or []),
        "kind": kind_of(cfg, repo, names[0] if names else ""),
    }


def assign_repo(cfg, repo, kind, note=""):
    """把 `incoming/` 里这份仓库挪到对的类型目录，并记进清单。

    「移文件」和「写清单」必须同一次做完：
      · 只移不记 → 下次重装照清单重下，这批还是进 incoming，等于白归位；
      · 只记不移 → 文件留在暂存区，引擎扫不到，界面也会显示成没下过。
    所以这里两件事一起干，失败要说清哪一半没成。

    返回 {ok, moved:[相对路径], skipped:[已存在没覆盖的], cleared:目录是否清空,
          manifest:"added"/"updated"/"failed"/"none", error}
    """
    cfg = cfg or {}
    k = str(kind or "").strip()
    if k not in KINDS:
        return {"ok": False, "error": "类型只能是：%s" % "、".join(KINDS)}
    repo = str(repo or "").strip()
    if not repo:
        return {"ok": False, "error": "缺少仓库名"}
    root = str(cfg.get("hf_dir") or cfg.get("download_dir") or "").strip()
    if not root:
        return {"ok": False, "error": "没有配模型根目录（hf_dir），不知道往哪归"}
    sub = sub_dir_name(repo)
    dst = os.path.join(root, k, sub)
    src = _find_src(root, sub)
    if not src:
        return {"ok": False, "error": "找不到这份仓库：暂存区和各类型目录里都没有 %s" % sub}
    # 已经在目标类型下了：只补/改清单，别把它自己挪进自己
    if os.path.normcase(os.path.realpath(src)) == os.path.normcase(os.path.realpath(dst)):
        state = _remember_kind(cfg, repo, k, note)
        return {"ok": True, "moved": [], "skipped": [], "failed": [], "cleared": False,
                "manifest": state, "dest": dst, "note": "已经在这个类型下了，只更新了清单"}

    moved, skipped, failed = [], [], []
    for cur, _dirs, names in os.walk(src):
        for name in sorted(names):
            s = os.path.join(cur, name)
            rel = os.path.relpath(s, src)
            d = os.path.join(dst, rel)
            if os.path.exists(d):
                skipped.append(rel.replace("\\", "/"))   # 不覆盖：目标已有同名文件，交给人判断
                continue
            try:
                os.makedirs(os.path.dirname(d), exist_ok=True)
                os.replace(s, d)                          # 同盘是改名，秒完
            except OSError:
                try:
                    shutil.move(s, d)                     # 跨盘只能真搬，大文件会比较久
                except OSError as e:
                    failed.append("%s（%s）" % (rel, e))
                    continue
            moved.append(rel.replace("\\", "/"))

    # 挪空了就把 incoming 下那个目录删掉，别留一堆空壳子
    cleared = False
    try:
        if not any(names for _c, _d, names in os.walk(src)):
            shutil.rmtree(src, ignore_errors=True)
            cleared = not os.path.isdir(src)
    except OSError:                                       # silent-ok: 空壳删不掉不影响归位
        pass

    if not moved:
        return {"ok": False, "moved": [], "skipped": skipped, "failed": failed, "cleared": cleared,
                "error": "一个文件都没挪成%s" % ("（目标处已有同名文件，没覆盖）" if skipped else "")}

    state = _remember_kind(cfg, repo, k, note)
    return {"ok": True, "moved": moved, "skipped": skipped, "failed": failed,
            "cleared": cleared, "manifest": state,
            "dest": dst}


def _find_src(root, sub):
    """这份仓库现在躺在哪：incoming 优先，其次各类型目录（按 KINDS 顺序）。

    人要能把归错类的再改回来，所以源不能只认暂存区——已经在 vae/ 里的
    也得能再挪到 loras/。目标类型本身也照常查：找到它就知道「已经在该目录」。
    """
    p = os.path.join(root, INCOMING, sub)
    if os.path.isdir(p):
        return p
    for k in KINDS:
        q = os.path.join(root, k, sub)
        if os.path.isdir(q):
            return q
    return ""


def _dump_manifest(raw):
    """按清单自己的版式写回去：一条模型一行，kind 变了空一行。

    为什么不用 json.dump：这份文件要进库、要人 review。dump 会把每条摊成五行
    （40 行 → 230 行），归一次位 git 上就是整块红绿，以后没法看 diff。
    这里复刻原排版，归位在 git 上只多一行。顶层多出来的键原样带走，不丢。
    """
    note = raw.get("_note")
    kinds = [str(k) for k in (raw.get("kinds") or KINDS)]
    rows = [r for r in (raw.get("models") or []) if isinstance(r, dict)]
    out = ["{"]
    if note is not None:
        out.append('  "_note": %s,' % json.dumps(note, ensure_ascii=False))
    out.append('  "version": %s,' % json.dumps(raw.get("version", 1), ensure_ascii=False))
    out.append('  "kinds": [')
    for i, k in enumerate(kinds):
        out.append("    %s%s" % (json.dumps(k, ensure_ascii=False), "," if i < len(kinds) - 1 else ""))
    out.append("  ],")
    out.append('  "models": [')
    prev = None
    for i, r in enumerate(rows):
        kind = str(r.get("kind") or "")
        seg = []
        for key in ("match", "kind", "note"):
            if r.get(key) is not None:
                seg.append('"%s": %s' % (key, json.dumps(r[key], ensure_ascii=False)))
        for key, val in r.items():                 # 人手工加的键也跟着写，别悄悄丢掉
            if key not in ("match", "kind", "note") and val is not None:
                seg.append('"%s": %s' % (key, json.dumps(val, ensure_ascii=False)))
        if prev is not None and kind != prev:
            out.append("")                         # 分组之间空一行，跟原文件一样
        out.append("    {%s}%s" % (", ".join(seg), "," if i < len(rows) - 1 else ""))
        prev = kind
    out.append("  ]")
    extra = [(k, v) for k, v in raw.items() if k not in ("_note", "version", "kinds", "models")]
    if extra:
        out[-1] += ","
        for j, (k, v) in enumerate(extra):
            out.append('  %s: %s%s' % (json.dumps(k, ensure_ascii=False), json.dumps(v, ensure_ascii=False),
                                       "," if j < len(extra) - 1 else ""))
    out.append("}")
    return "\n".join(out) + "\n"


def _remember_kind(cfg, repo, kind, note=""):
    """把「这份仓库归哪类」记进清单。返回 added / updated / failed / none。

    键用**仓库全名小写**而不是片段：归位是人一次一次点的，精确记比片段稳，
    也不会顺手把同族的别的仓库一起改了类。
    """
    mp = manifest_path(cfg)
    if not mp:
        return "none"
    try:
        raw = {}
        if os.path.isfile(mp):
            with open(mp, "r", encoding="utf-8") as f:
                raw = json.load(f) or {}
        if not isinstance(raw, dict):
            raw = {}
        rows = [r for r in (raw.get("models") or []) if isinstance(r, dict)]
        key = repo.strip().lower()
        hit = [r for r in rows
               if str(r.get("match") or r.get("repo") or "").strip().lower() == key]
        if hit:
            for r in hit:
                r["kind"] = kind
            state = "updated"
        else:
            rows.append({"match": key, "kind": kind, "note": note or "归位时登记"})
            state = "added"
        raw["models"] = rows
        raw.setdefault("version", 1)
        raw.setdefault("kinds", list(KINDS))
        os.makedirs(os.path.dirname(mp), exist_ok=True)
        tmp = mp + ".tmp"
        # newline="\n" 必须显式给：清单是入库文件，Windows 文本模式默认会把 \n 写成 \r\n，
        # 一次归位就把整份文件的行尾全换掉，git 上变成上百行 diff，以后没法 review。
        # 末尾也补一个换行，和仓库里那份保持字节一致，写回才是幂等的。
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(_dump_manifest(raw))
        os.replace(tmp, mp)                  # 原子写：写一半断电也不会留下半截清单
        _manifest_cache.pop(mp, None)        # 立刻让下次 kind_of 读到新的
        return state
    except (OSError, ValueError):            # silent-ok: 清单写不进去，文件已经归好位了，别当成整体失败
        return "failed"


def _sha_from_entry(entry):
    """HF 的 LFS 文件才有真 sha256；普通小文件的 oid 是 git sha1，不能用。"""
    lfs = entry.get("lfs") or {}
    oid = str(lfs.get("oid") or "")
    if oid.startswith("sha256:"):
        oid = oid.split(":", 1)[1]
    if len(oid) == 64:
        return oid.lower()
    return ""


def list_tree(repo, revision="main", mirror=None, timeout=API_TIMEOUT):
    """列仓库文件（带缓存）；返回 [{path, size, sha256}]，按体积降序。"""
    base = (mirror or _cfg_mirror()).rstrip("/")
    rev = str(revision or branch_for(base))
    return _cached(("tree", base, str(repo), rev),
                   lambda: _list_tree(repo, revision, mirror, timeout))


def _list_tree(repo, revision="main", mirror=None, timeout=API_TIMEOUT):
    """列出仓库文件，返回 [{path, size, sha256}]，按体积降序。"""
    base = (mirror or _cfg_mirror()).rstrip("/")
    if is_modelscope(base):
        rev = urllib.parse.quote(str(revision or "master"), safe="")
        url = "%s/api/v1/models/%s/repo/files?Revision=%s&Recursive=true" % (base, repo, rev)
        data = _http_json(url, timeout)
        if not isinstance(data, dict) or data.get("Code") not in (0, 200):
            raise ValueError("ModelScope API 返回异常: %s" % str(data)[:120])
        out = []
        for e in ((data.get("Data") or {}).get("Files") or []):
            # ModelScope 用 blob 表示文件、tree 表示目录
            if (e.get("Type") or "blob").lower() not in ("file", "blob"):
                continue
            out.append({
                "path": e.get("Path") or e.get("Name") or "",
                "size": int(e.get("Size") or 0),
                "sha256": (str(e.get("Sha256") or "").lower()
                           if len(str(e.get("Sha256") or "")) == 64 else ""),
            })
        out.sort(key=lambda x: -x["size"])
        return out

    rev = urllib.parse.quote(str(revision or "main"), safe="")
    url = "%s/api/models/%s/tree/%s?recursive=true" % (base, repo, rev)
    data = _http_json(url, timeout)
    if not isinstance(data, list):
        raise ValueError("tree API 返回格式异常")
    out = []
    for e in data:
        if (e.get("type") or "file") != "file":
            continue
        out.append({
            "path": e.get("path") or "",
            "size": int(e.get("size") or 0),
            "sha256": _sha_from_entry(e),
        })
    out.sort(key=lambda x: -x["size"])
    return out


def find_entry(files, path):
    for f in files or []:
        if f.get("path") == path:
            return f
    return None


def prefer_ms(hfi, cfg=None):
    """HF 链接自动改投 ModelScope：同仓库 + 同文件存在时返回新的解析结果。

    返回 (hfi, note)。note 是给日志用的说明；没换源时为空串。
    失败一律保留原解析结果，不影响下载。
    """
    if not hfi or hfi.get("hub") != "huggingface":
        return hfi, ""
    cfg = cfg or _cfg()
    if not cfg.get("ms_prefer", True):
        return hfi, ""
    rev = "master" if str(hfi.get("revision")).lower() in ("main", "master") else hfi["revision"]
    try:
        files = list_tree(hfi["repo"], rev, _cfg_ms(), timeout=18)
    except Exception as e:
        return hfi, "ModelScope 探测失败（%s），继续走 hf-mirror" % str(e)[:60]
    path = hfi.get("path") or ""
    entry = find_entry(files, path) if path else ({"size": 0, "sha256": ""} if files else None)
    if not entry:
        return hfi, "ModelScope 无此文件，继续走 hf-mirror"
    return {
        "repo": hfi["repo"],
        "revision": rev,
        "path": path,
        "mirror": _cfg_ms(),
        "hub": "modelscope",
        "kind": hfi.get("kind") or "resolve",
        "_entry": entry,
    }, "ModelScope 有同名文件，已切换源"


def sha256_of(path, chunk=4 * 1024 * 1024, progress=None):
    h = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
            done += len(b)
            if progress:
                try:
                    progress(done, total)
                except Exception:
                    pass
    return h.hexdigest()


def verify_file(path, expect, progress=None):
    """比对 sha256；expect 为空或文件不存在返回 None（无法校验）。"""
    if not expect or not os.path.isfile(path):
        return None
    try:
        return sha256_of(path, progress=progress) == str(expect).lower()
    except Exception:
        return None


# --------------------------------------------------------------------------- #
# 搜索与文件清单（「找模型」页使用）
# --------------------------------------------------------------------------- #

QUANT_FULL_RE = re.compile(r"^(bf16|fp16|f16|f32|fp32|fp8|f8|mxfp4|nvfp4)$", re.I)
QUANT_START_RE = re.compile(r"^(iq\d+|q\d+)$", re.I)
QUANT_TAIL = {"K", "M", "L", "S", "XS", "XXS", "XL", "XXL", "NL", "N", "0"}
SHARD_RE = re.compile(r"-(\d{5})-of-(\d{5})$", re.I)


def quant_of(path):
    """从 GGUF 文件名里抽量化档（Q4_K_M / IQ4_XS / BF16…），抽不到返回空串。

    文件名里的量化写法很杂，这里按 - _ . 切词后从后往前认：
      Q4_K_M → Q4 + K + M
      IQ2_M  → IQ2 + M
      BF16   → BF16
    """
    base = os.path.basename(str(path or ""))
    if base.lower().endswith(".gguf"):
        base = base[:-5]
    base = SHARD_RE.sub("", base)
    toks = [t for t in re.split(r"[-_.]", base) if t]
    found = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if QUANT_FULL_RE.match(t):
            found.append(t.upper())
            i += 1
            continue
        if QUANT_START_RE.match(t):
            parts = [t.upper()]
            j = i + 1
            while j < len(toks) and j <= i + 3 and toks[j].upper() in QUANT_TAIL:
                parts.append(toks[j].upper())
                j += 1
            found.append("_".join(parts))
            i = j
            continue
        i += 1
    return found[-1] if found else ""


def _int(v):
    try:
        return int(v or 0)
    except Exception:
        return 0


def search_models(query, hub="huggingface", limit=30, page=1, gguf_only=False,
                  timeout=API_TIMEOUT):
    """搜索模型仓库。

    HF 走 <镜像>/api/models（hf-mirror 可用，huggingface.co 国内超时）；
    ModelScope 走 <源>/openapi/v1/models（老的 /api/v1/dolphin/models 已 404）。

    返回 {items, total, page, page_size, hub, mirror, gguf}
    注意：HF 接口不支持 offset 与总数，翻页只能靠一次多给几条。
    """
    q = (query or "").strip()
    if not q:
        raise ValueError("搜索关键词是空的")
    try:
        limit = max(5, min(50, int(limit or 30)))
        page = max(1, int(page or 1))
    except Exception:
        limit, page = 30, 1

    if str(hub).lower() in ("ms", "modelscope"):
        base = _cfg_ms()
        url = "%s/openapi/v1/models?search=%s&page_size=%d&page_number=%d&sort_by=downloads" % (
            base, urllib.parse.quote(q), limit, page)
        data = _cached_json(url, timeout) or {}
        d = data.get("data") or {}
        items = []
        for m in d.get("models") or []:
            items.append({
                "repo": m.get("id") or "",
                "title": m.get("display_name") or m.get("id") or "",
                "downloads": _int(m.get("downloads")),
                "likes": _int(m.get("likes")),
                "updated": m.get("last_modified") or "",
                "size": _int(m.get("file_size")),
                "tags": [t for t in (m.get("tags") or [])
                         if not str(t).startswith("license:")][:5],
                "hub": "modelscope",
            })
        return {"items": items, "total": _int(d.get("total_count")), "page": page,
                "page_size": limit, "hub": "modelscope", "mirror": base,
                "gguf": bool(gguf_only)}

    base = _cfg_mirror()
    url = "%s/api/models?search=%s&sort=downloads&direction=-1&limit=%d%s" % (
        base, urllib.parse.quote(q), limit, "&filter=gguf" if gguf_only else "")
    data = _cached_json(url, timeout) or []
    items = []
    for m in data:
        items.append({
            "repo": m.get("id") or "",
            "title": m.get("modelId") or m.get("id") or "",
            "downloads": _int(m.get("downloads")),
            "likes": _int(m.get("likes")),
            "updated": m.get("lastModified") or "",
            "size": 0,
            "tags": [t for t in (m.get("tags") or []) if not str(t).startswith("license:")][:5],
            "hub": "huggingface",
        })
    return {"items": items, "total": 0, "page": 1, "page_size": limit,
            "hub": "huggingface", "mirror": base, "gguf": bool(gguf_only)}


def repo_files(repo, hub="huggingface", revision="", gguf_only=False,
               timeout=API_TIMEOUT):
    """列出仓库文件，并把多分片 GGUF 合并成一行。

    返回 {repo, hub, mirror, revision, files, count}
    files 每项：{path, name, size, sha256, parts, shards, quant}
      parts 分片路径列表（单文件时只有一个）；shards 是声明的总片数。
    """
    ms = str(hub).lower() in ("ms", "modelscope")
    mirror = _cfg_ms() if ms else _cfg_mirror()
    rev = revision or branch_for(mirror)
    raw = list_tree(repo, rev, mirror, timeout)

    out, by_shard = [], {}
    for f in raw:
        path = f.get("path") or ""
        if not path:
            continue
        if gguf_only and not path.lower().endswith(".gguf"):
            continue
        base = os.path.basename(path)
        stem = base[:-5] if base.lower().endswith(".gguf") else base
        m = SHARD_RE.search(stem)
        if m:
            dirp = path[: len(path) - len(base)]
            key = dirp + stem[:m.start()]
            ent = by_shard.get(key)
            if not ent:
                ent = {"path": key, "name": os.path.basename(key), "size": 0,
                       "sha256": "", "parts": [], "shards": _int(m.group(2)),
                       "quant": quant_of(key)}
                by_shard[key] = ent
                out.append(ent)
            ent["size"] += _int(f.get("size"))
            ent["parts"].append(path)
            continue
        out.append({"path": path, "name": os.path.basename(path),
                    "size": _int(f.get("size")), "sha256": f.get("sha256") or "",
                    "parts": [path], "shards": 1, "quant": quant_of(path)})

    # 直链在这里一次算好，前端不再自己拼（两边编码规则不同，会拼出不一样的字串）
    for f in out:
        f["urls"] = [resolve_url(repo, rev, p, mirror) for p in f["parts"]]
        f["url"] = f["urls"][0] if f["urls"] else ""

    # 小的（量化等级低的）排前面；0 字节的配置/说明文件丢到最后
    out.sort(key=lambda x: x["size"] or (1 << 62))
    return {"repo": repo, "hub": "modelscope" if ms else "huggingface",
            "mirror": mirror, "revision": rev, "files": out, "count": len(out)}

