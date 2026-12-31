"""手机端那三颗胶囊：思考 / 角色 / 模型（S9-7d）。

钉三件事，都是「桌面改了、手机没跟上」最容易长出来的错：

1. **档位集合不许手机自己猜。** 认 `reasoning_effort` 的模型才有低/中/高，只认开关的
   只有 关闭/自动/开。这份集合由 `core/think.py` 给、经 `/api/state.think_items` 下发，
   手机只是照着画——测试里就钉「三档模型给三项、五档模型给五项」。
2. **档位按服务商各记一份。** 在 A 上选了高、切到 B 不该还是高。这条桌面侧已经有
   `test_think_tiers` 拦，手机这条只验「换成胶囊这条路径之后仍然是这个账」。
3. **四颗口子都得真打通。** /api/thinking、/api/persona、/api/switch-model、
   /api/switch-provider——少一个就是点了没反应。

不真跑一轮对话、不真起模型：这三颗改的都是「下一句」的口径。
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

from core import abilities, attach, personas, think, tools  # noqa: E402
from core.infra import config                            # noqa: E402
from core.phone import PhoneServer, RemoteAgent          # noqa: E402
from core.phone.static import V2, v2_page                # noqa: E402

PASS = FAIL = 0
PORT = 8799
checks = []


def ok(cond, what, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok  {what}")
    else:
        FAIL += 1
        print(f"  FAIL {what}" + (f"  [{detail}]" if detail else ""))


def read(rel: str) -> str:
    return (V2 / rel).read_text(encoding="utf-8")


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


# ── 1. 页面形状 ────────────────────────────────────────────
print("1. 页面：三颗胶囊、一个抽屉，值都由状态下发")
page = v2_page()
app_js = read("js/app.js")
css = read("css/app.css")

for cid in ("chips", "chipThink", "chipThinkV", "chipRole", "chipRoleV",
            "chipModel", "chipModelV", "chipAbility", "chipAbilityV"):
    ok(f'id="{cid}"' in page, f"页面有 {cid}")
for cid in ("sheet", "sheetMask", "sheetTitle", "sheetNote", "sheetList",
            "sheetCancel"):
    ok(f'id="{cid}"' in page, f"页面有抽屉零件 {cid}")

ok('"/api/thinking"' in app_js, "app.js 打 /api/thinking")
ok('"/api/persona"' in app_js, "app.js 打 /api/persona")
ok('"/api/switch-model"' in app_js, "app.js 打 /api/switch-model")
ok('"/api/switch-provider"' in app_js, "app.js 打 /api/switch-provider")

ok("function paintChips" in app_js, "胶囊的值由 paintChips 一处画")
ok("paintChips(s)" in app_js, "状态一到就重画胶囊（不多打一趟）")
ok("function openSheet" in app_js and "function closeSheet" in app_js,
   "抽屉有开有关")
ok("function bindChips" in app_js and "bindChips()" in app_js, "三颗胶囊接上事件")
ok("function tierShown" in app_js, "档位显示收成一个函数（三档模型上把低中高照实说成开）")
ok("st.think_items" in app_js, "档位清单吃后端下发的 think_items，不在页面里写死")
ok("st.effort" in app_js, "三档还是五档看 effort 能力位")
ok("chipCache.personas" in app_js, "角色清单吃 /api/state.personas")

# 能力那颗：清单跟桌面共用 core/abilities.py 那一份，手机不另抄表；
# 抽屉是多选（点一项不关），预留位灰着点不动
ok('"/api/abilities"' in app_js, "app.js 打 /api/abilities")
ok("function paintAbility" in app_js and "paintAbility()" in app_js,
   "能力那颗的值单独一处画（跟 paintChips 一起刷）")
ok("function toggleAbility" in app_js, "抽屉里点一下就走 toggleAbility")
ok("chipCache.abilities" in app_js, "能力清单吃 /api/state.abilities")
ok("sticky" in app_js, "抽屉支持多选模式（点一项不关）")
ok("b.disabled = true" in app_js, "预留位在抽屉里点不动")
ok("items" in app_js and "x.more" in app_js, "常用 / 不常用分组照 more 字段分")
ok(".sheet-item:disabled" in css, "app.css 给预留位一条灰掉的样式")

for cls in (".chips", ".chip", ".chip-k", ".chip-v", ".chip.off", ".sheet",
            ".sheet-mask", ".sheet-body", ".sheet-t", ".sheet-s", ".sheet-list",
            ".sheet-sec", ".sheet-item", ".sheet-item.on", ".si-t", ".si-s",
            ".sheet-cancel"):
    ok(cls in css, f"app.css 有 {cls}")

# 抽屉要放在 .app 里：键盘弹起时 .app 缩成「看得见的那一块」，抽屉才会跟着缩
ok(page.index('id="sheet"') < page.index('class="toast"'),
   "抽屉在 .app 之内、toast 之外（键盘弹起时不被压住）")

ok("var(--c-cover-bg)" in css, "抽屉遮罩用 token，不手写颜色")


# ── 2. 后端：给几档、按谁记 ────────────────────────────────
print("2. 后端：能力位决定档数，档位按服务商各记")
work = ROOT / "data" / "phone-chips-test"
shutil.rmtree(work, ignore_errors=True)
work.mkdir(parents=True)

cfg = config.load()
config.DATA_DIR = work
cfg["work_dir"] = str(work)
cfg["access"] = "full"
cfg["ui"] = {"think": {}}
cfg["phone"] = {"enabled": True, "host": "127.0.0.1", "port": PORT,
                "token": "chips-token"}
attach.DIR = work / "attachments"
tools.configure(cfg)
tools.load_all()
config.save = lambda _cfg: None      # 打桩：别写真实 config.json

remote = RemoteAgent(cfg)
cur = remote.current()
ok("effort" in cur, "current() 带 effort", str(sorted(cur))[:80])
ok(isinstance(cur.get("think_items"), list), "current() 带 think_items",
   str(type(cur.get("think_items"))))

# 选一个只认开关的服务商（local 那档没标 effort）
prov = cfg.get("provider")
name = str(prov)
model = str((cfg.get("providers") or {}).get(name, {}).get("model") or "")
config.set_model_caps(cfg, name, model, {"effort": False})
three = remote.current()
ok([i["key"] for i in three["think_items"]] == ["off", "auto", think.ONOFF_TIER],
   "不认 effort 的模型给三档",
   str([i["key"] for i in three["think_items"]]))
ok(all(i.get("label") for i in three["think_items"]), "三档带中文名",
   str(three["think_items"]))

config.set_model_caps(cfg, name, model, {"effort": True})
five = remote.current()
ok([i["key"] for i in five["think_items"]] == [k for k, _ in think.TIERS],
   "认 effort 的模型给五档", str([i["key"] for i in five["think_items"]]))
ok(len(five["think_items"]) == len(think.TIERS), "五档的档数就是 think.TIERS 的长度",
   str(len(five["think_items"])))

# 按服务商各记一份
remote.set_thinking("high")
ok(remote.current()["think"] == "high", "本档记成高", remote.current()["think"])
second = next((n for n in (cfg.get("providers") or {}) if n != name), "")
if second:
    remote.switch_provider(second)
    ok(remote.current()["think"] != "high", "换一家不跟着高的走",
       remote.current()["think"])
    remote.switch_provider(name)
    ok(remote.current()["think"] == "high", "换回来高还在",
       remote.current()["think"])


# ── 3. HTTP：四个口子 ──────────────────────────────────────
print("3. HTTP：四个口子都通")
ps = PhoneServer(cfg)
ps.remote = remote
ps.start()
base = f"http://127.0.0.1:{PORT}"
token = ps.token
try:
    state = json.loads(_get(base, "/api/state", token).read().decode("utf-8"))
    st = state.get("settings") or {}
    ok(isinstance(st.get("think_items"), list), "/api/state 带 think_items",
       str(list(st))[:100])
    ok("effort" in st, "/api/state 带 effort", str(st.get("effort")))

    ok(all(set(g) == {"key", "name", "hint"} for g in (state.get("personas") or [])),
       "角色候选只给 key/名字/一句话",
       str((state.get("personas") or [{}])[0])[:80])

    st1, j1 = _post(base, "/api/thinking", {"value": "medium"}, token)
    ok(st1 == 200 and j1.get("ok"), "/api/thinking 改得动", str((st1, j1.get("error"))))
    state2 = json.loads(_get(base, "/api/state", token).read().decode("utf-8"))
    ok((state2.get("settings") or {}).get("think") == "medium", "改完 state 里就是中",
       str((state2.get("settings") or {}).get("think")))

    st2, _ = _post(base, "/api/thinking", {"value": "乱写一档"}, token)
    state3 = json.loads(_get(base, "/api/state", token).read().decode("utf-8"))
    ok(st2 == 200 and (state3.get("settings") or {}).get("think") == "auto",
       "乱写的档落自动，不静默成别的",
       str((state3.get("settings") or {}).get("think")))

    st3, j3 = _post(base, "/api/persona", {"key": "office"}, token)
    ok(st3 == 200 and j3.get("name") == personas.name("office"),
       "/api/persona 改得动且回名字", str((st3, j3.get("name"))))

    # 换模型：拿当前服务商清单里的一个真名字
    models = (remote.current().get("models") or [])
    if len(models) >= 2:
        st4, j4 = _post(base, "/api/switch-model", {"model": models[1]}, token)
        ok(st4 == 200 and (remote.current().get("model") == models[1]),
           "/api/switch-model 切到清单里第二个",
           str((st4, remote.current().get("model"))))
        st5, j5 = _post(base, "/api/switch-model", {"model": "不存在的模型"}, token)
        ok(st5 == 400 and not j5.get("ok"), "清单外的模型被拒", str((st5, j5)))
    else:
        ok(False, "服务商清单至少两项（换模型才验得动）", str(models))

    st6, j6 = _post(base, "/api/switch-provider", {"name": "不存在"}, token)
    ok(st6 == 400 and not j6.get("ok"), "没有的服务商被拒", str((st6, j6)))

    # 能力：按开一套 → state 里就是这一套；关掉 → 清掉；预留位与不存在的一律拒
    ab = state.get("abilities") or {}
    ok(isinstance(ab.get("items"), list) and len(ab["items"]) == len(abilities.items()),
       "/api/state 带全九条能力", str(len(ab.get("items") or [])))
    ok(ab.get("on") == [], "起手一套都没开", str(ab.get("on")))
    ok(all(set(it) == {"key", "name", "hint", "ready", "more"} for it in ab["items"]),
       "能力条目只给 key/名字/一句话/接没接/长尾位",
       str((ab.get("items") or [{}])[0]))
    ok(any(it["key"] == "mail" and it["ready"] is False for it in ab["items"]),
       "邮件在清单里但是预留位")

    sa, ja = _post(base, "/api/abilities", {"key": "browser", "on": True}, token)
    ok(sa == 200 and ja.get("ok"), "/api/abilities 按得动", str((sa, ja.get("error"))))
    ok(ja.get("on_list") == ["browser"],
       "回执只带新的开关表（不带九条清单）", str(sorted(ja)))
    ok({"web", "webview", "mcp:browser"} <= abilities.opened(remote._agent.session.abilities),
       "开的那套的三组真下发（工具进表）",
       str(abilities.opened(remote._agent.session.abilities)))

    _post(base, "/api/abilities", {"key": "memory", "on": True}, token)
    state4 = json.loads(_get(base, "/api/state", token).read().decode("utf-8"))
    ok((state4.get("abilities") or {}).get("on") == ["browser", "memory"],
       "两套同时开着，顺序跟定义走",
       str((state4.get("abilities") or {}).get("on")))

    _post(base, "/api/abilities", {"key": "browser", "on": False}, token)
    state5 = json.loads(_get(base, "/api/state", token).read().decode("utf-8"))
    ok((state5.get("abilities") or {}).get("on") == ["memory"],
       "关掉一套就不在表里了", str((state5.get("abilities") or {}).get("on")))

    sm, jm = _post(base, "/api/abilities", {"key": "mail", "on": True}, token)
    ok(sm == 400 and not jm.get("ok"), "预留位按不开（点了也不下发）", str((sm, jm)))
    sx, jx = _post(base, "/api/abilities", {"key": "不存在的", "on": True}, token)
    ok(sx == 400 and not jx.get("ok"), "没有的那套被拒", str((sx, jx)))

    # 新开会话：照上一场那份带过去（S9-7g），不退回裸手
    sn, jn = _post(base, "/api/new-session", {}, token)
    ok(sn == 200 and jn.get("ok"), "/api/new-session 开得动", str((sn, jn)))
    state6 = json.loads(_get(base, "/api/state", token).read().decode("utf-8"))
    ok((state6.get("abilities") or {}).get("on") == ["memory"],
       "新会话继承上一场开着的", str((state6.get("abilities") or {}).get("on")))
    ok(remote._agent.session.abilities == ["memory"],
       "继承下来的也真进了这一场的会话", str(remote._agent.session.abilities))
finally:
    ps.stop()
    config.DATA_DIR = ROOT / "data"

print()
print(f"手机胶囊测试：{PASS} 通过 / {FAIL} 失败")
if FAIL:
    sys.exit(1)
