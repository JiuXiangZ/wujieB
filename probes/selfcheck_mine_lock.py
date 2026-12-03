"""零成本自检台 · 挖掘锁「打方块时不插别的动作」+ 树叶拍数上限（[我] 2026-12-03 批准）

依据（27 局 steps.jsonl 全扫，真打掉的 29 段）：
  树叶需要 1~6 拍 13 段、**10 拍** 10 段、**12 拍** 6 段；
  而旧上限 8 拍正好把 10~12 拍那 16 段全部拉黑。
  机制：一个环境步 = 1 tick，一次攻击只推进 1 tick 进度
        → 拍数 ≈ 硬度 × 1.5 ÷ 工具速度 × 20（树叶 0.2→6；原木 2.0→60，实测 65；工作台 80）。
  进度一被中断就清零，所以 step() 一开头先查挖掘锁，锁定期间只发攻击。

用法：python probes/selfcheck_mine_lock.py
"""
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "agent", "exp-craft", "tree_stage.py")
spec = importlib.util.spec_from_file_location("tree_stage_under_test", SRC)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

SAID = []


def new_stage():
    SAID.clear()
    return mod.TreeStage(ask=lambda p, i="": "", log_count=lambda o: 0,
                         say=SAID.append)


def obs(x=144.70, z=181.70, yaw=0.0, dist=0.42, name="leaves",
        cell=(144, 68, 182), y=67.0):
    return {
        "position": [float(x), float(y), float(z)],
        "orientation": {"yaw": float(yaw), "pitch": 0.0},
        "crosshair_hit": {"block_name": name, "block_distance": float(dist),
                          "traced_block_x": cell[0], "traced_block_y": cell[1],
                          "traced_block_z": cell[2], "harvest_level": 0,
                          "is_tool_not_required": True, "range_meters": 10},
        "inventory": [], "health": 20.0, "image_jpeg_base64": "",
        "noop_action": list(mod.NOOP), "step": 0, "step_limit": None,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "last_action": None,
    }


def main():
    ok = 0
    total = 0

    # A · 上锁：_lock_mine 返回攻击动作，并记住那一格
    total += 1
    st = new_stage()
    a = st._lock_mine((144, 68, 182))
    cond = a is not None and a[5] == 3 and st.mine_lock_cell == (144, 68, 182)
    print(f"[A] 上锁：动作={a}、锁={st.mine_lock_cell}（期望攻击 + 锁定该格）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # B · 锁定期间准心还指着同一块 → 每拍都继续攻击（不再走别的逻辑）
    total += 1
    st = new_stage()
    st._lock_mine((144, 68, 182))
    acts = [st._mine_lock_step(obs()) for _ in range(3)]
    cond = all(x is not None and x[5] == 3 for x in acts) and st.mine_lock_n == 3
    print(f"[B] 连打 3 拍：{acts[-1]}、已连打 {st.mine_lock_n}（期望全是攻击）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # C · 准心换到别的方块 → 立刻解锁，交回正常流程
    total += 1
    st = new_stage()
    st._lock_mine((144, 68, 182))
    a = st._mine_lock_step(obs(cell=(145, 68, 182)))
    cond = a is None and st.mine_lock_cell is None
    print(f"[C] 准心移到别的格：动作={a}、锁={st.mine_lock_cell}（期望 None/None）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # D · 连打满 MINE_LOCK_MAX 拍 → 放手（防止锁死在打不动的方块上）
    total += 1
    st = new_stage()
    st._lock_mine((144, 68, 182))
    for _ in range(mod.MINE_LOCK_MAX):
        st._mine_lock_step(obs())
    a = st._mine_lock_step(obs())
    cond = a is None and st.mine_lock_cell is None
    print(f"[D] 连打满 {mod.MINE_LOCK_MAX} 拍：动作={a}（期望 None，自动放手）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # E · 贴脸 0.42 米不再是"后退"，而是攻击并上锁（撤掉基于错误结论的后退改法）
    total += 1
    st = new_stage()
    o = obs(dist=0.42, cell=(144, 68, 182))
    a = st._leaf_block_clear(o, tuple(o["position"]), o["orientation"])
    cond = a is not None and a[5] == 3 and st.mine_lock_cell == (144, 68, 182)
    print(f"[E] 挡路树叶 @0.42 米：动作={a}（期望攻击 + 上锁，不再后退）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # F · 树叶拍数上限必须是 14（历史最长 12 拍 + 2 拍余量）
    total += 1
    cond = mod.LEAF_MAX_HITS == 14
    print(f"[F] LEAF_MAX_HITS={mod.LEAF_MAX_HITS}（期望 14）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # G · step() 里挖掘锁必须在最前面（源码顺序检查）
    total += 1
    src = open(SRC, encoding="utf-8").read()
    i_lock = src.find("_lock = self._mine_lock_step(observation)")
    i_water = src.find("return self._water_gate(observation, self._step_inner(observation))")
    cond = i_lock > 0 and i_water > i_lock
    print(f"[G] step() 中挖掘锁排在其它判定之前：{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
