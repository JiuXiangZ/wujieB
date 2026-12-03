"""零成本自检台 · 「这一格这一边试过不行」按格记住 + 左右都不行就原路回退（[我] 2026-12-03 批准）

依据 world-u2rgvncd（seed46g）：同一格反复「卡住 → 本地后退一格 → 这一格上次问过了 →
还是往左绕」300 拍。原因是 side_memo 把方向按格钉死，而 a_det_bad / b_det_bad
在好几个分支被清空，等于"忘了这边不行"。

修法：另加一份按格记的 side_bad_memo —— 绕行挑边时先扣掉；左右都扣完 → 立刻原路回退。

用法：python probes/selfcheck_side_memo.py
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
    st = mod.TreeStage(ask=lambda p, i="": "", log_count=lambda o: 0, say=SAID.append)
    return st


POS = (100.5, 70.0, 200.5)          # 站在 (100,200) 这一格


def main():
    ok = 0
    total = 0

    # A · 记下「这一格往左不行」→ 挑边必须选右
    total += 1
    st = new_stage()
    st._note_side_bad(POS, "左")
    ang = st._a_detour_start(POS, 0.0)
    cond = ang is not None and st.a_det_side == "右"
    print(f"[A] 左试过不行 → 挑到的边={st.a_det_side}（期望 右）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # B · 左右都记过 → 挑不出边，并且立刻进「原路回退」
    total += 1
    st = new_stage()
    st.prev = (POS[0], POS[2])
    st.trail = [(99, 200), (99, 201), (100, 201), (100, 200)]   # 走过的格子（回退要用）
    st._note_side_bad(POS, "左")
    st._note_side_bad(POS, "右")
    ang = st._a_detour_start(POS, 0.0)
    cond = ang is None and st.retreat_left > 0
    print(f"[B] 左右都试过不行 → 方向={ang}、回退剩余={st.retreat_left}"
          f"（期望 None 且 >0）-> {'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # C · 换到别的格 → 旧格的记忆不干扰
    total += 1
    st = new_stage()
    st._note_side_bad(POS, "左")
    other = (POS[0] + 3.0, POS[1], POS[2])
    ang = st._a_detour_start(other, 0.0)
    cond = ang is not None and st.a_det_side == "左"      # 新地方左可试
    print(f"[C] 在别的格挑边={st.a_det_side}（期望 左，不被旧格记忆影响）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # D · B 侧（W2）同样生效：左不行 → 选右
    total += 1
    st = new_stage()
    st._note_side_bad(POS, "左")
    started = st._b_detour_start(0.0, POS)
    cond = started and st.b_det_side == 1                  # 1 = 右
    print(f"[D] W2 绕行：左试过不行 → 选到的边={st.b_det_side}（1=右）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # E · B 侧左右都记过 → 立刻回退
    total += 1
    st = new_stage()
    st.prev = (POS[0], POS[2])
    st.trail = [(99, 200), (99, 201), (100, 201), (100, 200)]
    st._note_side_bad(POS, "左")
    st._note_side_bad(POS, "右")
    started = st._b_detour_start(0.0, POS)
    cond = (not started) and st.retreat_left > 0
    print(f"[E] W2 左右都试过不行 → 开始绕行={started}、回退剩余={st.retreat_left}-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    # F · 记忆上限：格数不会无限涨
    total += 1
    st = new_stage()
    for i in range(400):
        st._note_side_bad((float(i), 70.0, 0.5), "左")
    cond = len(st.side_bad_memo) <= 310
    print(f"[F] 记 400 格后 memo 大小={len(st.side_bad_memo)}（期望 ≤310）-> "
          f"{'OK' if cond else 'FAIL'}")
    ok += 1 if cond else 0

    print(f"\n结果：{ok}/{total} 通过")
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())
