"""自检 · ⑥ 锁树后"感知报无树"要连续 3 次才解锁（2026-12-03 立）

规则：锁着树的时候，感知报「无树」一次不算数，连续 TREE_MISS_MAX(3) 次才放弃这棵树；
      中途任何一次报「有树」→ 计数清零。

用法：python probes/selfcheck_losttree.py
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


WITH = ('{"树":"有","树干位置":"正中","树干高低":"中","远近":"中","水":"无",'
        '"危险":"无","群系":"森林","交界":"无","地形":"平地","地形位置":"正中"}')
WITHOUT = ('{"树":"无","水":"无","危险":"无","群系":"森林","交界":"无",'
           '"地形":"平地","地形位置":"正中"}')


def obs(pos=(0.5, 62.0, 0.5), yaw=0.0):
    return {"position": list(pos), "orientation": {"yaw": yaw, "pitch": 0.0},
            "crosshair_hit": {"block_name": "grass_block", "block_distance": 5.0,
                              "traced_block_x": 0, "traced_block_y": 61,
                              "traced_block_z": 5},
            "inventory": [], "step": 300, "image_jpeg_base64": "",
            "last_action": {"action": [1, 0, 0, 12, 12, 0, 0, 0]},
            "craftable": [], "nearby_tools": {}}


def stage(reply):
    said = []

    def ask(prompt, image=None):
        return reply

    st = mod.TreeStage(ask=ask, log_count=lambda o: 0, say=said.append)
    st.step_no = 300
    st.has_tree = True
    st.lock_band = "中"
    st.tree_yaw = 0.0
    return st, said


print("⑥-1 锁着树时，报一次「无」不解锁")
st, said = stage(WITHOUT)
st._perceive(obs())
check("树还锁着", st.has_tree is True)
check("漏报计数 = 1", st.tree_miss_n == 1, st.tree_miss_n)
check("日志说「还锁着」", any("还锁着" in s for s in said), said[-2:])

print("⑥-2 连报两次「无」仍不解锁")
st._perceive(obs())
check("树还锁着", st.has_tree is True)
check("漏报计数 = 2", st.tree_miss_n == 2, st.tree_miss_n)

print("⑥-3 第 3 次「无」→ 才解锁")
st._perceive(obs())
check("解锁了", st.has_tree is False)
check("计数清零", st.tree_miss_n == 0, st.tree_miss_n)
check("日志说放弃这棵树", any("放弃这棵树" in s for s in said), said[-2:])

print("⑥-4 中途报一次「有」→ 计数清零，重新数")
st, said = stage(WITH)
st._perceive(obs())
check("还是锁着", st.has_tree is True)
st2, said2 = stage(WITHOUT)
st2._perceive(obs())
st2._perceive(obs())
check("连报 2 次，计数 = 2", st2.tree_miss_n == 2, st2.tree_miss_n)
st2.ask = lambda p, image=None: WITH
st2._perceive(obs())
check("报了一次「有」→ 计数清零", st2.tree_miss_n == 0, st2.tree_miss_n)
check("树还锁着", st2.has_tree is True)

print("⑥-5 本来就没锁树 → 报「无」不会去数（不刷屏）")
st, said = stage(WITHOUT)
st.has_tree = False
st._perceive(obs())
check("计数仍是 0", st.tree_miss_n == 0, st.tree_miss_n)
check("没有「还锁着」的日志", not any("还锁着" in s for s in said), said)

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
