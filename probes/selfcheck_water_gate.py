"""零成本自检台 · 水门「命中水就要核对」（[我] 2026-12-03 批准）

依据 world-uuy1btjy（seed46 成功局，唯一一次死亡）：
  步 199~202 准心连续命中 water，但那几拍动作是「低头 / 原地」（人正在顺坡下落 y64→63→62），
  旧水门要求"这一拍必须是前进"→ 直接放行；等步 204 真发出「前进」时准心已经打空，
  命中水的前提没了 → 两拍错开 → 人走进湖里泡 1000+ 拍淹死（丢 2 分）。

用法：python probes/selfcheck_water_gate.py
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
    return mod.TreeStage(ask=lambda p, i="": "", log_count=lambda o: 0, say=SAID.append)


def obs(name="water", dist=2.0, cell=(123, 62, 194), x=123.5, z=193.5, yaw=0.0):
    return {
        "position": [float(x), 62.0, float(z)],
        "orientation": {"yaw": float(yaw), "pitch": 0.0},
        "crosshair_hit": {"block_name": name, "block_distance": float(dist),
                          "traced_block_x": cell[0], "traced_block_y": cell[1],
                          "traced_block_z": cell[2], "harvest_level": 0,
                          "is_tool_not_required": True, "range_meters": 10},
        "inventory": [], "health": 20.0, "image_jpeg_base64": "",
        "noop_action": list(mod.NOOP), "step": 200, "step_limit": None,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "last_action": None,
    }


def main():
    ok = 0
    total = 0
    forward = [1, 0, 0, 12, 12, 0, 0, 0]
    noop = list(mod.NOOP)

    # A · 真机那一幕：动作是「原地」+ 准心命中水 → 必须拦下来并开始核对
    total += 1
    st = new_stage()
    out = st._water_gate(obs(), noop)
    cond = out is not None and out[0] == 0 and st.insp_on
    print(f"[A] 原地 + 命中水：返回={out}、已启动核对={st.insp_on}（期望不前进且启动核对）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # B · 前进 + 命中水 → 同样拦
    total += 1
    st = new_stage()
    out = st._water_gate(obs(), forward)
    cond = out is not None and out[0] == 0
    print(f"[B] 前进 + 命中水：返回={out}（期望不前进）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # C · 命中实心 → 原动作放行
    total += 1
    st = new_stage()
    out = st._water_gate(obs(name="grass_block"), forward)
    cond = out == forward
    print(f"[C] 命中草方块：返回={out}（期望原样放行）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # D · 8 格外命中水（只剩"大概"）→ 按精度红线放行
    total += 1
    st = new_stage()
    out = st._water_gate(obs(dist=9.0), forward)
    cond = out == forward
    print(f"[D] 命中水但 9 米（超 8 格精度红线）：返回={out}（期望放行）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # E · 面前那一列核过能走（标「实」）→ 不再反复拦
    total += 1
    st = new_stage()
    fx, fz = mod.front_cell((123.5, 62.0, 193.5), 0.0)
    st.map.cell(fx, fz)["mark"].add("实")
    out = st._water_gate(obs(), forward)
    cond = out == forward
    print(f"[E] 面前那一列核过是实心：返回={out}（期望放行，不重复核）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # F · 正在核这一列 → 放行（不重复拦）
    total += 1
    st = new_stage()
    o = obs()
    fx, fz = mod.front_cell((123.5, 62.0, 193.5), 0.0)
    st.insp_on = True
    st.insp_cell = (fx, 61, fz)
    out = st._water_gate(o, forward)
    cond = out == forward
    print(f"[F] 正在核这一列：返回={out}（期望放行，不重复拦）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # G · 这一列已核过是水、绕行已经开跑 → 放行（否则绕行被饿死）
    total += 1
    st = new_stage()
    st.has_tree = True
    fx, fz = mod.front_cell((123.5, 62.0, 193.5), 0.0)
    cw = st.map.cell(fx, fz)
    cw["mark"].add("验")
    cw["water"] = 2
    st.b_det_ang = 90.0                      # 绕行已经在跑
    out = st._water_gate(obs(), forward)
    cond = out == forward
    print(f"[G] 已核过是水 + 绕行已开跑：返回={out}（期望放行）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # H · 已核过是水但还没开始绕 → 拦一拍并开绕（不能原地干站）
    total += 1
    st = new_stage()
    st.has_tree = True
    st.b_det_base = None
    fx, fz = mod.front_cell((123.5, 62.0, 193.5), 0.0)
    cw = st.map.cell(fx, fz)
    cw["mark"].add("验")
    cw["water"] = 2
    out = st._water_gate(obs(), forward)
    cond = out is not None and out[0] == 0 and st.b_det_ang is not None
    print(f"[H] 已核过是水、还没绕：返回={out}、绕行角={st.b_det_ang}（期望不前进且开绕）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
