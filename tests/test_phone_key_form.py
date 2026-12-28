"""手机端密钥表单：明文不下发、留空不改、切别家不伤别家的 key。

起因是真事故：两把真 key 被写成占位 sk-local。根子在表单——打开设置时把
「当前在用的那把」明文回填进输入框，切到别家再点保存，别家的真 key 就被
这把覆盖了。这几条钉的就是「不再可能发生」。
"""
import json
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core import attach, tools
from core.infra import config
from core.phone import PhoneServer, RemoteAgent, page as phone_page  # noqa: E402

checks = []
PORT = 8798
REAL_DEEP = "sk-abcdef0123456789abcdef0123456789"
REAL_STRATA = "sk-strata-THISshouldNOTleak1234567890"


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def _get(base, path, token=""):
    url = base + path
    if token:
        url += ("&" if "?" in path else "?") + "token=" + urllib.parse.quote(token)
    return urllib.request.urlopen(url, timeout=8)


def _post(base, path, body, token):
    req = urllib.request.Request(
        base + path + "?token=" + urllib.parse.quote(token),
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    try:
        r = urllib.request.urlopen(req, timeout=8)
        return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def main():
    work = ROOT / "data" / "phone-key-test"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    cfg = config.load()
    config.DATA_DIR = work
    cfg["work_dir"] = str(work)
    cfg["access"] = "full"
    cfg["provider"] = "deepseek"
    cfg["providers"] = {
        "deepseek": {"label": "DeepSeek", "base_url": "https://api.deepseek.com/v1",
                     "model": "deepseek-flash", "models": ["deepseek-flash"],
                     "api_key": REAL_DEEP},
        "strata": {"label": "Strata", "base_url": "http://127.0.0.1:8080/v1",
                   "model": "qwen4", "models": ["qwen4"], "api_key": REAL_STRATA},
        "local": {"label": "本地 llama.cpp", "base_url": "http://127.0.0.1:8686/v1",
                  "model": "qwen4", "models": ["qwen4"], "api_key": "sk-local"},
    }
    cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT,
                    "token": "key-token"}
    attach.DIR = work / "attachments"
    tools.configure(cfg)
    tools.load_all()
    config.save = lambda _cfg: None      # 打桩：别写真实 config.json

    remote = RemoteAgent(cfg)
    ps = PhoneServer(cfg)
    ps.remote = remote
    ps.start()
    base = f"http://127.0.0.1:{PORT}"
    token = ps.token

    print("1. 明文不下发")
    try:
        raw = _get(base, "/api/state", token).read().decode("utf-8")
        state = json.loads(raw)
        st = (state.get("settings") or {})
        check("state 里查不到 deepseek 明文", REAL_DEEP not in raw)
        check("state 里查不到 strata 明文", REAL_STRATA not in raw)
        check("settings.api_key 是空串（留空=不改）", st.get("api_key") == "",
              repr(st.get("api_key")))
        check("settings 带 has_key", st.get("has_key") is True, str(st.get("has_key")))
        check("settings 带尾号四位", st.get("key_tail") == REAL_DEEP[-4:],
              str(st.get("key_tail")))

        provs = st.get("providers") or []
        by = {p["name"]: p for p in provs}
        check("三家都在", set(by) == {"deepseek", "strata", "local"}, str(sorted(by)))
        check("每项都不带 api_key 字段",
              all("api_key" not in p for p in provs), str([list(p) for p in provs][:1]))
        check("deepseek 判为有真 key", by["deepseek"].get("has_key") is True)
        check("strata 判为有真 key", by["strata"].get("has_key") is True)
        check("local 占位不算真 key", by["local"].get("has_key") is False,
              str(by["local"].get("has_key")))
        check("local 没有尾号", by["local"].get("key_tail") == "",
              repr(by["local"].get("key_tail")))
    finally:
        pass

    print("2. 切别家 + 留空保存：别家的 key 不能被踩")
    try:
        st_code, _ = _post(base, "/api/settings/save", {
            "provider": "strata",
            "base_url": "http://127.0.0.1:8080/v1",
            "model": "qwen4",
            "api_key": "",                       # 表单留空 = 不改
        }, token)
        check("保存 200", st_code == 200, str(st_code))
        check("strata 的 key 原样还在",
              cfg["providers"]["strata"]["api_key"] == REAL_STRATA,
              cfg["providers"]["strata"]["api_key"])
        check("deepseek 的 key 没被顺手改掉",
              cfg["providers"]["deepseek"]["api_key"] == REAL_DEEP,
              cfg["providers"]["deepseek"]["api_key"])

        # 反过来：当前在 strata，存 local 的空 key，strata 也不能被拉下水
        _post(base, "/api/settings/save", {
            "provider": "local",
            "base_url": "http://127.0.0.1:8686/v1",
            "model": "qwen4",
            "api_key": "",
        }, token)
        check("切到 local 保存后 strata 还在",
              cfg["providers"]["strata"]["api_key"] == REAL_STRATA,
              cfg["providers"]["strata"]["api_key"])
        check("local 仍是占位", cfg["providers"]["local"]["api_key"] == "sk-local",
              cfg["providers"]["local"]["api_key"])

        print("3. 填了新的才替换")
        newkey = "sk-brandnew-1234567890abcdef"
        _post(base, "/api/settings/save", {
            "provider": "deepseek",
            "base_url": "https://api.deepseek.com/v1",
            "model": "deepseek-flash",
            "api_key": newkey,
        }, token)
        check("新 key 写进那一家",
              cfg["providers"]["deepseek"]["api_key"] == newkey,
              cfg["providers"]["deepseek"]["api_key"])
        check("别家不受影响",
              cfg["providers"]["strata"]["api_key"] == REAL_STRATA)
        raw2 = _get(base, "/api/state", token).read().decode("utf-8")
        check("新 key 也不下发", newkey not in raw2)
        check("尾号跟着换", json.loads(raw2)["settings"].get("key_tail") == newkey[-4:],
              str(json.loads(raw2)["settings"].get("key_tail")))
    finally:
        try:
            ps.stop()
        except Exception:
            pass

    print("4. 页面不再回填明文")
    text = phone_page.HTML if hasattr(phone_page, "HTML") else ""
    if not text:
        text = (ROOT / "core" / "phone" / "static" / "page.py").read_text(encoding="utf-8")
    check("页面里没有 inKey.value = settings/s.api_key",
          "inKey.value = s.api_key" not in text and "inKey.value = settings" not in text)
    check("有 keyHint（按状态给提示）", "function keyHint" in text)
    check("提示语说清「留空不改」", "留空不改" in text)
    check("提示能显示尾号", "key_tail" in text)
    check("保存仍按表单值提交（空串交给后端判）", "api_key: inKey.value" in text)

    ok = sum(1 for c in checks if c)
    print(f"\n密钥表单 {ok}/{len(checks)}: " + ("通过" if ok == len(checks) else "有失败"))
    shutil.rmtree(work, ignore_errors=True)  # 只清测试自己建的这一份工作目录
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
