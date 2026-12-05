"""自检 · ④ 卡住后"往哪边绕"交模型裁决（2026-12-03 [我] 批准）

规则：卡住 → 本地后退一格（不变）→ 下一拍把**画面**发给模型，只说
「往亮的方向、往户外走，只回一个字：左 或 右」→ 按它选的边走向轴绕行。
同一格只问一次；答不出就本地左先右后兜底。

用法：python probes/selfcheck_side.py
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
            "inventory": [], "step": 100, "image_jpeg_base64": "IMG",
            "last_action": {"action": [1, 0, 0, 12, 12, 0, 0, 0]},
            "craftable": [], "nearby_tools": {}}


def make(reply):
    said, asked = [], []

    def ask(prompt, image=None):
        asked.append((prompt, image))
        if isinstance(reply, Exception):
            raise reply
        return reply

    st = mod.TreeStage(ask=ask, log_count=lambda o: 0, say=said.append)
    st.init_i = 16
    st._seeded = True
    return st, said, asked


print("④-1 后退一格 → 记住了「下拍要问模型」")
st, said, asked = make("右")
act = st._corner_escape()
check("这一拍是后退", act[0] == 2, act)
check("标记了要问模型", st.side_pending is True)

print("④-2 下一拍：发画面 + 只问左右，模型回「右」")
act = st._step_inner(obs())
check("这一拍不动（等裁决）", act[0] == 0 and act[1] == 0, act)
check("问了 1 次模型", len(asked) == 1, len(asked))
check("提示词是「往亮的方向、往户外走」",
      "往亮的方向" in asked[0][0] and "往户外走" in asked[0][0], asked[0][0][:40])
check("提示词没提准心", "准心" not in asked[0][0])
check("把画面带上了", asked[0][1] == "IMG", asked[0][1])
check("记下往右", st.side_want == "右", st.side_want)
check("标记已消费", st.side_pending is False)

print("④-3 同一格再卡一次 → 不再问模型，沿用上次")
st, said, asked = make("右")
st._corner_escape()
st._step_inner(obs())
st._corner_escape()
st._step_inner(obs())
check("整轮只问了 1 次", len(asked) == 1, len(asked))
check("仍然往右", st.side_want == "右", st.side_want)

print("④-4 模型答不出 → 不猜，交给本地兜底；同一格也不再问")
st, said, asked = make("我不确定")
st._corner_escape()
st._step_inner(obs())
check("side_want 保持空", st.side_want is None, st.side_want)
check("日志说了兜底", any("兜底" in s for s in said), said[-2:])
st._corner_escape()
st._step_inner(obs())
check("同一格总共只问了 1 次", len(asked) == 1, len(asked))

print("④-5 绕行时优先走模型选的那边")
st, said, asked = make("右")
st.side_want = "右"
ang = st._a_detour_start((0.5, 62.0, 0.5), 0.0)
check("选了右边的轴 90°", ang == 90.0, ang)
check("用完清空", st.side_want is None, st.side_want)

st, said, asked = make("左")
st.side_want = "左"
ang = st._a_detour_start((0.5, 62.0, 0.5), 0.0)
check("选了左边的轴 270°", ang == 270.0, ang)

st, said, asked = make("右")
st.side_want = None
ang = st._a_detour_start((0.5, 62.0, 0.5), 0.0)
check("没裁决时照老规矩（左先）", ang == 270.0, ang)

print("④-6 模型没给左右字 → 走本地兜底（不崩）")
st, said, asked = make(Exception("boom"))
st._corner_escape()
try:
    act = st._step_inner(obs())        # _call 内部会吞掉异常
    ok = act is not None
except Exception as exc:
    ok = False
    print("   抛异常：", exc)
check("调用失败也不崩", ok)
check("side_want 仍是空", st.side_want is None, st.side_want)

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
