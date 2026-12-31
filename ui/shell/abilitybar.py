"""底栏能力胶囊的行为：点一下开、再点一下关，状态跟着会话走。

只做三件事——改会话里的开关、落盘、把按钮长相刷新到位。
真正的「谁压谁」在 `core/abilities.py`，这里不重复一遍规则。

为什么状态存会话而不是全局配置：「这次要干什么」属于这一场的语境。
存全局会出现「上一场开过浏览器，这一场它上来就自己开浏览器」，而用户
只是想接着聊两句话。
"""
from core import abilities


class AbilityMixin:
    def _on_ability(self, key: str, on: bool) -> None:
        """点了一颗胶囊。`on` 是 Qt 给的**点击后**状态（checkable 按钮自带）。"""
        s = self.ctl.session
        cur = [k for k in abilities.normalize(getattr(s, "abilities", None)) if k != key]
        if on:
            cur.append(key)
        s.abilities = abilities.normalize(cur)
        self._save_session()                # 会话文件就是这一份状态的唯一住处
        self._sync_abilities()

        cap = abilities.by_key(key)
        if not cap:
            return
        if not on:
            self._note(f"已关：{cap['name']}")
            return
        groups = cap["groups"]
        miss = [g for g in groups if not abilities.available(g)]
        if miss and len(miss) == len(groups):
            # 一颗按钮挂的组**全都**没注册（插件没配）：点亮也调不到一件东西。
            # 注意口径是「全缺」而不是「有一组缺」——一个按钮常挂两块（比如
            # 图片 = 出图组 + 工具箱），只要还有一块在，这按钮就是能用的。
            self._note(f"{cap['name']} 已点亮，但 {', '.join(miss)} 里没有工具——"
                       "去插件页看看这台在不在")
        elif miss:
            self._note(f"已开：{cap['name']}，下一轮起工具就下发"
                       f"（{', '.join(miss)} 那台没在，这部分工具这轮没有）")
        else:
            self._note(f"已开：{cap['name']}，下一轮起工具就下发")

    def _sync_abilities(self) -> None:
        """把按钮长相和会话里的开关对齐：亮不亮、是不是虚线（那组工具在不在）。

        两处要刷：底栏那一排实体胶囊（`ability_chips`）与「更多」菜单里的长尾项
        （`ability_more`）。规矩同源——都从 `abilities` 问，不在界面里重写一遍。
        """
        chips = getattr(self, "ability_chips", None)
        if not chips:
            return
        on = set(abilities.normalize(getattr(self.ctl.session, "abilities", None)))
        for key, b in chips.items():
            cap = abilities.by_key(key) or {}
            groups = cap.get("groups", ())
            miss = [g for g in groups if not abilities.available(g)]
            # 全缺才是死按钮：一个按钮挂两块（图片 = 出图组 + 工具箱），
            # 只要还有一块在，它照样能调出东西，不该画虚线吓人。
            dead = bool(groups) and len(miss) == len(groups)
            b.blockSignals(True)
            b.setChecked(key in on)
            b.blockSignals(False)
            b.setProperty("dead", dead)
            if not abilities.ready(key):
                # 预留位：摆着、点不动。这里不写 tip，措辞由 core/abilities 给，
                # 免得「还没接」这件事有两个版本。
                b.setProperty("reserved", True)
                b.setToolTip(cap.get("hint") or "")
            else:
                tip = (cap.get("hint") or "") + "\n点一下按开，再点一下关掉；下一轮生效"
                if dead:
                    tip += f"\n这台插件没在：{', '.join(miss)} 里一件工具都没有（去插件页看看）"
                elif miss:
                    tip += f"\n{', '.join(miss)} 那台没在，这部分工具暂时没有，其余照常"
                b.setToolTip(tip)
            b.style().unpolish(b)
            b.style().polish(b)

        # 「更多」：菜单项带勾；按钮上的字跟着「开了几个」走，
        # 别让人以为是另一颗能点的能力。
        more = getattr(self, "ability_more", None)
        if more:
            n = 0
            for key, act in more.items():
                on_it = key in on
                act.blockSignals(True)
                act.setChecked(on_it)
                act.blockSignals(False)
                if on_it:
                    n += 1
            btn = getattr(self, "more_btn", None)
            if btn is not None:
                btn.setText(f"更多 · {n} ▾" if n else "更多 ▾")
                btn.setProperty("on", bool(n))
                btn.style().unpolish(btn)
                btn.style().polish(btn)
