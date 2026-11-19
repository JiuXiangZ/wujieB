"""零成本自检台 · 2026-11-18 三处修正

1. **石镐按「累计获得」判**：开局预设 1 把 + 合成 1 把 = 累计 2 把；
   之后磨坏一把（手上只剩 1 把）**不应再要求合成**（原来会疯狂补、烧 5100 步）。
2. **扫描基准同步**：分支转向 90° 后进入 LEVEL 时，必须把扫描基准换成当前朝向
   （原来只在矿道初始化记一次，转向后 5 个扫描位整体指错方向）。
3. **拆工作台配额**：`TBL_BREAK_MAX` 必须 ≥ 工作台硬度折算的 75 tick 且留足余量。

用法：python probes/selfcheck_rules.py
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


def obs(inv, yaw=90.0, pitch=0.0, pos=(-6.5, 52.0, 244.5), table_near=False):
    return {
        "image_jpeg_base64": "",
        "inventory": [{"slot": i, "item_id": k, "variant": "",
                       "quantity": v, "equipped": (i == 0)}
                      for i, (k, v) in enumerate(inv.items())],
        "position": list(pos),
        "orientation": {"yaw": yaw, "pitch": pitch},
        "health": 20.0,
        "noop_action": list(mod.NOOP),
        "step": 1,
        "step_limit": None,
        "crosshair_hit": {"block_name": "none_in_range", "block_distance": None,
                          "traced_block_x": None, "traced_block_y": None,
                          "traced_block_z": None, "harvest_level": 0,
                          "is_tool_not_required": True, "range_meters": 10},
        "craftable": [],
        "nearby_tools": {"table": bool(table_near), "furnace": False},
        "last_action": None,
    }


def fresh():
    ag = mod.Agent()
    ag.configure({"agent": {"max_asks": 0, "max_calls": 0}})
    ag.reset({"goal": ["iron_pickaxe"]})
    return ag


def main():
    ok = True

    # ---------- 1 · 石镐累计口径 ----------
    ag = fresh()
    base = {"wooden_pickaxe": 1, "stone_pickaxe": 1, "stick": 12,
            "cobblestone": 64, "furnace": 1}
    # 1a：手上 2 把（累计 2）→ 不该再要石镐
    ag.act(obs(dict(base, stone_pickaxe=2)))
    plan = ag.next_craft(obs(dict(base, stone_pickaxe=2)))
    got = plan[1] if plan else None
    print(f"1a 手上 2 把 → 规划={plan}（峰值={ag.picks_peak}）")
    if got == "stone_pickaxe":
        ok = False
        print("  ✗ 累计已 2 把，不该再要石镐")

    # 1b：磨坏一把（手上 1 把，累计仍是 2）→ 仍不该再要石镐
    ag.act(obs(dict(base, stone_pickaxe=1)))
    plan = ag.next_craft(obs(dict(base, stone_pickaxe=1)))
    got = plan[1] if plan else None
    print(f"1b 磨坏一把后手上 1 把 → 规划={plan}（峰值={ag.picks_peak}）")
    if got == "stone_pickaxe":
        ok = False
        print("  ✗ 累计已 2 把，磨坏一把不该补合成")

    # 1c：一把都不剩 → 必须允许再合（否则没法干活）。给个「附近有台子」隔离出这条判据。
    ag = fresh()
    o = obs(dict(base, stone_pickaxe=0), table_near=True)
    ag.act(o)
    ag.act(o)
    plan = ag.next_craft(o)
    got = plan[1] if plan else None
    print(f"1c 一把都不剩 → 规划={plan}（峰值={ag.picks_peak}）")
    if got != "stone_pickaxe":
        ok = False
        print("  ✗ 没有镐时必须允许再合一把")

    # ---------- 2 · 扫描基准同步 ----------
    ag = fresh()
    ag.phase = "TUNNEL"
    # 石镐排第一 → 假观测里它就是「手持」，免得一直换镐卡住流程
    inv2 = {"stone_pickaxe": 1, "wooden_pickaxe": 1, "stick": 12,
            "cobblestone": 64, "furnace": 1}
    o = obs(inv2, yaw=180.0)
    ag.tun_v2_stage = None
    ag.act(o)                       # 首帧初始化（建矿脉状态等）
    # 模拟「分支转向 90° 之后」：掘进方向已变、基准还是旧的
    ag.tun_hdir = (0, -1)
    ag.tun_v2_stage = "LEVEL"
    ag.tun_base_yaw = 90.0
    ag.torch_stage = "DONE"        # 隔离火把支线
    for _ in range(4):
        ag.act(o)
        if ag.tun_v2_stage == "SCAN":
            break
    print(f"2 转向后 LEVEL：基准 {ag.tun_base_yaw} → 期望 180.0，阶段={ag.tun_v2_stage}")
    if ag.tun_v2_stage != "SCAN":
        ok = False
        print("  ✗ LEVEL 之后没进 SCAN")
    if abs(ag.tun_base_yaw - 180.0) > 1e-6:
        ok = False
        print("  ✗ 扫描基准没跟着朝更新")

    # ---------- 4 · 前进卡住自愈（方案 A）----------
    ag = fresh()
    ag.phase = "TUNNEL"
    pos = (-6.5, 52.0, 244.5)
    head_blk = (-8, 53, 244)      # 挡在正前方的那格（沙砾塌落之类）
    feet_blk = (-8, 52, 244)      # 它下面一格 = 脚格

    def o_adv(hit_cell, dist=0.3, pitch=0.0):
        o = obs(inv2, yaw=90.0, pitch=pitch, pos=pos)
        if hit_cell is None:
            o["crosshair_hit"] = {"block_name": "none_in_range", "block_distance": None,
                                  "traced_block_x": None, "traced_block_y": None,
                                  "traced_block_z": None}
        else:
            o["crosshair_hit"] = {"block_name": "gravel", "block_distance": dist,
                                  "traced_block_x": hit_cell[0], "traced_block_y": hit_cell[1],
                                  "traced_block_z": hit_cell[2]}
        return o

    ag.act(o_adv(None))                                  # 初始化
    ag.tun_hdir = (-1, 0)
    ag.tun_v2_stage = "ADVANCE"
    ag.tun_target = (-8, 244)                            # 走不到的目标（被沙砾挡住）
    ag.torch_stage = "DONE"
    seq = []
    hp = {head_blk: 0, feet_blk: 0}      # 每格打 3 下就破（假世界）
    BREAK = 3
    for _ in range(40):
        st = ag.tun_v2_stage
        pitch = 45.0 if st == "REBLOCK_L" else 0.0
        # 准心连续命中：看当前该挨打的是哪一格
        if st == "ADVANCE":
            hit = head_blk
        elif st == "REBLOCK_U":
            hit = head_blk if hp[head_blk] < BREAK else None
        elif st == "REBLOCK_L":
            hit = feet_blk if hp[feet_blk] < BREAK else None
        else:
            hit = None
        a = ag.act(o_adv(hit, pitch=pitch))
        if ag.tun_v2_stage not in seq:
            seq.append(ag.tun_v2_stage)
        if a[5] == 3 and hit is not None:
            hp[hit] += 1
        if "FLOOR" in seq:
            break
    print(f"4 卡住自愈阶段序列 = {seq}（期望含 ADVANCE→REBLOCK_U→REBLOCK_L→FLOOR）")
    for need in ("REBLOCK_U", "REBLOCK_L", "FLOOR"):
        if need not in seq:
            ok = False
            print(f"  ✗ 没进入 {need}")

    # ---------- 5 · 清沙砾先换泥土、清完换回镐 ----------
    ag = fresh()
    ag.phase = "TUNNEL"
    inv3 = {"stone_pickaxe": 1, "wooden_pickaxe": 1, "dirt": 10,
            "stick": 12, "cobblestone": 64, "furnace": 1}
    held = ["stone_pickaxe"]

    def o_swap(hit_cell, pitch=0.0):
        o = obs(inv3, yaw=90.0, pitch=pitch, pos=pos)
        for row in o["inventory"]:
            row["equipped"] = (row["item_id"] == held[0])
        if hit_cell is None:
            o["crosshair_hit"] = {"block_name": "none_in_range", "block_distance": None,
                                  "traced_block_x": None, "traced_block_y": None,
                                  "traced_block_z": None}
        else:
            o["crosshair_hit"] = {"block_name": "gravel", "block_distance": 0.3,
                                  "traced_block_x": hit_cell[0], "traced_block_y": hit_cell[1],
                                  "traced_block_z": hit_cell[2]}
        return o

    ag.act(o_swap(None))                     # 初始化
    ag.tun_hdir = (-1, 0)
    ag.tun_v2_stage = "ADVANCE"
    ag.tun_target = (-8, 244)
    ag.torch_stage = "DONE"
    seq2, hp2 = [], {head_blk: 0, feet_blk: 0}
    swapped_out = swapped_back = False
    for _ in range(60):
        st = ag.tun_v2_stage
        pitch = 45.0 if st == "REBLOCK_L" else 0.0
        if st == "ADVANCE":
            hit = head_blk
        elif st == "REBLOCK_U":
            hit = head_blk if hp2[head_blk] < 3 else None
        elif st == "REBLOCK_L":
            hit = feet_blk if hp2[feet_blk] < 3 else None
        else:
            hit = None
        a = ag.act(o_swap(hit, pitch=pitch))
        if ag.tun_v2_stage not in seq2:
            seq2.append(ag.tun_v2_stage)
        if a[5] == 5:                        # 换手：让假世界生效
            for row in obs(inv3)["inventory"]:
                if row.get("slot") == a[7]:
                    held[0] = row["item_id"]
            if held[0] == "dirt" and "SWAP_OUT" in seq2:
                swapped_out = True
            if held[0] != "dirt" and "SWAP_BACK" in seq2:
                swapped_back = True
        if a[5] == 3 and hit is not None:
            hp2[hit] += 1
        if "FLOOR" in seq2:
            break
    print(f"5 沙砾清路阶段序列 = {seq2}（换出泥土={swapped_out}，换回镐={swapped_back}，"
          f"末手持={held[0]}）")
    for need in ("SWAP_OUT", "REBLOCK_U", "REBLOCK_L", "SWAP_BACK"):
        if need not in seq2:
            ok = False
            print(f"  ✗ 没进入 {need}")
    if not swapped_out or not swapped_back:
        ok = False
        print("  ✗ 没有在清沙砾前后完成「换出泥土 / 换回镐」")
    if held[0] != "stone_pickaxe":
        ok = False
        print("  ✗ 清完应该手持石镐")

    # ---------- 6 · 熔炼前放工作台（TABLE_PRE）不再空转 ----------
    ag = fresh()
    ag.phase = "SMELT"
    ag.smelt_stage = "TABLE_PRE"
    ag.smelt_try = 0
    ag.tblpre_i, ag.tblpre_face, ag.tblpre_aim = 0, 0, 0
    ag.tblpre_pending, ag.tblpre_dig, ag.tblpre_mine = False, None, 0
    ag.tblpre_cands, ag.tblpre_dug = None, False
    inv6 = {"stone_pickaxe": 1, "crafting_table": 1, "dirt": 4, "stick": 9,
            "cobblestone": 20}
    o6 = obs(inv6, yaw=90.0, pitch=0.0, pos=(-7.5, 52.0, 257.5))
    tgt6 = (-8, 53, 257)                 # 熔炉所在矿格
    nonnoop = 0
    acts6 = []
    for _ in range(12):
        a6 = ag._smelt_table_pre(o6, None, None, tgt6)
        acts6.append(a6)
        if a6 != list(mod.NOOP):
            nonnoop += 1
    print(f"6 TABLE_PRE 12 步里非空转动作 = {nonnoop}（原实现恒为 0）")
    if nonnoop < 6:
        ok = False
        print("  ✗ TABLE_PRE 仍在空转")

    # ---------- 3 · 拆工作台配额 ----------
    print(f"3 TBL_BREAK_MAX = {mod.TBL_BREAK_MAX}（工作台约 75 tick，必须留足余量）")
    if mod.TBL_BREAK_MAX < 150:
        ok = False
        print("  ✗ 配额太小，又会「打不破」")

    print("=" * 60)
    print("全部通过" if ok else "有失败用例")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
