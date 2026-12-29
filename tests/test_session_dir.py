"""会话即目录（S7e / D07）：目录落盘、追加式、retry 标记、旧档迁移、覆盖表。

验六件事：
    1. 落盘长成目录：state.json + transcript.jsonl，元数据与消息分家；
    2. **追加式**：再存一次只多一行，旧行一个字节不动（P1-2 的根因就在这）；
    3. 重试/编辑/清空走 retry 标记：历史行留着，视图按 `valid_line` 与 `keep` 重建；
    4. 删会话 = 删目录（含 overrides / artifacts）；列出与检索对新旧两代档都认；
    5. 旧格式 `data/sessions/<sid>.json` 一读就迁成目录，旧文件挪进 var/archive；
    6. overrides.json 读写与空值清理。

用独立 data 目录，不碰真实会话。
"""
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config, store
from core.session import Session  # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def lines_of(sid):
    return store._read_lines(store.dir_of(sid) / store.TRANSCRIPT)


def main():
    tmp = ROOT / "data" / "test-session-dir"
    shutil.rmtree(tmp, ignore_errors=True)
    config.DATA_DIR = tmp
    # 迁移档的冷备落在 var/archive 下：这轮也指到临时目录，别把真备份搅了
    archive = tmp / "archive-sessions-legacy"
    shutil.rmtree(archive, ignore_errors=True)
    real_archive = store.archive_dir
    store.archive_dir = lambda: (archive.mkdir(parents=True, exist_ok=True) or archive)

    print("1. 落盘长成目录")
    s = Session()
    s.add_user("把 D:\\agent-work 里的 png 批量转 webp")
    s.add_assistant("转完了，一共 12 张。")
    p = store.save(s)
    check("存成一个目录", p.is_dir(), str(p.name))
    check("state.json 在", (p / store.STATE).is_file())
    check("transcript.jsonl 在", (p / store.TRANSCRIPT).is_file())
    st = json.loads((p / store.STATE).read_text(encoding="utf-8"))
    check("state 里没有消息正文", "messages" not in st, str(sorted(st))[:120])
    check("state 记了格式与条数", st.get("format") == store.FORMAT and st.get("count") == 2,
          f"format={st.get('format')} count={st.get('count')}")
    check("state 有有效末行指针", st.get("valid_line") == 2, str(st.get("valid_line")))
    check("transcript 两条 msg", len(lines_of(s.id)) == 2 and
          all(l.get("type") == "msg" for l in lines_of(s.id)))
    back = store.load(s.id)
    check("读回来消息一致", back.messages == s.messages, f"{len(back.messages)} 条")

    print("2. 追加式：再存只多一行")
    before_txt = (p / store.TRANSCRIPT).read_text(encoding="utf-8")
    s.add_user("顺便把体积压到 200KB 以下")
    store.save(s)
    after_txt = (p / store.TRANSCRIPT).read_text(encoding="utf-8")
    check("旧行一字未动", after_txt.startswith(before_txt))
    check("只多了一条", len(lines_of(s.id)) == 3, str(len(lines_of(s.id))))
    check("读完仍是三条", len(store.load(s.id).messages) == 3)

    print("3. 重试 / 编辑 / 清空都走 retry 标记")
    s2 = Session()
    for i in range(4):
        s2.add_user(f"第{i}问")
        s2.add_assistant(f"第{i}答")
    store.save(s2)
    n_before = len(lines_of(s2.id))
    del s2.messages[-2:]                      # 模拟「从上一轮重试」
    store.save(s2)
    ln = lines_of(s2.id)
    check("追加了一条 retry", any(l.get("type") == "retry" for l in ln), f"{n_before}→{len(ln)}")
    check("旧消息行没被物理删", len([l for l in ln if l.get("type") == "msg"]) == 8,
          str(len(ln)))
    check("视图按标记截断", len(store.load(s2.id).messages) == 6)
    s2.messages[-1]["content"] = "第2答（改过）"   # 模拟编辑上一轮
    store.save(s2)
    check("编辑后视图跟着改", store.load(s2.id).messages[-1]["content"] == "第2答（改过）")
    check("编辑也只追加不重写", len(lines_of(s2.id)) >= 9)
    s2.clear()
    store.save(s2)
    check("清空后视图为空", store.load(s2.id).messages == [])
    check("清空后历史行仍在（审计轨迹）", len([l for l in lines_of(s2.id) if l.get("type") == "msg"]) == 9)

    print("4. 删会话 = 删目录；列表与检索照样准")
    met = [m for m in store.list_meta() if m["id"] == s.id]
    check("列表里有这条", len(met) == 1, str(met[:1]))
    check("列表项带摘要", bool(met and met[0].get("gist")), str(met[:1])[:120])
    check("检索命中正文", any(r["id"] == s.id for r in store.search("webp")))
    store.set_overrides(s.id, {"model": "local"})
    check("覆盖表写进会话目录", (p / store.OVERRIDES).is_file())
    check("覆盖表读得回来", store.get_overrides(s.id).get("model") == "local")
    store.drop_overrides(s.id)
    check("覆盖表可清掉", store.get_overrides(s.id) == {})
    store.artifacts_dir(s.id, create=True).joinpath("图.png").write_bytes(b"x")
    store.delete(s.id)
    check("目录整个没了", not store.path_of(s.id).exists())
    check("删完不在列表里", s.id not in [m["id"] for m in store.list_meta()])

    print("5. 旧格式档案：一读就迁，旧文件进冷备")
    legacy_sid = "20200101-000000-aaaa"
    d = store._dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{legacy_sid}.json").write_text(json.dumps({
        "id": legacy_sid, "title": "老会话", "created": 1.0, "updated": 2.0, "gist": "",
        "usage": {"prompt": 0, "completion": 0, "total": 0}, "ctx_ratio": 1.0,
        "mode": "chat", "abilities": ["web"], "persona": "engineer",
        "messages": [{"role": "user", "content": "老格式里的一句话"},
                     {"role": "assistant", "content": "老格式里的回答"}],
    }, ensure_ascii=False), encoding="utf-8")
    old = store.load(legacy_sid)
    check("旧档读得出来", old.messages[-1]["content"] == "老格式里的回答", str(old.messages[-1]))
    check("旧档转成目录了", (store.dir_of(legacy_sid) / store.TRANSCRIPT).is_file())
    check("旧文件挪进冷备", not store.legacy_path_of(legacy_sid).exists() and
          (archive / f"{legacy_sid}.json").is_file())
    check("元数据没丢", old.persona == "engineer" and old.abilities == ["web"], f"{old.persona}")
    check("迁完再存一次不会重迁", store.migrate_legacy(legacy_sid) is False)

    print("6. 坏档不连累整场")
    bad_sid = "20200101-000000-badb"
    (d / f"{bad_sid}.json").write_text("{不是 JSON", encoding="utf-8")
    try:
        store.load(bad_sid)
        check("坏旧档抛中文 ValueError", False, "没抛")
    except store.SessionGone:
        check("坏旧档抛中文 ValueError", False, "抛成了 SessionGone（当成不存在）")
    except ValueError as e:
        check("坏旧档抛中文 ValueError", "坏了" in str(e), str(e))
    check("坏档不挡别人", store.load(s2.id).messages == [])

    print("7. 上一代进程残渣：旧档又写回来了")
    # R3：目录档建好之后，跑着旧代码的进程还会再写一遍单文件档（而且可能更新）
    (d / f"{legacy_sid}.json").write_text(json.dumps({
        "id": legacy_sid, "title": "老会话（残渣版）", "updated": 9.0,
        "messages": [{"role": "user", "content": "残渣里多出来的一问"},
                     {"role": "assistant", "content": "残渣里多出来的一答"}],
    }, ensure_ascii=False), encoding="utf-8")
    ids = [m["id"] for m in store.list_meta()]
    check("列表不会出现同名两条", ids.count(legacy_sid) == 1, str(ids))
    check("残渣不静默覆盖目录档", len(store.load(legacy_sid).messages) == 2,
          str(len(store.load(legacy_sid).messages)))
    check("要收得显式 --force", store.migrate_legacy(legacy_sid) is False)
    check("force 重建成功", store.migrate_legacy(legacy_sid, force=True) is True)
    got = store.load(legacy_sid)
    check("force 之后按旧档内容重建", len(got.messages) == 2 and
          got.messages[-1]["content"] == "残渣里多出来的一答", str(got.messages[-1]))
    check("旧目录进冷备留档", any(p.name.startswith(legacy_sid + ".dir-") for p in archive.iterdir()))

    store.archive_dir = real_archive
    ok = all(checks)
    print(f"\n会话即目录测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
