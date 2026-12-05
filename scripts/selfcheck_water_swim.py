"""树阶段「在水里」自检（0 成本，假观测，不调模型）。

[我] 2026-12-05 定的新规则（原话大意：只要在水里就一直发连续的前进+跳）：
  ① 判定「人就在水里」（准心命中自己那一列的水、≤1.5 米、同脚层±1）
      → 每拍都发「前进 + 跳」，不再分平视/俯视、不再分脚层/头层水
  ② 游满 90 拍还出不来 → 放弃这次，放行原动作
  ③ 出了水面（不再判定为在水里）→ 恢复正常前进
  ④ 远处的水（别的列、3 米外）→ 不算「在水里」

跑法：python probes/selfcheck_water_swim.py   （退出码 0 = 全过）
"""
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_here, "..", "agent", "exp-craft"))
import tree_stage as T      # noqa: E402

BAD = []
FWD = [1, 0, 0, 12, 12, 0, 0, 0]
SWIM = [1, 0, 1, 12, 12, 0, 0, 0]


def check(name, ok, detail=""):
    print(("  OK   " if ok else "  FAIL ") + name + (f"   {detail}" if detail else ""))
    if not ok:
        BAD.append(name)


def make_stage(said=None):
    said = said if said is not None else []
    st = T.TreeStage(ask=lambda *a, **k: {}, log_count=lambda obs: 0,
                     say=lambda m: said.append(str(m)))
    st.said = said
    st.last_biome = "森林"
    return st


def obs(pos=(147.5, 62.0, 185.5), yaw=0.0, pitch=0.0, name="water", d=0.75,
        cell=(147, 62, 185)):
    return {
        "position": list(pos),
        "orientation": {"yaw": yaw, "pitch": pitch},
        "crosshair_hit": {"block_name": name, "block_distance": d,
                          "traced_block_x": cell[0], "traced_block_y": cell[1],
                          "traced_block_z": cell[2]},
    }


print("① 判定在水里 → 每拍都是「前进+跳」")
st = make_stage()
for _ in range(3):
    act = st._water_gate(obs(), list(FWD))
    check(f"第 {st.water_swim} 拍：前进+跳", act == SWIM, f"act={act}")
check("日志说在水里/往水面游", any("在水里" in s for s in st.said), str(st.said[-1:]))

print("② 平视/俯视、脚层/头层都一样（不再分流）")
for pitch, cy in ((0.0, 62), (90.0, 62), (0.0, 63), (90.0, 63)):
    st = make_stage()
    act = st._water_gate(obs(pitch=pitch, cell=(147, cy, 185)), list(FWD))
    check(f"俯仰 {pitch:.0f}° / 水在 y={cy} → 前进+跳", act == SWIM, f"act={act}")

print("③ 游到上限还出不来 → 不再替换动作，随缘（不弃树）")
st = make_stage()
st.has_tree = True
st.water_swim = T.WATER_SWIM_GIVEUP
act = st._water_gate(obs(), list(FWD))
check("放行原动作", act == FWD, f"act={act}")
check("计数清零", st.water_swim == 0, f"swim={st.water_swim}")
check("不弃树（has_tree 还是 True）", st.has_tree is True)
check("日志说随缘", any("随缘" in s for s in st.said), str(st.said[-1:]))

print("④ 出了水面 → 恢复正常前进")
st = make_stage()
st._water_gate(obs(), list(FWD))                 # 在水里游一拍
st.water_swim = 5
act = st._water_gate(obs(name="grass_block", d=1.62, cell=(147, 61, 186)), list(FWD))
check("不再加跳（照常前进）", act == FWD, f"act={act}")

print("⑤ 远处的水（别的列、3 米外）→ 不算在水里")
st = make_stage()
act = st._water_gate(obs(d=3.0, cell=(150, 62, 190)), list(FWD))
check("不触发游泳（没有加跳）", act[2] != 1, f"act={act}")
check("没有游动计数", int(getattr(st, "water_swim", 0)) == 0,
      f"swim={getattr(st, 'water_swim', 0)}")

print()
if BAD:
    print(f"失败 {len(BAD)} 项：" + "、".join(BAD))
    sys.exit(1)
print("全部通过")
