"""自检 · U1（甲：封路资格 / 乙：否决不连锁 / 树不能锁在水对岸 / A 的绕行）

用法：python probes/selfcheck_u1.py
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


def new_stage():
    logs = []
    st = mod.TreeStage(ask=lambda *a, **k: "", log_count=0, say=logs.append)
    return st, logs


def obs(pos=(0.5, 62.0, 0.5), yaw=0.0, hit=(0, 61, 1), name="grass_block"):
    return {"position": list(pos), "orientation": {"yaw": yaw, "pitch": 0.0},
            "crosshair_hit": {"block_name": name, "block_distance": 1.0,
                              "traced_block_x": hit[0], "traced_block_y": hit[1],
                              "traced_block_z": hit[2]}}


def w1_stage():
    st, logs = new_stage()
    st.sector = 0
    st.accum = 0.0
    st.walk_left = 50
    st.map.visit(0, 1)        # 前方那一格先记成"走过"（不然会先触发一次核对）
    return st, logs


print("甲-1：感知猜出来的水 → 不封路（blocked=False，suspect=True）")
st, _ = new_stage()
st.map.note_water(0, 1, "湖泊", now=100)
check("blocked=False", not st.map.blocked(0.5, 1.5, now=100, pos=(0.5, 62.0, 0.5)))
check("suspect=True", st.map.suspect(0.5, 1.5, now=100))

print("甲-2：危险检查核对过的水 → 封路")
st._mark_unwalkable((0, 61, 1), "water")
check("blocked=True", st.map.blocked(0.5, 1.5, now=100, pos=(0.5, 62.0, 0.5)))
check("suspect=False（已核对）", not st.map.suspect(0.5, 1.5, now=100))

print("甲-3：过期的猜测也不封路")
st2, _ = new_stage()
st2.map.note_water(0, 1, "湖泊", now=100)
check("blocked=False（过期）", not st2.map.blocked(0.5, 1.5, now=400, pos=(0.5, 62.0, 0.5)))
check("suspect=False（过期）", not st2.map.suspect(0.5, 1.5, now=400))

print("乙-1：前方一格核过是水 → 这拍不迈，开始绕行（转左/右 60°），不记失败、不拍照")
st3, logs3 = w1_stage()
st3._mark_unwalkable((0, 61, 1), "water")
act = st3._w1_step(obs())
check("这一拍是 NOOP（不前进）", act[0] == 0 and act[1] == 0, f"act={act}")
check("扇区没换", st3.sector == 0, f"sector={st3.sector}")
check("扇区失败次数没加", st3.sectors[0]["fail"] == 0, f"fail={st3.sectors[0]['fail']}")
check("没有安排拍照", st3.tr_force is None, f"tr_force={st3.tr_force}")
check("已选出绕行方向", st3.a_det_ang is not None, f"a_det_ang={st3.a_det_ang}")
check("日志说要偏 60° 绕", any("偏 60°" in s for s in logs3), logs3)

print("乙-2：绕行方向没对准 → 先转过去")
act = st3._w1_step(obs(yaw=0.0))
check("是转向（act[4] != 12）", act[4] != 12, f"act={act}")
check("正在绕行", st3.a_det_ang is not None)

print("乙-3：对准后、绕行那一格还没核过 → 先触发低头核对")
st3.a_det_asked = False
for _ in range(5):
    act = st3._w1_step(obs(yaw=st3.a_det_ang))
    if st3.insp_on or st3.a_det_asked:
        break
check("触发了危险检查", st3.insp_on or st3.a_det_asked, f"insp_on={st3.insp_on}")
check("这一拍不前进", act[0] == 0, f"act={act}")

print("乙-4：绕行那一格核过是实心 → 走 1 格，然后回原方向")
fx = int((0.5 - __import__("math").sin(__import__("math").radians(st3.a_det_ang))) // 1)
fz = int((0.5 + __import__("math").cos(__import__("math").radians(st3.a_det_ang))) // 1)
st3.map.cell(fx, fz)["mark"].add("实")
st3.insp_on = False
act = st3._w1_step(obs(yaw=st3.a_det_ang))
check("是前进", act[0] == 1, f"act={act}")
check("绕行结束（回原方向）", st3.a_det_ang is None, f"a_det_ang={st3.a_det_ang}")

print("乙-5：绕行那一格核过是水 → 换另一侧")
st4, logs4 = w1_stage()
st4._mark_unwalkable((0, 61, 1), "water")
st4._w1_step(obs())                      # 开始绕行（左）
side1 = st4.a_det_side
st4._mark_unwalkable((1, 61, 1), "water")  # 左那一格是水
st4.a_det_asked = True
act = st4._w1_step(obs(yaw=st4.a_det_ang))
check("换到了另一侧", st4.a_det_side != side1, f"side={st4.a_det_side}")
check("仍在绕行", st4.a_det_ang is not None)
check("日志说换另一侧", any("换另一侧" in s for s in logs4), logs4)

print("乙-6：两侧都核过不能走 → 给扇区记 1 次失败（不拍照、换下一个）")
st4._mark_unwalkable((-1, 61, 1), "water")
st4.a_det_asked = True
act = st4._w1_step(obs(yaw=st4.a_det_ang))
check("扇区被放下（sector=None）", st4.sector is None, f"sector={st4.sector}")
check("扇区失败次数 +1", st4.sectors[0]["fail"] == 1, f"fail={st4.sectors[0]['fail']}")
check("没有安排拍照", st4.tr_force is None, f"tr_force={st4.tr_force}")

print("乙-7：能走的那一格 → 照常前进、否决计数清零")
st5, _ = w1_stage()
st5.a_veto_run = 2
act = st5._w1_step(obs())
check("是前进", act[0] == 1, f"act={act}")
check("否决计数清零", st5.a_veto_run == 0, f"a_veto_run={st5.a_veto_run}")

print("乙-8：最近那棵树在水对岸 → 不锁它，改锁另一棵")
st6, _ = new_stage()
st6.map.add_face("树", "树", 0.0, 20.0, (5.0, 12.0), 100)
st6.map.add_face("树", "树", 90.0, 20.0, (12.0, 28.0), 100)
st6.map.note_water(0, 2, "湖泊", now=100)
pick = st6._pick_tree((0.5, 62.0, 0.5))
check("选中方位 90° 那棵", pick is not None and abs(pick["yaw"] - 90.0) < 1e-6, f"pick={pick}")

print("乙-9：只有一棵、而且在水对岸 → 仍要选它（不空转）")
st7, _ = new_stage()
st7.map.add_face("树", "树", 0.0, 20.0, (5.0, 12.0), 100)
st7.map.note_water(0, 2, "湖泊", now=100)
pick = st7._pick_tree((0.5, 62.0, 0.5))
check("仍然选中它", pick is not None and abs(pick["yaw"]) < 1e-6, f"pick={pick}")

print("丙-1：B 侧被否 → 不硬转、改为偏 30° 绕（先核那一格）")
import math as _m
st8, logs8 = new_stage()
st8.has_tree = True
st8.tree_yaw = 0.0
st8._mark_unwalkable((0, 61, 1), "water")
st8._start_group(0, obs())
check("否决计数 +1", st8.veto_count == 1, f"veto_count={st8.veto_count}")
check("没有立刻起动作组", st8.group is None, f"group={st8.group}")
check("选出了绕行方向", st8.b_det_ang is not None, f"b_det_ang={st8.b_det_ang}")
check("日志说要偏 30° 绕", any("偏 30° 绕" in s for s in logs8), logs8)

print("丙-2：绕行方向没对准 → 先转过去")
act = st8._w2_step(obs(yaw=0.0))
check("是转向", act[4] != 12, f"act={act}")

print("丙-3：对准后、绕行那一格还没核过 → 先低头核")
act = st8._w2_step(obs(yaw=st8.b_det_ang))
check("触发了危险检查", st8.insp_on, f"insp_on={st8.insp_on}")
check("这一拍不前进", act[0] == 0, f"act={act}")

print("丙-4：核出实心 → 走 1 格，然后回树方位")
_dfx = int(_m.floor(0.5 - _m.sin(_m.radians(st8.b_det_ang))))
_dfz = int(_m.floor(0.5 + _m.cos(_m.radians(st8.b_det_ang))))
st8.map.cell(_dfx, _dfz)["mark"].add("实")
st8.insp_on = False
act = st8._w2_step(obs(yaw=st8.b_det_ang))
check("是前进", act[0] == 1, f"act={act}")
check("绕行结束", st8.b_det_ang is None, f"b_det_ang={st8.b_det_ang}")

print("丙-5：核出水 → 换另一侧")
st9, logs9 = new_stage()
st9.has_tree = True
st9.tree_yaw = 45.0
st9._mark_unwalkable((-1, 61, 1), "water")
st9._start_group(0, obs(yaw=45.0))
_side1 = st9.b_det_side
_ang1 = st9.b_det_ang
_fx1 = int(_m.floor(0.5 - _m.sin(_m.radians(_ang1))))
_fz1 = int(_m.floor(0.5 + _m.cos(_m.radians(_ang1))))
st9.map.note_water(_fx1, _fz1, "湖泊")
st9.map.cell(_fx1, _fz1)["mark"].add("验")
st9.b_det_asked = True
act = st9._w2_step(obs(yaw=_ang1))
check("换到了另一侧", st9.b_det_side != _side1, f"side={st9.b_det_side}（原 {_side1}）")
check("仍在绕行", st9.b_det_ang is not None)

print("丙-6：近档（站定瞄准）被否 → 不绕行、原地站定")
st10, logs10 = new_stage()
st10.has_tree = True
st10.lock_band = "近"
st10.tree_yaw = 0.0
st10._mark_unwalkable((0, 61, 1), "water")
st10._start_group(0, obs())
check("没起动作组", st10.group is None, f"group={st10.group}")
check("没有绕行", st10.b_det_ang is None, f"b_det_ang={st10.b_det_ang}")
check("否决计数 +1", st10.veto_count == 1, f"veto_count={st10.veto_count}")
check("日志说原地站定", any("站定" in s for s in logs10), logs10)

print("乙-10：要迈的那一格还没核过 → 先核一次（不直接前进）")
st11, logs11 = new_stage()
st11.sector = 0
st11.accum = 0.0
st11.walk_left = 50
act = st11._w1_step(obs())
check("这一拍是 NOOP", act[0] == 0, f"act={act}")
check("发起了危险检查", st11.insp_on, f"insp_on={st11.insp_on}")
check("日志说先核一次", any("先核一次" in s for s in logs11), logs11)
check("同一格不重复核", st11._front_unknown((0.5, 62.0, 0.5), 0.0) is None)

print("乙-11：那格走过了 → 不再核，直接前进")
st12, logs12 = w1_stage()
act = st12._w1_step(obs())
check("是前进", act[0] == 1, f"act={act}")
check("没有发起检查", not st12.insp_on, f"insp_on={st12.insp_on}")

print()
if FAILS:
    print(f"FAILED: {FAILS}")
    raise SystemExit(1)
print("PASS · 全部用例")
