"""附件回收测试：谁被引用、谁没人认领、删的时候守住底线。

这一刀最容易出的事故是**把还在用的图删了**，所以断言的重点全在「不该删的没删」：
  · 会话里存的是裸 id（不是 att://），按前缀扫会把活图判死
  · 图刚存下、会话还没落盘，那一刻它看起来就是没人引用
  · 别的目录（记忆、流程）里提到过也算引用
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import attach  # noqa: E402

PASS = FAIL = 0


def chk(name, ok, extra=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f" FAIL {name}  {extra}")


def touch(p: Path, size: int = 2048, age_h: float = 48) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\x89PNG" + b"x" * size)
    t = time.time() - age_h * 3600
    os.utime(p, (t, t))
    return p


tmp = Path(tempfile.mkdtemp(prefix="attgc-"))
data = tmp / "data"
atts = data / "attachments"
sess = data / "sessions"

LIVE = "0123456789abcdef"       # 会话里正在用（裸 id）
LIV2 = "fedcba9876543210"       # 只在记忆 md 里被提到
DEAD = "aaaaaaaaaaaaaaaa"       # 没人提
FRESH = "bbbbbbbbbbbbbbbb"      # 没人提，但刚存（24 小时内）

touch(atts / f"{LIVE}.png")
touch(atts / f"{LIV2}.png")
touch(atts / f"{DEAD}.png")
touch(atts / f"{FRESH}.png", age_h=0)
(sess).mkdir(parents=True, exist_ok=True)
(sess / "s1.json").write_text(json.dumps({
    "messages": [{"role": "user", "content": "", "images": [LIVE]},
                 {"role": "user", "content": "看这个 att://" + LIVE}],
}), encoding="utf-8")
(data / "memory.md").write_text(f"上次那张图的 id 是 {LIV2}\n", encoding="utf-8")

print("— 谁算「有人引用」—")
ids = attach.referenced(data)
chk("裸 id（会话 images 数组）算引用", LIVE in ids, sorted(ids))
chk("att:// 前缀算引用", LIVE in ids)
chk("记忆 md 里提到的也算引用", LIV2 in ids)
chk("没人提的不算", DEAD not in ids)
chk("扫不到目录时不炸", attach.referenced(tmp / "nowhere") == set())

print("— 盘点 —")
info = attach.inventory(root_dir=atts, scan_root=data)
chk("总数 4 张", info["total"] == 4, info["total"])
chk("只把 DEAD 判成孤儿（FRESH 太新不算）", info["orphans"] == 1,
    [p.name for p in info["files"]])
chk("孤儿字节数对得上", info["orphan_bytes"] == (atts / f"{DEAD}.png").stat().st_size)
chk("总数按全部算", info["total_bytes"] > info["orphan_bytes"])
chk("宽限期里的单独记一笔（FRESH）", info["young"] == 1, info.get("young"))
chk("宽限期字节数对得上", info["young_bytes"] == (atts / f"{FRESH}.png").stat().st_size)
chk("「在用」和「太新」分开算", info["orphans"] + info["young"] == 2,
    (info["orphans"], info["young"]))

print("— 只算不删是默认 —")
got = attach.sweep(root_dir=atts, scan_root=data)
chk("dry_run 默认不删", got["removed"] == 0 and (atts / f"{DEAD}.png").exists())
chk("dry_run 也报数", got["orphans"] == 1)

print("— 真删 —")
got = attach.sweep(root_dir=atts, scan_root=data, dry_run=False)
chk("删掉 1 张", got["removed"] == 1, got["removed"])
chk("孤儿没了", not (atts / f"{DEAD}.png").exists())
chk("在用的还在（裸 id）", (atts / f"{LIVE}.png").exists())
chk("在用的还在（记忆里提到的）", (atts / f"{LIV2}.png").exists())
chk("新图没动", (atts / f"{FRESH}.png").exists())

print("— 宽进严出：认不出的 id 一律留着 —")
odd = "cccccccccccccccccccc"          # 20 位，不是合法 id，但会出现前缀重合
touch(atts / f"{odd}.png")
ids2 = attach.referenced(data)
chk("20 位串不算 16 位 id 的引用", "cccccccccccccccc" not in ids2)
chk("怪异文件名不会把程序弄崩", isinstance(attach.inventory(root_dir=atts, scan_root=data), dict))

print("— 大会话文件里的引用也得算（2027-01-02 修）—")
# 以前超过 8MB 的文本整篇跳过，里面引用的图会被判成孤儿、过宽限期就被删
BIG = "dddddddddddddddd"
touch(atts / f"{BIG}.png")
big_sess = sess / "big.jsonl"
with open(big_sess, "w", encoding="utf-8") as f:
    f.write(json.dumps({"images": [BIG]}) + "\n")
    f.write("x" * (9 * 1024 * 1024))
    f.write("\n" + json.dumps({"images": ["eeeeeeeeeeeeeeee"]}))     # 也在末尾，跨块
chk("大会话文件真的超过 8MB", big_sess.stat().st_size > 8 * 1024 * 1024)
ids3 = attach.referenced(data)
chk("大文件开头的 id 算引用", BIG in ids3, sorted(ids3))
chk("大文件末尾的 id 也算引用", "eeeeeeeeeeeeeeee" in ids3)
info3 = attach.inventory(root_dir=atts, scan_root=data)
chk("大会话里引用的图不算孤儿", (atts / f"{BIG}.png") not in info3["files"])
got3 = attach.sweep(root_dir=atts, scan_root=data, dry_run=False)
chk("真删之后那张还在", (atts / f"{BIG}.png").exists(), f"删了 {got3['removed']} 张")
big_sess.unlink()

print("— 界面 —")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication([])

import ui.views.storage as st  # noqa: E402

fake = {"total": 4, "total_bytes": 8192, "orphans": 2,
        "orphan_bytes": 4096, "files": []}
fake_prof = {"exists": True, "total_bytes": 600 * 1024 * 1024,
             "clear_bytes": 220 * 1024 * 1024, "clear_dirs": 9,
             "keep_bytes": 380 * 1024 * 1024,
             "keeps": [("ProvenanceData", 176 * 1024 * 1024)],
             "state": ["Local State", "Login Data"]}
with mock.patch.object(st.config, "data_dir", return_value=tmp), \
        mock.patch.object(st.store, "list_meta", return_value=[{}] * 3), \
        mock.patch.object(st.attach, "inventory", side_effect=lambda *a, **k: dict(fake)), \
        mock.patch.object(st.profile, "stats",
                          side_effect=lambda *a, **k: dict(fake_prof)):
    panel = st.StoragePanel()
    chk("切到这一页之前不算（不预扫）", panel._loaded is False)
    panel.show()
    chk("露脸才开算", panel._loaded is True)
    panel.refresh_now()
    chk("位置那行写出来了", "数据都在这里" in panel.where.text())
    # S7o-6：句子换成了「大数字 + 一句说明」，数字在 num、说明在 cap
    chk("附件那颗 KPI 报字节", panel.k_attach.num.text() == "8 KB", panel.k_attach.num.text())
    chk("附件那颗 KPI 带张数与会话数",
        "4 张附件" in panel.k_attach.cap.text() and "会话 3 个" in panel.k_attach.cap.text(),
        panel.k_attach.cap.text())
    chk("能清那颗 KPI 报字节", panel.k_orphan.num.text() == "4 KB", panel.k_orphan.num.text())
    chk("能清那颗 KPI 报张数", "2 张" in panel.k_orphan.cap.text(), panel.k_orphan.cap.text())
    chk("孤儿行报了张数", "2 张" in panel.dead.text(), panel.dead.text())
    chk("有孤儿时按钮可点", panel.clean.isEnabled())
    chk("清附件那颗是 danger 不是 ghost",
        panel.clean.property("kitVariant") == "danger", panel.clean.property("kitVariant"))
    chk("档案那块报了总量", "600.0 MB" in panel.k_prof.num.text(), panel.k_prof.num.text())
    chk("能清的报了数", "220.0 MB" in panel.k_pclear.num.text(), panel.k_pclear.num.text())
    chk("能清的报了处数", "9 处" in panel.k_pclear.cap.text(), panel.k_pclear.cap.text())
    chk("不敢动的点了名", "ProvenanceData" in panel.pkeep.text(), panel.pkeep.text())
    chk("登录态写了还在", "Login Data" in panel.pstate.text(), panel.pstate.text())

    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.No):
        panel._clean()
    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
            mock.patch.object(st.attach, "sweep",
                              return_value={"removed": 2, "orphan_bytes": 4096}):
        panel._clean()
    chk("删完给一句交代", "清掉 2 张" in panel.verdict.text(), panel.verdict.text())

    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
            mock.patch.object(st.profile, "clear",
                              return_value={"freed": 220 * 1024 * 1024,
                                            "state": ["Login Data"]}):
        panel._clean_profile()
    chk("清缓存后报释放量", "220.0 MB" in panel.pverdict.text(), panel.pverdict.text())
    chk("清完也报一句登录态还在", "登录态还在" in panel.pverdict.text(), panel.pverdict.text())

fake0 = dict(fake, orphans=0, orphan_bytes=0)
prof0 = dict(fake_prof, clear_bytes=0, clear_dirs=0)
with mock.patch.object(st.config, "data_dir", return_value=tmp), \
        mock.patch.object(st.store, "list_meta", return_value=[]), \
        mock.patch.object(st.attach, "inventory", side_effect=lambda *a, **k: dict(fake0)), \
        mock.patch.object(st.profile, "stats",
                          side_effect=lambda *a, **k: dict(prof0)):
    panel0 = st.StoragePanel()
    panel0.refresh_now()
    chk("没东西可清时按钮灰掉", not panel0.clean.isEnabled())
    chk("没东西可清时说清楚", "没有可以清的" in panel0.dead.text(), panel0.dead.text())
    chk("缓存空时那颗按钮也灰掉", not panel0.pclean.isEnabled())

# 宽限期里那批：没孤儿，但也不许说成「都在用」
fake_y = {"total": 5, "total_bytes": 10240, "orphans": 0, "orphan_bytes": 0,
          "young": 3, "young_bytes": 6144, "files": []}
with mock.patch.object(st.config, "data_dir", return_value=tmp), \
        mock.patch.object(st.store, "list_meta", return_value=[]), \
        mock.patch.object(st.attach, "inventory", side_effect=lambda *a, **k: dict(fake_y)), \
        mock.patch.object(st.profile, "stats",
                          side_effect=lambda *a, **k: dict(prof0)):
    panel_y = st.StoragePanel()
    panel_y.refresh_now()
    txt = panel_y.dead.text()
    chk("宽限期里不说「都在用」", "都在用" not in txt, txt)
    chk("宽限期里点明「最近 24 小时」", "24 小时" in txt, txt)
    chk("宽限期里报了张数", "3 张" in txt, txt)
    chk("宽限期里按钮也是灰的", not panel_y.clean.isEnabled())

print("— 设置页存储页（S7m-2c-13l 起「浏览器」插在它前面，存储退到第五页）—")
from core.infra import config as cfg_mod
from ui.dialogs.settings import SettingsDialog  # noqa: E402

sd = SettingsDialog({"providers": {}, "provider": "local"})
chk("页签数对得上", sd.tabs.count() == 7, sd.tabs.count())
chk("存储页在最后一个", sd.tabs.tabText(4) == "存储", sd.tabs.tabText(4))
chk("第 6 页是「体检」（#57），第 7 页才是「更新」（#54 自动更新）",
    sd.tabs.tabText(5) == "体检" and sd.tabs.tabText(6) == "更新",
    f"{sd.tabs.tabText(5)}/{sd.tabs.tabText(6)}")
# S8-7 起这一页跟「模型」页一个口径：整页可滚（多了「重置」一块，600 高放不下）。
# 所以「是不是存储面板」要看滚动区**里面**那层，不能直接比 tab 页本身。
from PySide6.QtWidgets import QScrollArea  # noqa: E402
_last = sd.tabs.widget(4)
_inner = _last.widget() if isinstance(_last, QScrollArea) else _last
chk("最后一页就是存储面板", _inner is sd.storage_page)
chk("存储页套在滚动区里（内容比窗口长）", isinstance(_last, QScrollArea))
sd.close()

import shutil  # noqa: E402
shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{PASS} 通过 / {FAIL} 失败")
sys.exit(1 if FAIL else 0)
