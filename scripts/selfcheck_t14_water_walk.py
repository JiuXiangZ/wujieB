"""selfcheck_t14_water_walk —— 走点组遇到「前方是水」时的行为自检（0 次模型调用）。

背景（[我] 2026-11-26）：W1 扇区走路用 `Skills` 的走点组，这个函数**之前一行水检查都没有**，
后来补水检查时又写错返回值形状（返回动作列表而不是 `(动作, 回报)`），导致 agent 在
`step≈1288` 崩溃两次（`ValueError: too many values to unpack`）。

本自检专门锁死这两件事：
  1. 走点组遇到水**必须**先低头检查（第一条动作的俯仰不是平视）；
  2. 处理函数**必须**返回 `(动作, 回报)` 二元组，且动作是 8 个整数。
"""

import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "wujie-world-starter"))


def load_agent():
    path = os.path.join(ROOT, "agent", "exp-craft", "agent.py")
    spec = importlib.util.spec_from_file_location("ag_t14", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def obs_water(step=10):
    """前方准心命中 water 的假观测。"""
    return {
        "position": [0.0, 64.0, 0.0],
        "orientation": {"yaw": 0.0, "pitch": 0.0},
        "crosshair_hit": {"block_name": "water", "block_distance": 2.0,
                          "traced_block_x": 0, "traced_block_y": 63,
                          "traced_block_z": 2},
        "step": step,
    }


def main():
    ok = True
    mod = load_agent()

    sk = mod.Skills()
    sk.world = mod.WorldMap()
    obs = obs_water()

    started = sk.start("Walk_to_point", obs, x=0, z=10)
    print(f"1 走点组启动 = {started}（期望 True）")
    if not started:
        print("  ✗ 走点组没启动起来")
        return 1

    out = sk.step(obs)
    shape_ok = (isinstance(out, tuple) and len(out) == 2
                and isinstance(out[0], list) and len(out[0]) == 8)
    print(f"2 返回形状 = {type(out).__name__}/{len(out) if isinstance(out, tuple) else '-'}"
          f"（期望 tuple 且长度为 2、动作 8 个整数）")
    if not shape_ok:
        ok = False
        print("  ✗ 走点组返回的不是 (动作, 回报) —— 这正是崩溃的原因")

    act, rep = out if shape_ok else ([], None)
    pitch_bin = act[3] if len(act) == 8 else 12
    yaw_bin = act[4] if len(act) == 8 else 12
    print(f"3 第一拍动作 = {act}｜俯仰档 {pitch_bin}（期望 ≠12，即先低头检查）"
          f"、原地未走（前进={act[0] if act else '-'}）")
    if pitch_bin == 12:
        ok = False
        print("  ✗ 遇到水没有先低头检查")
    if len(act) == 8 and act[0] != 0:
        ok = False
        print("  ✗ 遇到水还往前迈了")

    # 4 · 确认是水 → **本地不转**（撤掉自动转向，交给模型）+ 本组结束 + 把"前方是水"当事实带上
    obs_low = obs_water()
    obs_low["orientation"]["pitch"] = 45.0
    sk.w2 = {}
    r = sk.run or {}
    r["避水"] = 1
    out2 = sk.step(obs_low)
    act2, rep2 = out2 if isinstance(out2, tuple) else (out2, None)
    no_turn = len(act2) == 8 and act2[4] == 12
    level = len(act2) == 8 and act2[3] != 15          # 不再是“低头 45”，而是回正
    fact = bool((sk.w2 or {}).get("wet_note"))
    print(f"4 确认是水 → 不转={no_turn}（期望 True）、回正={level}（期望 True）、"
          f"事实带上了={fact}（期望 True）")
    if not (no_turn and level and fact):
        ok = False
        print("  ✗ 确认是水后仍然本地转向 / 没回正 / 没把事实交给模型")

    # 5 · 水之外的方块不许触发低头检查（避免走路一直低头）
    obs_grass = obs_water()
    obs_grass["crosshair_hit"] = {"block_name": "grass_block", "block_distance": 2.0,
                                  "traced_block_x": 0, "traced_block_y": 63,
                                  "traced_block_z": 2}
    sk2 = mod.Skills()
    sk2.world = mod.WorldMap()
    sk2.start("Walk_to_point", obs_grass, x=0, z=10)
    out3 = sk2.step(obs_grass)
    act3 = out3[0] if isinstance(out3, tuple) else out3
    print(f"5 前方是草方块时动作 = {act3}（期望俯仰 12，不低头）")
    if len(act3) == 8 and act3[3] != 12:
        ok = False
        print("  ✗ 前方不是水也低头了（会让走路一直低头）")

    print("全部通过" if ok else "有失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
