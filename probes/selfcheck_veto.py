"""自检 · ⑤ 否决复核 + 三个方向全封就后退（2026-12-03 [我] 批准）

规则：
  · 同一格被否决到 VETO_RECHECK(3) 次 → 撤销它的"永久封"，这一拍强制重新低头核一次
  · B 阶段"前方/左/右"全都被标过水/危险 → **后退一格**（不再硬转 30° 原地打转）

用法：python probes/selfcheck_veto.py
"""
import importlib.util
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "tree_stage.py")
spec = importlib.util.spec_from_file_location("tree_stage_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name} {detail}")
        FAILS.append(name)


def obs(pos=(0.5, 62.0, 0.5), yaw=0.0, name="grass_block"):
    return {"position": list(pos), "orientation": {"yaw": yaw, "pitch": 0.0},
            "crosshair_hit": {"block_name": name, "block_distance": 0.3,
                              "traced_block_x": 0, "traced_block_y": 61,
                              "traced_block_z": 1},
            "inventory": [], "step": 500, "image_jpeg_base64": "",
            "last_action": {"action": [1, 0, 0, 12, 12, 0, 0, 0]},
            "craftable": [], "nearby_tools": {}}


def new_stage():
    logs = []
    st = mod.TreeStage(ask=lambda *a, **k: "", log_count=lambda o: 0, say=logs.append)
    st.step_no = 500
    st.has_tree = True
    return st, logs


print("⑤-1 否决 1、2 次 → 不动地图")
st, logs = new_stage()
st._mark_unwalkable((0, 61, 1), "water")
cell = st.map.cell(0, 1)
check("先确认这格是永久封（步号 0）", cell["step"] == 0, cell["step"])
check("第 1 次 → 不触发复核", st._veto_bump(0, 1, (0.5, 62.0, 0.5)) is False)
check("第 2 次 → 不触发复核", st._veto_bump(0, 1, (0.5, 62.0, 0.5)) is False)
check("地图没被改", st.map.cell(0, 1)["step"] == 0)

print("⑤-2 第 3 次 → 撤销永久封、要求复核")
check("第 3 次 → 触发复核", st._veto_bump(0, 1, (0.5, 62.0, 0.5)) is True)
check("步号改成当前步（不再永久）", st.map.cell(0, 1)["step"] == st.step_no,
      st.map.cell(0, 1)["step"])
check("「验」标记被撤掉", "验" not in st.map.cell(0, 1)["mark"], st.map.cell(0, 1)["mark"])
check("日志说了要复核", any("重新低头核" in s for s in logs), logs[-2:])
check("计数清零", st.veto_n.get((0, 1), 0) == 0, st.veto_n)

print("⑤-3 A 阶段：否决够次数 → 这一拍去核对，不迈")
st, logs = new_stage()
st.has_tree = False
st.sector = 0
st.accum = 0.0
st.walk_left = 40
st.sector_pos = (0.5, 0.5)
st.map.visit(0, 1)
st._mark_unwalkable((0, 61, 1), "water")
acts = []
for i in range(mod.VETO_RECHECK):
    st.a_det_ang = None          # 模拟"绕行已结束、又回到原方向"
    st.a_det_bad = set()
    st.a_det_asked = False
    acts.append(st._w1_step(obs()))
check("前几次都只是不迈", all(a[0] == 0 for a in acts[:2]), acts)
check("到第 3 次开始核对", st.insp_on is True, st.insp_on)
check("日志说了复核", any("重新低头核" in s for s in logs), logs[-2:])

print("⑤-4 B 阶段：复核的那一拍**不后退**，原地站着去核")
st, logs = new_stage()
st.map.visit(0, 1)
st._mark_unwalkable((0, 61, 1), "water")
for i in range(mod.VETO_RECHECK):
    st.b_det_ang = None
    st.b_det_bad = set()
    st.b_det_asked = False
    st.insp_on = False
    st._start_group(0, obs())
    st.group = None if i < mod.VETO_RECHECK - 1 else st.group
check("复核时没有排后退组", st.group != 14, st.group)
check("复核时开始了低头核对", st.insp_on is True, st.insp_on)

print("⑤-5 B 阶段：前/左/右全被封 → 后退一格，不硬转")
st, logs = new_stage()
pos = (0.5, 62.0, 0.5)
yaw = 0.0
for dy in (0.0, -90.0, 90.0):
    fx, fz = mod.front_cell(pos, yaw + dy)
    st._mark_unwalkable((fx, 61, fz), "water")
st._start_group(0, obs())
check("选的是后退组（14）", st.group == 14, st.group)
check("日志说三个方向都被封", any("都被标过水/危险" in s for s in logs), logs[-2:])

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
