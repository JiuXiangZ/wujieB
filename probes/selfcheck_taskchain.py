"""自检台：统一任务链（task_chain.py）

0 Docker / 0 模型调用 / 几秒出结果。

做两件事
  1) 用一组假背包，看它给出的「第一步」和整条计划。
  2) 独立**重放**整条计划：按动作列表逐步扣料、加料、检查前置条件
     （工具够不够、3x3 有没有工作台、熔炼有没有熔炉），最后确认背包里真的出了铁镐。
     —— 重放规则是另写一遍的，不复用 task_chain 的内部逻辑，否则等于自己验自己。

用法：python probes/selfcheck_taskchain.py
"""

import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "agent", "exp-craft"))

import task_chain as TC  # noqa: E402


# ---------------------------------------------------------------------------
# 独立重放器（规则另写一遍，用来验证计划真的可执行）
# ---------------------------------------------------------------------------
class Replay:
    def __init__(self, inv, table_ok=False, furnace_ok=False):
        self.inv = {k: int(v) for k, v in inv.items()}
        self.table = table_ok
        self.furnace = furnace_ok
        self.errors = []

    def have(self, item):
        if item == "log":
            return self.inv.get("log", 0) + self.inv.get("log2", 0)
        return self.inv.get(item, 0)

    def take(self, item, n):
        if self.have(item) < n:
            self.errors.append(f"原料不足：还要 {n} 个 {item}，只有 {self.have(item)}")
            return False
        if item == "log":
            left = n
            for key in ("log", "log2"):
                got = min(left, self.inv.get(key, 0))
                self.inv[key] = self.inv.get(key, 0) - got
                left -= got
        else:
            self.inv[item] = self.inv.get(item, 0) - n
        return True

    def give(self, item, n):
        self.inv[item] = self.inv.get(item, 0) + n

    def run(self, seq):
        for kind, item, qty in seq:
            spec = TC.RECIPES[item]

            if kind == "mine":
                tool = spec.get("tool")
                if tool and self.have(tool) < 1:
                    self.errors.append(f"无工具采集：挖 {item} 需要 {tool}")
                self.give(item, spec["out"] * qty)

            elif kind == "place":
                if self.have(item) < qty:
                    self.errors.append(f"放置失败：背包里没有 {item}")
                else:
                    self.take(item, qty)
                    if item == "crafting_table":
                        self.table = True
                    if item == "furnace":
                        self.furnace = True

            elif kind == "craft":
                if spec.get("table") and not self.table:
                    self.errors.append(f"3x3 无工作台：合成 {item}")
                ok = True
                for ing, n in spec["in"].items():
                    ok = self.take(ing, n * qty) and ok
                if ok:
                    self.give(item, spec["out"] * qty)

            elif kind == "smelt":
                if spec.get("need_furnace") and not self.furnace:
                    self.errors.append(f"无熔炉熔炼：{item}")
                ok = True
                for ing, n in spec["in"].items():
                    ok = self.take(ing, n * qty) and ok
                if ok:
                    self.give(item, spec["out"] * qty)

            else:
                self.errors.append(f"未知动作类型 {kind}")

        if self.have(TC.GOAL) < 1:
            self.errors.append(f"重放结束但没有 {TC.GOAL}")
        return self.errors


# ---------------------------------------------------------------------------
# 假背包用例：名称 / 背包 / 工作台在身边 / 熔炉在身边 / 期望的第一步
# ---------------------------------------------------------------------------
CASES = [
    ("空背包",                     {},                                                False, False, ("mine", "log")),
    ("1 原木",                     {"log": 1},                                        False, False, None),
    ("9 原木",                     {"log": 9},                                        False, False, ("craft", "planks")),
    ("木镐+9 原木",                {"log": 9, "wooden_pickaxe": 1},                   False, False, ("mine", "cobblestone")),
    ("木镐+石镐+9 原木",           {"log": 9, "wooden_pickaxe": 1, "stone_pickaxe": 1}, False, False, ("mine", "iron_ore")),
    ("石镐+3 铁矿+熔炉在身边",      {"wooden_pickaxe": 1, "stone_pickaxe": 1,
                                    "iron_ore": 3, "stick": 2, "planks": 4},          False, True,  ("smelt", "iron_ingot")),
    ("3 铁锭+2 木棍+工作台在身边",   {"iron_ingot": 3, "stick": 2},                      True,  True,  ("craft", "iron_pickaxe")),
    ("铁镐已到手",                  {"iron_pickaxe": 1},                                False, False, ("none", None)),
]


def main():
    print("=" * 78)
    print("统一任务链自检台")
    print("=" * 78)
    fails = 0

    for name, inv, table_ok, furnace_ok, expect in CASES:
        seq = TC.plan(inv, TC.GOAL, 1, table_ok, furnace_ok)
        first = TC.next_goal(inv, table_ok, furnace_ok)

        print(f"\n【{name}】背包={inv} 工作台={table_ok} 熔炉={furnace_ok}")
        print(f"  第一步 = {first}   期望 = {expect}")
        print(f"  计划 {len(seq)} 步：")
        for kind, item, qty in seq:
            print(f"     {kind:5s} {item:15s} x{qty}")

        if expect == ("none", None):
            if seq:
                print("  ✗ 铁镐已到手，不该再给动作")
                fails += 1
            else:
                print("  ✓ 正确地什么都不做")
            continue

        if expect is not None and first != expect:
            print(f"  ✗ 第一步不符，期望 {expect}")
            fails += 1

        if not seq:
            print("  ✗ 目标未达成却没有计划")
            fails += 1
            continue

        # ① 独立重放
        errs = Replay(inv, table_ok, furnace_ok).run(seq)
        if errs:
            print("  ✗ 重放失败：")
            for e in errs:
                print(f"     - {e}")
            fails += 1
        else:
            print("  ✓ 重放通过（扣料 / 前置 / 产出全部合法，末态确实拿到铁镐）")

        # ② 结构检查：3x3 之前必须已放工作台
        table_placed = table_ok
        bad = False
        for kind, item, qty in seq:
            if kind == "place" and item == "crafting_table":
                table_placed = True
            if kind == "craft" and TC.RECIPES[item].get("table") and not table_placed:
                print(f"  ✗ 结构错误：{item} 是 3x3，但没有先放工作台")
                bad = True

        # ③ 结构检查：工作台最多铺一次（铺了又拆再铺会白烧步数）
        if sum(1 for k, i, _ in seq if k == "place" and i == "crafting_table") > 1:
            print("  ✗ 结构错误：工作台被铺了不止一次")
            bad = True

        if bad:
            fails += 1

    print("\n" + "=" * 78)
    print("全部用例通过" if fails == 0 else f"有 {fails} 个用例失败")
    print("=" * 78)
    return 0 if fails == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
