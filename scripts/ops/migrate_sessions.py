r"""S7e 数据迁移器：把旧格式会话（`data/sessions/<sid>.json`）转成会话目录。

**默认只打印计划，不动任何东西；加 `--apply` 才真做。**

为什么单独一个脚本：方案 §9 把「旧档读不了」列成中/中风险，处置办法写的是
「迁移器做旧→新转换，旧文件移 `var/archive/` 留 30 天」。懒迁移（第一次被读到
就转）已经能兜住日常，但总有些会话很久没人点开——用户要的「100% 可读」
得靠这个脚本一次全转完，并且给出一份「转了几条 / 跳过几条 / 冷备在哪」的回执。

口径：
    · 每条旧档 → `data/sessions/<sid>/`（state.json + transcript.jsonl + overrides.json）
    · 旧文件挪进 `var/archive/sessions-legacy/`（不删，留 30 天）
    · 已经是目录的一律跳过（不覆盖新档）；坏 JSON 单独报出来，不挡别人
    · 转完顺手自检：每条目录都能 `store.load` 且消息条数与旧档一致

跑法：

    .\venv\Scripts\python.exe -X utf8 scripts/ops/migrate_sessions.py            # 干跑
    .\venv\Scripts\python.exe -X utf8 scripts/ops/migrate_sessions.py --apply    # 真做

回滚：把 `var/archive/sessions-legacy/` 里的 json 拷回 `data/sessions/`，删掉同名目录即可。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from core.infra import config, store  # noqa: E402


def plan() -> list:
    """[{"sid","legacy","target","msgs","state"}] 与 [坏档]。"""
    rows, bad = [], []
    d = store._dir()
    for lp in sorted(d.glob("*.json")):
        sid = store.safe_id(lp.stem)
        if not sid:
            bad.append((lp.name, "文件名不像会话号"))
            continue
        try:
            raw = json.loads(lp.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            bad.append((lp.name, f"读不出来：{e}"))
            continue
        rows.append({
            "sid": sid,
            "legacy": lp,
            "target": store.dir_of(sid),
            "msgs": len(raw.get("messages") or []),
            "done": (store.dir_of(sid) / store.STATE).is_file(),
            "newer": (raw.get("updated") or 0) > (store._read_state(store.dir_of(sid)).get("updated") or 0),
        })
    return rows, bad


def main() -> int:
    ap = argparse.ArgumentParser(description="旧会话 JSON → 会话目录（默认干跑）")
    ap.add_argument("--apply", action="store_true", help="真做；不加只打印计划")
    ap.add_argument("--no-archive", action="store_true", help="旧文件原地留着（不推荐）")
    ap.add_argument("--force", action="store_true",
                    help="目录已存在也照旧档重建（先把旧目录挪进冷备）——专治旧进程残渣")
    a = ap.parse_args()

    rows, bad = plan()
    todo = [r for r in rows if not r["done"] or a.force]
    stale = [r for r in rows if r["done"]]
    print(f"会话库：{config.data_dir('sessions')}")
    print(f"旧格式 {len(rows)} 条（已迁移 {len(stale)} 条），待转 {len(todo)} 条")
    for r in todo:
        mark = "（目录已存在·重建）" if r["done"] else ""
        print(f"  · {r['sid']}  {r['msgs']} 条消息{mark} → {r['target'].name}/")
    for r in stale:
        if a.force:
            continue
        hint = "旧档比目录新（上一代进程残渣），要收就加 --force" if r["newer"] else "目录档更新，旧档可弃"
        print(f"  ~ {r['sid']}  {hint}")
    for name, why in bad:
        print(f"  ! {name}  跳过：{why}")
    if not todo:
        print("没有要转的，收工。")
        return 0
    if not a.apply:
        print("\n（干跑）要真做加 --apply")
        return 0

    done, fail = [], []
    for r in todo:
        try:
            ok = store.migrate_legacy(r["sid"], archive=not a.no_archive, force=a.force)
        except Exception as e:                       # noqa: BLE001
            fail.append((r["sid"], str(e)))
            continue
        if not ok:
            fail.append((r["sid"], "migrate_legacy 返回 False"))
            continue
        # 自检：转完能不能读、条数对不对
        try:
            got = store.load(r["sid"])
        except Exception as e:                       # noqa: BLE001
            fail.append((r["sid"], f"转完读不出来：{e}"))
            continue
        if len(got.messages) != r["msgs"]:
            fail.append((r["sid"], f"条数不对：{len(got.messages)} ≠ {r['msgs']}"))
            continue
        done.append(r["sid"])

    print(f"\n转成 {len(done)} 条" + (f"，失败 {len(fail)} 条" if fail else "，无失败"))
    for sid, why in fail:
        print(f"  ! {sid}  {why}")
    if done and not a.no_archive:
        print(f"旧文件冷备在：{store.archive_dir()}")
    print("回执：" + json.dumps({"done": len(done), "fail": len(fail)}, ensure_ascii=False))
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
