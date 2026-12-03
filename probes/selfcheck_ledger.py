"""零成本自检台 · 材料账（6 根原木够不够走完整条链）

目的：把「合成链」跑一遍（不接环境、不调模型），只数木板/木棍/圆石，
看 6 根原木最终会不会刚好用完、熔炼的燃料（3 板）和木炭（1 根原木）是否还留着。

口径（[我] 2026-12-03 定）：
  工作台 1 张（合成完拆回背包，井下继续用）
  木棍不预先囤货，每个配方不够 2 根才合一次
  圆石分两批：先「第 1 把石镐 + 熔炉」，剩下来石镐后补

用法：python probes/selfcheck_ledger.py
"""
import sys
import types

_stub = types.ModuleType("model_api")


class _StubClient:
    def __init__(self, *a, **kw):
        self.calls = 0

    def ask(self, *a, **kw):
        raise RuntimeError("自检台不该调用模型")


_stub.ModelClient = _StubClient
sys.modules.setdefault("model_api", _stub)

import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "agent.py")
spec = importlib.util.spec_from_file_location("agent_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

LOGS = 6
COBBLE = 60          # 圆石给足，本自检只看木板/木棍
RECIPE = {
    "planks": {"log": 1},
    "stick": {"planks": 2},
    "crafting_table": {"planks": 4},
    "wooden_pickaxe": {"planks": 3, "stick": 2},
    "stone_pickaxe": {"cobblestone": 3, "stick": 2},
    "furnace": {"cobblestone": 8},
}
YIELD = {"planks": {"planks": 4}, "stick": {"stick": 4},
         "crafting_table": {"crafting_table": 1}, "wooden_pickaxe": {"wooden_pickaxe": 1},
         "stone_pickaxe": {"stone_pickaxe": 1}, "furnace": {"furnace": 1}}


def obs(inv):
    rows = [{"slot": i, "item_id": k, "variant": "", "quantity": v, "equipped": False}
            for i, (k, v) in enumerate(inv.items()) if v > 0]
    return {"inventory": rows, "position": [0.0, 68.0, 0.0],
            "orientation": {"yaw": 0.0, "pitch": 0.0}, "health": 20.0,
            "noop_action": list(mod.NOOP), "step": 1, "step_limit": None,
            "crosshair_hit": {"block_name": "none_in_range", "block_distance": None,
                              "traced_block_x": None, "traced_block_y": None,
                              "traced_block_z": None, "range_meters": 10},
            "craftable": [], "nearby_tools": {"table": True, "furnace": False},
            "last_action": None}


def main():
    # 第 1 根原木先做成工作台（4 板 → 1 张）：台子只做 1 张，合成完拆回背包反复用
    inv = {"log": LOGS - 1, "crafting_table": 1, "cobblestone": COBBLE}
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["iron_pickaxe"]})
    ag.tree_v3 = None
    ag.placed_table = True                  # 台子已放好（合成在井里/矿道里做）
    ag.tables_made = 1

    order = []
    for _ in range(400):
        plan = ag.next_craft(obs(inv))
        if plan is None:
            break
        kind, name = plan
        if kind == "place":
            break
        need = RECIPE.get(name)
        if not need or any(inv.get(k, 0) < v for k, v in need.items()):
            print(f"  !! 配方推出来却缺料：{name} 需要 {need}，现有 {inv}")
            break
        for k, v in need.items():
            inv[k] -= v
        for k, v in YIELD[name].items():
            inv[k] = inv.get(k, 0) + v
        order.append(name)
        if name == "stone_pickaxe":
            ag.picks_peak = max(ag.picks_peak, inv.get("stone_pickaxe", 0))

    print("  合成顺序：", " → ".join(order))

    # ---- 之后熔炼段还要的：铁镐 2 棍 + 火把 1 棍 = 3 棍；不预先囤，按需再合 ----
    need_sticks = 3
    while inv.get("stick", 0) < need_sticks:
        if inv.get("planks", 0) < 2:
            if inv.get("log", 0) + inv.get("log2", 0) > 1:   # 留 1 根原木烧木炭
                inv["planks"] = inv.get("planks", 0) + 4
                inv["log"] -= 1
                order.append("planks")
                continue
            break
        inv["planks"] -= 2
        inv["stick"] = inv.get("stick", 0) + 4
        order.append("stick")

    print("  结束背包：原木 {log}、木板 {planks}、木棍 {stick}、工作台 {table}、"
          "石镐 {pick}、熔炉 {furnace}、圆石 {cob}".format(
              log=inv.get("log", 0), planks=inv.get("planks", 0),
              stick=inv.get("stick", 0), table=inv.get("crafting_table", 0),
              pick=inv.get("stone_pickaxe", 0), furnace=inv.get("furnace", 0),
              cob=inv.get("cobblestone", 0)))
    used_cob = COBBLE - inv.get("cobblestone", 0)
    print(f"  圆石消耗 {used_cob}（{inv.get('stone_pickaxe', 0)} 把镐 ×3 + 熔炉 8）")

    ok = True
    if inv.get("stone_pickaxe", 0) != mod.STONE_PICKS_WANTED:
        print(f"  ✗ 石镐 {inv.get('stone_pickaxe', 0)}/{mod.STONE_PICKS_WANTED} 把，没做够")
        ok = False
    if inv.get("furnace", 0) != 1:
        print("  ✗ 熔炉没做出来")
        ok = False
    fuel = inv.get("planks", 0) * 300 + inv.get("stick", 0) * 100 + \
        inv.get("log", 0) * 300
    print(f"  熔炼燃料：木板 {inv.get('planks', 0)} + 木棍 {inv.get('stick', 0)} "
          f"+ 原木 {inv.get('log', 0)} = {fuel} tick（要 800：3 锭 600 + 木炭 200）")
    if fuel < 800:
        print("  ✗ 燃料不够 800 tick")
        ok = False
    if inv.get("log", 0) < 1:
        print("  ✗ 一根原木都没剩 → 烧不出木炭（木板烧不出木炭）")
        ok = False
    if inv.get("crafting_table", 0) < 1:
        print("  ✗ 背包里没有工作台 → 合不了铁镐")
        ok = False
    if inv.get("stick", 0) < 3:
        print(f"  ✗ 木棍只剩 {inv.get('stick', 0)}，铁镐 2 + 火把 1 要 3 根")
        ok = False

    print("全部通过" if ok else "有失败用例")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
