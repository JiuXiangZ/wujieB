"""沼泽水规则 + PAIR 空地挑选 自检（0 成本，假观测，不调模型）。

[我] 2026-12-05 定的两条：
① 沼泽特化（只树阶段）：沼泽里的水当"一格台阶/平地"，照走、不封路；
   只有"人已经完全淹没"（准心命中自己头格的水）才避让：沿原路返回（带跳）+ 封死这格 + 换路。
② PAIR 一定要在「周围一圈不是水」的空地上做：把周围 8 格脚层逐格瞄一眼，
   任一格是水 → 后退+跳 换位置再查；8 格都不是水 → 通过。

跑法：python probes/selfcheck_swamp_pair.py    （退出码 0 = 全过）
"""
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "agent", "exp-craft"))
sys.path.append(os.path.join(_here, "..", "wujie-world-starter"))   # model_api
import agent as A          # noqa: E402
import tree_stage as T     # noqa: E402

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]
FWD = [1, 0, 0, 12, 12, 0, 0, 0]
BAD = []


def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        BAD.append(name)


# ---------- ① 沼泽特化（树阶段） ----------
def stage_obs(pos=(147.5, 62.0, 185.5), pitch=0.0, cell=(147, 62, 185), name="water"):
    return {
        "position": list(pos),
        "orientation": {"yaw": 270.0, "pitch": pitch},
        "crosshair_hit": {"block_name": name, "block_distance": 0.75,
                          "traced_block_x": cell[0], "traced_block_y": cell[1],
                          "traced_block_z": cell[2]},
        "inventory": [], "image_jpeg_base64": "", "step": 100,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": {"action": FWD},
    }


def make_stage(biome="沼泽"):
    said = []
    st = T.TreeStage(ask=lambda *a, **k: [], log_count=lambda obs: 0,
                     say=lambda m: said.append(str(m)))
    st.said = said
    st.last_biome = biome
    st.trail = [(147, 185), (146, 185), (145, 185), (144, 185)]
    st.prev = (147.5, 185.5)
    return st


print("① 沼泽（已恢复）：脚层水 → 当平地照走")
st = make_stage()
act = st._water_gate(stage_obs(pitch=15.0, cell=(147, 62, 185)), list(FWD))
check("放行（还是原来的动作）", act == FWD, f"act={act}")
check("没启动退路", st.retreat_left == 0)

print("② 沼泽：人已淹没 → 不退回、不封路，直接用「前进+跳」游出去")
st = make_stage()
act = st._water_gate(stage_obs(pos=(147.5, 61.0, 185.5), pitch=0.0, cell=(147, 62, 185)),
                     list(FWD))
check("前进+跳", act[2] == 1, f"act={act}")
check("不进退路模式", st.retreat_left == 0, f"left={st.retreat_left}")

print("③ 非沼泽：同一画面 → 按「在水里就前进+跳」处理")
st = make_stage(biome="森林")
act = st._water_gate(stage_obs(pitch=15.0, cell=(147, 62, 185)), list(FWD))
check("改成前进+跳（第 3 个域 = 1）", act[2] == 1, f"act={act}")

# ---------- ② PAIR 空地挑选 ----------
A.EnvPerception.aim_at = staticmethod(lambda obs, *c: (0, 12))     # 测试里让"瞄准"一步到位


def pair_agent(near_water=True):
    ag = A.Agent.__new__(A.Agent)
    ag.step = 500
    ag.pair_dry_ok = False
    ag.pair_dry_i = 0
    ag.pair_dry_n = 0
    ag.map = A.WorldMap()
    if near_water:
        ag.map.note_cell(146, 187, 1, water=3)     # 附近有水记录 → 才做周围扫查
    return ag


def pair_obs(water_cell=None):
    cur = water_cell or (146, 62, 185)
    return {
        "position": [147.5, 62.0, 185.5],
        "orientation": {"yaw": 270.0, "pitch": 0.0},
        "crosshair_hit": {"block_name": "water" if water_cell else "grass_block",
                          "block_distance": 1.0,
                          "traced_block_x": cur[0], "traced_block_y": cur[1],
                          "traced_block_z": cur[2]},
        "inventory": [], "image_jpeg_base64": "", "step": 500,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": {"action": NOOP},
    }


print("④ PAIR：周围一圈都不是水 → 8 格查完就通过")
ag = pair_agent()
o = pair_obs()
for _ in range(10):
    if ag.pair_dry_step(o) is None and ag.pair_dry_ok:
        break
check("通过", ag.pair_dry_ok is True, f"i={ag.pair_dry_i}")

print("⑤ PAIR：周围一圈有一格是水 → 后退+跳，换位置重查")
ag = pair_agent()
hit = ag.pair_dry_step(pair_obs(water_cell=(146, 62, 185)))     # 第 1 格就是水
check("这一拍后退+跳", hit[0] == 2 and hit[2] == 1, f"act={hit}")
check("重查计数 +1", ag.pair_dry_n == 1, f"n={ag.pair_dry_n}")
check("没通过", ag.pair_dry_ok is False)

print("⑥ PAIR：怎么换都还是水 → 试满 5 次就放行（不无限挑地）")
ag = pair_agent()
for _ in range(5):
    ag.pair_dry_step(pair_obs(water_cell=(146, 62, 185)))
out = None
for _ in range(10):
    out = ag.pair_dry_step(pair_obs(water_cell=(146, 62, 185)))
    if ag.pair_dry_ok:
        break
check("最终放行", ag.pair_dry_ok is True, f"n={ag.pair_dry_n}")

print("⑦ PAIR：附近没有水记录 → 跳过周围扫查，直接开钻（省步数）")
ag = pair_agent(near_water=False)
out = ag.pair_dry_step(pair_obs())
check("直接通过", ag.pair_dry_ok is True and out is None, f"out={out}")

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
