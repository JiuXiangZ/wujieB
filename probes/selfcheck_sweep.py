"""自检 · ⑦ 砍完扫一圈 + 感知一次重问（2026-12-03 [我] 批准）

⑦-1 砍完一棵 → 下一拍开始扫（init_i 归零、sweep_mode=True）
⑦-2 扫到的读数里有 8 格内木头 → 直接锁最近那棵（不看模型）
⑦-3 扫一圈没木头 → 不锁，回 A
乙    感知第一次说"无"、第二次说"有" → 用第二次的答案（共 2 次调用）
乙-2  两次都说"无" → 也只问 2 次，不超

用法：python probes/selfcheck_sweep.py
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


WITH = ('{"树":"有","树干位置":"正中","树干高低":"中","远近":"近","水":"无",'
        '"危险":"无","群系":"森林","交界":"无","地形":"平地","地形位置":"正中"}')
WITHOUT = ('{"树":"无","水":"无","危险":"无","群系":"森林","交界":"无",'
           '"地形":"平地","地形位置":"正中"}')


def make(replies):
    said, calls = [], {"n": 0}

    def ask(prompt, image=None):
        i = min(calls["n"], len(replies) - 1)
        calls["n"] += 1
        return replies[i]

    st = mod.TreeStage(ask=ask, log_count=lambda o: 0, say=said.append)
    st.step_no = 500
    return st, said, calls


POS = (0.5, 62.0, 0.5)


def obs(step=500):
    return {"position": list(POS), "orientation": {"yaw": 0.0, "pitch": 0.0},
            "crosshair_hit": {"block_name": "grass_block", "block_distance": 5.0,
                              "traced_block_x": 0, "traced_block_y": 61,
                              "traced_block_z": 5},
            "inventory": [], "step": step, "image_jpeg_base64": "",
            "last_action": {"action": [1, 0, 0, 12, 12, 0, 0, 0]},
            "craftable": [], "nearby_tools": {}}


print("⑦-1 砍完一棵 → 下一拍开始扫（16 拍）")
st, said, calls = make([WITHOUT])
st._seeded = True
st.init_i = 16
st.init_base = 0.0
st.sweep_pending = True      # 模拟"刚砍完一棵"
st._step_inner(obs())
check("sweep_mode 打开", st.sweep_mode is True)
check("init_i 从 0 重新开始（已记下第 1 条读数）", st.init_i == 1, st.init_i)
check("读数表新建了（只有 1 条）", len(st.init_readings) == 1, st.init_readings)
check("日志说砍完扫一圈", any("砍完一棵" in s and "扫一圈" in s for s in said), said[-3:])

print("⑦-2 扫到 3 米处的木头 → 直接锁最近那棵")
st, said, calls = make([WITHOUT])
st.sweep_mode = True
st.init_i = 15
st.init_base = 0.0
st.init_readings = [
    {"方向": 45.0, "俯仰": 0.0, "格": (0, 61, 5), "名": "grass_block", "读": 5.0},
    {"方向": 90.0, "俯仰": 0.0, "格": (6, 61, 0), "名": "wood", "读": 7.2},
    {"方向": 135.0, "俯仰": 0.0, "格": (2, 61, -1), "名": "log", "读": 3.3},
]
st._lock_from_sweep()
check("锁上了", st.has_tree is True)
check("锁的是更近的那棵（3.3 < 7.2）", abs(st.tree_yaw - 135.0) < 1e-6, st.tree_yaw)
check("远近档是近", st.lock_band == "近", st.lock_band)
check("日志说扫一圈找到木头", any("扫一圈找到木头" in s for s in said), said[-2:])

print("⑦-3 扫一圈没木头 → 不锁")
st, said, calls = make([WITHOUT])
st.init_readings = [
    {"方向": 0.0, "俯仰": 0.0, "格": None, "名": "none_in_range", "读": None},
    {"方向": 45.0, "俯仰": 0.0, "格": (1, 61, 1), "名": "grass_block", "读": 2.0},
]
st._lock_from_sweep()
check("没锁", st.has_tree is False)
check("日志说没看到木头", any("都没看到 8 格内的木头" in s for s in said), said[-2:])

print("乙 感知：第一次无、第二次有 → 用第二次，共 2 次调用")
st, said, calls = make([WITHOUT, WITH])
st._perceive(obs())
check("调用了 2 次", calls["n"] == 2, calls["n"])
check("锁上树了", st.has_tree is True)
check("日志说重问一次", any("重问一次" in s for s in said), said[:4])

print("乙-2 两次都说无 → 也只问 2 次")
st, said, calls = make([WITHOUT, WITHOUT])
st.has_tree = True
st.lock_band = "中"
st._perceive(obs())
check("调用了 2 次（不是 3 次）", calls["n"] == 2, calls["n"])
check("日志说两次都没报出树", any("两次都没报出树" in s for s in said), said[-3:])

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
