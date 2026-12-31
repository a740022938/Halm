"""手机接入的两个内存保险箱：产物文件 token 表（LRU）与页面会话（cookie）。

为什么单独成文件：这两样都是「内存里的凭据表」，它们的正确性全靠三条——**有条数
上限、有过期、有明确的比较方式**。散在 `server.py` 里和业务代码混着写，改一个上限
很容易顺手踩到另一个；这两样也最容易被忘掉，因为它们不出错时完全看不见。

两条设计口径（S7b-4）：

1. **文件 token 要「同一文件复用同一个 token」。** 手机每拉一次 `/api/state` 都会把
   历史里的产物路径重新注册一遍；如果每次都发新 token，一小时能攒出几万个死链，
   而真正有用的那几个还在左下角。复用之后，同一个文件从头到尾只有一个链接，
   条数上限只用来兜「真的翻了上百个不同文件」这种情况。
2. **页面 token 只用来换一张会话票，不再留在地址栏。** 二维码里的 `?token=` 是
   **入场券**，扫一次就该收走：验证通过 → 发一张 HttpOnly 会话 cookie → 跳回不带
   参数的 `/`。此后地址栏、浏览历史、截屏、分享出去的链接里都没有钥匙。
   会话票本身也不明文存：表里只留 `sha256`，服务重启即全失效。
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
from collections import OrderedDict
from pathlib import Path

COOKIE_NAME = "halm"          # 会话票的 cookie 名
FILE_LIMIT = 96               # 同时存在的产物链接上限（够翻完一轮对话的图）
FILE_TTL = 12 * 3600          # 单个链接活 12 小时
SESSION_LIMIT = 8             # 同时在线几台手机/几个标签页
SESSION_TTL = 12 * 3600       # 会话票有效期


def digest(text: str) -> str:
    """凭据一律只比哈希：明文不驻留、日志里也不会被顺手打出来。"""
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


class FileTokens:
    """产物文件 token ↔ 真实路径，带条数上限与过期。

    线程安全：HTTP 是多线程的（`ThreadingHTTPServer`），注册与取用会并发。
    """

    def __init__(self, limit: int = FILE_LIMIT, ttl: float = FILE_TTL, clock=time.time):
        self.limit = max(1, int(limit))
        self.ttl = float(ttl)
        self._clock = clock
        self._lock = threading.Lock()
        self._by_tok: OrderedDict[str, tuple[Path, float]] = OrderedDict()
        self._by_path: dict[str, str] = {}      # 同一文件复用同一个 token

    # ── 写 ────────────────────────────────────────────────────

    def put(self, path: Path) -> str:
        """登记一个文件，返回它的 token（同一路径永远返回同一个）。"""
        key = str(path)
        now = self._clock()
        with self._lock:
            tok = self._by_path.get(key)
            if tok and tok in self._by_tok:
                self._by_tok[tok] = (path, now)
                self._by_tok.move_to_end(tok)
                return tok
            tok = secrets.token_hex(8)
            self._by_tok[tok] = (path, now)
            self._by_path[key] = tok
            self._expire(now)
            self._trim()
            return tok

    # ── 读 ────────────────────────────────────────────────────

    def get(self, tok: str) -> Path | None:
        """按 token 取路径；过期或不存在都返回 None。

        取用会把这一条挪到队尾：正在播的视频会反复发 Range 请求，
        不能因为它排得早就被后面的新文件挤出去。
        """
        now = self._clock()
        with self._lock:
            hit = self._by_tok.get(tok)
            if not hit:
                return None
            path, ts = hit
            if now - ts > self.ttl:
                self._forget(tok, path)
                return None
            self._by_tok[tok] = (path, now)
            self._by_tok.move_to_end(tok)
            return path

    def __len__(self) -> int:
        with self._lock:
            return len(self._by_tok)

    # ── 内部 ──────────────────────────────────────────────────

    def _forget(self, tok: str, path: Path) -> None:
        self._by_tok.pop(tok, None)
        if self._by_path.get(str(path)) == tok:
            self._by_path.pop(str(path), None)

    def _expire(self, now: float) -> None:
        for tok, (path, ts) in list(self._by_tok.items()):
            if now - ts > self.ttl:
                self._forget(tok, path)

    def _trim(self) -> None:
        # 超上限时先踢最久没被取用的那条：翻旧对话时前面的图会失效，
        # 但「正在看的」和「刚看的」不会——这是 LRU 而不是 FIFO 的意义。
        while len(self._by_tok) > self.limit:
            tok, (path, _ts) = self._by_tok.popitem(last=False)
            if self._by_path.get(str(path)) == tok:
                self._by_path.pop(str(path), None)


class SessionAuth:
    """页面会话票：发票、验票、过期。表里只存哈希。

    `store` 给了就把票表落盘（默认不给，纯内存）：服务重启后旧票仍然有效——
    开发期每改一次代码重启一次，不落盘就得重扫一次码（待修 #23）。文件里同样
    只有 `sha256`，没有明文票；写盘节流，命中只更新内存里的活跃时间，30 秒内
    不重复写，发票 / 吊销 / 清空立刻写。
    """

    SAVE_GAP = 30.0

    def __init__(self, limit: int = SESSION_LIMIT, ttl: float = SESSION_TTL,
                 clock=time.time, store: Path | str | None = None):
        self.limit = max(1, int(limit))
        self.ttl = float(ttl)
        self._clock = clock
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, float] = OrderedDict()   # 哈希 → 最后活跃
        self.store = Path(store) if store else None
        self._last_save = 0.0
        if self.store is not None:
            self._load()

    def issue(self) -> str:
        """发一张新票，返回明文（只在这一刻存在，之后只知道它的哈希）。"""
        sid = secrets.token_hex(16)
        now = self._clock()
        with self._lock:
            self._sessions[digest(sid)] = now
            self._expire(now)
            while len(self._sessions) > self.limit:
                self._sessions.popitem(last=False)
        self._save()
        return sid

    def check(self, sid: str) -> bool:
        if not sid:
            return False
        h = digest(sid)
        now = self._clock()
        with self._lock:
            ts = self._sessions.get(h)
            if ts is None:
                return False
            if now - ts > self.ttl:
                self._sessions.pop(h, None)
                return False
            self._sessions[h] = now
            self._sessions.move_to_end(h)
        self._maybe_save(now)
        return True

    def revoke(self, sid: str) -> None:
        with self._lock:
            self._sessions.pop(digest(sid), None)
        self._save()

    def clear(self) -> None:
        with self._lock:
            self._sessions.clear()
        self._save()

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)

    def _expire(self, now: float) -> None:
        for h, ts in list(self._sessions.items()):
            if now - ts > self.ttl:
                self._sessions.pop(h, None)

    # ── 落盘 ──────────────────────────────────────────────────

    def _load(self) -> None:
        """读回上次落盘的票；文件没写过、写坏了都当「还没有票」，不报错。"""
        try:
            raw = self.store.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError, TypeError):   # silent-ok: 票文件缺失/损坏等于没有票，重扫一次即可，不必惊动诊断
            return
        items = data.get("sessions") if isinstance(data, dict) else None
        if not isinstance(items, dict):
            return
        now = self._clock()
        rows = []
        for h, ts in items.items():
            if not isinstance(h, str) or not isinstance(ts, (int, float)):
                continue
            if now - float(ts) > self.ttl:      # 过期的不带回来
                continue
            rows.append((h, float(ts)))
        rows.sort(key=lambda r: r[1])           # 旧的在前：裁条数时先裁最不常来的
        with self._lock:
            for h, ts in rows[-self.limit:]:
                self._sessions[h] = ts
            self._last_save = now

    def _maybe_save(self, now: float) -> None:
        """命中时只更新时间戳，写盘按 SAVE_GAP 节流：每个 API 请求都落盘没必要。"""
        if self.store is None or now - self._last_save < self.SAVE_GAP:
            return
        self._save()

    def _save(self) -> None:
        if self.store is None:
            return
        # 先拷快照再出锁写盘：HTTP 是多线程的，别在锁里做 IO。
        with self._lock:
            now = self._clock()
            data = {"saved": now, "sessions": dict(self._sessions)}
            self._last_save = now
        tmp = self.store.with_name(self.store.name + ".tmp")
        try:
            tmp.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, self.store)
        except OSError:     # silent-ok: 票文件写不进去不该把服务带崩，内存里的票这一轮仍然有效
            return
