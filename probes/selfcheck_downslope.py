"""下坡核查自检（0 成本，假世界）。覆盖 [我] 2026-12-05 定的四种情况 + AIM/重问。

跑法：python probes/selfcheck_downslope.py   （退出码 0 = 全过）
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "agent", "exp-craft"))
import tree_stage as T   # noqa: E402

NOOP = [0, 0, 0, 12, 12, 0, 0, 0]


def make_stage():
    st = T.TreeStage(ask=lambda *a, **k: [], log_count=lambda obs: 0, say=lambda *a, **k: None)
    return st


def obs(x=100.5, y=70.0, z=200.5, yaw=0.0, pitch=0.0, step=1):
    return {
        "position": [x, y, z],
        "orientation": {"yaw": yaw, "pitch": pitch},
        "crosshair_hit": {"block_name": "stone", "block_distance": 1.5,
                          "traced_block_x": int(x), "traced_block_y": int(y) - 1,
                          "traced_block_z": int(z) + 1},
        "inventory": [], "image_jpeg_base64": "", "step": step,
        "craftable": [], "nearby_tools": {"table": False, "furnace": False},
        "health": 20.0, "last_action": None,
    }


def front_marked(st, x, z):
    c = st.map.cell(x, z)
    return "验" in c["mark"]


def case_aim():
    st = make_stage()
    st.ds_pending, st.ds_stage = True, None
    act = st._downslope_step(obs(pitch=0.0))
    assert act is not None and act[3] != 12, "AIM：应当先摆俯角"
    act2 = st._downslope_step(obs(pitch=T.DS_PITCH))
    assert act2 == NOOP and st.ds_stage == "ASK", "AIM 到位后应当转 ASK 并空一拍（去拍图）"
    return "AIM 摆俯角 → ASK"


def case_no_water():
    st = make_stage()
    st.ds_pending, st.ds_stage = True, "ASK"
    st._ask_downslope = lambda o: {"水": "无", "远近": "无", "坑": "无"}
    act = st._downslope_step(obs())
    assert act == NOOP and not st.ds_pending, "无水应当继续走"
    assert not front_marked(st, 100, 201), "无水不该封前方那一列"
    return "无水 → 继续走"


def case_near_water():
    st = make_stage()
    st.ds_pending, st.ds_stage = True, "ASK"
    st._ask_downslope = lambda o: {"水": "有", "远近": "近", "坑": "无"}
    act = st._downslope_step(obs())
    assert act == NOOP and not st.ds_pending, "近处有水 → 这一拍不前进"
    assert front_marked(st, 100, 201), "近处有水 → 前方那一列要封（交绕行）"
    return "水在近处 → 封前方列、交绕行"


def case_far_water():
    st = make_stage()
    st.ds_pending, st.ds_stage = True, "ASK"
    st._ask_downslope = lambda o: {"水": "有", "远近": "远", "坑": "无"}
    act = st._downslope_step(obs())
    assert act == NOOP and not st.ds_pending
    assert st.ds_recheck_left == T.DS_RECHECK_GRID, "远处有水 → 记下 3 格后再核"
    assert not front_marked(st, 100, 201), "远处有水不该立刻封路"
    # 走满 3 格 → 重新待查
    st.moved_now = 3.1
    st.ds_stage = "AIM"
    act2 = st._downslope_step(obs(pitch=0.0))
    assert st.ds_pending and act2 is not None, "走够距离应当重新俯瞰再核"
    return "水在远处 → 走 3 格再核"


def case_pit():
    st = make_stage()
    st.ds_pending, st.ds_stage = True, "ASK"
    st._ask_downslope = lambda o: {"水": "无", "远近": "无", "坑": "有"}
    st._downslope_step(obs())
    assert front_marked(st, 100, 201), "有坑 → 前方那一列要封"
    return "有坑 → 封前方列"


def case_unclear():
    st = make_stage()
    st.ds_pending, st.ds_stage = True, "ASK"
    st._ask_downslope = lambda o: None
    act = st._downslope_step(obs())
    assert act is not None and act[4] == 15, "问不出 → 转 45° 再看"
    n = 0
    while st.ds_pending and n < 10:
        st.ds_stage = "ASK"
        act = st._downslope_step(obs(pitch=T.DS_PITCH))
        n += 1
    assert not st.ds_pending, "连续问不出应当收手（按危险拦下）"
    assert front_marked(st, 100, 201), "连续问不出 → 封前方那一列"
    return "看不清 → 换向再看 → 仍不行按危险拦下"


def case_pitch_yield():
    st = make_stage()
    st.ds_pending, st.ds_stage = True, "AIM"
    act = st._pitch_rule(obs(pitch=60.0))
    assert act is None, "下坡核查期间平视规则必须让位（否则 0°↔60° 每拍翻、人原地不动）"
    st.ds_pending, st.ds_stage = False, None
    act = st._pitch_rule(obs(pitch=60.0))
    assert act is not None and act[3] != 12, "不核查时应照旧掰回平视"
    return "下坡核查时平视让位 / 平时照旧"


def main():
    cases = [case_aim, case_no_water, case_near_water, case_far_water, case_pit, case_unclear, case_pitch_yield]
    ok = 0
    for fn in cases:
        msg = fn()
        ok += 1
        print(f"[PASS] {fn.__name__}: {msg}")
    print(f"\n{ok}/{len(cases)} 通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
