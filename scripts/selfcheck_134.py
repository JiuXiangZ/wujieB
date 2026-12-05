"""自检 · 134 加固（2026-12-03 批准的三条）

① 感知不再重问：一次感知只问一遍（以前最多问 3 遍）
② 人在原地换扇区不拍照：位移 < SNAP_MOVE_MIN 格就不安排拍照
③ 走不动时别数扇区：同一扇区里挪不到 SECTOR_MOVE_MIN 格 → 先本地后退一格，
   连续 SECTOR_STUCK_MAX 次才放行换扇区

用法：python probes/selfcheck_134.py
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


def obs(pos=(0.5, 62.0, 0.5), yaw=0.0, hit=(0, 61, 1), name="grass_block"):
    return {"position": list(pos), "orientation": {"yaw": yaw, "pitch": 0.0},
            "crosshair_hit": {"block_name": name, "block_distance": 1.0,
                              "traced_block_x": hit[0], "traced_block_y": hit[1],
                              "traced_block_z": hit[2]}}


NO_TREE = ('{"树":"无","水":"无","危险":"无","群系":"森林","交界":"无",'
           '"地形":"平地","地形位置":"正中"}')

# ── ① 一次感知只问一遍 ───────────────────────────────────────────
print("① 感知只问一遍")
asked = []


def ask_once(prompt, image=None):
    asked.append(prompt)
    return NO_TREE


logs1 = []
st1 = mod.TreeStage(ask=ask_once, log_count=0, say=logs1.append)
st1._perceive(obs())
check("最多只问 2 遍（1 次重问保底，不再是 3 遍）", len(asked) == mod.PERCEIVE_ASK_MAX, f"calls={len(asked)}")
check("日志里不再出现「重问（第」", not any("重问（第" in s for s in logs1), logs1[-3:])
check("有记下拍照位置 last_snap_pos", st1.last_snap_pos is not None, st1.last_snap_pos)

# ── ② 原地换扇区不拍照 ──────────────────────────────────────────
print("② 原地换扇区不拍照")
st2 = mod.TreeStage(ask=lambda *a, **k: NO_TREE, log_count=0, say=[].append)
st2.last_snap_pos = (0.5, 0.5)          # 上次拍照就站在这里
st2._w1_step(obs())                     # 会挑一个扇区
check("人在原地 → 没安排拍照", st2.tr_force is None, f"tr_force={st2.tr_force}")
check("扇区确实选出来了", st2.sector is not None, st2.sector)

st3 = mod.TreeStage(ask=lambda *a, **k: NO_TREE, log_count=0, say=[].append)
st3.last_snap_pos = (100.0, 100.0)      # 上次拍照在 140 格外
st3.last_snap_sector = 7                # 强制"换了新扇区"
st3._w1_step(obs())
check("挪远了 → 安排拍照", st3.tr_force == "到扇区边界", f"tr_force={st3.tr_force}")

# ── ③ 走不动不数扇区 ───────────────────────────────────────────
print("③ 走不动时先后退、不记扇区失败")
st4 = mod.TreeStage(ask=lambda *a, **k: NO_TREE, log_count=0, say=[].append)
st4.sector = 3
st4.sector_pos = (0.5, 0.5)             # 进扇区就站在这里
acts = []
for i in range(1, mod.SECTOR_STUCK_MAX + 1):
    act = st4._sector_fail((0.55, 62.0, 0.5), "不该记的账")
    acts.append(act)
check("第 1 次就是「后退一格」", acts[0][0] == 2, acts[0])
check("前 3 次都没换扇区", st4.sector == 3, f"sector={st4.sector}")
check("前 3 次都没记失败", st4.sectors[3]["fail"] == 0, st4.sectors[3])
check("原地计数叠到 3", st4.sector_stuck == mod.SECTOR_STUCK_MAX, st4.sector_stuck)
act = st4._sector_fail((0.55, 62.0, 0.5), "放行换扇区")
check("第 4 次才换扇区", st4.sector is None, f"sector={st4.sector}")
check("第 4 次记 1 次失败", st4.sectors[3]["fail"] == 1, st4.sectors[3])
check("第 4 次不再是后退", act[0] == 0, act)

st5 = mod.TreeStage(ask=lambda *a, **k: NO_TREE, log_count=0, say=[].append)
st5.sector = 5
st5.sector_pos = (0.5, 0.5)
st5._sector_fail((0.5 + mod.SECTOR_MOVE_MIN + 0.1, 62.0, 0.5), "挪动了，照旧记账")
check("挪够了 → 立刻换扇区", st5.sector is None, f"sector={st5.sector}")
check("挪够了 → 记 1 次失败", st5.sectors[5]["fail"] == 1, st5.sectors[5])

print()
if FAILS:
    print("失败：", FAILS)
    raise SystemExit(1)
print("全部通过")
