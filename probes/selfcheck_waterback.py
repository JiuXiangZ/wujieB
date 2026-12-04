"""平高水域自救自检（0 成本，假世界）。[我] 2026-12-05 定：走进去的一刻后退+跳、标记这一格。

跑法：python probes/selfcheck_waterback.py   （退出码 0 = 全过）
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent", "exp-craft"))
import tree_stage as T   # noqa: E402


def make_stage():
    return T.TreeStage(ask=lambda *a, **k: [], log_count=lambda o: 0, say=lambda *a, **k: None)


def obs(x=139.19, y=61.0, z=210.42, cx_name="water", cx_dist=0.7,
        cx_cell=(139, 62, 210), yaw=0.0, step=1):
    return {
        "position": [x, y, z],
        "orientation": {"yaw": yaw, "pitch": 0.0},
        "crosshair_hit": {"block_name": cx_name, "block_distance": cx_dist,
                          "traced_block_x": cx_cell[0], "traced_block_y": cx_cell[1],
                          "traced_block_z": cx_cell[2]},
        "inventory": [], "image_jpeg_base64": "", "step": step,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": None,
    }


def case_back_jump():
    st = make_stage()
    act = st._water_gate(obs(), list(T.NOOP))
    assert act[:3] == [2, 0, 1], f"站在水里 → 应当后退+跳，得到 {act}"
    c = st.map.cell(139, 210)
    assert c["step"] == 0 and "验" in c["mark"], "这一格必须标成验过的水"
    return "站进水里 → 后退+跳 + 标记这一格"


def case_not_own_cell():
    st = make_stage()
    # 水在远处（别的列、3 米外）→ 不该触发自救
    act = st._water_gate(obs(cx_cell=(150, 62, 220), cx_dist=3.0), list(T.NOOP))
    assert act[:3] != [2, 0, 1], "不是自己这一格的水，不该后退"
    return "远处的水不触发自救"


def case_three_times():
    st = make_stage()
    for _ in range(3):
        st._water_gate(obs(), list(T.NOOP))
    act = st._water_gate(obs(), list(T.NOOP))
    # 第 4 次 → 交给脱困/回退，不再是后退+跳
    assert act[:3] != [2, 0, 1], "连退 3 次还在水里 → 改走回退"
    return "连退 3 次仍在水里 → 转回退"


def case_turn90():
    st = make_stage()
    a1 = st._water_gate(obs(), list(T.NOOP))            # 站水里 → 后退+跳
    assert a1[:3] == [2, 0, 1]
    # 下一拍已经在岸上（准心不再是水）→ 应当转 90°（6 档）
    a2 = st._water_gate(obs(cx_name="grass_block", cx_cell=(139, 63, 210)), list(T.NOOP))
    assert a2[4] == 18, f"退出水面后应转 90°（12+6），得到 {a2}"
    a3 = st._water_gate(obs(cx_name="grass_block", cx_cell=(139, 63, 210)), list(T.NOOP))
    assert a3[4] != 18, "只转一次 90°，不能每拍都转"
    return "退出水面 → 转 90°（只转一次）"


def main():
    cases = [case_back_jump, case_not_own_cell, case_three_times, case_turn90]
    for fn in cases:
        msg = fn()
        print(f"[PASS] {fn.__name__}: {msg}")
    print(f"\n{len(cases)}/{len(cases)} 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
