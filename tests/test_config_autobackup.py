"""配置写盘前的自动留档：能回滚、别堆垃圾、只留最近几份。

起因：两把真 key 被写成占位 sk-local，而当时手上没有任何一份「写之前」的自动
快照，只能翻白天手工建的 bak 才救回来。这几条钉的是：每次真写之前都留一份，
内容没变就不重复存，永远只留最近 AUTO_KEEP 份。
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


def _ver(path: Path) -> str:
    """盘上那一版的 key 是什么。

    文件里存的是 DPAPI 密文（S7b-2），比"版本"得先解回明文——
    这条测试比的是**哪一版进去了**，不是密文长什么样。
    """
    if not path.is_file():
        return ""
    try:
        v = json.loads(path.read_text(encoding="utf-8"))["providers"]["deepseek"]["api_key"]
    except (OSError, ValueError, KeyError):
        return ""
    try:
        return dpapi.unprotect(v)
    except dpapi.DpapiError:
        return v


def main():
    tmp = ROOT / "data" / "cfg-autobak-test"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)

    config.CONFIG_DIR = tmp
    config.CONFIG_FILE = tmp / "config.json"

    def body(i):
        return {"providers": {"deepseek": {"api_key": "sk-ver%d" % i, "label": "中文备注"}}}

    def bak(i):
        return tmp / ("config.json.autobak-%d" % i)

    print("1. 首次写盘：没有旧文件，不产生备份")
    config.save(body(1))
    check("主文件写出来了", _ver(config.CONFIG_FILE) == "sk-ver1", _ver(config.CONFIG_FILE))
    check("没有多出备份", not bak(0).exists())
    check("中文没被转义", "中文备注" in config.CONFIG_FILE.read_text(encoding="utf-8"))

    print("2. 第二次写：上一版进 autobak-0")
    config.save(body(2))
    check("主文件是新版", _ver(config.CONFIG_FILE) == "sk-ver2", _ver(config.CONFIG_FILE))
    check("autobak-0 是上一版", _ver(bak(0)) == "sk-ver1", _ver(bak(0)))

    print("3. 同内容再写一遍：不重复存")
    config.save(body(2))
    config.save(body(2))
    check("autobak-0 没被换成同样的新版", _ver(bak(0)) == "sk-ver1", _ver(bak(0)))
    check("没有冒出 autobak-1", not bak(1).exists())

    print("4. 轮转：只留最近 %d 份" % config.AUTO_KEEP)
    for i in range(3, 3 + config.AUTO_KEEP + 3):
        config.save(body(i))
    files = sorted(p.name for p in tmp.glob("config.json.autobak-*"))
    check("正好 %d 份" % config.AUTO_KEEP, len(files) == config.AUTO_KEEP, str(files))
    check("编号从 0 到 %d" % (config.AUTO_KEEP - 1),
          files == ["config.json.autobak-%d" % i for i in range(config.AUTO_KEEP)],
          str(files))
    last = 3 + config.AUTO_KEEP + 3 - 1
    check("autobak-0 是倒数第二次写进去的那版",
          _ver(bak(0)) == "sk-ver%d" % (last - 1), _ver(bak(0)))
    check("最旧的没被留下", "sk-ver1" not in [_ver(bak(i)) for i in range(config.AUTO_KEEP)],
          str([_ver(bak(i)) for i in range(config.AUTO_KEEP)]))

    print("4b. 历史遗留的超额档会被收掉（AUTO_KEEP 从 5 收到 3 时留下的那些）")
    # 轮转只搬 0..AUTO_KEEP-2，没人管 AUTO_KEEP 以后的 —— S8-4 之前 autobak-3/4
    # 就永远躺在 config/ 根下，界面上看着像「配置坏了一堆」。这里手造几份，
    # 走一次真 save，看它们是不是真被收走。
    for i in (config.AUTO_KEEP, config.AUTO_KEEP + 1, config.AUTO_KEEP + 9):
        bak(i).write_bytes(b'{"providers":{}}')
    config.save(body(97))
    files = sorted(p.name for p in tmp.glob("config.json.autobak-*"))
    check("超额档被删干净，还是正好 %d 份" % config.AUTO_KEEP,
          len(files) == config.AUTO_KEEP, str(files))
    check("留下的是 0..%d，不是被删的那几个" % (config.AUTO_KEEP - 1),
          files == ["config.json.autobak-%d" % i for i in range(config.AUTO_KEEP)],
          str(files))

    print("5. 主文件被写坏/删掉时，备份还在（能人工捞回来）")
    config.CONFIG_FILE.write_text("{这不是合法 JSON", encoding="utf-8")
    config.save(body(99))            # 主文件坏了也拦不住写；关键是不炸
    check("坏文件也能被覆盖成新的", _ver(config.CONFIG_FILE) == "sk-ver99",
          _ver(config.CONFIG_FILE))
    check("坏文件内容也留了一份（autobak-0 就是它）",
          bak(0).read_text(encoding="utf-8").startswith("{这不是合法 JSON"),
          bak(0).read_text(encoding="utf-8")[:12])

    ok = sum(1 for c in checks if c)
    print(f"\n配置自动留档 {ok}/{len(checks)}: " + ("通过" if ok == len(checks) else "有失败"))
    shutil.rmtree(tmp, ignore_errors=True)      # 只清测试自己建的这一份
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
