"""自检 · ⑧ 卡住时沿原路往回退（2026-12-03 [我] 批准）

依据 run161：卡在湖岸死角，只退 1 格 → 又撞回去，退 134 次没挪出 10 格。

规则：
  · 走过的格子记进"原路"（最近 TRAIL_MAX 格）
  · 卡住 → 选"原路往回 RETREAT_CELLS 格"那个格子当目标，转过去走过去
  · 到达（<0.7 格）或拍数超 RETREAT_MAX_TICKS → 结束，清掉扇区/绕行方向，重新选方向
  · 退路期间不走水门（原路是走过的，准心撞水是正常的）

用法：python probes/selfcheck_retreat.py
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


def make():
    said = []
    st = mod.TreeStage(ask=lambda *a, **k: "", log_count=lambda o: 0, say=said.append)
    st.step_no = 900
    st._seeded = True
    st.init_i = 16
    return st, said


def obs(pos, yaw=0.0, name="grass_block"):
    return {"position": list(pos), "orientation": {"yaw": yaw, "pitch": 0.0},
            "crosshair_hit": {"block_name": name, "block_distance": 3.0,
                              "traced_block_x": 0, "traced_block_y": 61,
                              "traced_block_z": 3},
            "inventory": [], "step": 900, "image_jpeg_base64": "",
            "last_action": {"action": [0, 0, 0, 12, 12, 0, 0, 0]},
            "craftable": [], "nearby_tools": {}}


print("⑧-0 第一次卡住不回头，同一片地方卡到第 3 次才回头")
st, said = make()
st.trail = [(i, 0) for i in range(10)]
st.stuck_same = 1
st.stuck_at = (9, 0)
act = st._corner_escape()
check("第 1 次只后退一格", act[0] == 2, act)
check("没进退路", st.retreat_left == 0, st.retreat_left)
st.stuck_same = 3
act = st._corner_escape()
check("第 3 次进了退路", st.retreat_left > 0, st.retreat_left)
check("日志说沿原路", any("沿原路往回退" in s for s in said), said[-2:])

print("⑧-1 走过的格子会记进原路")
st, said = make()
for i in range(8):
    st._step_inner(obs((0.5 + i, 62.0, 0.5)))
check("记了 8 格", len(st.trail) == 8, st.trail)
check("最后一格是当前位置", st.trail[-1] == (7, 0), st.trail[-1])

print("⑧-2 卡住 → 目标是「往回 5 格」，扇区不删、只记 1 次失败")
st, said = make()
st.trail = [(i, 0) for i in range(10)]
st.sector = 3
st._retreat_start()
check("挂上了退路", st.retreat_left > 0, st.retreat_left)
check("目标是往回第 5 格", st.retreat_to == (4, 0), st.retreat_to)
check("扇区没被删（还是 3）", st.sector == 3, st.sector)
check("扇区 3 记了 1 次失败", st.sectors[3]["fail"] == 1, st.sectors[3])
check("绕行方向已清", st.a_det_ang is None)
check("日志说沿原路往回退", any("沿原路往回退" in s for s in said), said[-2:])

print("⑧-3 退路里：先转向目标，再走")
st, said = make()
st.trail = [(i, 0) for i in range(10)]
st._retreat_start()          # 目标 (4,0) 的中心 = (4.5, 0.5)；人在 (9.5,0.5) → 要往 -x
act = st._retreat_step(obs((9.5, 62.0, 0.5), yaw=0.0))
check("先转（yaw 位不为 12）", act[4] != 12, act)
st2, _ = make()
st2.trail = [(i, 0) for i in range(10)]
st2._retreat_start()
act = st2._retreat_step(obs((9.5, 62.0, 0.5), yaw=90.0))   # 已经朝 -x
check("对准了就前进", act[0] == 1, act)

print("⑧-4 走到目标格 → 退路结束、清状态")
st, said = make()
st.trail = [(i, 0) for i in range(10)]
st._retreat_start()
act = st._retreat_step(obs((4.6, 62.0, 0.6)))     # 已经到目标格中心附近
check("返回 None（交回正常流程）", act is None, act)
check("退路清空", st.retreat_left == 0 and st.retreat_to is None)
check("日志说退路走完", any("退路走完" in s for s in said), said[-2:])

print("⑧-5 拍数超上限也会收工（防死磕）")
st, said = make()
st.trail = [(i, 0) for i in range(10)]
st._retreat_start()
act = None
for _ in range(mod.RETREAT_MAX_TICKS + 2):
    act = st._retreat_step(obs((9.5, 62.0, 0.5), yaw=90.0))   # 原地不动，永远到不了
check("最终返回 None", act is None, act)
check("退路已清空", st.retreat_left == 0, st.retreat_left)

print("⑧-6 退路期间不看水门（准心撞水也照样退）")
st, said = make()
st.trail = [(i, 0) for i in range(10)]
st._retreat_start()
act = st.step(obs((9.5, 62.0, 0.5), yaw=90.0, name="water"))
check("照样在走（没被水门拦成不动）", act[0] == 1 or act[4] != 12, act)

print("⑧-7 退路上准心打到树干 → 取消退路、锁这棵（来时路边的树别漏）")
st, said = make()
st.trail = [(i, 0) for i in range(10)]
st._retreat_start()
act = st._retreat_step(obs((9.5, 62.0, 0.5), yaw=90.0, name="wood"))
check("这一拍交回正常流程", act is None, act)
check("退路取消", st.retreat_left == 0 and st.retreat_to is None)
check("锁上这棵树", st.has_tree is True)
check("日志说退路上看到树", any("退路上准心打到木头" in s for s in said), said[-2:])

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
