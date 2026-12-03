"""零成本自检台 · 动作组每迈一拍前查「下一格是否被封」（[我] 2026-12-03 批准，方案 A）

真机现场（world-abarfxu_，seed 46 重跑，步 203~222）：
  步 204 危险检查已判 (123,192) 是水、也写进地图，
  可「前进一格」动作组（0 号）已经开跑；组内不复查 → 人一路走进水里，
  之后 841 拍泡在原地（y 62~63 浮沉、四周全是水、所有方向又被自己否掉）。

修法：动作组每迈一拍之前，用坐标算出「要走进去的那一格」，查一次封路标记；
命中就当场中断这个组，这一拍不迈。拦在唯一出口 → 不管标记是哪一处写进去的都生效。

用法：python probes/selfcheck_walk_guard.py
"""
import importlib.util
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "tree_stage.py")
spec = importlib.util.spec_from_file_location("tree_stage_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def new_stage():
    return mod.TreeStage(ask=lambda p, i="": "", log_count=lambda o: 0,
                         say=lambda m: None)


def obs(x, z, yaw, y=51.0):
    return {
        "position": [float(x), float(y), float(z)],
        "orientation": {"yaw": float(yaw), "pitch": 0.0},
        "crosshair_hit": {"block_name": "stone", "block_distance": 1.0,
                          "traced_block_x": None, "traced_block_y": None,
                          "traced_block_z": None, "harvest_level": 0,
                          "is_tool_not_required": True, "range_meters": 10},
        "inventory": [], "health": 20.0, "image_jpeg_base64": "",
        "noop_action": list(mod.NOOP), "step": 0, "step_limit": None,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "last_action": None,
    }


def run_group(stage, g, observation, walk_n=9):
    stage.group = g
    stage.walk_n = walk_n
    stage.group_steps = 0
    stage.grp_from = tuple(observation["position"])
    return stage._exec(observation)


def main():
    ok = 0
    total = 0

    # A · 真机那一幕：前方一格被标水 → 前进组必须当场中断，不得迈
    total += 1
    st = new_stage()
    st.step_no = 210
    st._mark_unwalkable((123, 62, 192), "water")
    o = obs(123.5, 191.5, 0.0)          # 朝 +z，前方那格 = (123,192)
    a = run_group(st, 0, o)
    cond = a is None and st.group is None
    print(f"[A] 前方那格是核过的水：动作={a}、组={st.group}（期望 None/None）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # B · 前方干净 → 照常前进
    total += 1
    st = new_stage()
    st.step_no = 210
    o = obs(123.5, 191.5, 0.0)
    a = run_group(st, 0, o)
    cond = a is not None and a[0] == 1 and st.group == 0
    print(f"[B] 前方干净：动作={a}（期望 [1,...] 且组还在）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # C · 后退组：身后那格是水 → 中断（不能往水里退）
    total += 1
    st = new_stage()
    st.step_no = 210
    st._mark_unwalkable((123, 62, 190), "water")
    o = obs(123.5, 191.5, 0.0)          # 朝 +z，身后 = (123,190)
    a = run_group(st, 14, o)
    cond = a is None and st.group is None
    print(f"[C] 身后那格是核过的水：动作={a}（期望 None）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # D · 后退组：只有前方是水，身后干净 → 允许退
    total += 1
    st = new_stage()
    st.step_no = 210
    st._mark_unwalkable((123, 62, 192), "water")
    o = obs(123.5, 191.5, 0.0)
    a = run_group(st, 14, o)
    cond = a is not None and a[0] == 2
    print(f"[D] 只有前方是水、身后干净：动作={a}（期望 [2,...] 后退）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # E · 左移组：左边那格是水 → 中断
    #   注：本代码里 front_cell(pos, yaw−90) 才是「左」，yaw=0（朝 +z）时左 = +x → (124,191)
    total += 1
    st = new_stage()
    st.step_no = 210
    st._mark_unwalkable((124, 62, 191), "water")
    o = obs(123.5, 191.5, 0.0)
    a = run_group(st, 1, o)
    cond = a is None and st.group is None
    print(f"[E] 左边那格是核过的水：动作={a}（期望 None）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # E2 · 只有「右」那格是水 → 左移不受影响（别误拦）
    total += 1
    st = new_stage()
    st.step_no = 210
    st._mark_unwalkable((122, 62, 191), "water")      # yaw=0 时右 = −x
    o = obs(123.5, 191.5, 0.0)
    a = run_group(st, 1, o)
    cond = a is not None and a[1] == 1
    print(f"[E2] 只有右那格是水：左移动作={a}（期望 [0,1,...] 照常）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # F · 感知「猜」出来的水（没核过）不许封路 → 照常前进
    total += 1
    st = new_stage()
    st.step_no = 210
    st.map.note_water(123, 192, "water", now=210)     # 只记猜的，没有「验」
    o = obs(123.5, 191.5, 0.0)
    a = run_group(st, 0, o)
    cond = a is not None and a[0] == 1
    print(f"[F] 只是猜出来的水（无「验」）：动作={a}（期望照常前进）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # G · 9 格之外的封路不作数（精度红线：8 格内才算事实）
    total += 1
    st = new_stage()
    st.step_no = 210
    st._mark_unwalkable((123, 62, 200), "water")      # 距今 8.5 格
    o = obs(123.5, 191.5, 0.0)
    a = run_group(st, 0, o)
    cond = a is not None and a[0] == 1
    print(f"[G] 封路格在 8 格外：动作={a}（期望照常前进）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
