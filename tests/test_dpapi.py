"""密钥落盘加密的护栏。

钉住三件事：
  1. DPAPI 这一层本身能用（加解密往返、幂等、坏密文要报错而不是静默返回空）；
  2. save() 写出去的文件里**看不到明文 key**，而 load() 读回来还是明文；
  3. 「内容没变就不写盘」这条老规矩在加密之后仍然成立——DPAPI 每次密文都不同，
     照字符串比会永远判定"变了"，每次起停都会白轮转一份 autobak。
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config, dpapi

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


KEY = "sk-guard-0123456789abcdefghij"
PLAIN_LOCAL = "sk-local"


def main():
    tmp = ROOT / "data" / "dpapi-guard-test"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    real = (config.CONFIG_DIR, config.CONFIG_FILE)
    config.CONFIG_DIR = tmp
    config.CONFIG_FILE = tmp / "config.json"
    try:
        print("1. DPAPI 本体")
        c = dpapi.protect(KEY)
        check("有 dpapi:v1: 前缀", dpapi.is_protected(c), c[:12])
        check("解回原文", dpapi.unprotect(c) == KEY)
        check("重复加密不会叠层", dpapi.protect(c) == c)
        check("没前缀的当明文原样返回", dpapi.unprotect(KEY) == KEY)
        check("两次密文不同（DPAPI 带随机量）", dpapi.protect(KEY) != c)
        check("空串不加密", dpapi.protect("") == "")

        bad = 0
        try:
            dpapi.unprotect(dpapi.PREFIX + "这不是base64")
        except dpapi.DpapiError:
            bad += 1
        check("坏密文抛 DpapiError（不许静默返回空）", bad == 1)

        fake = dpapi.PREFIX + "QUJDREVGR0g="
        bad = 0
        try:
            dpapi.unprotect(fake)
        except dpapi.DpapiError:
            bad += 1
        check("解不开的密文也抛错（换用户/换机的场景）", bad == 1)

        print("2. save 落盘是密文，load 回来是明文")
        config.save({"providers": {"deepseek": {"api_key": KEY},
                                   "local": {"api_key": PLAIN_LOCAL}}})
        text = config.CONFIG_FILE.read_text(encoding="utf-8")
        check("文件里没有明文 key", KEY not in text)
        check("文件里是 dpapi 密文", dpapi.PREFIX in text)
        check("占位 key 也同样加密（形态统一，不留白）", PLAIN_LOCAL not in text)
        got = config.load()["providers"]
        check("load 解回真 key", got["deepseek"]["api_key"] == KEY, got["deepseek"]["api_key"])
        check("load 解回占位 key", got["local"]["api_key"] == PLAIN_LOCAL)
        check("没有解密记账", not config.KEY_WARNINGS, str(config.KEY_WARNINGS))

        print("3. 内存里那份永远是明文（不许拿密文去拼请求）")
        cfg = {"providers": {"deepseek": {"api_key": KEY}}}
        config.save(cfg)
        check("save 不改调用方手里那份", cfg["providers"]["deepseek"]["api_key"] == KEY,
              cfg["providers"]["deepseek"]["api_key"])

        print("4. 内容没变不写盘（加密随机性不能把这条规矩顶掉）")
        two = {"providers": {"deepseek": {"api_key": KEY},
                             "local": {"api_key": PLAIN_LOCAL}}}
        config.save(two)                       # 先把盘上那份对齐成"两个服务商"
        before = config.CONFIG_FILE.read_bytes()
        n_bak = len(list(tmp.glob("config.json.autobak-*")))
        config.save(two)
        check("同一份内容再存一遍，文件原封不动", config.CONFIG_FILE.read_bytes() == before)
        check("也没有因此多冒一份轮转备份",
              len(list(tmp.glob("config.json.autobak-*"))) == n_bak,
              str(sorted(p.name for p in tmp.glob("config.json.autobak-*"))))

        print("5. 老明文配置照样能读（迁移不用一次性做完）")
        config.CONFIG_FILE.write_text(json.dumps(
            {"providers": {"deepseek": {"api_key": "sk-oldplain-0123456789"}}},
            ensure_ascii=False), encoding="utf-8")
        got = config.load()["providers"]["deepseek"]["api_key"]
        check("盘上是明文时 load 原样给出", got == "sk-oldplain-0123456789", got)
        config.save({"providers": {"deepseek": {"api_key": "sk-oldplain-0123456789"}}})
        check("再存一遍就变成密文了",
              "sk-oldplain-0123456789" not in config.CONFIG_FILE.read_text(encoding="utf-8"))

        print("6. 解不开的 key 记账，不许悄悄变空")
        config.KEY_WARNINGS.clear()
        config.CONFIG_FILE.write_text(json.dumps(
            {"providers": {"deepseek": {"api_key": dpapi.PREFIX + "QUJDREVGR0g="}}},
            ensure_ascii=False), encoding="utf-8")
        got = config.load()["providers"]["deepseek"]["api_key"]
        check("拿到空串（连不上时别把密文当 key 发出去）", got == "", repr(got))
        check("但记了账", bool(config.KEY_WARNINGS), str(config.KEY_WARNINGS))
    finally:
        config.KEY_WARNINGS.clear()
        config.CONFIG_DIR, config.CONFIG_FILE = real
        shutil.rmtree(tmp, ignore_errors=True)

    ok = sum(1 for x in checks if x)
    print(f"\n密钥落盘加密 {ok}/{len(checks)}: " + ("通过" if ok == len(checks) else "有失败"))
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
