"""会话写占用测试：同一进程里桌面 / 手机两套 Agent 不许整文件互盖（P1-2）。

验三件事：
    1. store.claim / release / owner_of 的语义（先到先得、只放自己的那把）；
    2. 两个 Agent 持同一条会话时，第二个拿到的是「没占到」，不会静默改写归属；
    3. 手机 RemoteAgent 启动时若桌面正占着最近那条，手机另开一条自己的，
       桌面那条文件一个字节都不动；从列表里显式点开时另存「（手机）」副本。

用独立 data 目录，不碰真实会话。
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.infra import config, store
from core.agent import Agent                       # noqa: E402
from core.phone import RemoteAgent                 # noqa: E402
from core.session import Session                   # noqa: E402

checks = []


def check(name, ok, detail=""):
    checks.append(bool(ok))
    print(("  OK  " if ok else "  FAIL") + f" {name}" + (f" — {detail}" if detail else ""))


def snap(sid):
    """会话落点的字节快照：S7e 之后一场会话是一个目录，把所有文件拼起来比。"""
    d = store.path_of(sid)
    if not d.is_dir():
        return b""
    out = b""
    for p in sorted(d.rglob("*")):
        if p.is_file():
            out += p.relative_to(d).as_posix().encode("utf-8") + b"\0" + p.read_bytes() + b"\0"
    return out


def main():
    tmp = ROOT / "data" / "test-session-claim"
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)
    config.DATA_DIR = tmp

    cfg = config.load()
    cfg["access"] = "standard"
    cfg["enable_shell"] = False

    # ── 1. 占用表语义 ──
    print("1. claim / release / owner_of")
    desk = Session()
    desk.add_user("电脑上正在聊的一条")
    store.save(desk)
    check("没人占时 owner_of 是空", store.owner_of(desk.id) == "")
    check("第一个占的上", store.claim(desk.id, "desktop"))
    check("同一个 owner 重复占仍算成功", store.claim(desk.id, "desktop"))
    check("别人占不上", not store.claim(desk.id, "phone"))
    check("owner_of 报的是先到的那位", store.owner_of(desk.id) == "desktop",
          store.owner_of(desk.id))
    store.release(desk.id, "phone")
    check("非主人放不掉别人的锁", store.owner_of(desk.id) == "desktop")
    store.release(desk.id, "desktop")
    check("主人一放就空出来了", store.owner_of(desk.id) == "")

    # ── 2. 原子落盘：不留临时文件、内容还读得回来 ──
    print("2. 落盘原子性")
    store.save(desk)
    leftovers = list(store._dir().glob("*.tmp"))
    check("落盘后没有 .tmp 残留", not leftovers, [p.name for p in leftovers])
    check("内容读得回来", store.load(desk.id).messages == desk.messages)

    # ── 3. 两个 Agent 抢同一条：第二个拿到「没占到」 ──
    print("3. 两个 Agent 抢同一条会话")
    a1 = Agent(cfg, lambda ev: None, session=desk)
    check("第一个 Agent 占到写权", a1._claim_sid == desk.id, a1._claim_sid)
    a2 = Agent(cfg, lambda ev: None, session=desk)
    check("第二个 Agent 没占到", a2._claim_sid == "", a2._claim_sid)
    check("占用仍归第一个", store.owner_of(desk.id) == a1._owner)
    a1.use_session(Session())
    check("切走后放掉旧会话", store.owner_of(desk.id) == "",
          store.owner_of(desk.id))
    a2.use_session(desk)
    check("空出来之后第二个能占到", a2._claim_sid == desk.id)

    # ── 4. 手机启动：桌面占着最近那条 → 手机另开一条，桌面文件不动 ──
    print("4. 手机启动不抢桌面那条")
    store.release(desk.id, a2._owner)
    desktop = Agent(cfg, lambda ev: None, session=store.load(desk.id))
    check("桌面占住最近一条", store.owner_of(desk.id) == desktop._owner)
    before = snap(desk.id)

    remote = RemoteAgent(cfg)
    check("手机没有再载入桌面那条", remote._agent.session.id != desk.id,
          remote._agent.session.id)
    check("手机自己新开一条（标题可认）", remote._agent.session.title == "手机对话",
          remote._agent.session.title)
    check("桌面会话文件一个字节没动",
          snap(desk.id) == before)

    # ── 5. 手机上显式点开桌面那条 → 另存副本，不覆盖原件 ──
    print("5. 显式点开时另存副本")
    remote.load_session(desk.id)
    forked = remote._agent.session
    check("副本换了 id", forked.id != desk.id, forked.id)
    check("副本标题带（手机）", "（手机）" in (forked.title or ""), forked.title)
    check("副本接着原来那几句", forked.messages == store.load(desk.id).messages)
    check("原件仍归桌面", store.owner_of(desk.id) == desktop._owner)
    check("副本归手机", store.owner_of(forked.id) == remote._agent._owner)
    check("原件文件没被改写", snap(desk.id) == before)

    ok = all(checks)
    print(f"\n会话占用测试 {sum(checks)}/{len(checks)}:", "通过" if ok else "失败")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
