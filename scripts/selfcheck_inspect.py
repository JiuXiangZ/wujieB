"""自检 · #14 危险检查（2026-11-30 定稿版）

规则（[我] 定）：
  · 先垂直看「前方那一列的地板」（y−1 格中心）
  · 读到 y 或 y−1：水 → 不可以往前；实心 → 可走
  · 读不到（前方低了一层）→ 再低头 1 档（15°）看一眼：
        y−2 是实心 → 可走；是水 → 不可以往前；还读不到 → 判摔落
  · （y−2 平时被地板挡着，只有 y−1 是空的时候才看得见）

用法：python probes/selfcheck_inspect.py
"""
import importlib.util
import math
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


def obs(pos, yaw, hit, name, pitch=0.0):
    return {"position": list(pos), "orientation": {"yaw": yaw, "pitch": pitch},
            "crosshair_hit": {"block_name": name, "block_distance": 1.0,
                              "traced_block_x": hit[0], "traced_block_y": hit[1],
                              "traced_block_z": hit[2]}}


def new_stage():
    logs = []
    st = mod.TreeStage(ask=lambda *a, **k: "", log_count=0, say=logs.append)
    st.insp_on = True
    return st, logs


def run(hit, name, pos=(0.5, 62.0, 0.5), yaw=0.0, pitch0=0.0, follow=True, frames=24):
    """hit 可以是格子元组，也可以是 f(pitch) → 格子元组（模拟"不同俯仰看到不同东西"）"""
    st, logs = new_stage()
    pitch = pitch0
    n = 0
    for _ in range(frames):
        h = hit(pitch) if callable(hit) else hit
        act = st._inspect_step(obs(pos, yaw, h, name, pitch))
        n += 1
        if not st.insp_on:
            break
        if follow and act is not None and act[3] != 12:
            pitch += (act[3] - 12) * 15.0     # 动作是"相对转多少"，12 = 不动
    return st, logs, n


print("用例 1：水在脚踩层 y（浅坑/湖面）→ 不可以往前")
st, logs, n = run((0, 62, 1), "water")
check("结束检查", not st.insp_on)
check("地图该列标成水", st.map.cell(0, 1)["water"] > 0, f"cell={st.map.cell(0, 1)}")
check("步号 0（永久有效）", st.map.cell(0, 1)["step"] == 0)
check("日志说不可以往前", any("不可以往前" in s for s in logs), logs)

print("用例 2：水在地板层 y−1 → 不可以往前")
st, logs, n = run((0, 61, 1), "water")
check("结束检查", not st.insp_on)
check("地图该列标成水", st.map.cell(0, 1)["water"] > 0)
check("日志说不可以往前", any("不可以往前" in s for s in logs), logs)

print("用例 3：平地干草（地板实心）→ 可走")
st, logs, n = run((0, 61, 1), "grass_block")
check("结束检查", not st.insp_on)
check("没被标成水/危险", not (st.map.cell(0, 1)["water"] or st.map.cell(0, 1)["danger"]))
check("标了「实」", "实" in st.map.cell(0, 1)["mark"])
check("日志说可走", any("可走" in s for s in logs), logs)

print("用例 4：一格台阶（脚踩层是实心方块）→ 可走")
st, logs, n = run((0, 62, 1), "dirt")
check("结束检查", not st.insp_on)
check("标了「实」", "实" in st.map.cell(0, 1)["mark"])
check("日志说可走", any("可走" in s for s in logs), logs)

print("用例 5：8 拍一直没对准 → 结论不明，什么都不标")
st, logs, n = run((5, 60, 5), "grass_block", pitch0=0.0, follow=False)
check("结束检查", not st.insp_on)
check("拍数 = 9（调俯仰 8 拍后收工）", n == 9, f"n={n}")
check("没有标水/危险", not (st.map.cell(0, 1)["water"] or st.map.cell(0, 1)["danger"]))
check("日志说结论不明", any("结论不明" in s for s in logs), logs)

print("用例 6：下一格低一层（低一格那一层看得见）→ 可走")
st, logs, n = run(lambda p: (0, 60, 1) if p >= 75 else (0, 58, 2), "grass_block")
check("结束检查", not st.insp_on)
check("走的是『再低头一档』这条", any("再低头一档" in s for s in logs), logs)
check("没被标成危险", not (st.map.cell(0, 1)["water"] or st.map.cell(0, 1)["danger"]),
      f"cell={st.map.cell(0, 1)}")
check("标了「实」", "实" in st.map.cell(0, 1)["mark"])
check("日志说可走", any("可走" in s for s in logs), logs)

print("用例 7：低两层以上（再低头也读不到）→ 判摔落")
st, logs, n = run((0, 58, 1), "grass_block")
check("结束检查", not st.insp_on)
check("走的是『再低头一档』这条", any("再低头一档" in s for s in logs), logs)
check("地图该列标成坠落", st.map.cell(0, 1)["danger"] > 0, f"cell={st.map.cell(0, 1)}")
check("步号 0（永久有效）", st.map.cell(0, 1)["step"] == 0)
check("日志说判摔落", any("判摔落" in s for s in logs), logs)

print("用例 8：水在再低一层（低一层的水坑）→ 不可以往前")
st, logs, n = run(lambda p: (0, 60, 1) if p >= 75 else (0, 58, 2), "water")
check("结束检查", not st.insp_on)
check("地图该列标成水", st.map.cell(0, 1)["water"] > 0, f"cell={st.map.cell(0, 1)}")
check("日志说不可以往前", any("不可以往前" in s for s in logs), logs)

print("用例 9：低头档位与前方那一列（yaw=0 → 前方 (0,1)；yaw=90 → 前方 (−1,0)）")
st, logs = new_stage()
act = st._inspect_step(obs((0.5, 62.0, 0.5), 0.0, (5, 60, 5), "grass_block", 0.0))
check("动作长度 8", isinstance(act, list) and len(act) == 8)
check("在低头（act[3] > 12 = 俯仰档往下）", act[3] > 12, f"act={act}")
check("三层 = 脚踩(0,62,1) / 地板(0,61,1) / 再低一层(0,60,1)",
      st.insp_top == (0, 62, 1) and st.insp_cell == (0, 61, 1) and st.insp_low == (0, 60, 1),
      f"top={st.insp_top} floor={st.insp_cell} low={st.insp_low}")
check("先看地板（第 0 阶段）", st.insp_stage == 0, f"stage={st.insp_stage}")
st2, _ = new_stage()
st2._inspect_step(obs((0.5, 62.0, 0.5), 90.0, (5, 60, 5), "grass_block", 0.0))
check("yaw=90 → 前方列 = (−1,0)", st2.insp_top == (-1, 62, 0), f"top={st2.insp_top}")

print("用例 10：读到的是自己脚下那格 → 按坐标往前挪（不跨出格子），贴到边界就收工")
st, logs = new_stage()
pz = 0.5
acts = []
for _ in range(12):
    own = (0, 62, int(math.floor(pz)))
    act = st._inspect_step(obs((0.5, 62.0, pz), 0.0, own, "grass_block", 0.0))
    acts.append(act)
    if not st.insp_on:
        break
    if act[0] == 1:
        pz += 0.12
check("第一次是前进 1 拍", acts[0][0] == 1, f"act={acts[0]}")
check("不改朝向/俯仰", acts[0][3] == 12 and acts[0][4] == 12, f"act={acts[0]}")
check("日志说被自己挡住、在往前挪", any("被自己挡住" in s for s in logs), logs)
check("没有跨出格子（z < 1.0）", pz < 1.0, f"pz={pz:.2f}")
check("贴到边界后收工、结论不明",
      (not st.insp_on) and any("结论不明" in s for s in logs), logs)

print("用例 11：已经贴边（离边界 0.10 格）→ 不前移，直接结论不明")
st, logs = new_stage()
act = st._inspect_step(obs((0.5, 62.0, 0.90), 0.0, (0, 62, 0), "grass_block", 0.0))
check("没有前进", act[0] == 0, f"act={act}")
check("收工了", not st.insp_on, f"insp_on={st.insp_on}")
check("日志说不再前移", any("不再前移" in s for s in logs), logs)

print()
if FAILS:
    print(f"FAILED: {FAILS}")
    raise SystemExit(1)
print("PASS · 全部 11 个用例")
