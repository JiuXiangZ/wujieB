"""自检 · 绕行"走满 2 格不马上回头，再沿同方向走 3 格"（2026-12-03 [我] 批准）

依据 run158 录像：顶着土墙只绕 2 格就回原方向 → 换个距离又撞同一面墙，900 拍没上去。

用法：python probes/selfcheck_det.py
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


def obs(pos=(0.5, 62.0, 0.5), yaw=0.0):
    return {"position": list(pos), "orientation": {"yaw": yaw, "pitch": 0.0},
            "crosshair_hit": {"block_name": "grass_block", "block_distance": 3.0,
                              "traced_block_x": 0, "traced_block_y": 61,
                              "traced_block_z": 3},
            "inventory": [], "step": 700, "image_jpeg_base64": "",
            "last_action": {"action": [1, 0, 0, 12, 12, 0, 0, 0]},
            "craftable": [], "nearby_tools": {}}


def stage_A():
    said = []
    st = mod.TreeStage(ask=lambda *a, **k: "", log_count=lambda o: 0, say=said.append)
    st.step_no = 700
    st.has_tree = False
    st.sector = 0
    st.accum = 0.0
    st.walk_left = 50
    st.a_det_ang = 0.0          # 正在绕行，方向 = 正 +z
    st.a_det_side = "右"
    st.a_det_need = 1           # 还差 1 格就走满
    st.map.visit(0, 1)          # 绕行那一格"走过"，核过是实心
    return st, said


print("绕行第 2 格走完：不回头，改成再走 3 格")
st, said = stage_A()
act = st._w1_step(obs())
check("这一拍在走", act[0] == 1, act)
check("绕行还在继续（没清掉方向）", st.a_det_ang is not None, st.a_det_ang)
check("延长到 3 格", st.a_det_need == mod.DET_EXTRA, st.a_det_need)
check("标记已延长过", st.a_det_ext is True)
check("日志说再走 3 格", any("再走 %d 格" % mod.DET_EXTRA in s for s in said), said[-2:])

print("延长的那 3 格走完 → 才回原方向")
st, said = stage_A()
st.a_det_ext = True
st.a_det_need = 1
act = st._w1_step(obs())
check("这一拍仍在走", act[0] == 1, act)
check("绕行方向清掉", st.a_det_ang is None, st.a_det_ang)
check("延长标记复位", st.a_det_ext is False)
check("日志说一共走了 5 格", any("一共往外走了 %d 格" % (mod.DET_CELLS + mod.DET_EXTRA) in s
                               for s in said), said[-2:])

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
