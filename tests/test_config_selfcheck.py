"""配置三层 + 结构自检 + 原子写 + 幽灵模型清理（S7d）。

钉的是「写错会怎样」这一类：配置是界面在写、App 自己也可能写歪，坏了之后
症状一律表现为"模型连不上"，最难查。这里验四件事：

1. `selfcheck()` 把类型/枚举/必填项讲人话，且**绝不抛异常**；
2. `sanitize()` 出口夹紧：空串/重复/半截模型名清掉，当前 model 补进清单；
3. `save()` 先自检再原子写：不留 `.tmp`、盘上永远是完整 JSON；
4. 幽灵键（P2-2）真的被清掉，真模型名不被误删。
"""
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  ok   " if ok else "  FAIL ") + name + (f" — {detail}" if detail else ""))


def main():
    tmp = ROOT / "data" / "cfg-selfcheck-test"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    config.CONFIG_DIR = tmp
    config.CONFIG_FILE = tmp / "config.json"

    print("— selfcheck：讲人话、不抛异常 —")
    good = {"provider": "local",
            "providers": {"local": {"base_url": "http://x/v1", "model": "m",
                                    "models": ["m"]}},
            "access": "full", "max_steps": 8,
            "context": {"max_tokens": 32768}, "tools": {}, "ui": {},
            "phone": {}, "web": {}, "mcp": {}, "notify": {}, "autonomous": {}}
    check("一份好配置没有问题", config.selfcheck(good) == [], str(config.selfcheck(good)))

    bad = json.loads(json.dumps(good))
    bad["access"] = "godmode"
    bad["max_steps"] = "八步"
    bad["provider"] = "nowhere"
    bad["context"] = "不是对象"
    bad["providers"]["local"]["base_url"] = ""
    bad["providers"]["local"]["model"] = ""
    bad["providers"]["local"]["models"] = "不是列表"
    msgs = config.selfcheck(bad)
    joined = " | ".join(msgs)
    check("枚举越界被点名", "access" in joined and "godmode" in joined, joined[:60])
    check("非整数步数被点名", "max_steps" in joined)
    check("provider 指向不存在的档被点名", "nowhere" in joined)
    check("容器类型错被点名", "context" in joined)
    check("空 base_url / model 被点名", "base_url 为空" in joined and "model 为空" in joined)
    check("models 不是列表被点名", "models 不是列表" in joined)
    check("selfcheck 不抛异常（喂垃圾也只记账）",
          isinstance(config.selfcheck({"providers": {"x": 3}}), list))
    check("根不是 dict 也能给一句人话",
          config.selfcheck(["not a dict"]) == ["配置根不是对象，整份配置无效"])

    print("— sanitize：出口夹紧 —")
    dirty = json.loads(json.dumps(good))
    p = dirty["providers"]["local"]
    p["models"] = ["", "m", "m", "  m2  "]
    p["model"] = "m3"
    p["model_ctx"] = {"m3": {"max_tokens": 1}, "": {}, "  ": {}}
    p["model_steps"] = {"m3": 9, "": 3}
    dirty["max_steps"] = 999
    dirty["context"] = {"max_tokens": 10}
    config.sanitize(dirty)
    p = dirty["providers"]["local"]
    check("空串与重复被清掉", p["models"].count("m") == 1 and "" not in p["models"],
          str(p["models"]))
    check("首尾空格被修掉", "m2" in p["models"], str(p["models"]))
    check("当前 model 补进清单且排第一", p["models"][0] == "m3", str(p["models"]))
    check("model_ctx 里的空键被清", list(p["model_ctx"]) == ["m3"], str(p["model_ctx"]))
    check("model_steps 里的空键被清", list(p["model_steps"]) == ["m3"])
    check("max_steps 夹到 64", dirty["max_steps"] == 64, str(dirty["max_steps"]))
    check("context.max_tokens 兜到 4000", dirty["context"]["max_tokens"] == 4000)

    print("— 幽灵键清理（P2-2）：敲字留下的半截名字 —")
    ghost = json.loads(json.dumps(good))
    gp = ghost["providers"]["local"]
    gp["models"] = ["qwen4"]
    gp["model"] = "qwen4"
    gp["model_ctx"] = {"q": {"max_tokens": 1000}, "qw": {"max_tokens": 1000},
                       "qwe": {"max_tokens": 1000}, "qwen4": {"max_tokens": 32768}}
    gp["model_steps"] = {"qw": 3, "qwen4": 9}
    config.sanitize(ghost)
    gp = ghost["providers"]["local"]
    check("半截名字被清掉", list(gp["model_ctx"]) == ["qwen4"], str(gp["model_ctx"]))
    check("真模型名的步数留着", gp["model_steps"].get("qwen4") == 9, str(gp["model_steps"]))
    check("半截名字的步数也清掉", "qw" not in gp["model_steps"])

    real = json.loads(json.dumps(good))
    rp = real["providers"]["local"]
    rp["models"] = ["gpt-4o", "gpt-4o-mini"]
    rp["model"] = "gpt-4o-mini"
    rp["model_ctx"] = {"gpt-4o": {"max_tokens": 1}, "gpt-4o-mini": {"max_tokens": 2}}
    config.sanitize(real)
    rp = real["providers"]["local"]
    check("清单里的前缀模型不被误删（gpt-4o 是真模型）",
          set(rp["model_ctx"]) == {"gpt-4o", "gpt-4o-mini"}, str(rp["model_ctx"]))

    print("— save()：原子写 + 先自检 —")
    config.CONFIG_WARNINGS.clear()
    body = {"provider": "local",
            "providers": {"local": {"base_url": "http://x/v1", "model": "m",
                                    "models": ["m"], "api_key": "sk-a"}},
            "access": "godmode"}
    config.save(body)
    txt = config.CONFIG_FILE.read_text(encoding="utf-8")
    check("盘上是完整 JSON", isinstance(json.loads(txt), dict))
    check("没有留下 .tmp", not (tmp / "config.json.tmp").exists(),
          str([x.name for x in tmp.iterdir()]))
    check("自检问题进了 CONFIG_WARNINGS",
          any("godmode" in w for w in config.CONFIG_WARNINGS), str(config.CONFIG_WARNINGS))
    check("写盘没被自检拦住（照写，只是记账）", "local" in json.loads(txt)["providers"])

    print("— 原子写：临时文件写了但没人 replace 时，主文件不受影响 —")
    before = config.CONFIG_FILE.read_text(encoding="utf-8")
    (tmp / "config.json.tmp").write_text("{半个文件", encoding="utf-8")
    check("主文件仍是完整旧版", config.CONFIG_FILE.read_text(encoding="utf-8") == before)
    (tmp / "config.json.tmp").unlink()

    print("— load()：三层合并 + 清理过的模型清单 —")
    # 先把盘上那份改成「不含 max_steps」的一版：save() 会顺手夹一个默认值进去，
    # 留着它就盖住了下面 defaults.json 想验的 9。
    config.CONFIG_FILE.write_text(json.dumps(
        {"provider": "local", "access": "godmode",
         "providers": {"local": {"base_url": "http://x/v1", "model": "m",
                                 "models": ["m"], "api_key": "sk-a"}}},
        ensure_ascii=False), encoding="utf-8")
    defaults = tmp / "defaults.json"
    defaults.write_text(json.dumps({"access": "read", "max_steps": 9,
                                    "providers": {"local": {"label": "出厂"}}}),
                        encoding="utf-8")
    old_defaults = config.DEFAULTS_FILE
    config.DEFAULTS_FILE = defaults
    try:
        cfg = config.load()
        check("defaults.json 覆盖内置默认", cfg.get("max_steps") == 9, str(cfg.get("max_steps")))
        check("默认档位被 config.json 盖住", cfg.get("access") == "godmode",
              str(cfg.get("access")))
        check("providers 按名字合并（label 不丢）",
              cfg["providers"]["local"].get("label") in ("出厂", "本地 llama.cpp"),
              str(cfg["providers"]["local"].get("label")))
        check("load 出来的模型清单是干净的",
              cfg["providers"]["local"]["models"] == ["m"],
              str(cfg["providers"]["local"]["models"]))
    finally:
        config.DEFAULTS_FILE = old_defaults

    # ---- 模型根里的 ${ROOT}（S7m-2c-13h）----
    # 壳搬到别的盘，这一行不该要人回去改：写占位，认的是「壳现在装在哪」。
    print()
    print("— 模型根：${ROOT} 占位跟着壳走，不写死盘符 —")
    config.DEFAULTS_FILE = ROOT / "config" / "defaults.json"      # 用真的默认文件，不造假
    config.CONFIG_FILE.write_text(json.dumps({
        "models_dir": r"D:\AI-Models",
        "model_roots": ["${ROOT}/models"],
    }, ensure_ascii=False), encoding="utf-8")
    c = config.load()
    check("${ROOT} 展开成壳自己的位置",
          str(config.ROOT / "models") in c["model_roots"], str(c["model_roots"]))
    check("models_dir 仍是第一根", c["model_roots"][0] == c["models_dir"], str(c["model_roots"]))
    check("壳内正式仓排在老盘后面（不抢第一根）",
          c["model_roots"].index(str(config.ROOT / "models")) > 0, str(c["model_roots"]))

    config.CONFIG_FILE.write_text(json.dumps({
        "models_dir": str(config.ROOT / "models"),
        "model_roots": ["${ROOT}/models"],
    }, ensure_ascii=False), encoding="utf-8")
    c = config.load()
    check("和 models_dir 撞上就不重复列",
          c["model_roots"] == [str(config.ROOT / "models")], str(c["model_roots"]))

    ok = sum(1 for c in checks if c)
    print(f"\n配置分层与自检 {ok}/{len(checks)}: " + ("通过" if ok == len(checks) else "有失败"))
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
