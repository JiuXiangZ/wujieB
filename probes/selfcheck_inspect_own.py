"""自检 · 危险检查"命中自己那一列 = 换档条件"（2026-12-03 [我] 批准）

规则：低头那几档射线打到自己那一列（水/雪层/脚下地板）时，**这本身就是"角度不对"**，
      先换一档没试过的俯角再看（75/60/45 里离当前最近的），最多换 3 档；
      都试过还打到自己 → 才回到老规矩（往前挪 / 结论不明）。

用法：python probes/selfcheck_inspect_own.py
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


def obs(pos, yaw, hit, name, pitch):
    return {"position": list(pos), "orientation": {"yaw": yaw, "pitch": pitch},
            "crosshair_hit": {"block_name": name, "block_distance": 1.0,
                              "traced_block_x": hit[0], "traced_block_y": hit[1],
                              "traced_block_z": hit[2]}}


POS = (0.5, 62.0, 0.5)
OWN = (0, 62, 0)            # 自己那一列
FRONT = (0, 61, 1)          # 前方那一列的地板


def stage():
    logs = []
    st = mod.TreeStage(ask=lambda *a, **k: "", log_count=0, say=logs.append)
    st.insp_on = True
    st.insp_cell = FRONT
    st.insp_top = (0, 62, 1)
    st.insp_low = (0, 60, 1)
    st.insp_stage = 0
    return st, logs


def loop(hit_of, name, pitch0=0.0, frames=12):
    """按动作里给的俯仰差，真的把 pitch 改掉（模拟环境执行），直到核对结束。"""
    st, logs = stage()
    pitch = pitch0
    acts = []
    for _ in range(frames):
        act = st._inspect_step(obs(POS, 0.0, hit_of(pitch), name, pitch))
        acts.append(act)
        if not st.insp_on:
            break
        if act[3] != 12:
            pitch += (act[3] - 12) * 15.0
    return st, logs, pitch, acts


print("① 命中自己那一列（草）→ 第一拍是**打掉它**，不是换档、也不是前进")
st, logs, pitch, acts = loop(lambda th: OWN, "grass")
check("第一拍是攻击（3 号位）", acts[0][5] == 3, acts[0])
check("日志说脚下的草挡住射线、先打掉",
      any("挡住射线" in s and "打掉" in s for s in logs), logs[:3])
check("连打不超过 3 次", sum(1 for a in acts if a[5] == 3) <= 3,
      [a for a in acts if a[5] == 3])

print("①b 命中自己那一列（雪层）→ 同样是打掉")
st, logs, pitch, acts = loop(lambda th: OWN, "snow_layer")
check("第一拍是攻击", acts[0][5] == 3, acts[0])

print("①c 命中自己那一列（实心草方块，打不掉）→ 走换档")
st, logs, pitch, acts = loop(lambda th: OWN if th < 75 else FRONT, "grass_block")
check("第一拍换了俯角", acts[0][3] != 12, acts[0])
check("换到 75° 后看到了前方地板、核对收工", not st.insp_on,
      f"pitch={pitch} insp_on={st.insp_on}")

print("② 命中自己那一列（水）→ 直接判「是水、不可以往前」，不进结论不明")
st, logs, pitch, acts = loop(lambda th: OWN, "water")
check("不再换档空转", acts[0][3] == 12, acts[0])
check("这一拍站住", acts[0][0] == 0 and acts[0][5] == 0, acts[0])
check("核对结束（不再追问）", not st.insp_on, st.insp_on)
check("日志说「水就在脚下 → 前方是水」",
      any("水就在脚下" in s for s in logs), logs[:3])
check("前方那一格被标成不能走", st.map.blocked(0.5, 1.5, st.step_no, POS),
      st.map.cell(0, 1))

print("③ 三档都试过还打到自己 → 回到老规矩（往前挪/结论不明），不再空换")
st, logs, pitch, acts = loop(lambda th: OWN, "grass_block", frames=20)
switch_n = sum(1 for a in acts if a[3] != 12)
check("换档不超过 3 次", switch_n <= 3, switch_n)
check("之后有非换档动作（前进或站住）",
      any(a[3] == 12 for a in acts[1:]), acts)

print("④ 已经换过的那一档不会再来一遍")
st, logs, pitch, acts = loop(lambda th: OWN, "grass_block")
angles = []
p = 0.0
for a in acts:
    if a[3] != 12:
        p += (a[3] - 12) * 15.0
        angles.append(p)
check("走过的档位不重复", len(angles) == len(set(angles)), angles)

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
